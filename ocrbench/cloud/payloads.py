"""Result payload builders, candidate indexing, and raw-output archive packing."""

from __future__ import annotations

import gzip
import hashlib
import json
import statistics
import tarfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ocrbench.cloud.context import RepoAssets
from ocrbench.cloud.probes import evaluate_probe_checks
from ocrbench.constants import SCHEMA_VERSION
from ocrbench.identity import (
    build_accuracy_identity,
    build_probe_identity,
    build_speed_identity,
    compute_test_key,
)
from ocrbench.manifests import DatasetManifest, ModelManifest, SpeedSetManifest
from ocrbench.results import is_speed_slice_valid
from ocrbench.shapes import ShapeSpec


@dataclass(frozen=True)
class CandidateTest:
    """One test identity from repo manifests matched against bucket outputs."""

    test_key: str
    kind: str
    model: ModelManifest
    image_digest: str
    identity: dict[str, Any]
    shape: ShapeSpec
    dataset: DatasetManifest | None = None
    speed_set: SpeedSetManifest | None = None
    is_private: bool = False


def build_candidate_index(assets: RepoAssets) -> dict[str, CandidateTest]:
    """Index all enabled test identities by test_key."""
    index: dict[str, CandidateTest] = {}
    for model in assets.models.values():
        digest = assets.images_lock.model_digest(model.id)
        acc_shape = assets.shapes.shapes[model.effective_accuracy_shape]
        for ds in assets.datasets.values():
            if ds.kind == "probe":
                ident = build_probe_identity(model, ds, image_digest=digest)
                key = compute_test_key(ident)
                index[key] = CandidateTest(
                    test_key=key,
                    kind="probe",
                    model=model,
                    image_digest=digest,
                    identity=ident,
                    shape=acc_shape,
                    dataset=ds,
                    is_private=False,
                )
            else:
                ident = build_accuracy_identity(model, ds, image_digest=digest)
                key = compute_test_key(ident)
                index[key] = CandidateTest(
                    test_key=key,
                    kind="accuracy",
                    model=model,
                    image_digest=digest,
                    identity=ident,
                    shape=acc_shape,
                    dataset=ds,
                    is_private=ds.is_private,
                )
        if assets.speed_set is not None:
            for shape_id in model.supported_shapes:
                shape_spec = assets.shapes.shapes[shape_id]
                ident = build_speed_identity(
                    model, shape_spec, assets.speed_set, image_digest=digest
                )
                key = compute_test_key(ident)
                index[key] = CandidateTest(
                    test_key=key,
                    kind="speed",
                    model=model,
                    image_digest=digest,
                    identity=ident,
                    shape=shape_spec,
                    speed_set=assets.speed_set,
                    is_private=False,
                )
    return index


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = int(round((pct / 100.0) * (len(sorted_vals) - 1)))
    return sorted_vals[max(0, min(idx, len(sorted_vals) - 1))]


def sha256_file(path: Path) -> str:
    """Compute lowercase SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tar_filter(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    info.mtime = 0
    return info


def pack_archive(src_dir: Path, archive_path: Path) -> str:
    """Create a deterministic tar.gz archive of src_dir and return its SHA-256 hex digest."""
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with (
        archive_path.open("wb") as raw_fh,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw_fh, mtime=0) as gz,
        tarfile.open(fileobj=gz, mode="w") as tar,
    ):
        if src_dir.is_dir():
            for child in sorted(src_dir.rglob("*")):
                arcname = child.relative_to(src_dir).as_posix()
                tar.add(child, arcname=arcname, recursive=False, filter=_tar_filter)
    return sha256_file(archive_path)


def _maybe_pack_archive(
    outputs_dir: Path, archive_path: Path, *, pack_archives: bool
) -> str | None:
    if not pack_archives:
        return None
    if not outputs_dir.is_dir() or not any(outputs_dir.rglob("*")):
        return None
    return pack_archive(outputs_dir, archive_path)


def _base_envelope(
    cand: CandidateTest,
    marker: dict[str, Any],
    run_meta: dict[str, Any] | None,
    *,
    status: str,
) -> dict[str, Any]:
    meta = run_meta or {}
    zone = str(marker.get("zone") or "").strip() or None
    region = str(marker.get("region") or "").strip() or (
        zone.rsplit("-", 1)[0] if zone and "-" in zone else None
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "test_key": cand.test_key,
        "identity": cand.identity,
        "kind": cand.kind,
        "status": status,
        "failure_reason": marker.get("failure_reason") if status == "failed_permanent" else None,
        "model": cand.model.id,
        "model_version": cand.model.model_version,
        "weights_revisions": cand.model.weights_revisions,
        "image_digest": cand.image_digest,
        "harness_version": cand.identity["harness_version"],
        "created_at": str(
            marker.get("finished_at") or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        ),
        "run_id": str(marker.get("run_id", "unknown")),
        "execution": {
            "shape": str(marker.get("shape", cand.shape.id)),
            "machine_type": str(marker.get("machine_type", cand.shape.machine_type)),
            "provisioning": str(marker.get("provisioning", "spot")),
            "region": region,
            "zone": zone,
            "cpu_platform": marker.get("cpu_platform"),
            "gpu_model": marker.get("gpu_model"),
            "driver_version": marker.get("driver_version"),
            "startup_seconds": round(
                float(marker.get("image_pull_seconds", 0.0))
                + float(marker.get("weight_download_seconds", 0.0))
                + float(meta.get("model_load_seconds", 0.0)),
                3,
            ),
            "wall_seconds": float(marker.get("wall_seconds", meta.get("wall_seconds", 0.0))),
            "peak_gpu_mem_mb": float(meta.get("peak_gpu_mem_mb", 0.0)),
            "cpu_util_pct": float(meta.get("cpu_util_pct", 0.0)),
            "gpu_util_pct": float(meta.get("gpu_util_pct", 0.0)),
        },
    }


def _read_timings(outputs_dir: Path) -> list[dict[str, Any]]:
    tpath = outputs_dir / "timings.jsonl"
    if not tpath.is_file():
        return []
    return [
        json.loads(line) for line in tpath.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def build_accuracy_payload(
    cand: CandidateTest,
    marker: dict[str, Any],
    run_meta: dict[str, Any] | None,
    outputs_dir: Path,
    archives_dir: Path,
    *,
    status: str,
    pack_archives: bool = True,
) -> dict[str, Any]:
    """Assemble and archive a validated accuracy test result dictionary."""
    assert cand.dataset is not None
    payload = _base_envelope(cand, marker, run_meta, status=status)
    timings = _read_timings(outputs_dir)
    latencies = sorted(float(t.get("inference_seconds", 0.0)) for t in timings)
    total = len(timings)
    failed = sum(1 for t in timings if t.get("status") == "failed")
    cutoff = sum(1 for t in timings if t.get("status") == "cutoff")
    looped = sum(1 for t in timings if t.get("status") == "looped")
    ok_count = sum(1 for t in timings if t.get("status") == "ok")
    succeeded = (total - failed) if status == "finished" else ok_count

    archive_name: str | None = None
    archive_sha: str | None = None
    if outputs_dir.is_dir() and any(outputs_dir.rglob("*")):
        archive_name = f"{cand.model.id}__{cand.dataset.id}__{cand.test_key[:12]}.tar.gz"
        archive_sha = _maybe_pack_archive(
            outputs_dir, archives_dir / archive_name, pack_archives=pack_archives
        )

    payload.update(
        {
            "dataset": cand.dataset.id,
            "dataset_version": cand.dataset.version,
            "pages": {
                "total": total,
                "succeeded": succeeded,
                "failed": failed,
                "cutoff": cutoff,
                "looped": looped,
            },
            "timings_summary": {
                "total_inference_seconds": round(sum(latencies), 6),
                "median_page_seconds": round(_percentile(latencies, 50.0), 6),
                "p95_page_seconds": round(_percentile(latencies, 95.0), 6),
            },
            "raw_outputs": {
                "archive_name": archive_name,
                "archive_sha256": archive_sha,
                "archive_tag": None,
                "publishable": bool(
                    cand.dataset.allow_output_redistribution and not cand.is_private
                ),
            },
            "scoring": None,
        }
    )
    return payload


def build_speed_payload(
    cand: CandidateTest,
    marker: dict[str, Any],
    run_meta: dict[str, Any] | None,
    outputs_dir: Path,
    archives_dir: Path,
    *,
    status: str,
    pack_archives: bool = True,
) -> dict[str, Any]:
    """Assemble and archive a validated speed test result dictionary."""
    assert cand.speed_set is not None
    payload = _base_envelope(cand, marker, run_meta, status=status)
    meta = run_meta or {}
    ss_path = outputs_dir / "speed_summary.json"
    ss = json.loads(ss_path.read_text(encoding="utf-8")) if ss_path.is_file() else {}
    passes = list(ss.get("passes", []))
    sweep = list(ss.get("sweep", []))
    timings = _read_timings(outputs_dir)

    _maybe_pack_archive(
        outputs_dir,
        archives_dir / f"{cand.model.id}__{cand.shape.id}__{cand.test_key[:12]}.tar.gz",
        pack_archives=pack_archives,
    )

    pps_vals = [float(p.get("pages_per_second", 0.0)) for p in passes] or [0.0]
    passes_valid = bool(passes) and all(
        is_speed_slice_valid(int(p.get("pages_processed", 0)), int(p.get("failed_pages", 0)))
        for p in passes
    )
    valid = status == "finished" and bool(ss.get("valid", True)) and passes_valid
    invalid_reason = ss.get("invalid_reason")
    if status == "finished" and not passes_valid and not invalid_reason:
        invalid_reason = "More than 1% failed pages"

    pull_s = float(marker.get("image_pull_seconds", 0.0))
    dl_s = float(marker.get("weight_download_seconds", 0.0))
    load_s = float(meta.get("model_load_seconds", 0.0))
    payload.update(
        {
            "shape": cand.shape.id,
            "speed_set_version": cand.speed_set.version,
            "best_pages_in_flight": int(ss.get("best_pages_in_flight", 1)),
            "startup": {
                "image_pull_seconds": pull_s,
                "weight_download_seconds": dl_s,
                "model_load_seconds": load_s,
                "total_seconds": round(pull_s + dl_s + load_s, 3),
            },
            "sweep": sweep,
            "passes": passes,
            "summary": {
                "valid": valid,
                "invalid_reason": invalid_reason,
                "pages_per_second_median": round(statistics.median(pps_vals), 4),
                "pages_per_second_min": round(min(pps_vals), 4),
                "pages_per_second_max": round(max(pps_vals), 4),
                "latency_p1_median_seconds": float(ss.get("latency_p1_median_seconds", 0.0)),
                "latency_p1_p95_seconds": float(ss.get("latency_p1_p95_seconds", 0.0)),
                "failed_pages_total": sum(1 for t in timings if t.get("status") == "failed"),
                "cutoff_pages_total": sum(1 for t in timings if t.get("status") == "cutoff"),
                "looped_pages_total": sum(1 for t in timings if t.get("status") == "looped"),
                "cpu_bound": bool(ss.get("cpu_bound", False)),
            },
        }
    )
    return payload


def build_probe_payload(
    cand: CandidateTest,
    marker: dict[str, Any],
    run_meta: dict[str, Any] | None,
    outputs_dir: Path,
    archives_dir: Path,
    *,
    status: str,
    pack_archives: bool = True,
    datasets_dir: Path | None = None,
) -> dict[str, Any]:
    """Assemble and archive a validated probe test result dictionary."""
    assert cand.dataset is not None
    payload = _base_envelope(cand, marker, run_meta, status=status)
    timings = _read_timings(outputs_dir)
    checks = evaluate_probe_checks(
        cand.model,
        outputs_dir,
        dataset_path=cand.dataset.path,
        datasets_dir=datasets_dir,
        status=status,
    )
    _maybe_pack_archive(
        outputs_dir,
        archives_dir / f"{cand.model.id}__probes__{cand.test_key[:12]}.tar.gz",
        pack_archives=pack_archives,
    )
    failed = sum(1 for t in timings if t.get("status") == "failed")
    payload.update(
        {
            "probe_set_version": cand.dataset.version,
            "pages": {
                "total": len(timings),
                "succeeded": len(timings) - failed,
                "failed": failed,
            },
            "timings_summary": {
                "total_inference_seconds": round(
                    sum(float(t.get("inference_seconds", 0.0)) for t in timings), 6
                )
            },
            "checks": checks if isinstance(checks, dict) else {},
        }
    )
    return payload
