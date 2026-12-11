"""Unit tests for test identity, result validation, skip logic, and failure rules."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from ocrbench.errors import ValidationError
from ocrbench.identity import (
    build_accuracy_identity,
    build_probe_identity,
    build_speed_identity,
    compute_test_key,
    result_path,
)
from ocrbench.images import load_images_lock
from ocrbench.manifests import (
    SpeedSetManifest,
    load_dataset_manifest,
    load_model_manifest,
    load_scorer_manifest,
)
from ocrbench.results import (
    check_duplicate_result,
    classify_failure,
    is_speed_slice_valid,
    is_test_done,
    load_result,
    needs_rescore,
    validate_result,
    verify_run_meta_matches_identity,
    write_result,
)
from ocrbench.shapes import load_shapes_config

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "core"


def _sample_accuracy_result(
    identity: dict[str, Any], *, status: str = "finished"
) -> dict[str, Any]:
    key = compute_test_key(identity)
    return {
        "schema_version": 1,
        "test_key": key,
        "identity": identity,
        "kind": "accuracy",
        "status": status,
        "failure_reason": (
            None
            if status == "finished"
            else {"category": "oom", "message": "CUDA OOM at pif=1", "detail": ""}
        ),
        "model": identity["model"],
        "model_version": "0.1.0",
        "weights_revisions": identity["weights_revisions"],
        "image_digest": identity["image_digest"],
        "harness_version": identity["harness_version"],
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
        "dataset": identity["dataset"],
        "dataset_version": identity["dataset_version"],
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


def test_identity_fields_and_hardware_content_hashing() -> None:
    model = load_model_manifest(FIXTURE_ROOT / "models" / "fake_ocr" / "model.yaml")
    dataset = load_dataset_manifest(FIXTURE_ROOT / "datasets" / "sample" / "dataset.yaml")
    shapes = load_shapes_config(FIXTURE_ROOT / "infra" / "shapes.yaml")
    lock = load_images_lock(FIXTURE_ROOT / "images.lock.yaml")
    digest = lock.model_digest(model.id)

    acc_id = build_accuracy_identity(model, dataset, image_digest=digest)
    assert set(acc_id) == {
        "kind",
        "model",
        "weights_revisions",
        "image_digest",
        "model_settings",
        "dataset",
        "dataset_version",
        "manifest_sha256",
        "harness_version",
    }
    assert "shape" not in acc_id
    assert "scorer" not in acc_id

    k1 = compute_test_key(acc_id)
    assert (
        compute_test_key(
            build_accuracy_identity(model, dataset, image_digest=digest, harness_version="2")
        )
        != k1
    )
    assert (
        compute_test_key(
            build_accuracy_identity(model, dataset, image_digest=digest, manifest_sha256="f" * 64)
        )
        != k1
    )

    mod_rev = replace(
        model,
        weights=({**model.weights[0], "revision": "fake-rev-2"},),
    )
    assert compute_test_key(build_accuracy_identity(mod_rev, dataset, image_digest=digest)) != k1

    # Speed identity includes machine_type, gpu_type, gpu_count, and speed_set_sha256.
    speed_set = SpeedSetManifest(
        version="1",
        source_dataset="sample",
        page_count=2,
        pages=(
            {"page_id": "p1", "sha256": "a" * 64},
            {"page_id": "p2", "sha256": "b" * 64},
        ),
    )
    mod_with_pif = replace(
        model,
        serving={
            **model.serving,
            "pages_in_flight": 8,
            "accuracy_pages_in_flight": 4,
            "max_pages_in_flight": 16,
        },
    )
    spd_a = build_speed_identity(model, shapes.shapes["cpu16"], speed_set, image_digest=digest)
    spd_b = build_speed_identity(
        mod_with_pif, shapes.shapes["cpu16"], speed_set, image_digest=digest
    )
    # max_pages_in_flight stays in speed identity (a cap changes speed);
    # accuracy_pages_in_flight is excluded from speed and included in accuracy.
    assert compute_test_key(spd_a) != compute_test_key(spd_b)
    mod_acc_pif = replace(
        model, serving={**model.serving, "pages_in_flight": 8, "accuracy_pages_in_flight": 4}
    )
    assert compute_test_key(spd_a) == compute_test_key(
        build_speed_identity(mod_acc_pif, shapes.shapes["cpu16"], speed_set, image_digest=digest)
    )
    mod_cap = replace(
        model, serving={**model.serving, "pages_in_flight": 8, "max_pages_in_flight": 16}
    )
    assert compute_test_key(
        build_accuracy_identity(model, dataset, image_digest=digest)
    ) == compute_test_key(build_accuracy_identity(mod_cap, dataset, image_digest=digest))
    assert spd_a["machine_type"] == "c4-standard-16"
    assert spd_a["gpu_count"] == 0

    spd_rtx = build_speed_identity(
        model, shapes.shapes["rtxpro6000"], speed_set, image_digest=digest
    )
    spd_a100 = build_speed_identity(
        model, shapes.shapes["a100_40gb"], speed_set, image_digest=digest
    )
    assert compute_test_key(spd_rtx) != compute_test_key(spd_a100)

    probe_ds = replace(dataset, kind="probe")
    probe_id = build_probe_identity(model, probe_ds, image_digest=digest)
    assert probe_id["kind"] == "probe"
    assert len(compute_test_key(probe_id)) == 64


def test_result_validation_skip_and_run_meta_verification(tmp_path: Path) -> None:
    model = load_model_manifest(FIXTURE_ROOT / "models" / "fake_ocr" / "model.yaml")
    dataset = load_dataset_manifest(FIXTURE_ROOT / "datasets" / "sample" / "dataset.yaml")
    lock = load_images_lock(FIXTURE_ROOT / "images.lock.yaml")
    ident = build_accuracy_identity(model, dataset, image_digest=lock.model_digest(model.id))
    key = compute_test_key(ident)

    assert not is_test_done(tmp_path, ident)
    payload = _sample_accuracy_result(ident, status="finished")
    rpath = result_path(tmp_path, ident, key)
    write_result(rpath, payload)

    assert is_test_done(tmp_path, ident)
    assert not is_test_done(tmp_path, ident, force=True)
    assert load_result(rpath, expected_key=key)["test_key"] == key

    # Verify run_meta check catches setting, weights, or manifest digest mismatch.
    good_meta = {
        "effective_settings": ident["model_settings"],
        "weights_resolved": [{"id": "fake_weights", "revision": "fake-rev-1"}],
        "manifest_sha256": ident["manifest_sha256"],
    }
    verify_run_meta_matches_identity(good_meta, ident)

    with pytest.raises(ValidationError, match="effective_settings"):
        verify_run_meta_matches_identity(
            {**good_meta, "effective_settings": {"engine": "tampered"}}, ident
        )
    with pytest.raises(ValidationError, match="weights_resolved"):
        verify_run_meta_matches_identity(
            {**good_meta, "weights_resolved": [{"id": "fake_weights", "revision": "other"}]},
            ident,
        )
    with pytest.raises(ValidationError, match="manifest_sha256"):
        verify_run_meta_matches_identity(
            {**good_meta, "manifest_sha256": "0" * 64},
            ident,
        )


def test_result_validation_rejects_tampering_and_secrets() -> None:
    model = load_model_manifest(FIXTURE_ROOT / "models" / "fake_ocr" / "model.yaml")
    dataset = load_dataset_manifest(FIXTURE_ROOT / "datasets" / "sample" / "dataset.yaml")
    lock = load_images_lock(FIXTURE_ROOT / "images.lock.yaml")
    ident = build_accuracy_identity(model, dataset, image_digest=lock.model_digest(model.id))
    payload = _sample_accuracy_result(ident)

    with pytest.raises(ValidationError, match="Identity hash mismatch"):
        validate_result(dict(payload, test_key="0" * 64))
    with pytest.raises(ValidationError, match="!= total"):
        validate_result(
            dict(
                payload,
                pages={"total": 5, "succeeded": 3, "failed": 1, "cutoff": 0, "looped": 0},
            )
        )
    for bad_path in (
        "/home/alice/secret_run",
        "/prefix/sub/home/bob/work",
        "/Users/carol/repo",
        r"C:\Users\dave\repo",
    ):
        with pytest.raises(ValidationError, match="Sensitive identifier"):
            validate_result(dict(payload, run_id=bad_path))
    # Web URLs with /home/ in path are allowed.
    assert validate_result(dict(payload, run_id="https://example.com/home/docs"))["kind"] == (
        "accuracy"
    )
    with pytest.raises(ValidationError, match="Forbidden key"):
        validate_result(dict(payload, project_id="my-gcp-project"))


def test_failure_classification_rescore_and_speed_validity() -> None:
    assert classify_failure(0) == ("finished", None)

    perm_status, perm_reason = classify_failure(2, stderr="CUDA out of memory")
    assert perm_status == "failed_permanent"
    assert perm_reason is not None and perm_reason["category"] == "oom"

    # First crash/timeout is transient; second becomes permanent.
    assert classify_failure(137, prior_attempts=0) == ("transient", None)
    crash2, crash2_reason = classify_failure(137, prior_attempts=1)
    assert crash2 == "failed_permanent"
    assert crash2_reason is not None and crash2_reason["category"] == "crashed"

    to2, to2_reason = classify_failure(124, prior_attempts=1)
    assert to2 == "failed_permanent"
    assert to2_reason is not None and to2_reason["category"] == "timeout_exceeded"

    # Progress-aware retry: timeout/crash with progress stays transient until MAX_RESUME_ATTEMPTS.
    assert classify_failure(124, prior_attempts=1, made_progress=True) == ("transient", None)
    assert classify_failure(137, prior_attempts=4, made_progress=True) == ("transient", None)
    cap_status, cap_reason = classify_failure(124, prior_attempts=5, made_progress=True)
    assert cap_status == "failed_permanent"
    assert cap_reason is not None and cap_reason["category"] == "timeout_exceeded"
    # Dead-engine structured failure_reason from run_meta is preserved when promoted.
    dead_meta = {
        "status": "failed_retryable",
        "failure_reason": {
            "category": "crashed",
            "message": "Aborted after 20 consecutive page failures",
            "detail": "EngineDeadError",
        },
    }
    dead_status, dead_reason = classify_failure(
        1, run_meta=dead_meta, prior_attempts=1, made_progress=False
    )
    assert dead_status == "failed_permanent"
    assert dead_reason == dead_meta["failure_reason"]

    assert is_speed_slice_valid(500, 5) is True
    assert is_speed_slice_valid(500, 6) is False

    scorer = load_scorer_manifest(FIXTURE_ROOT / "scorers" / "local_exact" / "scorer.yaml")
    lock = load_images_lock(FIXTURE_ROOT / "images.lock.yaml")
    s_digest = lock.scorer_digest("local_exact")
    scored_res = {
        "kind": "accuracy",
        "status": "finished",
        "scoring": {
            "scorer_commit": scorer.upstream["commit"],
            "scorer_image_digest": s_digest,
        },
    }
    assert needs_rescore(scored_res, scorer, scorer_image_digest=s_digest) is False
    assert needs_rescore(scored_res, scorer, scorer_image_digest="sha256:" + "9" * 64) is True

    # Duplicate comparison checks
    a = {"kind": "accuracy", "status": "finished", "scoring": {"overall": 85.0}}
    b_bad = {"kind": "accuracy", "status": "finished", "scoring": {"overall": 88.0}}
    assert check_duplicate_result(a, b_bad) is not None
