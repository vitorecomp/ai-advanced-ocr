"""Workstation scoring stage (`./bench score`) implementation."""

from __future__ import annotations

import hashlib
import json
import subprocess
import tarfile
import tempfile
from collections.abc import Mapping, Sequence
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

    lock_path = Path(options.get("images_lock") or (repo_root / "images.lock.yaml"))
    images_lock: ImagesLock | None = load_images_lock(lock_path) if lock_path.is_file() else None
    datasets = _load_datasets_with_private(
        datasets_dir, repo_root=repo_root, config_path=config_path
    )

    scorer_cache: dict[str, ScorerManifest] = {}
    scored_count = 0

    with tempfile.TemporaryDirectory(prefix="bench_score_stage_") as tmpdir:
        tmp_root = Path(tmpdir)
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

            preds_dir = _resolve_predictions_dir(
                res_data,
                work_dir=work_dir,
                tmp_extract_dir=tmp_root,
                release_downloader=release_downloader,
            )
            gt_dir = _resolve_ground_truth_dir(dataset, work_dir=work_dir)
            scoring_payload = score_outputs(
                predictions_dir=preds_dir,
                ground_truth_dir=gt_dir,
                dataset=dataset,
                scorer=scorer,
                local=local or (scorer.id == "sample"),
                scorer_image_digest=digest,
                images_lock=images_lock,
                container_runtime=container_runtime,
                command_runner=command_runner,
            )
            res_data["scoring"] = scoring_payload
            write_result(res_path, res_data)
            scored_count += 1
            print(
                f"Scored {res_data.get('model')} on {ds_id}: overall={scoring_payload['overall']}"
            )

    if scored_count == 0:
        print("All finished accuracy results are already scored.")
    return 0
