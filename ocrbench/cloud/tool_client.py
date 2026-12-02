"""Subprocess command runner and container / Git / GitHub CLI client methods."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from ocrbench.cloud.clients import CloudToolError, CommandResult, CommandRunner


class SubprocessCommandRunner:
    """Subprocess-backed CommandRunner."""

    def run(
        self,
        cmd: list[str],
        *,
        cwd: Path | None = None,
        stdin_text: str | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandResult:
        merged_env = dict(os.environ)
        if env:
            merged_env.update(env)
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd is not None else None,
            input=stdin_text,
            env=merged_env,
            capture_output=True,
            text=True,
            check=False,
        )
        return CommandResult(returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)

    def which(self, executable: str) -> str | None:
        return shutil.which(executable)


def require_ok(res: CommandResult, action: str) -> str:
    """Return stdout if returncode == 0, else raise CloudToolError."""
    if res.returncode != 0:
        detail = res.stderr.strip() or res.stdout.strip() or f"exit {res.returncode}"
        raise CloudToolError(f"{action} failed: {detail}")
    return res.stdout


class LocalToolsMixin:
    """Container, prepare-script, GitHub CLI, and Git CLI methods."""

    _runner: CommandRunner

    def which(self, tool: str) -> str | None:
        return self._runner.which(tool)

    def run_container(
        self,
        *,
        runtime: str,
        image_ref: str,
        command: list[str],
        volumes: list[tuple[Path, str, str]],
        env: dict[str, str] | None = None,
        network: str | None = None,
    ) -> CommandResult:
        cmd = [runtime, "run", "--rm"]
        if network:
            cmd.append(f"--network={network}")
        for host_path, container_path, mode in volumes:
            cmd.extend(["-v", f"{host_path}:{container_path}:{mode}"])
        for k, v in sorted((env or {}).items()):
            cmd.extend(["-e", f"{k}={v}"])
        cmd.append(image_ref)
        cmd.extend(command)
        return self._runner.run(cmd)

    def run_prepare_script(
        self, script_path: Path, dataset_dir: Path, output_dir: Path
    ) -> CommandResult:
        if script_path.suffix == ".py":
            cmd = [sys.executable, str(script_path), "--output-dir", str(output_dir)]
        else:
            cmd = [str(script_path), "--output-dir", str(output_dir)]
        return self._runner.run(cmd, cwd=dataset_dir)

    def resolve_image_digest(self, runtime: str, full_tag_ref: str) -> str:
        res = self._runner.run([runtime, "manifest", "inspect", full_tag_ref])
        if res.returncode == 0 and res.stdout.strip():
            data = res.stdout.encode("utf-8")
            try:
                manifest_json = json.loads(res.stdout)
            except json.JSONDecodeError:
                manifest_json = None
            if isinstance(manifest_json, dict) and isinstance(manifest_json.get("manifests"), list):
                for entry in manifest_json["manifests"]:
                    if not isinstance(entry, dict):
                        continue
                    plat = entry.get("platform") or {}
                    ann = entry.get("annotations") or {}
                    if (
                        ann.get("vnd.docker.reference.type") == "attestation-manifest"
                        or plat.get("os") == "unknown"
                        or plat.get("architecture") == "unknown"
                    ):
                        continue
                    digest = entry.get("digest")
                    if (
                        plat.get("os") == "linux"
                        and plat.get("architecture") == "amd64"
                        and isinstance(digest, str)
                        and re.match(r"^sha256:[0-9a-f]{64}$", digest)
                    ):
                        return digest
                return f"sha256:{hashlib.sha256(data).hexdigest()}"
            if isinstance(manifest_json, dict):
                return f"sha256:{hashlib.sha256(data).hexdigest()}"
        require_ok(self._runner.run([runtime, "pull", full_tag_ref]), f"{runtime} pull")
        inspect_res = self._runner.run(
            [runtime, "image", "inspect", full_tag_ref, "--format={{.Digest}}"]
        )
        digest = require_ok(inspect_res, f"{runtime} inspect {full_tag_ref}").strip()
        if not re.match(r"^sha256:[0-9a-f]{64}$", digest):
            raise CloudToolError(f"Invalid digest returned for {full_tag_ref}: {digest!r}")
        return digest

    def gh_release_exists(self, tag: str, *, repo_root: Path) -> bool:
        return self._runner.run(["gh", "release", "view", tag], cwd=repo_root).returncode == 0

    def gh_release_create(self, tag: str, title: str, notes: str, *, repo_root: Path) -> None:
        require_ok(
            self._runner.run(
                ["gh", "release", "create", tag, "--title", title, "--notes", notes], cwd=repo_root
            ),
            f"gh release create {tag}",
        )

    def gh_release_upload(self, tag: str, files: list[Path], *, repo_root: Path) -> None:
        if not files:
            return
        cmd = ["gh", "release", "upload", tag, "--clobber", *[str(f) for f in files]]
        require_ok(self._runner.run(cmd, cwd=repo_root), f"gh release upload {tag}")

    def git_status_porcelain(self, repo_root: Path) -> list[str]:
        out = require_ok(
            self._runner.run(["git", "status", "--porcelain"], cwd=repo_root), "git status"
        )
        return [line for line in out.splitlines() if line.strip()]

    def git_add(self, repo_root: Path, paths: list[Path]) -> None:
        if paths:
            require_ok(
                self._runner.run(["git", "add", *[str(p) for p in paths]], cwd=repo_root),
                "git add",
            )

    def git_commit(self, repo_root: Path, message: str, *, paths: list[Path] | None = None) -> str:
        cmd = ["git", "commit", "-m", message]
        if paths:
            cmd.extend(["--", *[str(p) for p in paths]])
        require_ok(self._runner.run(cmd, cwd=repo_root), "git commit")
        return require_ok(
            self._runner.run(["git", "rev-parse", "HEAD"], cwd=repo_root), "git rev-parse"
        ).strip()

    def git_push(self, repo_root: Path) -> None:
        require_ok(self._runner.run(["git", "push"], cwd=repo_root), "git push")
