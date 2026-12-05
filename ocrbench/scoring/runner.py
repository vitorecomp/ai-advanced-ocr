"""Scorer execution wrapper for local sample and containerized official scorers."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ocrbench.errors import BenchError, ValidationError
from ocrbench.images import ImagesLock, load_images_lock
from ocrbench.manifests import DatasetManifest, ScorerManifest

ZERO_DIGEST = "sha256:" + ("0" * 64)
CommandRunner = Callable[[Sequence[str], Path | None], None]


def _default_command_runner(cmd: Sequence[str], cwd: Path | None) -> None:
    subprocess.run(list(cmd), cwd=cwd, check=True)


def _find_repo_root(dataset: DatasetManifest, scorer: ScorerManifest) -> Path | None:
    for path_attr in (scorer.path, dataset.path):
        if path_attr is not None:
            resolved = path_attr.resolve()
            if len(resolved.parents) >= 3:
                return resolved.parents[2]
    return None


def resolve_scorer_digest(
    scorer: ScorerManifest,
    *,
    repo_root: Path | None = None,
    images_lock: ImagesLock | None = None,
) -> str:
    """Resolve the pinned scorer container digest from images.lock.yaml or return zero digest."""
    lock = images_lock
    if lock is None and repo_root is not None:
        lock_path = repo_root / "images.lock.yaml"
        if lock_path.is_file():
            lock = load_images_lock(lock_path)
    if lock is not None and scorer.id in lock.scorers:
        return lock.scorers[scorer.id].digest
    return ZERO_DIGEST


def _resolve_scorer_image_ref(scorer: ScorerManifest, images_lock: ImagesLock | None) -> str:
    if images_lock is not None and scorer.id in images_lock.scorers:
        return images_lock.scorers[scorer.id].full_ref(images_lock.registry)
    return str(scorer.container["image_name"])


def _detect_container_runtime(preferred: str | None = None) -> str:
    if preferred:
        if shutil.which(preferred) is None:
            raise BenchError(f"Requested container runtime {preferred!r} not found on PATH")
        return preferred
    for candidate in ("podman", "docker"):
        if shutil.which(candidate) is not None:
            return candidate
    raise BenchError("Container runtime ('podman' or 'docker') not found on PATH")


def _stage_predictions(
    predictions_dir: Path,
    staged_dir: Path,
    manifest_path: Path | None,
) -> None:
    """Copy predicted <page_id>.md files and emit 0-byte files for missing pages."""
    staged_dir.mkdir(parents=True, exist_ok=True)
    src_pages = (
        predictions_dir / "pages" if (predictions_dir / "pages").is_dir() else predictions_dir
    )

    if manifest_path is not None and manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for entry in manifest.get("pages", []):
            pid = str(entry["page_id"])
            src = src_pages / f"{pid}.md"
            text = src.read_text(encoding="utf-8") if src.is_file() else ""
            (staged_dir / f"{pid}.md").write_text(text, encoding="utf-8")
        return

    if src_pages.is_dir():
        for md in sorted(src_pages.glob("*.md")):
            shutil.copy2(md, staged_dir / md.name)


def _format_command(
    template: Sequence[str],
    *,
    predictions_dir: Path,
    ground_truth_dir: Path,
    manifest_path: Path | None,
    output_json: Path,
    workers: int | None = None,
) -> list[str]:
    mapping = {
        "predictions_dir": str(predictions_dir),
        "ground_truth_dir": str(ground_truth_dir),
        "manifest": str(manifest_path) if manifest_path is not None else "",
        "output_json": str(output_json),
        "workers": str(workers) if workers is not None else "",
    }
    formatted: list[str] = []
    skip_next = False
    for idx, token in enumerate(template):
        if skip_next:
            skip_next = False
            continue
        if token == "--manifest" and idx + 1 < len(template) and "{manifest}" in template[idx + 1]:
            if manifest_path is None:
                skip_next = True
                continue
        if token == "--workers" and idx + 1 < len(template) and "{workers}" in template[idx + 1]:
            if workers is None:
                skip_next = True
                continue
        formatted.append(token.format(**mapping))
    return formatted


def _normalize_scoring_payload(
    raw: Mapping[str, Any],
    *,
    scorer: ScorerManifest,
    scorer_image_digest: str,
) -> dict[str, Any]:
    for required in ("overall", "metrics"):
        if required not in raw:
            raise ValidationError(f"Scorer {scorer.id!r} output missing required key {required!r}")
    if not isinstance(raw["metrics"], Mapping):
        raise ValidationError(f"Scorer {scorer.id!r} 'metrics' must be a mapping")
    return {
        "scorer": str(raw.get("scorer") or scorer.id),
        "scorer_version": str(raw.get("scorer_version") or scorer.version),
        "scorer_commit": str(raw.get("scorer_commit") or scorer.upstream["commit"]),
        "scorer_image_digest": scorer_image_digest,
        "scored_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "overall": raw["overall"],
        "metrics": dict(raw["metrics"]),
        "by_doc_type": dict(raw.get("by_doc_type") or {}),
    }


def score_outputs(
    *,
    predictions_dir: Path,
    ground_truth_dir: Path,
    dataset: DatasetManifest,
    scorer: ScorerManifest,
    local: bool = False,
    scorer_image_digest: str | None = None,
    images_lock: ImagesLock | None = None,
    container_runtime: str | None = None,
    command_runner: CommandRunner | None = None,
    workers: int | None = None,
) -> dict[str, Any]:
    """Score page predictions using the local sample scorer or pinned scorer container."""
    if workers is not None and workers < 1:
        raise ValidationError(f"Scorer workers must be >= 1, got {workers}")
    repo_root = _find_repo_root(dataset, scorer)
    lock = images_lock
    if lock is None and repo_root is not None:
        lock_path = repo_root / "images.lock.yaml"
        if lock_path.is_file():
            lock = load_images_lock(lock_path)
    digest = scorer_image_digest or resolve_scorer_digest(
        scorer, repo_root=repo_root, images_lock=lock
    )

    manifest_candidate = ground_truth_dir.parent / "manifest.json"
    if not manifest_candidate.is_file() and dataset.path is not None:
        alt = dataset.path.parent / "manifest.json"
        if alt.is_file():
            manifest_candidate = alt
    manifest_path = manifest_candidate if manifest_candidate.is_file() else None
    runner = command_runner or _default_command_runner

    with tempfile.TemporaryDirectory(prefix=f"score_{scorer.id}_") as tmpdir:
        tmp = Path(tmpdir)
        staged_preds = tmp / "predictions"
        _stage_predictions(predictions_dir, staged_preds, manifest_path)
        output_json = tmp / "output" / "score.json"
        output_json.parent.mkdir(parents=True, exist_ok=True)

        use_local_python = local and (
            scorer.id == "sample" or str(scorer.upstream.get("commit")) == "local"
        )
        if use_local_python:
            cmd = _format_command(
                scorer.command,
                predictions_dir=staged_preds,
                ground_truth_dir=ground_truth_dir,
                manifest_path=manifest_path,
                output_json=output_json,
                workers=workers,
            )
            if cmd and cmd[0] in ("python", "python3"):
                cmd[0] = sys.executable
            runner(cmd, repo_root)
        else:
            runtime = _detect_container_runtime(container_runtime)
            image_ref = _resolve_scorer_image_ref(scorer, lock)
            inner_cmd = _format_command(
                scorer.command,
                predictions_dir=Path("/work/predictions"),
                ground_truth_dir=Path("/work/ground_truth"),
                manifest_path=Path("/work/manifest.json") if manifest_path else None,
                output_json=Path("/work/output/score.json"),
                workers=workers,
            )
            container_cmd = [
                runtime,
                "run",
                "--rm",
                "--network=none",
                "--pids-limit",
                "8192",
                # Prevent nested OpenMP/BLAS/ImageMagick thread storms (e.g. ImageMagick
                # defaulting to 127 OpenMP threads per CDM worker process on large hosts).
                "-e",
                "MAGICK_THREAD_LIMIT=1",
                "-e",
                "OMP_NUM_THREADS=1",
                "-e",
                "OPENBLAS_NUM_THREADS=1",
                "-e",
                "MKL_NUM_THREADS=1",
                "-e",
                "NUMEXPR_NUM_THREADS=1",
                "-v",
                f"{staged_preds.resolve()}:/work/predictions:ro",
                "-v",
                f"{ground_truth_dir.resolve()}:/work/ground_truth:ro",
                "-v",
                f"{output_json.parent.resolve()}:/work/output:rw",
            ]
            if manifest_path is not None:
                container_cmd.extend(["-v", f"{manifest_path.resolve()}:/work/manifest.json:ro"])
            if os.name == "posix" and runtime == "podman":
                container_cmd.append("--userns=keep-id")
            container_cmd.extend(["--entrypoint", "", image_ref])
            # Runtime compatibility guards for older pinned scorer images:
            # 1) NLTK 3.10+ refuses group/world-writable NLTK_DATA dirs (`chmod a+rwX`).
            # 2) OmniDocBench quick_match/TEDS deadlock when forked multiprocessing.Process
            #    runs inside ThreadPoolExecutor(workers>1); clamp those two to 1 while keeping
            #    cdm_workers=workers for full multi-process CDM scaling.
            runtime_guard = (
                "if [ -d /opt/nltk_data ] && "
                '[ -n "$(find /opt/nltk_data -maxdepth 0 -perm /022 2>/dev/null)" ]; then '
                "cp -a /opt/nltk_data /tmp/nltk_data && "
                "chmod -R go-w /tmp/nltk_data && "
                "export NLTK_DATA=/tmp/nltk_data; "
                "fi; "
                'if [ "${2:-}" = "/opt/omnidocbench/score_entrypoint.py" ] && '
                "grep -q '\"match_workers\": workers' "
                "/opt/omnidocbench/score_entrypoint.py 2>/dev/null; then "
                'sed \'s/"match_workers": workers/"match_workers": 1/g; '
                's/"teds_workers": workers/"teds_workers": 1/g\' '
                "/opt/omnidocbench/score_entrypoint.py > /tmp/omnidoc_score_entrypoint.py && "
                'py="$1"; shift 2; exec "$py" /tmp/omnidoc_score_entrypoint.py "$@"; '
                'fi; exec "$@"'
            )
            container_cmd.extend(["sh", "-c", runtime_guard, "--"])
            container_cmd.extend(inner_cmd)
            runner(container_cmd, None)

        if not output_json.is_file():
            raise BenchError(f"Scorer {scorer.id!r} did not write output JSON: {output_json}")
        raw_payload = json.loads(output_json.read_text(encoding="utf-8"))
        return _normalize_scoring_payload(raw_payload, scorer=scorer, scorer_image_digest=digest)
