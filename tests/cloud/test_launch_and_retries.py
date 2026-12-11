"""Hermetic tests for launch: locks, cross-run harvest, fallback, retries, and resume."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import ocrbench.cloud.launcher as launcher_mod
from ocrbench.cloud import CloudToolError, LockError, run_stage
from ocrbench.cloud.jobs import job_timeout_seconds, pack_batches
from ocrbench.errors import SpendingLimitError
from ocrbench.fake import run_fake_model
from ocrbench.identity import build_accuracy_identity, compute_test_key, result_path
from ocrbench.images import load_images_lock
from ocrbench.manifests import load_dataset_manifest, load_model_manifest
from ocrbench.planner import PlannedTest, RunPlan
from ocrbench.results import load_result
from ocrbench.shapes import load_shapes_config
from tests.cloud.fakes import FakeCloudClient, FakePromptIO, setup_fake_repo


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
    assert client.create_vm_calls[0]["request_valid_for_duration"] == 90
    assert client.create_vm_calls[1]["request_valid_for_duration"] is None
    assert client.create_vm_calls[1]["source_template"] == "tpl-l4-spot"
    vm_call = client.create_vm_calls[1]
    assert vm_call["labels"]["workload"] == "ocrbench"
    assert vm_call["metadata"]["block-project-ssh-keys"] == "TRUE"
    assert vm_call["metadata"]["enable-oslogin"] == "TRUE"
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


def test_job_timeout_inside_machine_lifetime_and_batches_interleave_shapes() -> None:
    assert job_timeout_seconds(140.0, 14400) == 1800  # small test: 30 minute floor
    assert job_timeout_seconds(2000.0, 14400) == 5000  # 2.5x the estimate
    assert job_timeout_seconds(6724.0, 14400) == 13500  # 15 minutes inside the 4 h lifetime
    assert job_timeout_seconds(6724.0, 1200) == 1800  # the floor wins on a tiny lifetime

    shapes = load_shapes_config(
        Path(__file__).resolve().parents[1] / "fixtures" / "core" / "infra" / "shapes.yaml"
    ).shapes

    def _planned(shape: str, idx: int) -> PlannedTest:
        return PlannedTest(
            test_key=f"{shape}-{idx}",
            kind="accuracy",
            model="m",
            target="d",
            shape=shape,
            is_private=False,
            identity={},
            result_file="",
            estimated_seconds=10_000.0,
            estimated_cost_usd=1.0,
        )

    plan = RunPlan(
        total_candidates=5,
        skipped_done=0,
        pending=tuple(
            [_planned("cpu16", i) for i in range(3)] + [_planned("l4", i) for i in range(2)]
        ),
        estimated_total_seconds=50_000.0,
        estimated_total_cost_usd=5.0,
        spending_limit_usd=1000.0,
        region="us-central1",
        price_tier="on_demand",
    )
    batches = pack_batches(plan, shapes)
    # One 10,000 s test fills a 4 h machine; CPU and GPU machines alternate in the queue.
    assert [b.shape.id for b in batches] == ["cpu16", "l4", "cpu16", "l4", "cpu16"]
    assert [len(b.tests) for b in batches] == [1, 1, 1, 1, 1]


def test_launch_survives_failed_machine_listings_and_reports_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = setup_fake_repo(tmp_path)
    client = FakeCloudClient()
    prompter = FakePromptIO()
    failures_left = {"n": 2}
    test_counts: list[int] = []

    def _fail_twice_then_complete(fc: FakeCloudClient) -> None:
        if failures_left["n"] > 0:
            failures_left["n"] -= 1
            raise CloudToolError("gcloud compute instances list failed: 503 backend error")
        for vm_name in list(fc.vms):
            job_uri = next(
                c["metadata"]["ocrbench-job-uri"]
                for c in fc.create_vm_calls
                if c["name"] == vm_name
            )
            job = json.loads(fc.gs_read_bytes(job_uri).decode("utf-8"))
            test_counts.append(len(job["tests"]))
            assert all(t["timeout_seconds"] == 1800 for t in job["tests"])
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

    client.on_list_vms = _fail_twice_then_complete
    rc = run_stage(
        "launch",
        {"repo_root": repo, "client": client, "prompter": prompter, "poll_interval_seconds": 0.0},
    )
    assert rc == 0
    assert len(client.create_vm_calls) == 1
    assert sum("Listing machines failed" in w for w in prompter.warnings) == 2
    n = test_counts[0]
    joined = "\n".join(prompter.messages)
    assert f"Started machine {client.create_vm_calls[0]['name']} (cpu16, spot, " in joined
    assert f"with {n} test(s)." in joined
    assert (
        f"{n} finished, 0 failed, 0 to retry after an error, 0 not run (of {n} test(s))." in joined
    )

    # A listing that keeps failing ends the run instead of waiting forever.
    monkeypatch.setattr(launcher_mod, "MAX_CONSECUTIVE_POLL_FAILURES", 1)
    repo2 = setup_fake_repo(tmp_path / "always_failing")
    broken = FakeCloudClient()

    def _always_fail(fc: FakeCloudClient) -> None:
        raise CloudToolError("gcloud compute instances list failed: reauthentication required")

    broken.on_list_vms = _always_fail
    with pytest.raises(CloudToolError, match="reauthentication required"):
        run_stage("launch", {"repo_root": repo2, "client": broken, "poll_interval_seconds": 0.0})


def test_job_timeout_scales_by_remaining_pages_and_respects_caps() -> None:
    # Half pages remaining -> half estimated time -> 2.5x = 5000s.
    assert job_timeout_seconds(4000.0, 14400, total_pages=1000, completed_pages=500) == 5000
    # 90% done -> floor 1800s wins.
    assert job_timeout_seconds(4000.0, 14400, total_pages=1000, completed_pages=900) == 1800
    # Very slow model even with 20% done -> still capped by VM lifetime minus margin.
    assert job_timeout_seconds(20000.0, 14400, total_pages=1000, completed_pages=200) == 13500


def test_progress_aware_retry_requeues_past_crash_limit_and_stops_on_stall_or_cap(
    tmp_path: Path,
) -> None:
    # Case 1: Slow test makes progress on attempts 1 and 2 (exceeding MAX_CRASH_ATTEMPTS=2),
    # then finishes on attempt 3.
    repo = setup_fake_repo(tmp_path / "progress_done")
    client = FakeCloudClient()
    attempts_seen = 0

    def _progress_then_done(fc: FakeCloudClient, call: dict[str, Any]) -> None:
        nonlocal attempts_seen
        attempts_seen += 1
        job = json.loads(fc.gs_read_bytes(call["metadata"]["ocrbench-job-uri"]).decode("utf-8"))
        test = job["tests"][0]
        key = test["test_key"]
        if attempts_seen < 3:
            timings_lines = [
                json.dumps({"page_id": f"p_{i}", "status": "ok", "inference_seconds": 1.0})
                for i in range(attempts_seen * 2)
            ]
            fc.gs_write_bytes(
                f"gs://example-work-bucket/tests/{key}/outputs/timings.jsonl",
                ("\n".join(timings_lines) + "\n").encode("utf-8"),
            )
            fc.gs_write_bytes(
                f"gs://example-work-bucket/tests/{key}/attempts/{attempts_seen}.json",
                json.dumps(
                    {
                        "attempt": attempts_seen,
                        "exit_code": 124,
                        "timed_out": True,
                        "new_pages": 2,
                        "made_progress": True,
                    }
                ).encode("utf-8"),
            )
        else:
            _seed_bucket_done(
                fc,
                bucket="example-work-bucket",
                repo=repo,
                model_id=test["model"],
                dataset_id="sample",
                run_id=job["run_id"],
            )
        fc.vms.pop(call["name"], None)

    client.on_vm_create = _progress_then_done
    rc = run_stage("launch", {"repo_root": repo, "client": client, "poll_interval_seconds": 0.0})
    assert rc == 0
    assert attempts_seen == 3

    # Case 2: Attempt 1 makes progress, Attempt 2 adds 0 new pages -> stops after 2 attempts.
    repo2 = setup_fake_repo(tmp_path / "stall_stop")
    client2 = FakeCloudClient()
    stall_attempts = 0

    def _progress_then_stall(fc: FakeCloudClient, call: dict[str, Any]) -> None:
        nonlocal stall_attempts
        stall_attempts += 1
        job = json.loads(fc.gs_read_bytes(call["metadata"]["ocrbench-job-uri"]).decode("utf-8"))
        key = job["tests"][0]["test_key"]
        # Always write the same 1 completed page so attempt 2 adds 0 new pages.
        fc.gs_write_bytes(
            f"gs://example-work-bucket/tests/{key}/outputs/timings.jsonl",
            (
                json.dumps({"page_id": "p_0", "status": "ok", "inference_seconds": 1.0}) + "\n"
            ).encode("utf-8"),
        )
        fc.gs_write_bytes(
            f"gs://example-work-bucket/tests/{key}/attempts/{stall_attempts}.json",
            json.dumps(
                {
                    "attempt": stall_attempts,
                    "exit_code": 1,
                    "new_pages": 1 if stall_attempts == 1 else 0,
                    "made_progress": stall_attempts == 1,
                }
            ).encode("utf-8"),
        )
        fc.vms.pop(call["name"], None)

    client2.on_vm_create = _progress_then_stall
    rc2 = run_stage("launch", {"repo_root": repo2, "client": client2, "poll_interval_seconds": 0.0})
    assert rc2 == 0
    assert stall_attempts == 2

    # Case 3: Keeps adding 1 page forever -> stops at MAX_RESUME_ATTEMPTS (6).
    repo3 = setup_fake_repo(tmp_path / "cap_stop")
    client3 = FakeCloudClient()
    cap_attempts = 0

    def _always_progress_never_finish(fc: FakeCloudClient, call: dict[str, Any]) -> None:
        nonlocal cap_attempts
        cap_attempts += 1
        job = json.loads(fc.gs_read_bytes(call["metadata"]["ocrbench-job-uri"]).decode("utf-8"))
        key = job["tests"][0]["test_key"]
        timings_lines = [
            json.dumps({"page_id": f"p_{i}", "status": "ok", "inference_seconds": 1.0})
            for i in range(cap_attempts)
        ]
        fc.gs_write_bytes(
            f"gs://example-work-bucket/tests/{key}/outputs/timings.jsonl",
            ("\n".join(timings_lines) + "\n").encode("utf-8"),
        )
        fc.gs_write_bytes(
            f"gs://example-work-bucket/tests/{key}/attempts/{cap_attempts}.json",
            json.dumps(
                {
                    "attempt": cap_attempts,
                    "exit_code": 124,
                    "new_pages": 1,
                    "made_progress": True,
                }
            ).encode("utf-8"),
        )
        fc.vms.pop(call["name"], None)

    client3.on_vm_create = _always_progress_never_finish
    rc3 = run_stage("launch", {"repo_root": repo3, "client": client3, "poll_interval_seconds": 0.0})
    assert rc3 == 0
    assert cap_attempts == 6


def test_vm_killed_at_lifetime_cap_with_partial_pages_requeues_without_preempt_exhaustion(
    tmp_path: Path,
) -> None:
    repo = setup_fake_repo(tmp_path)
    client = FakeCloudClient()
    launches = 0

    def _hard_kill_with_partial_uploads(fc: FakeCloudClient, call: dict[str, Any]) -> None:
        nonlocal launches
        launches += 1
        job = json.loads(fc.gs_read_bytes(call["metadata"]["ocrbench-job-uri"]).decode("utf-8"))
        test = job["tests"][0]
        key = test["test_key"]
        # First 4 VMs die with NO attempts/*.json (e.g. 8h cap) after uploading partial pages.
        if launches <= 4:
            timings_lines = [
                json.dumps({"page_id": f"p_{i}", "status": "ok", "inference_seconds": 1.0})
                for i in range(launches)
            ]
            fc.gs_write_bytes(
                f"gs://example-work-bucket/tests/{key}/outputs/timings.jsonl",
                ("\n".join(timings_lines) + "\n").encode("utf-8"),
            )
        else:
            _seed_bucket_done(
                fc,
                bucket="example-work-bucket",
                repo=repo,
                model_id=test["model"],
                dataset_id="sample",
                run_id=job["run_id"],
            )
        fc.vms.pop(call["name"], None)

    client.on_vm_create = _hard_kill_with_partial_uploads
    rc = run_stage(
        "launch",
        {
            "repo_root": repo,
            "client": client,
            "max_preemption_retries": 2,
            "poll_interval_seconds": 0.0,
        },
    )
    assert rc == 0
    assert launches == 5
