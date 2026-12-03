"""In-memory fakes and fixture workspace builder for hermetic cloud tests."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ocrbench.cloud.clients import (
    CommandResult,
    LockError,
    ProvisioningError,
    VMInstance,
)
from tests.cloud.repo_fakes import (
    CORE_FIXTURE,
    add_private_dataset,
    setup_fake_repo,
    write_synthetic_dataset_files,
)

__all__ = [
    "CORE_FIXTURE",
    "FakeCloudClient",
    "FakePromptIO",
    "add_private_dataset",
    "setup_fake_repo",
    "write_synthetic_dataset_files",
]

_TPL_KEYS = ("cpu16_spot", "l4_flex_start", "l4_spot", "rtxpro6000_spot", "a100_40gb_spot")


class FakePromptIO:
    """Deterministic PromptIO for non-interactive tests."""

    def __init__(
        self,
        *,
        answers: list[str] | None = None,
        secrets: list[str] | None = None,
        confirms: list[bool] | None = None,
    ) -> None:
        self.answers = list(answers or [])
        self.secrets = list(secrets or [])
        self.confirms = list(confirms or [])
        self.messages: list[str] = []
        self.warnings: list[str] = []

    def info(self, message: str) -> None:
        self.messages.append(message)

    def warn(self, message: str) -> None:
        self.warnings.append(message)

    def ask_text(self, prompt: str, default: str = "") -> str:
        return (self.answers.pop(0) or default) if self.answers else default

    def ask_secret(self, prompt: str) -> str:
        return self.secrets.pop(0) if self.secrets else ""

    def confirm(self, prompt: str, *, default: bool = False) -> bool:
        return self.confirms.pop(0) if self.confirms else default


@dataclass
class FakeCloudClient:
    """Pure-Python in-memory fake implementing CloudClient."""

    active_project: str | None = "example-project"
    active_account: str | None = "user@example.com"
    available_tools: set[str] = field(
        default_factory=lambda: {"gcloud", "terraform", "podman", "gh", "git"}
    )
    quotas: dict[str, float] = field(
        default_factory=lambda: {
            "PREEMPTIBLE_NVIDIA_L4_GPUS": 2.0,
            "PREEMPTIBLE_NVIDIA_RTX_PRO_6000_GPUS": 2.0,
            "PREEMPTIBLE_NVIDIA_A100_GPUS": 1.0,
        }
    )
    quotas_by_region: dict[str, dict[str, float]] = field(default_factory=dict)
    quota_error_regions: set[str] = field(default_factory=set)
    machine_type_zones: dict[str, list[str]] = field(default_factory=dict)
    buckets: set[str] = field(default_factory=set)
    secrets: dict[str, list[str]] = field(default_factory=dict)
    objects: dict[str, bytes] = field(default_factory=dict)
    vms: dict[str, VMInstance] = field(default_factory=dict)
    templates: dict[str, dict[str, Any]] = field(
        default_factory=lambda: {k: {"id": f"tpl-{k.replace('_', '-')}"} for k in _TPL_KEYS}
    )
    digests: dict[str, str] = field(default_factory=dict)
    releases: dict[str, list[Path]] = field(default_factory=dict)
    release_notes: dict[str, str] = field(default_factory=dict)
    git_dirty: list[str] = field(default_factory=list)
    git_staged: list[Path] = field(default_factory=list)
    git_commits: list[str] = field(default_factory=list)
    git_commit_paths: list[list[Path] | None] = field(default_factory=list)
    git_pushed: int = 0
    tf_init_called: bool = False
    tf_applied: bool = False
    tf_destroyed: bool = False
    tf_destroyed_after_init: bool = False
    tf_plan_vars: list[dict[str, Any]] = field(default_factory=list)
    tf_apply_vars: list[dict[str, Any]] = field(default_factory=list)
    tf_destroy_vars: list[dict[str, Any]] = field(default_factory=list)
    deleted_vms: list[str] = field(default_factory=list)
    ensured_nat_regions: list[str] = field(default_factory=list)
    cleaned_nats_count: int = 0
    create_vm_calls: list[dict[str, Any]] = field(default_factory=list)
    create_vm_error_queue: dict[tuple[str, str], list[Exception]] = field(default_factory=dict)
    on_vm_create: Callable[[FakeCloudClient, dict[str, Any]], None] | None = None
    on_list_vms: Callable[[FakeCloudClient], None] | None = None
    fail_flex_start_count: int = 0

    def which(self, tool: str) -> str | None:
        return f"/usr/bin/{tool}" if tool in self.available_tools else None

    def get_active_gcloud_project(self) -> str | None:
        return self.active_project

    def get_active_gcloud_account(self) -> str | None:
        return self.active_account

    def check_gpu_quota(self, project_id: str, region: str) -> dict[str, float]:
        if region in self.quota_error_regions:
            raise LockError(f"Quota query failed in {region}")
        if region in self.quotas_by_region:
            return dict(self.quotas_by_region[region])
        return dict(self.quotas)

    def list_all_gpu_quotas(self, project_id: str) -> dict[str, dict[str, float]]:
        return {}

    def list_machine_type_zones(self, project_id: str, machine_type: str) -> list[str]:
        return list(self.machine_type_zones.get(machine_type, ()))

    def secret_exists(self, project_id: str, secret_id: str) -> bool:
        return secret_id in self.secrets

    def secret_has_version(self, project_id: str, secret_id: str) -> bool:
        return bool(self.secrets.get(secret_id))

    def set_secret_version(self, project_id: str, secret_id: str, value: str) -> None:
        self.secrets.setdefault(secret_id, []).append(value)

    def bucket_exists(self, bucket_name: str, project_id: str) -> bool:
        return bucket_name in self.buckets

    def create_bucket(self, bucket_name: str, project_id: str, region: str) -> None:
        self.buckets.add(bucket_name)

    def gs_exists(self, gcs_uri: str) -> bool:
        return gcs_uri in self.objects

    def gs_read_bytes(self, gcs_uri: str) -> bytes:
        return self.objects[gcs_uri]

    def gs_write_bytes(
        self,
        gcs_uri: str,
        data: bytes,
        *,
        if_generation_match: int | None = None,
        content_type: str = "application/json",
    ) -> None:
        if if_generation_match == 0 and gcs_uri in self.objects:
            raise LockError(f"Lock object already exists: {gcs_uri}")
        self.objects[gcs_uri] = data

    def gs_delete(self, gcs_uri: str) -> None:
        self.objects.pop(gcs_uri, None)

    def gs_list(self, prefix_uri: str) -> list[str]:
        prefix = prefix_uri.rstrip("/") + "/"
        return sorted(k for k in self.objects if k.startswith(prefix) or k == prefix_uri)

    def gs_rsync_upload(self, local_dir: Path, gcs_uri: str) -> None:
        base = gcs_uri.rstrip("/")
        for path in sorted(local_dir.rglob("*")):
            if path.is_file():
                rel = path.relative_to(local_dir).as_posix()
                self.objects[f"{base}/{rel}"] = path.read_bytes()

    def gs_rsync_download(self, gcs_uri: str, local_dir: Path) -> None:
        base = gcs_uri.rstrip("/") + "/"
        local_dir.mkdir(parents=True, exist_ok=True)
        for uri, data in self.objects.items():
            if uri.startswith(base):
                rel = uri[len(base) :]
                dest = local_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)

    def terraform_init(self, infra_dir: Path, state_bucket: str, state_prefix: str) -> None:
        self.tf_init_called = True
        return None

    def terraform_plan(self, infra_dir: Path, tf_vars: dict[str, Any]) -> str:
        self.tf_plan_vars.append(dict(tf_vars))
        return f"Plan: 8 to add, 0 to change, 0 to destroy (project={tf_vars.get('project_id')})"

    def terraform_apply(self, infra_dir: Path, tf_vars: dict[str, Any]) -> str:
        self.tf_applied = True
        self.tf_apply_vars.append(dict(tf_vars))
        self.buckets.add(str(tf_vars["working_bucket_name"]))
        self.secrets.setdefault("ocrbench-hf-token", [])
        return "Apply complete! Resources: 8 added, 0 changed, 0 destroyed."

    def terraform_destroy(self, infra_dir: Path, tf_vars: dict[str, Any]) -> str:
        self.tf_destroyed = True
        self.tf_destroyed_after_init = self.tf_init_called
        self.tf_destroy_vars.append(dict(tf_vars))
        return "Destroy complete! Resources: 8 destroyed."

    def terraform_output(self, infra_dir: Path) -> dict[str, Any]:
        return {"hf_secret_id": "ocrbench-hf-token", "instance_templates": self.templates}

    def create_vm_from_template(
        self,
        *,
        project_id: str,
        zone: str,
        name: str,
        source_template: str,
        request_valid_for_duration: int | None,
        metadata: dict[str, str],
        labels: dict[str, str],
        provisioning: str,
        metadata_from_file: dict[str, Path] | None = None,
    ) -> VMInstance:
        call = {
            "name": name,
            "zone": zone,
            "source_template": source_template,
            "request_valid_for_duration": request_valid_for_duration,
            "metadata": dict(metadata),
            "metadata_from_file": dict(metadata_from_file or {}),
            "labels": dict(labels),
            "provisioning": provisioning,
        }
        self.create_vm_calls.append(call)
        for key in ((zone, provisioning), (zone, "*")):
            queue = self.create_vm_error_queue.get(key)
            if queue:
                raise queue.pop(0)
        if provisioning == "flex_start" and self.fail_flex_start_count > 0:
            self.fail_flex_start_count -= 1
            raise ProvisioningError("ZONE_RESOURCE_POOL_EXHAUSTED", retryable_fallback=True)
        vm = VMInstance(
            name=name,
            zone=zone,
            machine_type="fake-machine",
            status="RUNNING",
            provisioning=provisioning,
            labels=labels,
        )
        self.vms[name] = vm
        if self.on_vm_create is not None:
            self.on_vm_create(self, call)
        return vm

    def list_vms(self, project_id: str, *, name_prefix: str = "ocrbench-") -> list[VMInstance]:
        if self.on_list_vms is not None:
            self.on_list_vms(self)
        return [vm for vm in self.vms.values() if vm.name.startswith(name_prefix)]

    def delete_vm(self, project_id: str, zone: str, name: str) -> None:
        self.deleted_vms.append(name)
        self.vms.pop(name, None)

    def ensure_region_nat(
        self,
        project_id: str,
        region: str,
        *,
        network: str = "ocrbench-vpc",
        subnet: str = "",
        name_prefix: str = "ocrbench",
    ) -> None:
        if region not in self.ensured_nat_regions:
            self.ensured_nat_regions.append(region)

    def cleanup_region_nats(self, project_id: str, *, name_prefix: str = "ocrbench") -> int:
        count = len(self.ensured_nat_regions)
        self.ensured_nat_regions.clear()
        self.cleaned_nats_count += 1
        return count

    def run_container(
        self,
        *,
        runtime: str,
        image_ref: str,
        command: list[str],
        volumes: list[tuple[Path, str, str]],
        env: dict[str, str] | None = None,
        network: str | None = None,
    ) -> CommandResult:
        return CommandResult(returncode=0, stdout="", stderr="")

    def run_prepare_script(
        self, script_path: Path, dataset_dir: Path, output_dir: Path
    ) -> CommandResult:
        write_synthetic_dataset_files(output_dir, ds_id=dataset_dir.name, count=2)
        return CommandResult(returncode=0, stdout="prepared\n", stderr="")

    def resolve_image_digest(self, runtime: str, full_tag_ref: str) -> str:
        if full_tag_ref in self.digests:
            return self.digests[full_tag_ref]
        return "sha256:" + hashlib.sha256(full_tag_ref.encode("utf-8")).hexdigest()

    def gh_release_exists(self, tag: str, *, repo_root: Path) -> bool:
        return tag in self.releases

    def gh_release_create(self, tag: str, title: str, notes: str, *, repo_root: Path) -> None:
        self.releases.setdefault(tag, [])
        self.release_notes[tag] = notes

    def gh_release_upload(self, tag: str, files: list[Path], *, repo_root: Path) -> None:
        self.releases.setdefault(tag, []).extend(files)

    def git_status_porcelain(self, repo_root: Path) -> list[str]:
        return list(self.git_dirty)

    def git_add(self, repo_root: Path, paths: list[Path]) -> None:
        self.git_staged.extend(paths)

    def git_commit(self, repo_root: Path, message: str, *, paths: list[Path] | None = None) -> str:
        sha = hashlib.sha256(message.encode("utf-8")).hexdigest()[:40]
        self.git_commits.append(message)
        self.git_commit_paths.append(list(paths) if paths is not None else None)
        return sha

    def git_push(self, repo_root: Path) -> None:
        self.git_pushed += 1
