"""Workstation scoring stage (`./bench score`) implementation."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tarfile
import tempfile
import threading
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ocrbench.config import default_config_path, load_local_config
from ocrbench.errors import BenchError
from ocrbench.images import ImagesLock, load_images_lock
from ocrbench.manifests import (
    DatasetManifest,
    ScorerManifest,
    load_all_datasets,
    load_dataset_manifest,
    load_scorer_manifest,
)
from ocrbench.results import needs_rescore, write_result
from ocrbench.scoring.runner import CommandRunner, resolve_scorer_digest, score_outputs


def _default_release_downloader(cmd: Sequence[str], cwd: Path | None) -> None:
    subprocess.run(list(cmd), cwd=cwd, check=True)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_tar_archive(
    archive_path: Path, dest: Path, expected_sha256: str | None = None
) -> Path:
    if expected_sha256:
        actual = _sha256_file(archive_path)
        if actual != expected_sha256:
            raise BenchError(
                f"Archive SHA-256 mismatch for {archive_path.name}: {actual} != {expected_sha256}"
            )
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, "r:gz") as tf:
        tf.extractall(dest, filter="data")
    return dest / "pages" if (dest / "pages").is_dir() else dest


def _iter_accuracy_result_files(results_dir: Path) -> list[Path]:
    files: list[Path] = []
    pub_dir = results_dir / "tests" / "accuracy"
    if pub_dir.is_dir():
        files.extend(sorted(pub_dir.glob("*.json")))
    priv_dir = results_dir / "private"
    if priv_dir.is_dir():
        files.extend(sorted(priv_dir.rglob("*.json")))
    return files


def _resolve_predictions_dir(
    result_data: Mapping[str, Any],
    *,
    work_dir: Path,
    tmp_extract_dir: Path,
    release_downloader: CommandRunner | None = None,
) -> Path:
    test_key = str(result_data["test_key"])
    collect_out = work_dir / "collect" / test_key / "outputs"
    if collect_out.is_dir():
        return collect_out / "pages" if (collect_out / "pages").is_dir() else collect_out

    archives_dir = work_dir / "archives"
    for candidate in (
        archives_dir / test_key / "pages",
        archives_dir / test_key,
    ):
        if candidate.is_dir():
            if candidate.name == "pages" or list(candidate.glob("*.md")):
                return candidate

    raw_outputs = result_data.get("raw_outputs") or {}
    archive_name = raw_outputs.get("archive_name")
    archive_sha = str(raw_outputs["archive_sha256"]) if raw_outputs.get("archive_sha256") else None
    safe_archive_name = Path(str(archive_name)).name if archive_name else None

    tar_candidates: list[Path] = []
    if safe_archive_name:
        tar_candidates.append(archives_dir / safe_archive_name)
    tar_candidates.append(archives_dir / f"{test_key}.tar.gz")
    for archive_tar in tar_candidates:
        if archive_tar.is_file():
            return _extract_tar_archive(archive_tar, tmp_extract_dir / test_key, archive_sha)

    local_runs = work_dir / "local" / "runs"
    if local_runs.is_dir():
        for match in sorted(local_runs.glob(f"*/{test_key}/pages")):
            if match.is_dir():
                return match

    archive_tag = raw_outputs.get("archive_tag")
    if safe_archive_name and archive_tag:
        archives_dir.mkdir(parents=True, exist_ok=True)
        dl = release_downloader or _default_release_downloader
        dl(
            [
                "gh",
                "release",
                "download",
                str(archive_tag),
                "--pattern",
                safe_archive_name,
                "--dir",
                str(archives_dir),
            ],
            None,
        )
        downloaded = archives_dir / safe_archive_name
        if not downloaded.is_file():
            raise BenchError(f"Downloaded Release archive missing for {test_key}: {downloaded}")
        return _extract_tar_archive(downloaded, tmp_extract_dir / test_key, archive_sha)

    raise BenchError(
        f"Raw outputs not found for test {test_key} under {work_dir / 'collect'}, "
        f"{archives_dir}, or {local_runs}"
    )


def _resolve_ground_truth_dir(
    dataset: DatasetManifest,
    *,
    work_dir: Path,
) -> Path:
    prepared_gt = work_dir / "prepared" / dataset.id / dataset.version / "ground_truth"
    if prepared_gt.is_dir():
        return prepared_gt
    local_prepared = work_dir / "local" / "prepared" / dataset.id / dataset.version / "ground_truth"
    if local_prepared.is_dir():
        return local_prepared
    if dataset.path is not None:
        in_repo_gt = dataset.path.parent / "ground_truth"
        if in_repo_gt.is_dir():
            return in_repo_gt
    raise BenchError(
        f"Prepared ground truth not found for dataset {dataset.id!r} ({dataset.version})"
    )


def _load_datasets_with_private(
    datasets_dir: Path,
    *,
    repo_root: Path,
    config_path: Path,
) -> dict[str, DatasetManifest]:
    datasets = load_all_datasets(datasets_dir, include_disabled=True)
    local_cfg = load_local_config(config_path)
    for name, ref in sorted(local_cfg.private_datasets.items()):
        manifest_path = Path(ref.manifest)
        if not manifest_path.is_absolute():
            manifest_path = repo_root / manifest_path
        if not manifest_path.is_file():
            continue
        ds = load_dataset_manifest(manifest_path)
        datasets[ds.id] = ds
        datasets.setdefault(name, ds)
    return datasets


_MAX_AUTO_JOBS = 24
_MAX_AUTO_WORKERS_PER_JOB = 32
_SCORER_PRIORITY: dict[str, int] = {
    "omnidocbench": 0,
    "mdpbench": 0,
    "olmocr_bench": 1,
    "readoc": 2,
    "bressay": 3,
    "portuguese": 3,
    "sample": 4,
}


@dataclass(frozen=True)
class _ScoreJob:
    res_path: Path
    res_data: dict[str, Any]
    ds_id: str
    dataset: DatasetManifest
    scorer: ScorerManifest
    digest: str


def _scorer_supports_workers(scorer: ScorerManifest) -> bool:
    return any("{workers}" in tok for tok in scorer.command)


def _resolve_concurrency(
    jobs_list: Sequence[_ScoreJob],
    *,
    requested_jobs: int | None,
    requested_workers: int | None,
    cpu_count: int | None = None,
) -> tuple[int, int]:
    """Compute (parallel_jobs, per_scorer_workers) to saturate host CPUs safely."""
    if requested_jobs is not None and requested_jobs < 1:
        raise BenchError(f"--jobs must be >= 1, got {requested_jobs}")
    if requested_workers is not None and requested_workers < 1:
        raise BenchError(f"--workers must be >= 1, got {requested_workers}")

    n_tasks = len(jobs_list)
    if n_tasks == 0:
        return (1, requested_workers or 1)

    cpus = max(1, cpu_count if cpu_count is not None else (os.cpu_count() or 1))
    if requested_jobs is None:
        parallel_jobs = min(n_tasks, max(1, min(cpus, _MAX_AUTO_JOBS)))
    else:
        parallel_jobs = min(n_tasks, requested_jobs)

    if requested_workers is not None:
        return (parallel_jobs, requested_workers)

    n_multi = sum(1 for item in jobs_list if _scorer_supports_workers(item.scorer))
    if n_multi == 0:
        return (parallel_jobs, 1)

    concurrent_multi = min(parallel_jobs, n_multi)
    other_concurrent = max(0, parallel_jobs - concurrent_multi)
    reserved = min(other_concurrent, cpus // 4)
    budget = max(1, cpus - reserved)
    workers = max(1, min(_MAX_AUTO_WORKERS_PER_JOB, budget // concurrent_multi))
    return (parallel_jobs, workers)


def _parse_optional_int(value: Any, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise BenchError(f"--{name} must be an integer, got {value!r}")
    return value


def score_stage(
    options: Mapping[str, Any],
    *,
    command_runner: CommandRunner | None = None,
    release_downloader: CommandRunner | None = None,
) -> int:
    """Execute the `score` stage across accuracy result files needing scoring."""
    repo_root = Path(options.get("repo_root") or Path(__file__).resolve().parent.parent.parent)
    results_dir = Path(options.get("results_dir") or (repo_root / "results"))
    datasets_dir = Path(options.get("datasets_dir") or (repo_root / "datasets"))
    scorers_dir = Path(options.get("scorers_dir") or (repo_root / "scorers"))
    work_dir = Path(options.get("work_dir") or (repo_root / ".bench_work"))
    config_path = Path(options.get("config") or default_config_path(repo_root))
    force = bool(options.get("force", False))
    local = bool(options.get("local", False))
    container_runtime = (
        str(options["container_runtime"]) if options.get("container_runtime") else None
    )
    requested_jobs = _parse_optional_int(options.get("jobs"), "jobs")
    requested_workers = _parse_optional_int(options.get("workers"), "workers")

    lock_path = Path(options.get("images_lock") or (repo_root / "images.lock.yaml"))
    images_lock: ImagesLock | None = load_images_lock(lock_path) if lock_path.is_file() else None
    datasets = _load_datasets_with_private(
        datasets_dir, repo_root=repo_root, config_path=config_path
    )

    scorer_cache: dict[str, ScorerManifest] = {}
    pending_jobs: list[_ScoreJob] = []
    for res_path in _iter_accuracy_result_files(results_dir):
        res_data = json.loads(res_path.read_text(encoding="utf-8"))
        ds_id = str(res_data.get("dataset", ""))
        if ds_id not in datasets:
            continue
        dataset = datasets[ds_id]
        if not dataset.scorer:
            continue
        if dataset.scorer not in scorer_cache:
            scorer_cache[dataset.scorer] = load_scorer_manifest(
                scorers_dir / dataset.scorer / "scorer.yaml"
            )
        scorer = scorer_cache[dataset.scorer]
        digest = resolve_scorer_digest(scorer, repo_root=repo_root, images_lock=images_lock)
        if not needs_rescore(res_data, scorer, scorer_image_digest=digest, force=force):
            continue
        pending_jobs.append(
            _ScoreJob(
                res_path=res_path,
                res_data=res_data,
                ds_id=ds_id,
                dataset=dataset,
                scorer=scorer,
                digest=digest,
            )
        )

    if not pending_jobs:
        print("All finished accuracy results are already scored.", flush=True)
        return 0

    # Longest-processing-time-first ordering minimizes wall-clock tail latency.
    pending_jobs.sort(
        key=lambda item: (_SCORER_PRIORITY.get(item.scorer.id, 3), item.res_path.name)
    )
    parallel_jobs, per_scorer_workers = _resolve_concurrency(
        pending_jobs,
        requested_jobs=requested_jobs,
        requested_workers=requested_workers,
    )
    print(
        f"Scoring {len(pending_jobs)} accuracy result(s) with jobs={parallel_jobs}, "
        f"per-scorer workers={per_scorer_workers} (host CPUs={os.cpu_count() or 1})...",
        flush=True,
    )

    print_lock = threading.Lock()
    scored_count = 0

    with tempfile.TemporaryDirectory(prefix="bench_score_stage_") as tmpdir:
        tmp_root = Path(tmpdir)

        def _run_one(job: _ScoreJob) -> None:
            nonlocal scored_count
            preds_dir = _resolve_predictions_dir(
                job.res_data,
                work_dir=work_dir,
                tmp_extract_dir=tmp_root,
                release_downloader=release_downloader,
            )
            gt_dir = _resolve_ground_truth_dir(job.dataset, work_dir=work_dir)
            workers_arg = per_scorer_workers if _scorer_supports_workers(job.scorer) else None
            scoring_payload = score_outputs(
                predictions_dir=preds_dir,
                ground_truth_dir=gt_dir,
                dataset=job.dataset,
                scorer=job.scorer,
                local=local or (job.scorer.id == "sample"),
                scorer_image_digest=job.digest,
                images_lock=images_lock,
                container_runtime=container_runtime,
                command_runner=command_runner,
                workers=workers_arg,
            )
            job.res_data["scoring"] = scoring_payload
            write_result(job.res_path, job.res_data)
            with print_lock:
                scored_count += 1
                print(
                    f"[{scored_count}/{len(pending_jobs)}] Scored {job.res_data.get('model')} "
                    f"on {job.ds_id}: overall={scoring_payload['overall']}",
                    flush=True,
                )

        if parallel_jobs == 1:
            for job in pending_jobs:
                _run_one(job)
        else:
            first_error: BaseException | None = None
            with ThreadPoolExecutor(max_workers=parallel_jobs) as executor:
                futures = [executor.submit(_run_one, job) for job in pending_jobs]
                for fut in as_completed(futures):
                    try:
                        fut.result()
                    except BaseException as exc:
                        if first_error is None:
                            first_error = exc
            if first_error is not None:
                raise first_error

    return 0
