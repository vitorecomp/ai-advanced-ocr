"""Repository quality checks invoked by `./bench check`."""

import shutil
import subprocess
import sys
from pathlib import Path


def _python_in_venv(repo_root: Path) -> str:
    venv_py = repo_root / ".venv" / "bin" / "python"
    if venv_py.is_file():
        return str(venv_py)
    return sys.executable


def _run_step(label: str, cmd: list[str], cwd: Path) -> int:
    print(f"==> {label}: {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, cwd=str(cwd), check=False)
    if proc.returncode != 0:
        print(f"FAILED: {label} (exit {proc.returncode})", file=sys.stderr)
    return proc.returncode


def run_checks(repo_root: Path) -> int:
    """Run ruff lint/format, mypy, pytest, and Terraform validation when infra/ has .tf files."""
    py = _python_in_venv(repo_root)
    steps: list[tuple[str, list[str]]] = [
        ("ruff check", [py, "-m", "ruff", "check", "."]),
        ("ruff format", [py, "-m", "ruff", "format", "--check", "."]),
        ("mypy", [py, "-m", "mypy", "ocrbench", "tests"]),
        ("pytest", [py, "-m", "pytest"]),
    ]

    for label, cmd in steps:
        rc = _run_step(label, cmd, repo_root)
        if rc != 0:
            return rc

    infra_dir = repo_root / "infra"
    tf_files = list(infra_dir.glob("*.tf")) if infra_dir.is_dir() else []
    if tf_files:
        tf_bin = shutil.which("terraform")
        if not tf_bin:
            print("FAILED: terraform binary not found while infra/*.tf exists", file=sys.stderr)
            return 1
        for label, cmd in (
            ("terraform fmt", [tf_bin, "fmt", "-check", "-recursive", str(infra_dir)]),
            (
                "terraform init",
                [tf_bin, f"-chdir={infra_dir}", "init", "-backend=false", "-input=false"],
            ),
            ("terraform validate", [tf_bin, f"-chdir={infra_dir}", "validate"]),
        ):
            rc = _run_step(label, cmd, repo_root)
            if rc != 0:
                return rc
        tflint_bin = shutil.which("tflint")
        if tflint_bin:
            rc = _run_step("tflint", [tflint_bin, f"--chdir={infra_dir}"], repo_root)
            if rc != 0:
                return rc
    else:
        print("==> terraform: skipped (no infra/*.tf files yet)", flush=True)

    print("ALL CHECKS PASSED", flush=True)
    return 0
