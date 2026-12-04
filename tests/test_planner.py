"""Unit tests for the plan stage (filtering, skipping, estimates, spending limit)."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from ocrbench.errors import SpendingLimitError
from ocrbench.identity import (
    build_accuracy_identity,
    build_speed_identity,
    compute_test_key,
    result_path,
)
from ocrbench.images import load_images_lock
from ocrbench.manifests import SpeedSetManifest, load_dataset_manifest, load_model_manifest
from ocrbench.planner import _load_measured_speeds, build_plan
from ocrbench.pricing import load_price_file
from ocrbench.results import write_result
from ocrbench.shapes import load_shapes_config

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "core"


def _done_accuracy_payload(ident: dict[str, object]) -> dict[str, object]:
    key = compute_test_key(ident)
    return {
        "schema_version": 1,
        "test_key": key,
        "identity": ident,
        "kind": "accuracy",
        "status": "finished",
        "failure_reason": None,
        "model": ident["model"],
        "model_version": "0.1.0",
        "weights_revisions": ident["weights_revisions"],
        "image_digest": ident["image_digest"],
        "harness_version": ident["harness_version"],
        "created_at": "2026-12-02T00:00:00Z",
        "run_id": "20261202T000000Z_12345678",
        "execution": {
            "shape": "cpu16",
            "machine_type": "c4-standard-16",
            "provisioning": "local",
            "cpu_platform": "x86_64",
            "gpu_model": None,
            "driver_version": None,
            "startup_seconds": 0.1,
            "wall_seconds": 0.5,
            "peak_gpu_mem_mb": 0.0,
            "cpu_util_pct": 10.0,
            "gpu_util_pct": 0.0,
        },
        "dataset": ident["dataset"],
        "dataset_version": ident["dataset_version"],
        "pages": {"total": 5, "succeeded": 5, "failed": 0, "cutoff": 0, "looped": 0},
        "timings_summary": {
            "total_inference_seconds": 0.4,
            "median_page_seconds": 0.08,
            "p95_page_seconds": 0.1,
        },
        "raw_outputs": {
            "archive_name": None,
            "archive_sha256": None,
            "archive_tag": None,
            "publishable": True,
        },
        "scoring": None,
    }


def test_plan_skips_finished_and_estimates_remaining(tmp_path: Path) -> None:
    model = load_model_manifest(FIXTURE_ROOT / "models" / "fake_ocr" / "model.yaml")
    dataset = load_dataset_manifest(FIXTURE_ROOT / "datasets" / "sample" / "dataset.yaml")
    shapes = load_shapes_config(FIXTURE_ROOT / "infra" / "shapes.yaml")
    price_file = load_price_file(FIXTURE_ROOT / "pricing" / "gcp" / "2026-12-01.yaml")
    images_lock = load_images_lock(FIXTURE_ROOT / "images.lock.yaml")
    speed_set = SpeedSetManifest(
        version="1",
        source_dataset="sample",
        page_count=500,
        pages=tuple({"page_id": f"p{i}", "sha256": f"{i:064x}"} for i in range(500)),
    )

    plan1 = build_plan(
        models={model.id: model},
        datasets={dataset.id: dataset},
        speed_set=speed_set,
        shapes=shapes,
        price_file=price_file,
        images_lock=images_lock,
        results_root=tmp_path,
    )
    assert plan1.total_candidates == 2
    assert plan1.skipped_done == 0
    assert len(plan1.pending) == 2
    assert plan1.estimated_total_cost_usd > 0.0
    # No speed was measured yet: both estimates assume the pessimistic 4 s/page.
    by_kind = {item.kind: item for item in plan1.pending}
    assert by_kind["accuracy"].estimated_seconds == pytest.approx(120.0 + 5 / 0.25)
    assert by_kind["speed"].estimated_seconds == pytest.approx(120.0 + 30.0 + 840.0 + 3600.0)

    # Mark accuracy test done; second plan must keep only the speed test.
    acc_ident = build_accuracy_identity(
        model, dataset, image_digest=images_lock.model_digest(model.id)
    )
    key = compute_test_key(acc_ident)
    write_result(result_path(tmp_path, acc_ident, key), _done_accuracy_payload(acc_ident))

    plan2 = build_plan(
        models={model.id: model},
        datasets={dataset.id: dataset},
        speed_set=speed_set,
        shapes=shapes,
        price_file=price_file,
        images_lock=images_lock,
        results_root=tmp_path,
    )
    assert plan2.total_candidates == 2
    assert plan2.skipped_done == 1
    assert len(plan2.pending) == 1
    assert plan2.pending[0].kind == "speed"


def test_plan_enforces_spending_limit_and_private_paths(tmp_path: Path) -> None:
    model = load_model_manifest(FIXTURE_ROOT / "models" / "fake_ocr" / "model.yaml")
    dataset = load_dataset_manifest(FIXTURE_ROOT / "datasets" / "sample" / "dataset.yaml")
    private_ds = replace(dataset, kind="private")
    shapes = load_shapes_config(FIXTURE_ROOT / "infra" / "shapes.yaml")
    price_file = load_price_file(FIXTURE_ROOT / "pricing" / "gcp" / "2026-12-01.yaml")
    images_lock = load_images_lock(FIXTURE_ROOT / "images.lock.yaml")

    plan = build_plan(
        models={model.id: model},
        datasets={private_ds.id: private_ds},
        speed_set=None,
        shapes=shapes,
        price_file=price_file,
        images_lock=images_lock,
        results_root=tmp_path,
        kinds=("accuracy",),
        spending_limit_usd=1000.0,
    )
    assert len(plan.pending) == 1
    assert plan.pending[0].is_private is True
    assert f"{tmp_path}/private/{private_ds.id}/" in plan.pending[0].result_file

    with pytest.raises(SpendingLimitError, match="exceeds spending limit"):
        build_plan(
            models={model.id: model},
            datasets={private_ds.id: private_ds},
            speed_set=None,
            shapes=shapes,
            price_file=price_file,
            images_lock=images_lock,
            results_root=tmp_path,
            kinds=("accuracy",),
            spending_limit_usd=0.0001,
        )


def test_planner_ignores_invalid_speed_results(tmp_path: Path) -> None:
    model = load_model_manifest(FIXTURE_ROOT / "models" / "fake_ocr" / "model.yaml")
    shapes = load_shapes_config(FIXTURE_ROOT / "infra" / "shapes.yaml")
    lock = load_images_lock(FIXTURE_ROOT / "images.lock.yaml")
    speed_set = SpeedSetManifest(
        version="1",
        source_dataset="sample",
        page_count=1,
        pages=({"page_id": "p1", "sha256": "a" * 64},),
    )
    spd_ident = build_speed_identity(
        model, shapes.shapes["cpu16"], speed_set, image_digest=lock.model_digest(model.id)
    )
    spd_key = compute_test_key(spd_ident)
    summary: dict[str, Any] = {
        "valid": False,
        "invalid_reason": "More than 1% failed pages",
        "pages_per_second_median": 99.0,
        "pages_per_second_min": 99.0,
        "pages_per_second_max": 99.0,
        "latency_p1_median_seconds": 0.01,
        "latency_p1_p95_seconds": 0.02,
    }
    spd_payload: dict[str, Any] = {
        "schema_version": 1,
        "test_key": spd_key,
        "identity": spd_ident,
        "kind": "speed",
        "status": "finished",
        "failure_reason": None,
        "model": model.id,
        "model_version": model.model_version,
        "weights_revisions": model.weights_revisions,
        "image_digest": lock.model_digest(model.id),
        "harness_version": "1",
        "created_at": "2026-12-02T00:00:00Z",
        "run_id": "20261202T000000Z_12345678",
        "execution": {"shape": "cpu16", "machine_type": "c4-standard-16", "provisioning": "local"},
        "shape": "cpu16",
        "speed_set_version": "1",
        "best_pages_in_flight": 1,
        "startup": {"total_seconds": 10.0},
        "sweep": [],
        "passes": [],
        "summary": summary,
    }
    spd_path = result_path(tmp_path, spd_ident, spd_key)
    write_result(spd_path, spd_payload)
    assert _load_measured_speeds(tmp_path) == {}

    summary["valid"] = True
    summary["invalid_reason"] = None
    write_result(spd_path, spd_payload)
    assert _load_measured_speeds(tmp_path)[(model.id, "cpu16")] == (99.0, 10.0)
