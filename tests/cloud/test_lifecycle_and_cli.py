"""Hermetic tests for status, down, run chain, and SubprocessCloudClient CLI calls."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ocrbench.cloud import (
    CloudToolError,
    CommandResult,
    SubprocessCloudClient,
    VMInstance,
    run_stage,
)
from ocrbench.errors import ConfigError
from ocrbench.fake import run_fake_model
from ocrbench.identity import build_accuracy_identity, compute_test_key
from ocrbench.images import load_images_lock
from ocrbench.manifests import load_dataset_manifest, load_model_manifest
from tests.cloud.fakes import FakeCloudClient, FakePromptIO, setup_fake_repo


def _seed_sample_done(
    client: FakeCloudClient, *, bucket: str, repo: Path, model_id: str, run_id: str
) -> None:
    model = load_model_manifest(repo / "models" / model_id / "model.yaml")
    ds = load_dataset_manifest(repo / "datasets" / "sample" / "dataset.yaml")
    lock = load_images_lock(repo / "images.lock.yaml")
    key = compute_test_key(
        build_accuracy_identity(model, ds, image_digest=lock.model_digest(model.id))
    )
    out_dir = repo / ".tmp_run_out" / key
    out_dir.mkdir(parents=True, exist_ok=True)
    run_fake_model(
        mode="accuracy",
        input_dir=repo / "datasets" / "sample",
        output_dir=out_dir,
        model=model,
    )
    client.gs_rsync_upload(out_dir, f"gs://{bucket}/tests/{key}/outputs")
    marker = {
        "test_key": key,
        "run_id": run_id,
        "attempt": 1,
        "status": "finished",
        "exit_code": 0,
        "finished_at": "2026-12-02T06:00:00Z",
        "machine_name": f"ocrbench-{run_id}-1",
        "zone": "us-central1-b",
        "shape": "cpu16",
        "machine_type": "c4-standard-16",
        "provisioning": "spot",
        "cpu_platform": "Intel",
        "gpu_model": None,
        "driver_version": None,
        "image_pull_seconds": 1.0,
        "weight_download_seconds": 0.5,
        "weights_source": "baked_in",
        "wall_seconds": 2.0,
        "failure_reason": None,
    }
    client.gs_write_bytes(
        f"gs://{bucket}/tests/{key}/DONE.json", json.dumps(marker).encode("utf-8")
    )


def test_status_down_and_run_pipeline_chain(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    client = FakeCloudClient(
        secrets={"ocrbench-hf-token": ["v1"]},
        vms={
            "ocrbench-leftover-1": VMInstance(
                name="ocrbench-leftover-1",
                zone="us-central1-b",
                machine_type="c4-standard-16",
                status="RUNNING",
                provisioning="spot",
                labels={"workload": "ocrbench"},
            ),
            "ocrbench-foreign-unlabeled": VMInstance(
                name="ocrbench-foreign-unlabeled",
                zone="us-central1-b",
                machine_type="c4-standard-16",
                status="RUNNING",
                labels={},
            ),
            "unrelated-vm": VMInstance(
                name="unrelated-vm",
                zone="us-central1-b",
                machine_type="e2-micro",
                status="RUNNING",
            ),
        },
    )
    prompter = FakePromptIO(confirms=[False])
    assert run_stage("status", {"repo_root": repo, "client": client, "prompter": prompter}) == 0
    assert any("Active ocrbench VMs: 2" in m for m in prompter.messages)

    # Declining down confirmation leaves VMs untouched.
    assert run_stage("down", {"repo_root": repo, "client": client, "prompter": prompter}) == 1
    assert client.deleted_vms == []

    assert (
        run_stage("down", {"repo_root": repo, "client": client, "destroy_infra": True, "yes": True})
        == 0
    )
    assert client.deleted_vms == ["ocrbench-leftover-1"]
    assert "ocrbench-foreign-unlabeled" in client.vms
    assert "unrelated-vm" in client.vms
    assert client.tf_destroyed is True
    assert client.tf_destroyed_after_init is True


def test_run_pipeline_harvests_and_chains(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    # Seed a completed bucket test before `run`; stage_run must harvest it before build_plan.
    pre_client = FakeCloudClient(secrets={"ocrbench-hf-token": ["v1"]})
    _seed_sample_done(
        pre_client,
        bucket="example-work-bucket",
        repo=repo,
        model_id="fake_ocr",
        run_id="prior_bucket_run",
    )
    pre_stages: list[str] = []

    def _pre_score(_opts: dict[str, Any]) -> int:
        pre_stages.append("score")
        return 0

    def _pre_report(**_kw: Any) -> None:
        pre_stages.append("report")

    assert (
        run_stage(
            "run",
            {
                "repo_root": repo,
                "client": pre_client,
                "yes": True,
                "max_spend_usd": 0.0001,
                "poll_interval_seconds": 0.0,
                "score_fn": _pre_score,
                "report_fn": _pre_report,
            },
        )
        == 0
    )
    assert pre_client.create_vm_calls == []
    assert pre_stages == ["score", "report"]

    # Clean results so the full VM-launch run path is also exercised.
    for path in (repo / "results").rglob("*.json"):
        path.unlink()

    run_client = FakeCloudClient(secrets={"ocrbench-hf-token": ["v1"]})

    def _finish_vm(fc: FakeCloudClient, call: dict[str, Any]) -> None:
        job = json.loads(fc.gs_read_bytes(call["metadata"]["ocrbench-job-uri"]).decode("utf-8"))
        for t in job["tests"]:
            _seed_sample_done(
                fc,
                bucket="example-work-bucket",
                repo=repo,
                model_id=t["model"],
                run_id=job["run_id"],
            )
        fc.vms.pop(call["name"], None)

    run_client.on_vm_create = _finish_vm
    stages_called: list[str] = []

    def _score_stub(_opts: dict[str, Any]) -> int:
        stages_called.append("score")
        return 0

    def _report_stub(**_kw: Any) -> None:
        stages_called.append("report")

    rc = run_stage(
        "run",
        {
            "repo_root": repo,
            "client": run_client,
            "yes": True,
            "poll_interval_seconds": 0.0,
            "score_fn": _score_stub,
            "report_fn": _report_stub,
        },
    )
    assert rc == 0
    assert stages_called == ["score", "report"]


class _RecordingRunner:
    def __init__(self, manifest_outputs: dict[str, str] | None = None) -> None:
        self.calls: list[tuple[list[str], str | None]] = []
        self.manifest_outputs = manifest_outputs or {}

    def which(self, executable: str) -> str | None:
        return f"/usr/bin/{executable}"

    def run(
        self,
        cmd: list[str],
        *,
        cwd: Path | None = None,
        stdin_text: str | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandResult:
        self.calls.append((cmd, stdin_text))
        if cmd[1:3] == ["manifest", "inspect"]:
            out = self.manifest_outputs.get(cmd[3], "")
            return CommandResult(0 if out else 1, out, "")
        if cmd[:4] == ["gcloud", "compute", "instances", "create"]:
            return CommandResult(
                0,
                json.dumps([{"name": cmd[4], "zone": "us-central1-b", "status": "RUNNING"}]),
                "",
            )
        return CommandResult(0, "", "")


def test_subprocess_cloud_client_cli_contracts() -> None:
    import hashlib

    single_manifest = json.dumps(
        {
            "schemaVersion": 2,
            "config": {"digest": "sha256:" + ("b" * 64)},
            "layers": [{"digest": "sha256:" + ("c" * 64)}],
        }
    )
    amd64_digest = "sha256:" + ("a" * 64)
    multi_index = json.dumps(
        {
            "schemaVersion": 2,
            "manifests": [
                {
                    "digest": "sha256:" + ("f" * 64),
                    "platform": {"os": "unknown", "architecture": "unknown"},
                    "annotations": {"vnd.docker.reference.type": "attestation-manifest"},
                },
                {
                    "digest": "sha256:" + ("d" * 64),
                    "platform": {"os": "linux", "architecture": "arm64"},
                },
                {
                    "digest": amd64_digest,
                    "platform": {"os": "linux", "architecture": "amd64"},
                },
            ],
        }
    )
    runner = _RecordingRunner(
        manifest_outputs={
            "ghcr.io/example/single:main": single_manifest,
            "ghcr.io/example/multi:main": multi_index,
        }
    )
    client = SubprocessCloudClient(runner)

    expected_single = f"sha256:{hashlib.sha256(single_manifest.encode('utf-8')).hexdigest()}"
    assert client.resolve_image_digest("podman", "ghcr.io/example/single:main") == expected_single
    assert client.resolve_image_digest("podman", "ghcr.io/example/multi:main") == amd64_digest

    client.set_secret_version("proj", "ocrbench-hf-token", "hf_super_secret")
    sec_cmd, sec_stdin = runner.calls[-1]
    assert "--data-file=-" in sec_cmd
    assert "hf_super_secret" not in " ".join(sec_cmd)
    assert sec_stdin == "hf_super_secret"

    client.gs_write_bytes("gs://b/locks/active_run.json", b"{}", if_generation_match=0)
    cp_cmd, _ = runner.calls[-1]
    assert "--if-generation-match=0" in cp_cmd

    client.create_vm_from_template(
        project_id="proj",
        zone="us-central1-b",
        name="ocrbench-vm-1",
        source_template="tpl-l4-flex",
        request_valid_for_duration=300,
        metadata={"ocrbench-job-uri": "gs://b/job.json"},
        labels={"ocrbench-shape": "l4", "workload": "ocrbench"},
        provisioning="flex_start",
        metadata_from_file={"startup-script": Path("/tmp/runner.sh")},
    )
    vm_cmd, _ = runner.calls[-1]
    assert "--source-instance-template=tpl-l4-flex" in vm_cmd
    assert "--request-valid-for-duration=300s" in vm_cmd
    assert "--metadata=ocrbench-job-uri=gs://b/job.json" in vm_cmd
    assert "--metadata-from-file=startup-script=/tmp/runner.sh" in vm_cmd

    client.git_commit(Path("/tmp/repo"), "msg", paths=[Path("/tmp/repo/results")])
    commit_cmd, _ = runner.calls[-2]
    assert commit_cmd[-2:] == ["--", "/tmp/repo/results"]


def test_subprocess_client_guards() -> None:
    client = SubprocessCloudClient(_RecordingRunner())
    for bad_uri in ("", "http://b/obj", "gs://b", "gs://b/", "gs://b/tests/*.json"):
        with pytest.raises(CloudToolError):
            client.gs_delete(bad_uri)
    with pytest.raises(CloudToolError):
        client.list_vms("proj", name_prefix="")
    with pytest.raises(CloudToolError):
        client.delete_vm("proj", "us-central1-b", "unrelated-vm")
    with pytest.raises(CloudToolError):
        client.delete_vm("", "us-central1-b", "ocrbench-1")


def test_launch_force_clears_markers_and_attempts(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    fc = FakeCloudClient()
    _seed_sample_done(
        fc, bucket="example-work-bucket", repo=repo, model_id="fake_ocr", run_id="old_run"
    )
    key = next(
        p.split("/")[4]
        for p in fc.objects
        if p.startswith("gs://example-work-bucket/tests/") and p.endswith("/DONE.json")
    )
    attempt_uri = f"gs://example-work-bucket/tests/{key}/attempts/1.json"
    fc.gs_write_bytes(attempt_uri, b'{"attempt": 1}')

    def _finish_forced(fake: FakeCloudClient, call: dict[str, Any]) -> None:
        assert not fake.gs_exists(attempt_uri)
        assert not fake.gs_exists(f"gs://example-work-bucket/tests/{key}/DONE.json")
        job = json.loads(fake.gs_read_bytes(call["metadata"]["ocrbench-job-uri"]).decode("utf-8"))
        _seed_sample_done(
            fake,
            bucket="example-work-bucket",
            repo=repo,
            model_id="fake_ocr",
            run_id=job["run_id"],
        )
        fake.vms.pop(call["name"], None)

    fc.on_vm_create = _finish_forced
    assert (
        run_stage(
            "launch",
            {"repo_root": repo, "client": fc, "force": True, "poll_interval_seconds": 0.0},
        )
        == 0
    )


def test_vm_metadata_requires_startup_script(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    (repo / "infra" / "startup" / "runner.sh").unlink()
    fc = FakeCloudClient()
    with pytest.raises(ConfigError, match="Missing VM startup script"):
        run_stage(
            "launch",
            {"repo_root": repo, "client": fc, "poll_interval_seconds": 0.0},
        )
    assert fc.create_vm_calls == []
