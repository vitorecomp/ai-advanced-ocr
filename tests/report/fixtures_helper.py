"""Shared fixture builders scoped to tests/report/."""

import shutil
from pathlib import Path
from typing import Any

from ocrbench.identity import (
    build_accuracy_identity,
    build_speed_identity,
    compute_test_key,
    result_path,
)
from ocrbench.manifests import SpeedSetManifest, load_dataset_manifest, load_model_manifest
from ocrbench.results import write_result
from ocrbench.shapes import load_shapes_config

CORE_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "core"
REPORT_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "report"


def setup_multi_model_repo(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Copy report and core fixtures into an isolated temp repo for hermetic tests."""
    repo = tmp_path / "repo"
    shutil.copytree(REPORT_FIXTURES / "models", repo / "models")
    shutil.copytree(REPORT_FIXTURES / "datasets", repo / "datasets")
    shutil.copy2(REPORT_FIXTURES / "images.lock.yaml", repo / "images.lock.yaml")

    price_path = repo / "pricing" / "gcp" / "2026-12-01.yaml"
    price_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(CORE_FIXTURES / "pricing" / "gcp" / "2026-12-01.yaml", price_path)

    shapes_path = repo / "infra" / "shapes.yaml"
    shapes_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(CORE_FIXTURES / "infra" / "shapes.yaml", shapes_path)

    results_dir = repo / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    return repo, results_dir, price_path


def write_accuracy_result(
    results_dir: Path,
    *,
    repo: Path,
    model_id: str,
    dataset_id: str,
    overall: float,
    digest: str,
    is_private: bool = False,
    failed_pages: int = 0,
    cutoff_pages: int = 0,
    looped_pages: int = 0,
    total_pages: int = 10,
) -> None:
    """Write a validated accuracy result JSON file."""
    model = load_model_manifest(repo / "models" / model_id / "model.yaml")
    dataset = load_dataset_manifest(repo / "datasets" / dataset_id / "dataset.yaml")
    ident = build_accuracy_identity(model, dataset, image_digest=digest)
    key = compute_test_key(ident)
    total = total_pages
    payload: dict[str, Any] = {
        "schema_version": 1,
        "test_key": key,
        "identity": ident,
        "kind": "accuracy",
        "status": "finished",
        "failure_reason": None,
        "model": model.id,
        "model_version": model.model_version,
        "weights_revisions": model.weights_revisions,
        "image_digest": digest,
        "harness_version": "1",
        "created_at": "2026-12-02T05:00:00Z",
        "run_id": "20261202T050000Z_abc12345",
        "execution": {
            "shape": model.effective_accuracy_shape,
            "machine_type": "g2-standard-8",
            "provisioning": "flex_start",
            "cpu_platform": "x86_64",
            "gpu_model": "NVIDIA L4",
            "driver_version": "570.0",
            "startup_seconds": 30.0,
            "wall_seconds": 120.0,
            "peak_gpu_mem_mb": 4096.0,
            "cpu_util_pct": 35.0,
            "gpu_util_pct": 85.0,
        },
        "dataset": dataset.id,
        "dataset_version": dataset.version,
        "pages": {
            "total": total,
            "succeeded": total - failed_pages,
            "failed": failed_pages,
            "cutoff": cutoff_pages,
            "looped": looped_pages,
        },
        "timings_summary": {
            "total_inference_seconds": 25.0,
            "median_page_seconds": 2.4,
            "p95_page_seconds": 3.1,
        },
        "raw_outputs": {
            "archive_name": f"{model_id}_{dataset_id}.tar.zst",
            "archive_sha256": "d" * 64,
            "archive_tag": "v0.1",
            "publishable": True,
            "url": f"https://example.org/{model_id}_{dataset_id}.tar.zst",
        },
        "scoring": {
            "scorer": "omni_scorer",
            "scorer_version": "1.6.0",
            "scorer_commit": "abc123",
            "scorer_image_digest": "sha256:" + "e" * 64,
            "scored_at": "2026-12-02T05:05:00Z",
            "overall": overall,
            "metrics": {"table_teds": overall - 2.0, "formula_cdm": overall + 1.0},
            "by_doc_type": {
                "academic": {"score": overall + 1.0, "pages": 6},
                "newspaper": {"score": overall - 1.0, "pages": 4},
            },
        },
    }
    write_result(result_path(results_dir, ident, key, is_private=is_private), payload)


def write_speed_result(
    results_dir: Path,
    *,
    repo: Path,
    model_id: str,
    shape_id: str,
    digest: str,
    pps: float,
    startup_seconds: float,
    valid: bool = True,
    cpu_bound: bool = False,
    status: str = "finished",
) -> None:
    """Write a validated speed result JSON file."""
    model = load_model_manifest(repo / "models" / model_id / "model.yaml")
    shapes = load_shapes_config(repo / "infra" / "shapes.yaml")
    shape_spec = shapes.shapes[shape_id]
    speed_set = SpeedSetManifest(
        version="1",
        source_dataset="omnidocbench",
        page_count=2,
        pages=(
            {"page_id": "p1", "sha256": "1" * 64},
            {"page_id": "p2", "sha256": "2" * 64},
        ),
    )
    ident = build_speed_identity(model, shape_spec, speed_set, image_digest=digest)
    key = compute_test_key(ident)
    payload: dict[str, Any] = {
        "schema_version": 1,
        "test_key": key,
        "identity": ident,
        "kind": "speed",
        "status": status,
        "failure_reason": (
            None
            if status == "finished"
            else {"category": "oom", "message": "OOM on shape", "detail": ""}
        ),
        "model": model.id,
        "model_version": model.model_version,
        "weights_revisions": model.weights_revisions,
        "image_digest": digest,
        "harness_version": "1",
        "created_at": "2026-12-02T05:10:00Z",
        "run_id": "20261202T051000Z_abc12345",
        "execution": {
            "shape": shape_id,
            "machine_type": shape_spec.machine_type,
            "provisioning": "flex_start",
            "cpu_platform": "x86_64",
            "gpu_model": shape_spec.gpu_type,
            "driver_version": "570.0",
            "startup_seconds": startup_seconds,
            "wall_seconds": 320.0,
            "peak_gpu_mem_mb": 12000.0 if shape_spec.gpu else 0.0,
            "cpu_util_pct": 95.0 if cpu_bound else 40.0,
            "gpu_util_pct": 45.0 if cpu_bound else 92.0,
        },
        "shape": shape_id,
        "speed_set_version": "1",
        "best_pages_in_flight": 8 if status == "finished" else 1,
        "startup": {
            "image_pull_seconds": 10.0,
            "weight_download_seconds": 15.0,
            "model_load_seconds": max(0.0, startup_seconds - 25.0),
            "total_seconds": startup_seconds,
        },
        "sweep": [],
        "passes": [
            {
                "pass_index": 1,
                "pages_in_flight": 8,
                "pages_processed": 500,
                "failed_pages": 0 if valid else 20,
                "valid": valid,
                "duration_seconds": 500.0 / max(pps, 0.1),
                "pages_per_second": pps,
                "peak_gpu_mem_mb": 12000.0,
                "cpu_util_pct": 95.0 if cpu_bound else 40.0,
                "gpu_util_pct": 45.0 if cpu_bound else 92.0,
            }
        ],
        "summary": {
            "valid": valid and status == "finished",
            "invalid_reason": None if valid else "More than 1% failed pages",
            "pages_per_second_median": pps,
            "pages_per_second_min": pps * 0.95,
            "pages_per_second_max": pps * 1.05,
            "latency_p1_median_seconds": 1.0 / max(pps, 0.1),
            "latency_p1_p95_seconds": 1.5 / max(pps, 0.1),
            "failed_pages_total": 0 if valid else 20,
            "cutoff_pages_total": 0,
            "looped_pages_total": 0,
            "cpu_bound": cpu_bound,
        },
    }
    write_result(result_path(results_dir, ident, key), payload)
