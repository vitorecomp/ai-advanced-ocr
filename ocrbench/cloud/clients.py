"""External CLI and cloud client protocols, exceptions, and prompt I/O."""

from __future__ import annotations

import getpass
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from ocrbench.errors import BenchError


class CloudToolError(BenchError):
    """Raised when an external CLI tool is missing or returns an unexpected error."""


class LockError(BenchError):
    """Raised when the working bucket run lock is held by another active run."""


class ProvisioningError(BenchError):
    """Raised when a VM cannot be provisioned (capacity, timeout, or API error)."""

    def __init__(self, message: str, *, retryable_fallback: bool = False) -> None:
        super().__init__(message)
        self.retryable_fallback = retryable_fallback


# Compute Engine words a quota refusal as "Quota 'CPUS_PER_VM_FAMILY' exceeded. Limit: 24.0 in
# region us-central1." or "... Limit: 10.0 globally."; some APIs use the QUOTA_EXCEEDED code.
_QUOTA_EXCEEDED_RE = re.compile(r"QUOTA_EXCEEDED|\bquota\b[^\n]{0,160}?\bexceeded\b", re.IGNORECASE)
_GLOBAL_QUOTA_RE = re.compile(r"\bglobally\b|_ALL_REGIONS\b", re.IGNORECASE)


def quota_error_scope(message: str) -> str | None:
    """Return 'regional' or 'global' when message is a quota refusal, else None."""
    if not _QUOTA_EXCEEDED_RE.search(message):
        return None
    return "global" if _GLOBAL_QUOTA_RE.search(message) else "regional"


@dataclass(frozen=True)
class CommandResult:
    """Captured output of a subprocess invocation."""

    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class VMInstance:
    """Metadata describing a Compute Engine benchmark worker VM."""

    name: str
    zone: str
    machine_type: str
    status: str
    provisioning: str = "spot"
    labels: dict[str, str] = field(default_factory=dict)
    creation_timestamp: str = ""


class CommandRunner(Protocol):
    """Low-level subprocess execution interface for external tools."""

    def run(
        self,
        cmd: list[str],
        *,
        cwd: Path | None = None,
        stdin_text: str | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandResult:
        """Execute cmd and return captured CommandResult."""

    def which(self, executable: str) -> str | None:
        """Locate an executable on PATH, or return None."""


class PromptIO(Protocol):
    """Interactive prompt and status output interface."""

    def info(self, message: str) -> None:
        """Display an informational message."""

    def warn(self, message: str) -> None:
        """Display a warning message."""

    def ask_text(self, prompt: str, default: str = "") -> str:
        """Prompt the user for a text value with an optional default."""

    def ask_secret(self, prompt: str) -> str:
        """Prompt the user for a sensitive value without echoing."""

    def confirm(self, prompt: str, *, default: bool = False) -> bool:
        """Prompt the user for yes/no confirmation."""


class CloudClient(Protocol):
    """Unified interface for all gcloud, gsutil, terraform, container, gh, and git calls."""

    def which(self, tool: str) -> str | None:
        """Return path to tool binary if installed, else None."""

    def get_active_gcloud_project(self) -> str | None:
        """Return currently configured gcloud default project, or None."""

    def get_active_gcloud_account(self) -> str | None:
        """Return currently authenticated gcloud account, or None."""

    def check_gpu_quota(self, project_id: str, region: str) -> dict[str, float]:
        """Return regional Compute Engine quota limits keyed by metric name."""

    def list_all_gpu_quotas(self, project_id: str) -> dict[str, dict[str, float]]:
        """Return Compute Engine quota limits across all regions in one bulk call."""

    def list_machine_type_zones(self, project_id: str, machine_type: str) -> list[str]:
        """Return all standard GCP zones where machine_type is available in project_id."""

    def secret_exists(self, project_id: str, secret_id: str) -> bool:
        """Return True if a Secret Manager secret exists."""

    def secret_has_version(self, project_id: str, secret_id: str) -> bool:
        """Return True if the Secret Manager secret has at least one enabled version."""

    def set_secret_version(self, project_id: str, secret_id: str, value: str) -> None:
        """Add a new version to an existing Secret Manager secret via stdin."""

    def bucket_exists(self, bucket_name: str, project_id: str) -> bool:
        """Return True if the GCS bucket exists."""

    def create_bucket(self, bucket_name: str, project_id: str, region: str) -> None:
        """Create a regional GCS bucket with uniform bucket-level access."""

    def gs_exists(self, gcs_uri: str) -> bool:
        """Return True if the GCS object URI exists."""

    def gs_read_bytes(self, gcs_uri: str) -> bytes:
        """Download bytes of a single GCS object."""

    def gs_write_bytes(
        self,
        gcs_uri: str,
        data: bytes,
        *,
        if_generation_match: int | None = None,
        content_type: str = "application/json",
    ) -> None:
        """Upload bytes to a single GCS object, optionally enforcing generation precondition."""

    def gs_delete(self, gcs_uri: str) -> None:
        """Delete a single GCS object."""

    def gs_list(self, prefix_uri: str) -> list[str]:
        """List GCS object URIs under prefix_uri."""

    def gs_rsync_upload(self, local_dir: Path, gcs_uri: str) -> None:
        """Synchronize local_dir contents to gcs_uri."""

    def gs_rsync_download(self, gcs_uri: str, local_dir: Path) -> None:
        """Synchronize gcs_uri contents to local_dir."""

    def terraform_init(self, infra_dir: Path, state_bucket: str, state_prefix: str) -> None:
        """Run terraform init configured with the GCS remote state bucket."""

    def terraform_plan(self, infra_dir: Path, tf_vars: dict[str, Any]) -> str:
        """Run terraform plan and return rendered plan output."""

    def terraform_apply(self, infra_dir: Path, tf_vars: dict[str, Any]) -> str:
        """Run terraform apply with non-interactive auto-approve and return stdout."""

    def terraform_destroy(self, infra_dir: Path, tf_vars: dict[str, Any]) -> str:
        """Run terraform destroy with non-interactive auto-approve and return stdout."""

    def terraform_output(self, infra_dir: Path) -> dict[str, Any]:
        """Return parsed JSON dictionary from terraform output -json."""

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
        """Create a Compute Engine VM from an instance template."""

    def list_vms(self, project_id: str, *, name_prefix: str = "ocrbench-") -> list[VMInstance]:
        """List Compute Engine VMs whose name starts with name_prefix."""

    def delete_vm(self, project_id: str, zone: str, name: str) -> None:
        """Delete a Compute Engine VM."""

    def ensure_region_nat(
        self,
        project_id: str,
        region: str,
        *,
        network: str = "ocrbench-vpc",
        subnet: str = "",
        name_prefix: str = "ocrbench",
    ) -> None:
        """Ensure an on-demand Cloud Router + Cloud NAT exists for region's private subnet."""

    def cleanup_region_nats(self, project_id: str, *, name_prefix: str = "ocrbench") -> int:
        """Delete all managed Cloud NATs and Cloud Routers for name_prefix; return router count."""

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
        """Execute a container command."""

    def run_prepare_script(
        self, script_path: Path, dataset_dir: Path, output_dir: Path
    ) -> CommandResult:
        """Execute a local dataset preparation script."""

    def resolve_image_digest(self, runtime: str, full_tag_ref: str) -> str:
        """Resolve an OCI image tag reference to a sha256:... digest."""

    def gh_release_exists(self, tag: str, *, repo_root: Path) -> bool:
        """Return True if a GitHub release with tag exists."""

    def gh_release_create(self, tag: str, title: str, notes: str, *, repo_root: Path) -> None:
        """Create a GitHub release."""

    def gh_release_upload(self, tag: str, files: list[Path], *, repo_root: Path) -> None:
        """Upload archive files to an existing GitHub release."""

    def git_status_porcelain(self, repo_root: Path) -> list[str]:
        """Return non-empty lines from git status --porcelain."""

    def git_add(self, repo_root: Path, paths: list[Path]) -> None:
        """Stage paths with git add."""

    def git_commit(self, repo_root: Path, message: str, *, paths: list[Path] | None = None) -> str:
        """Create a git commit and return the commit hash."""

    def git_push(self, repo_root: Path) -> None:
        """Push current branch to origin."""


class StdPromptIO:
    """Default stdin/stdout implementation of PromptIO."""

    def __init__(self, *, assume_yes: bool = False) -> None:
        self.assume_yes = assume_yes

    def info(self, message: str) -> None:
        print(message, flush=True)

    def warn(self, message: str) -> None:
        print(f"Warning: {message}", flush=True)

    def ask_text(self, prompt: str, default: str = "") -> str:
        if self.assume_yes:
            return default
        suffix = f" [{default}]" if default else ""
        answer = input(f"{prompt}{suffix}: ").strip()
        return answer or default

    def ask_secret(self, prompt: str) -> str:
        if self.assume_yes:
            return ""
        return getpass.getpass(f"{prompt}: ").strip()

    def confirm(self, prompt: str, *, default: bool = False) -> bool:
        if self.assume_yes:
            return True
        hint = "Y/n" if default else "y/N"
        answer = input(f"{prompt} [{hint}]: ").strip().lower()
        if not answer:
            return default
        return answer in {"y", "yes"}
