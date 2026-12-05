"""Hermetic tests for multi-region/zone placement, quota checks, and failover."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

import ocrbench.cloud.placement as placement_mod
from ocrbench.cloud import ProvisioningError, run_stage
from ocrbench.cloud.clients import CommandResult, quota_error_scope
from ocrbench.cloud.jobs import template_ref
from ocrbench.cloud.placement import ordered_zone_candidates
from ocrbench.cloud.subprocess_client import SubprocessCloudClient
from ocrbench.config import load_local_config, save_local_config
from ocrbench.errors import ConfigError
from ocrbench.fake import run_fake_model
from ocrbench.identity import build_accuracy_identity, compute_test_key
from ocrbench.images import load_images_lock
from ocrbench.manifests import load_dataset_manifest, load_model_manifest
from ocrbench.results import load_result
from ocrbench.shapes import load_shapes_config
from tests.cloud.fakes import FakeCloudClient, FakePromptIO, setup_fake_repo


def _set_shape_zones(repo: Path, zones_by_region: dict[str, dict[str, list[str]]]) -> None:
    shapes_path = repo / "infra" / "shapes.yaml"
    data = yaml.safe_load(shapes_path.read_text(encoding="utf-8"))
    for shape_id, region_map in zones_by_region.items():
        if shape_id in data["shapes"]:
            data["shapes"][shape_id]["zones_by_region"] = region_map
    shapes_path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _regional_templates() -> dict[str, dict[str, Any]]:
    tpls: dict[str, dict[str, Any]] = {}
    for region, short in (("us-central1", "usc1"), ("us-east1", "use1")):
        for suffix, prov_model in (("flex", "FLEX_START"), ("spot", "SPOT")):
            tpls[f"{region}__l4_{suffix}"] = {
                "id": f"tpl-{short}-l4-{suffix}",
                "region": region,
                "shape": "l4",
                "provisioning_model": prov_model,
            }
    return tpls


def _complete_job(fc: FakeCloudClient, repo: Path, call: dict[str, Any]) -> None:
    job = json.loads(fc.gs_read_bytes(call["metadata"]["ocrbench-job-uri"]).decode("utf-8"))
    for test in job["tests"]:
        model = load_model_manifest(repo / "models" / test["model"] / "model.yaml")
        ds = load_dataset_manifest(repo / "datasets" / "sample" / "dataset.yaml")
        lock = load_images_lock(repo / "images.lock.yaml")
        key = compute_test_key(
            build_accuracy_identity(model, ds, image_digest=lock.model_digest(model.id))
        )
        out_dir = repo / ".tmp_seed" / key
        out_dir.mkdir(parents=True, exist_ok=True)
        run_fake_model(
            mode="accuracy", input_dir=repo / "datasets" / "sample", output_dir=out_dir, model=model
        )
        fc.gs_rsync_upload(out_dir, f"gs://example-work-bucket/tests/{key}/outputs")
        marker = {
            "test_key": key,
            "run_id": job["run_id"],
            "attempt": 1,
            "status": "finished",
            "exit_code": 0,
            "finished_at": "2026-12-02T05:00:00Z",
            "machine_name": call["name"],
            "zone": call["zone"],
            "region": call["zone"].rsplit("-", 1)[0],
            "shape": model.effective_accuracy_shape,
            "machine_type": "g2-standard-8",
            "provisioning": call["provisioning"],
            "image_pull_seconds": 1.0,
            "weight_download_seconds": 0.5,
            "wall_seconds": 2.0,
            "failure_reason": None,
        }
        fc.gs_write_bytes(
            f"gs://example-work-bucket/tests/{key}/DONE.json",
            json.dumps(marker).encode("utf-8"),
        )
    fc.vms.pop(call["name"], None)


def test_init_and_tf_vars_multiregion_quota_fallback(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    prompter = FakePromptIO(
        answers=["", "us-central1", "us-central1-b", "", "", "us-central1,us-east1"]
    )
    client = FakeCloudClient(
        quotas_by_region={
            "us-central1": {"PREEMPTIBLE_NVIDIA_L4_GPUS": 0.0, "PREEMPTIBLE_NVIDIA_A100_GPUS": 1.0},
            "us-east1": {"PREEMPTIBLE_NVIDIA_L4_GPUS": 2.0, "PREEMPTIBLE_NVIDIA_A100_GPUS": 1.0},
        },
        quota_error_regions=set(),
    )
    rc = run_stage(
        "init",
        {
            "repo_root": repo,
            "client": client,
            "prompter": prompter,
            "hf_token": "hf_test",
            "enabled_shapes": "l4",
            "regions": ["us-central1", "us-east1"],
        },
    )
    assert rc == 0
    assert any("Insufficient GPU quota in us-central1" in w for w in prompter.warnings)

    prompter_infra = FakePromptIO(confirms=[True, True])
    assert (
        run_stage(
            "infra",
            {
                "repo_root": repo,
                "client": client,
                "prompter": prompter_infra,
                "regions": "us-central1,us-east1",
            },
        )
        == 0
    )
    assert client.tf_apply_vars[-1]["regions"] == ["us-central1", "us-east1"]

    prompter_down = FakePromptIO(confirms=[True])
    assert (
        run_stage(
            "down",
            {
                "repo_root": repo,
                "client": client,
                "prompter": prompter_down,
                "destroy_infra": True,
                "regions": ["us-central1", "us-east1"],
            },
        )
        == 0
    )
    assert client.tf_destroy_vars[-1]["regions"] == ["us-central1", "us-east1"]


def test_ordered_zone_candidates_respects_zones_by_region_and_priority(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    _set_shape_zones(
        repo,
        {
            "l4": {
                "us-central1": ["us-central1-a", "us-central1-b", "us-central1-c"],
                "us-east1": ["us-east1-b", "us-east1-c"],
            }
        },
    )
    l4 = load_shapes_config(repo / "infra" / "shapes.yaml").shapes["l4"]

    tpls = _regional_templates()
    pairs = ordered_zone_candidates(
        l4,
        regions=["us-central1", "us-east1", "europe-west4"],
        preferred_zone="us-central1-b",
        templates=tpls,
        provisioning="flex_start",
    )
    assert [(r, z) for r, z, _ in pairs] == [
        ("us-central1", "us-central1-b"),
        ("us-central1", "us-central1-a"),
        ("us-central1", "us-central1-c"),
        ("us-east1", "us-east1-b"),
        ("us-east1", "us-east1-c"),
    ]


@pytest.mark.parametrize(
    ("stderr_msg", "expected_retryable"),
    [
        ("STOCKOUT in zone", True),
        ("ZONE_RESOURCE_POOL_EXHAUSTED", True),
        ("Insufficient capacity", True),
        ("Reservation EXPIRED", True),
        ("QUOTA_EXCEEDED for GPU", True),
        ("RESOURCE_EXHAUSTED", True),
        ("Machine type does not exist in zone us-east4-c", True),
        ("Service UNAVAILABLE", True),
        (
            "ERROR: (gcloud.compute.instances.create) Could not fetch resource:\n"
            " - Quota 'CPUS_PER_VM_FAMILY' exceeded.  Limit: 24.0 in region us-central1.",
            True,
        ),
        ("Quota 'GPUS_ALL_REGIONS' exceeded.  Limit: 1.0 globally.", True),
        ("Not enough resources. Try a different zone, or try again later.", True),
        ("PERMISSION_DENIED", False),
        ("Constraint constraints/compute.requireOsLogin violated for project 1.", False),
    ],
)
def test_subprocess_client_retryable_provisioning_markers(
    stderr_msg: str, expected_retryable: bool
) -> None:
    class _Runner:
        def run(self, cmd: list[str], **kwargs: Any) -> CommandResult:
            return CommandResult(returncode=1, stdout="", stderr=stderr_msg)

        def which(self, executable: str) -> str | None:
            return f"/usr/bin/{executable}"

    client = SubprocessCloudClient(_Runner())
    with pytest.raises(ProvisioningError) as exc_info:
        client.create_vm_from_template(
            project_id="p",
            zone="us-central1-b",
            name="vm1",
            source_template="tpl",
            request_valid_for_duration=0,
            metadata={},
            labels={},
            provisioning="flex_start",
        )
    assert exc_info.value.retryable_fallback is expected_retryable


def test_template_ref_regional_metadata_and_legacy_fallback() -> None:
    tpls = {
        "us-east1__l4_flex": {"id": "tpl-use1-flex"},
        "custom-meta": {
            "id": "tpl-euw4-spot",
            "region": "europe-west4",
            "shape": "l4",
            "provisioning_model": "SPOT",
        },
        "l4_spot": {"id": "tpl-legacy-spot"},
    }
    assert template_ref(tpls, "l4", "flex_start", region="us-east1") == "tpl-use1-flex"
    assert template_ref(tpls, "l4", "spot", region="europe-west4") == "tpl-euw4-spot"
    assert template_ref(tpls, "l4", "spot", region="us-west1") == "tpl-legacy-spot"
    with pytest.raises(ConfigError, match="region='us-west1'"):
        template_ref(tpls, "l4", "flex_start", region="us-west1")


def test_launch_3phase_order_backoff_and_payload_execution_region(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = setup_fake_repo(tmp_path, include_gpu_model=True)
    sleeps: list[float] = []
    monkeypatch.setattr(placement_mod.time, "sleep", sleeps.append)

    tpls = _regional_templates()
    client = FakeCloudClient(templates=tpls)
    client.create_vm_error_queue[("us-central1-b", "flex_start")] = [
        ProvisioningError("STOCKOUT", retryable_fallback=True),
        ProvisioningError("STOCKOUT", retryable_fallback=True),
    ]
    client.create_vm_error_queue[("us-central1-b", "spot")] = [
        ProvisioningError("CAPACITY", retryable_fallback=True),
        ProvisioningError("CAPACITY", retryable_fallback=True),
    ]
    client.on_vm_create = lambda fc, call: _complete_job(fc, repo, call)

    rc = run_stage(
        "launch",
        {
            "repo_root": repo,
            "client": client,
            "model": ["gpu_ocr"],
            "regions": ["us-central1"],
            "max_provision_rounds": 2,
            "provision_retry_backoff_seconds": 12.5,
            "poll_interval_seconds": 0.0,
        },
    )
    assert rc == 0
    assert sleeps == [12.5]
    assert [
        (c["provisioning"], c["request_valid_for_duration"]) for c in client.create_vm_calls
    ] == [
        ("flex_start", 90),
        ("spot", None),
        ("flex_start", 90),
        ("spot", None),
        ("flex_start", 300),
    ]

    assert run_stage("collect", {"repo_root": repo, "client": client}) == 0
    model = load_model_manifest(repo / "models" / "gpu_ocr" / "model.yaml")
    ds = load_dataset_manifest(repo / "datasets" / "sample" / "dataset.yaml")
    digest = load_images_lock(repo / "images.lock.yaml").model_digest("gpu_ocr")
    expected_key = compute_test_key(build_accuracy_identity(model, ds, image_digest=digest))
    result = load_result(
        repo / "results" / "tests" / "accuracy" / f"gpu_ocr__sample__{expected_key[:12]}.json"
    )
    assert result["test_key"] == expected_key
    assert result["execution"]["region"] == "us-central1"
    assert result["execution"]["zone"] == "us-central1-b"


def test_quota_exhausted_zone_failover_preemption_rotation_and_nonpriced_region(
    tmp_path: Path,
) -> None:
    repo = setup_fake_repo(tmp_path, include_gpu_model=True)
    _set_shape_zones(
        repo,
        {
            "l4": {
                "us-central1": ["us-central1-a", "us-central1-b"],
                "us-east1": ["us-east1-b", "us-east1-c"],
            }
        },
    )
    cfg = load_local_config(repo / ".bench.local.yaml")
    cfg.region = "us-east1"
    cfg.zone = "us-east1-b"
    cfg.regions = ["us-east1", "us-central1"]
    save_local_config(repo / ".bench.local.yaml", cfg)

    client = FakeCloudClient(templates=_regional_templates())
    # status should succeed even when primary region us-east1 is not in pricing/gcp/*.yaml
    assert run_stage("status", {"repo_root": repo, "client": client}) == 0

    # Quota error on us-east1-b deprioritizes us-east1 and fails over on flex_start to us-central1-b
    client.create_vm_error_queue[("us-east1-b", "flex_start")] = [
        ProvisioningError("QUOTA_EXCEEDED in us-east1", retryable_fallback=True),
    ]
    preempt_once = {"done": False}

    def _preempt_then_complete(fc: FakeCloudClient, call: dict[str, Any]) -> None:
        if not preempt_once["done"] and call["zone"] == "us-central1-a":
            preempt_once["done"] = True
            fc.vms.pop(call["name"], None)
            return
        _complete_job(fc, repo, call)

    client.on_vm_create = _preempt_then_complete
    rc = run_stage(
        "launch",
        {
            "repo_root": repo,
            "client": client,
            "model": ["gpu_ocr"],
            "max_provision_rounds": 1,
            "provision_retry_backoff_seconds": 0.0,
            "poll_interval_seconds": 0.0,
        },
    )
    assert rc == 0
    assert [(c["zone"], c["provisioning"]) for c in client.create_vm_calls] == [
        ("us-east1-b", "flex_start"),
        ("us-central1-a", "flex_start"),
        ("us-east1-c", "spot"),
    ]
    assert run_stage("collect", {"repo_root": repo, "client": client}) == 0
    model = load_model_manifest(repo / "models" / "gpu_ocr" / "model.yaml")
    ds = load_dataset_manifest(repo / "datasets" / "sample" / "dataset.yaml")
    digest = load_images_lock(repo / "images.lock.yaml").model_digest("gpu_ocr")
    key = compute_test_key(build_accuracy_identity(model, ds, image_digest=digest))
    result = load_result(
        repo / "results" / "tests" / "accuracy" / f"gpu_ocr__sample__{key[:12]}.json"
    )
    assert result["execution"]["region"] == "us-east1"
    assert result["execution"]["zone"] == "us-east1-c"


def test_init_raises_only_when_no_eligible_region_has_quota(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    _set_shape_zones(repo, {"a100_40gb": {"us-central1": ["us-central1-a"]}})
    client = FakeCloudClient(
        quotas_by_region={
            "us-central1": {"PREEMPTIBLE_NVIDIA_L4_GPUS": 2.0, "PREEMPTIBLE_NVIDIA_A100_GPUS": 1.0},
            "us-east4": {"PREEMPTIBLE_NVIDIA_L4_GPUS": 2.0, "PREEMPTIBLE_NVIDIA_A100_GPUS": 0.0},
        }
    )
    # us-east4 has no zones for a100_40gb, so us-central1 quota passes cleanly.
    assert (
        run_stage(
            "init",
            {
                "repo_root": repo,
                "client": client,
                "yes": True,
                "regions": ["us-central1", "us-east4"],
            },
        )
        == 0
    )

    # Zero quota across all regions for enabled shape raises ConfigError.
    client.quotas_by_region["us-central1"]["PREEMPTIBLE_NVIDIA_L4_GPUS"] = 0.0
    client.quotas_by_region["us-east4"]["PREEMPTIBLE_NVIDIA_L4_GPUS"] = 0.0
    with pytest.raises(ConfigError, match="us-central1, us-east4"):
        run_stage(
            "init",
            {
                "repo_root": repo,
                "client": client,
                "yes": True,
                "enabled_shapes": "l4",
                "regions": ["us-central1", "us-east4"],
            },
        )


def test_init_live_discovers_all_regions_and_launch_loops_until_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = setup_fake_repo(tmp_path, include_gpu_model=True)
    sleeps: list[float] = []
    monkeypatch.setattr(placement_mod.time, "sleep", sleeps.append)

    client = FakeCloudClient(
        machine_type_zones={
            "g2-standard-8": ["us-central1-b", "europe-west1-b"],
            "c4-standard-16": ["us-central1-a", "asia-northeast1-a"],
        },
        templates={
            "us-central1__l4_flex": {"id": "tpl-usc1-l4-flex", "region": "us-central1"},
            "us-central1__l4_spot": {"id": "tpl-usc1-l4-spot", "region": "us-central1"},
            "europe-west1__l4_flex": {"id": "tpl-euw1-l4-flex", "region": "europe-west1"},
            "europe-west1__l4_spot": {"id": "tpl-euw1-l4-spot", "region": "europe-west1"},
        },
    )
    assert (
        run_stage(
            "init",
            {
                "repo_root": repo,
                "client": client,
                "yes": True,
                "enabled_shapes": ["cpu16", "l4"],
            },
        )
        == 0
    )
    cfg = load_local_config(repo / ".bench.local.yaml")
    assert set(cfg.regions) == {"us-central1", "europe-west1", "asia-northeast1"}
    assert cfg.zones_by_shape["l4"] == {
        "europe-west1": ["europe-west1-b"],
        "us-central1": ["us-central1-b"],
    }

    assert run_stage("infra", {"repo_root": repo, "client": client, "yes": True}) == 0
    assert client.tf_apply_vars[-1]["shape_regions"]["l4"] == ["us-central1", "europe-west1"]

    # Fail both regions across round 1 (flex+spot), then succeed in round 2 (unlimited rounds).
    for zone in ("us-central1-b", "europe-west1-b"):
        client.create_vm_error_queue[(zone, "flex_start")] = [
            ProvisioningError("STOCKOUT", retryable_fallback=True),
            ProvisioningError("STOCKOUT", retryable_fallback=True),
        ]
        client.create_vm_error_queue[(zone, "spot")] = [
            ProvisioningError("CAPACITY", retryable_fallback=True),
        ]
    client.on_vm_create = lambda fc, call: _complete_job(fc, repo, call)
    assert (
        run_stage(
            "launch",
            {
                "repo_root": repo,
                "client": client,
                "model": ["gpu_ocr"],
                "provision_retry_backoff_seconds": 5.0,
                "poll_interval_seconds": 0.0,
            },
        )
        == 0
    )
    assert sleeps == [5.0]
    assert client.create_vm_calls[-1]["zone"] in {"us-central1-b", "europe-west1-b"}
    assert len(client.create_vm_calls) == 7
    assert client.ensured_nat_regions == [client.create_vm_calls[-1]["zone"].rsplit("-", 1)[0]]

    # Down with --destroy-infra cleans up on-demand Cloud Routers/NATs before Terraform destroy.
    assert (
        run_stage("down", {"repo_root": repo, "client": client, "destroy_infra": True, "yes": True})
        == 0
    )
    assert client.cleaned_nats_count == 1
    assert client.ensured_nat_regions == []


def test_subprocess_client_on_demand_router_nat_and_cleanup() -> None:
    calls: list[list[str]] = []

    class _Runner:
        def run(self, cmd: list[str], **kwargs: Any) -> CommandResult:
            calls.append(list(cmd))
            if cmd[:4] == ["gcloud", "compute", "routers", "describe"]:
                return CommandResult(returncode=1, stdout="", stderr="not found")
            if cmd[:5] == ["gcloud", "compute", "routers", "nats", "describe"]:
                return CommandResult(returncode=1, stdout="", stderr="not found")
            if cmd[:4] == ["gcloud", "compute", "routers", "list"]:
                payload = [
                    {
                        "name": "ocrbench-router-europe-west1",
                        "region": "https://.../regions/europe-west1",
                        "nats": [{"name": "ocrbench-nat-europe-west1"}],
                    }
                ]
                return CommandResult(returncode=0, stdout=json.dumps(payload), stderr="")
            return CommandResult(returncode=0, stdout="", stderr="")

        def which(self, executable: str) -> str | None:
            return f"/usr/bin/{executable}"

    client = SubprocessCloudClient(_Runner())
    client.ensure_region_nat("demo-proj", "europe-west1")
    assert any(
        c[:5] == ["gcloud", "compute", "routers", "create", "ocrbench-router-europe-west1"]
        for c in calls
    )
    nat_create = next(
        c
        for c in calls
        if c[:6] == ["gcloud", "compute", "routers", "nats", "create", "ocrbench-nat-europe-west1"]
    )
    assert "--nat-custom-subnet-ip-ranges=ocrbench-subnet-europe-west1" in nat_create

    calls.clear()
    assert client.cleanup_region_nats("demo-proj") == 1
    # NAT must be deleted BEFORE its parent Cloud Router.
    nat_del_idx = next(
        i
        for i, c in enumerate(calls)
        if c[:5] == ["gcloud", "compute", "routers", "nats", "delete"]
    )
    router_del_idx = next(
        i for i, c in enumerate(calls) if c[:4] == ["gcloud", "compute", "routers", "delete"]
    )
    assert nat_del_idx < router_del_idx


def test_flex_start_probes_top_3_zones_then_spot_then_remaining_flex_zones(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path, include_gpu_model=True)
    _set_shape_zones(
        repo,
        {
            "l4": {
                "us-central1": ["us-central1-a", "us-central1-b", "us-central1-c"],
                "us-east1": ["us-east1-b", "us-east1-c"],
            }
        },
    )
    cfg = load_local_config(repo / ".bench.local.yaml")
    cfg.region = "us-central1"
    cfg.zone = "us-central1-b"
    cfg.regions = ["us-central1", "us-east1"]
    save_local_config(repo / ".bench.local.yaml", cfg)

    client = FakeCloudClient(templates=_regional_templates())
    all_zones = ("us-central1-b", "us-central1-a", "us-central1-c", "us-east1-b", "us-east1-c")
    for z in all_zones:
        client.create_vm_error_queue[(z, "spot")] = [
            ProvisioningError("CAPACITY", retryable_fallback=True),
        ]
    for z in ("us-central1-b", "us-central1-a", "us-central1-c", "us-east1-b"):
        client.create_vm_error_queue[(z, "flex_start")] = [
            ProvisioningError("ZONE_RESOURCE_POOL_EXHAUSTED", retryable_fallback=True),
        ]
    client.on_vm_create = lambda fc, call: _complete_job(fc, repo, call)

    rc = run_stage(
        "launch",
        {
            "repo_root": repo,
            "client": client,
            "model": ["gpu_ocr"],
            "max_provision_rounds": 0,
            "provision_retry_backoff_seconds": 0.0,
            "poll_interval_seconds": 0.0,
        },
    )
    assert rc == 0
    seq = [
        (c["zone"], c["provisioning"], c["request_valid_for_duration"])
        for c in client.create_vm_calls
    ]
    # First 3 Flex-start 90s probes, then Spot across all 5 zones, then remaining Flex-start zones.
    assert seq[:3] == [
        ("us-central1-b", "flex_start", 90),
        ("us-central1-a", "flex_start", 90),
        ("us-central1-c", "flex_start", 90),
    ]
    assert [p for _, p, _ in seq[3:8]] == ["spot"] * 5
    assert set(z for z, _, _ in seq[3:8]) == set(all_zones)
    assert seq[8:] == [
        ("us-east1-b", "flex_start", 90),
        ("us-east1-c", "flex_start", 90),
    ]

    gcloud_err = ProvisioningError(
        "Failed to create VM vm1 (flex_start): WARNING: You have selected a disk size...\n"
        "Disk size: '100 GB' is larger than image size: '10 GB'.\n"
        "ERROR: (gcloud.compute.instances.create) Could not fetch resource:\n"
        " - The zone 'us-central1-b' does not have enough resources available.",
        retryable_fallback=True,
    )
    assert (
        placement_mod._short_provisioning_reason(gcloud_err)
        == "The zone 'us-central1-b' does not have enough resources available."
    )


def test_regional_quota_skips_the_region_and_global_quota_stops_the_scan(tmp_path: Path) -> None:
    regional = (
        "Failed to create VM vm1 (spot): ERROR: (gcloud.compute.instances.create) "
        "Could not fetch resource:\n"
        " - Quota 'CPUS_PER_VM_FAMILY' exceeded.  Limit: 24.0 in region us-central1.\n"
        "\tmetric name = compute.googleapis.com/cpus_per_vm_family\n"
        "\tdimensions = region: us-central1\nvm_family: C4\n"
        "Try your request in another zone, or view documentation on how to increase quotas."
    )
    worldwide = (
        "Failed to create VM vm1 (spot): Quota 'CPUS_ALL_REGIONS' exceeded.  Limit: 32.0 globally."
    )
    assert quota_error_scope(regional) == "regional"
    assert quota_error_scope(worldwide) == "global"
    assert quota_error_scope("QUOTA_EXCEEDED in us-east1") == "regional"
    assert quota_error_scope("ZONE_RESOURCE_POOL_EXHAUSTED: no capacity") is None

    def _launch(sub: str, zone_error: tuple[str, str], message: str) -> tuple[list[Any], list[str]]:
        repo = setup_fake_repo(tmp_path / sub, include_gpu_model=True)
        _set_shape_zones(
            repo,
            {
                "l4": {
                    "us-central1": ["us-central1-a", "us-central1-b"],
                    "us-east1": ["us-east1-b", "us-east1-c"],
                }
            },
        )
        cfg = load_local_config(repo / ".bench.local.yaml")
        cfg.region = "us-central1"
        cfg.zone = "us-central1-b"
        cfg.regions = ["us-central1", "us-east1"]
        save_local_config(repo / ".bench.local.yaml", cfg)

        client = FakeCloudClient(templates=_regional_templates())
        client.create_vm_error_queue[zone_error] = [
            ProvisioningError(message, retryable_fallback=True)
        ]
        client.on_vm_create = lambda fc, call: _complete_job(fc, repo, call)
        prompter = FakePromptIO()
        rc = run_stage(
            "launch",
            {
                "repo_root": repo,
                "client": client,
                "prompter": prompter,
                "model": ["gpu_ocr"],
                "provision_retry_backoff_seconds": 0.0,
                "poll_interval_seconds": 0.0,
            },
        )
        assert rc == 0
        return [(c["zone"], c["provisioning"]) for c in client.create_vm_calls], prompter.warnings

    # Regional quota: the other zone of us-central1 is not tried, us-east1 gets the machine.
    calls, warnings = _launch("regional", ("us-central1-b", "*"), regional)
    assert calls == [("us-central1-b", "flex_start"), ("us-east1-b", "flex_start")]
    assert any("Quota 'CPUS_PER_VM_FAMILY' exceeded" in w for w in warnings)

    # Global quota: no other region can help Flex-start, so the scan stops and Spot goes next.
    calls, _ = _launch("global", ("us-central1-b", "flex_start"), worldwide)
    assert calls == [("us-central1-b", "flex_start"), ("us-east1-b", "spot")]


def test_placement_memory_skips_recently_exhausted_zone_on_next_vm(tmp_path: Path) -> None:
    from ocrbench.cloud.placement import PlacementMemory, ordered_zone_candidates
    from ocrbench.shapes import load_shapes_config

    shapes = load_shapes_config(Path(__file__).resolve().parents[2] / "infra" / "shapes.yaml")
    l4 = shapes.shapes["l4"]
    templates = {
        "us-central1__l4_flex": {"self_link": "tpl-uc1", "region": "us-central1"},
        "us-east1__l4_flex": {"self_link": "tpl-ue1", "region": "us-east1"},
    }
    mem = PlacementMemory(ttl_seconds=600.0)
    mem.mark_zone_unavailable("l4", "us-central1-b")
    fz, fr = mem.deprioritized("l4")
    cands = ordered_zone_candidates(
        l4,
        regions=("us-central1", "us-east1"),
        preferred_zone="us-central1-b",
        templates=templates,
        provisioning="flex_start",
        deprioritized_zones=fz,
        deprioritized_regions=fr,
    )
    assert cands[0][1] == "us-central1-a"
    assert cands[-1][1] == "us-central1-b"

    # Once a zone succeeds again, it is cleared from cooldown.
    mem.mark_zone_available("l4", "us-central1-b", "us-central1")
    fz2, fr2 = mem.deprioritized("l4")
    assert fz2 == [] and fr2 == []


def test_subprocess_gs_list_distinguishes_empty_prefix_from_auth_error() -> None:
    from ocrbench.cloud.clients import CloudToolError, CommandResult
    from ocrbench.cloud.subprocess_client import SubprocessCloudClient

    class _StubRunner:
        def __init__(self, result: CommandResult) -> None:
            self._result = result

        def which(self, name: str) -> str | None:
            return f"/usr/bin/{name}"

        def run(
            self,
            cmd: list[str],
            *,
            cwd: Path | None = None,
            stdin_text: str | None = None,
            env: dict[str, str] | None = None,
        ) -> CommandResult:
            del cmd, cwd, stdin_text, env
            return self._result

    empty_client = SubprocessCloudClient(
        runner=_StubRunner(
            CommandResult(
                returncode=1,
                stdout="",
                stderr="ERROR: (gcloud.storage.ls) One or more URLs matched no objects.",
            )
        )
    )
    assert empty_client.gs_list("gs://demo-bucket/tests") == []

    auth_client = SubprocessCloudClient(
        runner=_StubRunner(
            CommandResult(
                returncode=1,
                stdout="",
                stderr=(
                    "ERROR: Reauthentication failed. "
                    "cannot prompt during non-interactive execution."
                ),
            )
        )
    )
    with pytest.raises(CloudToolError, match="Reauthentication failed"):
        auth_client.gs_list("gs://demo-bucket/tests")
