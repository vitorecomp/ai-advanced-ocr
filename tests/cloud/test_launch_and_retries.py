"""Hermetic tests for launch: locks, cross-run harvest, fallback, retries, and resume."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from ocrbench.cloud import LockError, run_stage
from ocrbench.errors import SpendingLimitError
from ocrbench.fake import run_fake_model
from ocrbench.identity import build_accuracy_identity, compute_test_key, result_path
from ocrbench.images import load_images_lock
from ocrbench.manifests import load_dataset_manifest, load_model_manifest
from ocrbench.results import load_result
from tests.cloud.fakes import FakeCloudClient, setup_fake_repo


def _seed_bucket_done(
    client: FakeCloudClient,
    *,
    bucket: str,
    repo: Path,
    model_id: str,
    dataset_id: str,
    run_id: str,
    status: str = "finished",
) -> str:
    model = load_model_manifest(repo / "models" / model_id / "model.yaml")
    ds = load_dataset_manifest(repo / "datasets" / dataset_id / "dataset.yaml")
    lock = load_images_lock(repo / "images.lock.yaml")
    ident = build_accuracy_identity(model, ds, image_digest=lock.model_digest(model.id))
    key = compute_test_key(ident)

    if status == "finished":
        out_dir = repo / ".tmp_seed" / key
        out_dir.mkdir(parents=True, exist_ok=True)
        run_fake_model(
            mode="accuracy",
            input_dir=repo / "datasets" / dataset_id,
            output_dir=out_dir,
            model=model,
        )
        client.gs_rsync_upload(out_dir, f"gs://{bucket}/tests/{key}/outputs")
        marker_name = "DONE.json"
        reason: dict[str, str] | None = None
    else:
        marker_name = "FAILED_PERMANENT.json"
        reason = {"category": "oom", "message": "CUDA OOM at pif=1", "detail": ""}

    marker = {
        "test_key": key,
        "run_id": run_id,
        "attempt": 1,
        "status": status,
        "exit_code": 0 if status == "finished" else 2,
        "finished_at": "2026-12-02T05:00:00Z",
        "machine_name": "ocrbench-prev-1",
        "zone": "us-central1-b",
        "shape": model.effective_accuracy_shape,
        "machine_type": "c4-standard-16",
        "provisioning": "spot",
        "cpu_platform": "Intel",
        "gpu_model": None,
        "driver_version": None,
        "image_pull_seconds": 1.0,
        "weight_download_seconds": 0.5,
        "weights_source": "baked_in",
        "wall_seconds": 2.0,
        "failure_reason": reason,
    }
    client.gs_write_bytes(
        f"gs://{bucket}/tests/{key}/{marker_name}", json.dumps(marker).encode("utf-8")
    )
    return key


def test_launch_lock_conflict_and_expired_ttl_recovery(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    client = FakeCloudClient()
    lock_uri = "gs://example-work-bucket/locks/active_run.json"
    client.gs_write_bytes(
        lock_uri,
        json.dumps(
            {
                "run_id": "other_active_run",
                "started_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "ttl_seconds": 3600,
            }
        ).encode("utf-8"),
    )
    with pytest.raises(LockError, match="other_active_run"):
        run_stage("launch", {"repo_root": repo, "client": client, "poll_interval_seconds": 0.0})

    # Expired lock is replaced cleanly and released after launch finishes.
    expired_ts = (datetime.now(UTC) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    client.gs_write_bytes(
        lock_uri,
        json.dumps({"run_id": "stale_run", "started_at": expired_ts, "ttl_seconds": 60}).encode(
            "utf-8"
        ),
    )

    def _finish_immediately(fc: FakeCloudClient, call: dict[str, Any]) -> None:
        job = json.loads(fc.gs_read_bytes(call["metadata"]["ocrbench-job-uri"]).decode("utf-8"))
        for test in job["tests"]:
            _seed_bucket_done(
                fc,
                bucket="example-work-bucket",
                repo=repo,
                model_id=test["model"],
                dataset_id="sample",
                run_id=job["run_id"],
            )
        fc.vms.pop(call["name"], None)

    client.on_vm_create = _finish_immediately
    rc = run_stage("launch", {"repo_root": repo, "client": client, "poll_interval_seconds": 0.0})
    assert rc == 0
    assert not client.gs_exists(lock_uri)


def test_launch_harvests_done_and_failed_permanent_before_planning(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path, include_gpu_model=True)
    client = FakeCloudClient()
    _seed_bucket_done(
        client,
        bucket="example-work-bucket",
        repo=repo,
        model_id="fake_ocr",
        dataset_id="sample",
        run_id="prior_run_1",
        status="finished",
    )
    fail_key = _seed_bucket_done(
        client,
        bucket="example-work-bucket",
        repo=repo,
        model_id="gpu_ocr",
        dataset_id="sample",
        run_id="prior_run_2",
        status="failed_permanent",
    )

    rc = run_stage("launch", {"repo_root": repo, "client": client, "poll_interval_seconds": 0.0})
    assert rc == 0
    assert client.create_vm_calls == []
    failed_res = load_result(
        repo / "results" / "tests" / "accuracy" / f"gpu_ocr__sample__{fail_key[:12]}.json"
    )
    assert failed_res["status"] == "failed_permanent"
    assert failed_res["failure_reason"]["category"] == "oom"


def test_launch_spending_limit_refusal_and_concurrent_vm_cap(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path, include_gpu_model=True)
    client = FakeCloudClient()
    with pytest.raises(SpendingLimitError, match="exceeds spending limit"):
        run_stage(
            "launch",
            {
                "repo_root": repo,
                "client": client,
                "max_spend_usd": 0.0001,
                "poll_interval_seconds": 0.0,
            },
        )

    observed_max_active = 0

    def _track_and_complete(fc: FakeCloudClient) -> None:
        nonlocal observed_max_active
        observed_max_active = max(observed_max_active, len(fc.vms))
        for vm_name in list(fc.vms):
            job_uri = next(
                c["metadata"]["ocrbench-job-uri"]
                for c in fc.create_vm_calls
                if c["name"] == vm_name
            )
            job = json.loads(fc.gs_read_bytes(job_uri).decode("utf-8"))
            for t in job["tests"]:
                _seed_bucket_done(
                    fc,
                    bucket="example-work-bucket",
                    repo=repo,
                    model_id=t["model"],
                    dataset_id="sample",
                    run_id=job["run_id"],
                )
            fc.vms.pop(vm_name, None)

    client.on_list_vms = _track_and_complete
    rc = run_stage(
        "launch",
        {
            "repo_root": repo,
            "client": client,
            "max_concurrent_vms": 1,
            "poll_interval_seconds": 0.0,
        },
    )
    assert rc == 0
    assert len(client.create_vm_calls) == 2
    assert observed_max_active == 1


def test_launch_flex_start_to_spot_fallback_and_metadata(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path, include_gpu_model=True)
    client = FakeCloudClient(
        fail_flex_start_count=1,
        templates={
            "l4_flex_start": {"id": "tpl-l4-flex-start"},
            "l4_spot": {"id": "tpl-l4-spot"},
        },
    )

    def _complete(fc: FakeCloudClient, call: dict[str, Any]) -> None:
        job = json.loads(fc.gs_read_bytes(call["metadata"]["ocrbench-job-uri"]).decode("utf-8"))
        for t in job["tests"]:
            _seed_bucket_done(
                fc,
                bucket="example-work-bucket",
                repo=repo,
                model_id=t["model"],
                dataset_id="sample",
                run_id=job["run_id"],
            )
        fc.vms.pop(call["name"], None)

    client.on_vm_create = _complete
    rc = run_stage(
        "launch",
        {
            "repo_root": repo,
            "client": client,
            "model": ["gpu_ocr"],
            "poll_interval_seconds": 0.0,
        },
    )
    assert rc == 0
    assert [c["provisioning"] for c in client.create_vm_calls] == ["flex_start", "spot"]
    assert client.create_vm_calls[0]["source_template"] == "tpl-l4-flex-start"
    assert client.create_vm_calls[0]["request_valid_for_duration"] == 300
    assert client.create_vm_calls[1]["request_valid_for_duration"] is None
    assert client.create_vm_calls[1]["source_template"] == "tpl-l4-spot"
    vm_call = client.create_vm_calls[1]
    assert vm_call["labels"]["workload"] == "ocrbench"
    assert vm_call["metadata"]["block-project-ssh-keys"] == "TRUE"
    assert vm_call["metadata"]["enable-oslogin"] == "FALSE"
    assert (
        vm_call["metadata_from_file"]["startup-script"] == repo / "infra" / "startup" / "runner.sh"
    )
    job = json.loads(client.gs_read_bytes(vm_call["metadata"]["ocrbench-job-uri"]).decode("utf-8"))
    assert job["tests"][0]["image_ref"] == ("ghcr.io/example/ai-advanced-ocr@sha256:" + ("2" * 64))
    mcfg = job["tests"][0]["model_config"]
    assert mcfg["model_version"] == "0.1.0"
    assert mcfg["returns_boxes"] is False
    assert mcfg["weights"][0]["baked_in"] is True


def test_launch_preemption_retry_vs_two_attempt_crash_promotion(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path, include_gpu_model=True)
    client = FakeCloudClient()
    events: dict[str, int] = {}

    def _simulate(fc: FakeCloudClient, call: dict[str, Any]) -> None:
        job = json.loads(fc.gs_read_bytes(call["metadata"]["ocrbench-job-uri"]).decode("utf-8"))
        for t in job["tests"]:
            key = t["test_key"]
            events[t["model"]] = events.get(t["model"], 0) + 1
            count = events[t["model"]]
            if t["model"] == "fake_ocr":
                # Preempt twice (no marker, no attempt file), succeed on 3rd try.
                if count >= 3:
                    _seed_bucket_done(
                        fc,
                        bucket="example-work-bucket",
                        repo=repo,
                        model_id="fake_ocr",
                        dataset_id="sample",
                        run_id=job["run_id"],
                    )
            else:
                # Crash attempt 1 -> retry -> crash attempt 2 -> FAILED_PERMANENT.json.
                fc.gs_write_bytes(
                    f"gs://example-work-bucket/tests/{key}/attempts/{count}.json",
                    json.dumps({"attempt": count, "exit_code": 137}).encode("utf-8"),
                )
                if count >= 2:
                    _seed_bucket_done(
                        fc,
                        bucket="example-work-bucket",
                        repo=repo,
                        model_id="gpu_ocr",
                        dataset_id="sample",
                        run_id=job["run_id"],
                        status="failed_permanent",
                    )
        fc.vms.pop(call["name"], None)

    client.on_vm_create = _simulate
    rc = run_stage(
        "launch",
        {
            "repo_root": repo,
            "client": client,
            "max_preemption_retries": 3,
            "poll_interval_seconds": 0.0,
        },
    )
    assert rc == 0
    assert events["fake_ocr"] == 3
    # gpu_ocr ran flex_start (attempt 1 crash -> retry) + spot/flex (attempt 2 promoted).
    assert events["gpu_ocr"] == 2
    gpu_key = compute_test_key(
        build_accuracy_identity(
            load_model_manifest(repo / "models" / "gpu_ocr" / "model.yaml"),
            load_dataset_manifest(repo / "datasets" / "sample" / "dataset.yaml"),
            image_digest="sha256:" + ("2" * 64),
        )
    )
    assert client.gs_exists(f"gs://example-work-bucket/tests/{gpu_key}/FAILED_PERMANENT.json")


def test_mid_run_kill_and_resume_launches_only_missing_tests(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path, include_gpu_model=True)
    client = FakeCloudClient()

    # Run 1 starts both tests, fake_ocr finishes, then VM2 is killed mid-run.
    def _run1_handler(fc: FakeCloudClient, call: dict[str, Any]) -> None:
        job = json.loads(fc.gs_read_bytes(call["metadata"]["ocrbench-job-uri"]).decode("utf-8"))
        for t in job["tests"]:
            if t["model"] == "fake_ocr":
                _seed_bucket_done(
                    fc,
                    bucket="example-work-bucket",
                    repo=repo,
                    model_id="fake_ocr",
                    dataset_id="sample",
                    run_id=job["run_id"],
                )
        fc.vms.pop(call["name"], None)

    client.on_vm_create = _run1_handler
    run_stage(
        "launch",
        {
            "repo_root": repo,
            "client": client,
            "wait": False,
            "poll_interval_seconds": 0.0,
        },
    )
    assert len(client.create_vm_calls) == 2

    # Run 2 resumes: harvests fake_ocr from bucket, launches ONLY gpu_ocr!
    client.create_vm_calls.clear()

    def _run2_handler(fc: FakeCloudClient, call: dict[str, Any]) -> None:
        job = json.loads(fc.gs_read_bytes(call["metadata"]["ocrbench-job-uri"]).decode("utf-8"))
        for t in job["tests"]:
            _seed_bucket_done(
                fc,
                bucket="example-work-bucket",
                repo=repo,
                model_id=t["model"],
                dataset_id="sample",
                run_id=job["run_id"],
            )
        fc.vms.pop(call["name"], None)

    client.on_vm_create = _run2_handler
    rc = run_stage("launch", {"repo_root": repo, "client": client, "poll_interval_seconds": 0.0})
    assert rc == 0
    assert len(client.create_vm_calls) == 1
    launched_job = json.loads(
        client.gs_read_bytes(client.create_vm_calls[0]["metadata"]["ocrbench-job-uri"]).decode(
            "utf-8"
        )
    )
    assert [t["model"] for t in launched_job["tests"]] == ["gpu_ocr"]
    fake_res_path = result_path(
        repo / "results",
        build_accuracy_identity(
            load_model_manifest(repo / "models" / "fake_ocr" / "model.yaml"),
            load_dataset_manifest(repo / "datasets" / "sample" / "dataset.yaml"),
            image_digest=load_images_lock(repo / "images.lock.yaml").model_digest("fake_ocr"),
        ),
    )
    assert fake_res_path.is_file()
