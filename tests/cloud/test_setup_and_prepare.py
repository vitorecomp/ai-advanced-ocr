"""Hermetic tests for init, infra, prepare, and lock-images stages."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from ocrbench.cloud import CloudToolError, run_stage
from ocrbench.config import load_local_config
from ocrbench.errors import ConfigError, ValidationError
from ocrbench.images import load_images_lock
from ocrbench.manifests import load_dataset_manifest
from tests.cloud.fakes import FakeCloudClient, FakePromptIO, setup_fake_repo


def test_init_prompts_checks_and_saves_local_config(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    (repo / ".bench.local.yaml").unlink()
    client = FakeCloudClient(
        active_project="proj-from-gcloud",
        secrets={"ocrbench-hf-token": ["existing-secret-ver"]},
    )
    prompter = FakePromptIO(answers=["", "us-central1", "us-central1-c", "", ""])

    rc = run_stage(
        "init",
        {
            "repo_root": repo,
            "client": client,
            "prompter": prompter,
            "hf_token": "hf_test_token_value",
        },
    )
    assert rc == 0
    saved = load_local_config(repo / ".bench.local.yaml")
    assert saved.project_id == "proj-from-gcloud"
    assert saved.region == "us-central1"
    assert saved.zone == "us-central1-c"
    assert "hf_test_token_value" not in (repo / ".bench.local.yaml").read_text(encoding="utf-8")


def test_init_rejects_missing_tool_auth_quota_and_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HF_TOKEN", raising=False)
    repo = setup_fake_repo(tmp_path)
    no_tool = FakeCloudClient(available_tools={"gcloud", "terraform", "gh", "git"})
    with pytest.raises(CloudToolError, match="podman"):
        run_stage("init", {"repo_root": repo, "client": no_tool, "yes": True})

    no_auth = FakeCloudClient(active_account=None)
    with pytest.raises(ConfigError, match="gcloud auth login"):
        run_stage("init", {"repo_root": repo, "client": no_auth, "yes": True})

    zero_quota = FakeCloudClient(quotas={"PREEMPTIBLE_NVIDIA_L4_GPUS": 0.0, "NVIDIA_L4_GPUS": 0.0})
    with pytest.raises(ConfigError, match="Insufficient GPU quota"):
        run_stage("init", {"repo_root": repo, "client": zero_quota, "yes": True})

    # Optional a100_40gb is skipped by default, but enforced when enabled_shapes includes it.
    shapes_path = repo / "infra" / "shapes.yaml"
    shapes_text = shapes_path.read_text(encoding="utf-8").replace(
        "nvidia-tesla-a100", "nvidia-a100-40gb"
    )
    shapes_path.write_text(shapes_text, encoding="utf-8")
    zero_a100 = FakeCloudClient(
        quotas={
            "PREEMPTIBLE_NVIDIA_L4_GPUS": 2.0,
            "PREEMPTIBLE_NVIDIA_RTX_PRO_6000_GPUS": 2.0,
            "PREEMPTIBLE_NVIDIA_A100_GPUS": 0.0,
            "NVIDIA_A100_GPUS": 0.0,
        }
    )
    assert run_stage("init", {"repo_root": repo, "client": zero_a100, "yes": True}) == 0
    with pytest.raises(ConfigError, match="a100_40gb"):
        run_stage(
            "init",
            {
                "repo_root": repo,
                "client": zero_a100,
                "yes": True,
                "enabled_shapes": ["l4", "a100_40gb"],
            },
        )

    empty_secret = FakeCloudClient(secrets={"ocrbench-hf-token": []})
    with pytest.raises(ConfigError, match="without an enabled version"):
        run_stage("init", {"repo_root": repo, "client": empty_secret, "yes": True})


def test_infra_creates_state_bucket_confirms_and_uploads_secret(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    client = FakeCloudClient()

    # Invalid bucket names are rejected before any cloud mutation.
    with pytest.raises(ConfigError, match="Invalid state_bucket"):
        run_stage(
            "infra",
            {"repo_root": repo, "client": client, "state_bucket": "gs://bad-bucket", "yes": True},
        )

    # Declining state bucket prompt aborts before creating the bucket.
    declined_bucket = FakePromptIO(confirms=[False])
    assert (
        run_stage("infra", {"repo_root": repo, "client": client, "prompter": declined_bucket}) == 1
    )
    assert "example-tfstate" not in client.buckets

    # Confirming state bucket but declining TF apply leaves tf_applied=False.
    declined_apply = FakePromptIO(confirms=[True, False])
    rc_abort = run_stage("infra", {"repo_root": repo, "client": client, "prompter": declined_apply})
    assert rc_abort == 1
    assert "example-tfstate" in client.buckets
    assert client.tf_applied is False

    rc_apply = run_stage(
        "infra",
        {"repo_root": repo, "client": client, "yes": True, "hf_token": "hf_secret_123"},
    )
    assert rc_apply == 0
    assert client.tf_applied is True
    assert client.secrets["ocrbench-hf-token"] == ["hf_secret_123"]


def test_terraform_output_suppressed_by_default_and_shown_with_verbose(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    big_plan = (
        "\x1b[1m  # google_compute_region_instance_template.runner\x1b[0m will be created\n"
        '  + "startup-script" = "VERY_LONG_STARTUP_SCRIPT_BODY"\n'
        "\x1b[32mPlan: 42 to add, 0 to change, 0 to destroy.\x1b[0m\n"
    )
    big_apply = (
        "google_compute_network.vpc: Creating...\n"
        "google_compute_network.vpc: Creation complete after 3s\n"
        "\x1b[32mApply complete! Resources: 42 added, 0 changed, 0 destroyed.\x1b[0m\n"
    )
    big_destroy = (
        "google_compute_network.vpc: Destroying...\n"
        "\x1b[32mDestroy complete! Resources: 42 destroyed.\x1b[0m\n"
    )

    class _VerboseTfClient(FakeCloudClient):
        def terraform_plan(self, infra_dir: Path, tf_vars: dict[str, object]) -> str:
            super().terraform_plan(infra_dir, tf_vars)
            return big_plan

        def terraform_apply(self, infra_dir: Path, tf_vars: dict[str, object]) -> str:
            super().terraform_apply(infra_dir, tf_vars)
            return big_apply

        def terraform_destroy(self, infra_dir: Path, tf_vars: dict[str, object]) -> str:
            super().terraform_destroy(infra_dir, tf_vars)
            return big_destroy

    # Default (non-verbose): concise summary on screen, ANSI-stripped full logs on disk.
    quiet_client = _VerboseTfClient(buckets={"example-tfstate"})
    quiet_prompter = FakePromptIO()
    assert (
        run_stage(
            "infra",
            {"repo_root": repo, "client": quiet_client, "prompter": quiet_prompter, "yes": True},
        )
        == 0
    )
    assert (
        run_stage(
            "down",
            {
                "repo_root": repo,
                "client": quiet_client,
                "prompter": quiet_prompter,
                "destroy_infra": True,
                "yes": True,
            },
        )
        == 0
    )
    joined_quiet = "\n".join(quiet_prompter.messages)
    assert "VERY_LONG_STARTUP_SCRIPT_BODY" not in joined_quiet
    assert "google_compute_network.vpc: Creating" not in joined_quiet
    assert "google_compute_network.vpc: Destroying" not in joined_quiet
    assert "Terraform plan: Plan: 42 to add, 0 to change, 0 to destroy." in joined_quiet
    assert (
        "Terraform apply: Apply complete! Resources: 42 added, 0 changed, 0 destroyed."
        in joined_quiet
    )
    assert "Terraform destroy: Destroy complete! Resources: 42 destroyed." in joined_quiet

    logs_dir = repo / ".bench_work" / "logs"
    plan_log = (logs_dir / "terraform-plan.log").read_text(encoding="utf-8")
    apply_log = (logs_dir / "terraform-apply.log").read_text(encoding="utf-8")
    destroy_log = (logs_dir / "terraform-destroy.log").read_text(encoding="utf-8")
    assert "VERY_LONG_STARTUP_SCRIPT_BODY" in plan_log and "\x1b[" not in plan_log
    assert "google_compute_network.vpc: Creating" in apply_log and "\x1b[" not in apply_log
    assert "google_compute_network.vpc: Destroying" in destroy_log and "\x1b[" not in destroy_log

    # Verbose (--verbose): prints full Terraform output on screen.
    verbose_client = _VerboseTfClient(buckets={"example-tfstate"})
    verbose_prompter = FakePromptIO()
    assert (
        run_stage(
            "infra",
            {
                "repo_root": repo,
                "client": verbose_client,
                "prompter": verbose_prompter,
                "yes": True,
                "verbose": True,
            },
        )
        == 0
    )
    assert (
        run_stage(
            "down",
            {
                "repo_root": repo,
                "client": verbose_client,
                "prompter": verbose_prompter,
                "destroy_infra": True,
                "yes": True,
                "verbose": True,
            },
        )
        == 0
    )
    joined_verbose = "\n".join(verbose_prompter.messages)
    assert "VERY_LONG_STARTUP_SCRIPT_BODY" in joined_verbose
    assert "google_compute_network.vpc: Creating" in joined_verbose
    assert "google_compute_network.vpc: Destroying" in joined_verbose


def test_prepare_uploads_model_manifest_and_speed_set_without_ground_truth(
    tmp_path: Path,
) -> None:
    repo = setup_fake_repo(tmp_path)
    client = FakeCloudClient(buckets={"example-work-bucket"})

    # Add a speed_set.yaml derived from sample dataset pages.
    ds = load_dataset_manifest(repo / "datasets" / "sample" / "dataset.yaml")
    sample_manifest = json.loads((repo / "datasets" / "sample" / "manifest.json").read_text())
    speed_set_yaml = {
        "schema_version": 1,
        "version": "1",
        "source_dataset": "sample",
        "page_count": len(sample_manifest["pages"]),
        "pages": [
            {
                "page_id": p["page_id"],
                "doc_type": p["doc_type"],
                "rel_image_path": p["rel_image_path"],
                "sha256": p["sha256"],
            }
            for p in sample_manifest["pages"]
        ],
    }
    (repo / "datasets" / "speed_set.yaml").write_text(yaml.safe_dump(speed_set_yaml))

    rc = run_stage("prepare", {"repo_root": repo, "client": client, "yes": True})
    assert rc == 0

    uploaded_keys = list(client.objects)
    assert uploaded_keys
    assert not any("ground_truth" in k for k in uploaded_keys)

    ds_prefix = f"gs://example-work-bucket/datasets/sample/{ds.manifest_sha256[:12]}"
    assert f"{ds_prefix}/manifest.json" in client.objects
    uploaded_manifest = json.loads(client.objects[f"{ds_prefix}/manifest.json"].decode("utf-8"))
    assert set(uploaded_manifest) == {"dataset", "version", "pages"}
    assert all(set(p) == {"page_id", "rel_image_path"} for p in uploaded_manifest["pages"])
    assert any(k.startswith(f"{ds_prefix}/pages/") for k in uploaded_keys)
    assert any(k.startswith("gs://example-work-bucket/speed-sets/") for k in uploaded_keys)


def test_prepare_script_execution_and_hash_mismatch_rejection(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    ds_yaml_path = repo / "datasets" / "sample" / "dataset.yaml"
    ds_raw = yaml.safe_load(ds_yaml_path.read_text())
    ds_raw["source"]["prepare_script"] = "prepare.py"
    ds_raw["page_count"] = 2
    ds_yaml_path.write_text(yaml.safe_dump(ds_raw, sort_keys=False))

    client = FakeCloudClient(buckets={"example-work-bucket"})
    # Fake prepare script yields synthetic 2-page manifest whose sha256 != sample's pinned sha256.
    with pytest.raises(ValidationError, match="manifest_sha256 mismatch"):
        run_stage("prepare", {"repo_root": repo, "client": client, "yes": True})


def test_lock_images_resolves_digests(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path, include_gpu_model=True)
    # Add a disabled model and an uncontainerized model; lock-images must skip both.
    disabled_dir = repo / "models" / "disabled_ocr"
    disabled_dir.mkdir(parents=True, exist_ok=True)
    model_raw = yaml.safe_load((repo / "models" / "fake_ocr" / "model.yaml").read_text())
    model_raw["id"] = "disabled_ocr"
    model_raw["enabled"] = False
    model_raw["container"]["image_name"] = "model-disabled-ocr"
    (disabled_dir / "model.yaml").write_text(yaml.safe_dump(model_raw, sort_keys=False))
    (disabled_dir / "Containerfile").write_text("FROM scratch\n", encoding="utf-8")

    local_model_dir = repo / "models" / "local_only_ocr"
    local_model_dir.mkdir(parents=True, exist_ok=True)
    local_model_raw = yaml.safe_load((repo / "models" / "fake_ocr" / "model.yaml").read_text())
    local_model_raw["id"] = "local_only_ocr"
    local_model_raw["container"]["image_name"] = "model-local-only-ocr"
    (local_model_dir / "model.yaml").write_text(yaml.safe_dump(local_model_raw, sort_keys=False))

    # Add an uncontainerized scorer (no Containerfile, like scorers/sample/); must be skipped.
    local_scorer_dir = repo / "scorers" / "sample_local"
    local_scorer_dir.mkdir(parents=True, exist_ok=True)
    scorer_raw = yaml.safe_load((repo / "scorers" / "local_exact" / "scorer.yaml").read_text())
    scorer_raw["id"] = "sample_local"
    scorer_raw["container"]["image_name"] = "scorer-sample-local"
    (local_scorer_dir / "scorer.yaml").write_text(yaml.safe_dump(scorer_raw, sort_keys=False))

    expected_digest = "sha256:" + ("a" * 64)
    scorer_digest = "sha256:" + ("b" * 64)
    client = FakeCloudClient(
        digests={
            "ghcr.io/example/ai-advanced-ocr:model-fake-ocr-v2": expected_digest,
            "ghcr.io/example/ai-advanced-ocr:scorer-local-exact-v2": scorer_digest,
        }
    )

    rc = run_stage("lock-images", {"repo_root": repo, "client": client, "tag": "v2"})
    assert rc == 0
    locked = load_images_lock(repo / "images.lock.yaml")
    assert locked.models["fake_ocr"].digest == expected_digest
    assert locked.models["fake_ocr"].tag == "model-fake-ocr-v2"
    assert locked.models["fake_ocr"].full_ref(locked.registry) == (
        f"ghcr.io/example/ai-advanced-ocr@{expected_digest}"
    )
    assert "gpu_ocr" in locked.models
    assert "disabled_ocr" not in locked.models
    assert "local_only_ocr" not in locked.models
    assert locked.scorers["local_exact"].tag == "scorer-local-exact-v2"
    assert locked.scorers["local_exact"].digest == scorer_digest
    assert "sample_local" not in locked.scorers
