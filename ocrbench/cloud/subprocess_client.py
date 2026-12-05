"""Subprocess-backed CloudClient implementation for GCP, GCS, and Terraform CLIs."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ocrbench.cloud.clients import (
    CloudToolError,
    CommandRunner,
    LockError,
    ProvisioningError,
    VMInstance,
    quota_error_scope,
)
from ocrbench.cloud.tool_client import LocalToolsMixin, SubprocessCommandRunner, require_ok

_STANDARD_ZONE_RE = re.compile(r"^[a-z]+-[a-z]+[0-9]+-[a-z]$")


def _tf_var_args(tf_vars: dict[str, Any]) -> list[str]:
    args: list[str] = []
    for key, val in sorted(tf_vars.items()):
        encoded = json.dumps(val) if isinstance(val, (list, dict, bool)) else str(val)
        args.extend(["-var", f"{key}={encoded}"])
    return args


class SubprocessCloudClient(LocalToolsMixin):
    """Production CloudClient delegating external calls to CLI subprocesses."""

    def __init__(self, runner: CommandRunner | None = None) -> None:
        self._runner: CommandRunner = runner or SubprocessCommandRunner()

    def get_active_gcloud_project(self) -> str | None:
        res = self._runner.run(["gcloud", "config", "get-value", "project", "--quiet"])
        val = res.stdout.strip()
        return val if res.returncode == 0 and val and val != "(unset)" else None

    def get_active_gcloud_account(self) -> str | None:
        res = self._runner.run(
            ["gcloud", "auth", "list", "--filter=status:ACTIVE", "--format=value(account)"]
        )
        lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        return lines[0] if res.returncode == 0 and lines else None

    def check_gpu_quota(self, project_id: str, region: str) -> dict[str, float]:
        res = self._runner.run(
            [
                "gcloud",
                "compute",
                "regions",
                "describe",
                region,
                f"--project={project_id}",
                "--format=json(quotas)",
            ]
        )
        out = require_ok(res, f"gcloud regions describe {region}")
        payload = json.loads(out)
        quotas: dict[str, float] = {}
        for item in payload.get("quotas", []):
            metric = str(item.get("metric", ""))
            limit = item.get("limit")
            if metric and isinstance(limit, (int, float)):
                quotas[metric] = float(limit)
        return quotas

    def list_all_gpu_quotas(self, project_id: str) -> dict[str, dict[str, float]]:
        res = self._runner.run(
            [
                "gcloud",
                "compute",
                "regions",
                "list",
                f"--project={project_id}",
                "--format=json(name,quotas)",
            ]
        )
        if res.returncode != 0 or not res.stdout.strip():
            return {}
        try:
            items = json.loads(res.stdout)
        except json.JSONDecodeError:
            return {}
        if not isinstance(items, list):
            return {}
        by_region: dict[str, dict[str, float]] = {}
        for entry in items:
            if not isinstance(entry, dict):
                continue
            region_name = str(entry.get("name", "")).strip()
            if not region_name:
                continue
            quotas: dict[str, float] = {}
            for item in entry.get("quotas") or []:
                metric = str(item.get("metric", ""))
                limit = item.get("limit")
                if metric and isinstance(limit, (int, float)):
                    quotas[metric] = float(limit)
            by_region[region_name] = quotas
        return by_region

    def list_machine_type_zones(self, project_id: str, machine_type: str) -> list[str]:
        res = self._runner.run(
            [
                "gcloud",
                "compute",
                "machine-types",
                "list",
                f"--project={project_id}",
                f"--filter=name={machine_type}",
                "--format=value(zone.basename())",
            ]
        )
        if res.returncode != 0:
            return []
        zones = {
            line.strip()
            for line in res.stdout.splitlines()
            if _STANDARD_ZONE_RE.match(line.strip())
        }
        return sorted(zones)

    def secret_exists(self, project_id: str, secret_id: str) -> bool:
        res = self._runner.run(
            ["gcloud", "secrets", "describe", secret_id, f"--project={project_id}", "--quiet"]
        )
        return res.returncode == 0

    def secret_has_version(self, project_id: str, secret_id: str) -> bool:
        res = self._runner.run(
            [
                "gcloud",
                "secrets",
                "versions",
                "list",
                secret_id,
                f"--project={project_id}",
                "--filter=state:ENABLED",
                "--format=value(name)",
            ]
        )
        return res.returncode == 0 and bool(res.stdout.strip())

    def set_secret_version(self, project_id: str, secret_id: str, value: str) -> None:
        res = self._runner.run(
            [
                "gcloud",
                "secrets",
                "versions",
                "add",
                secret_id,
                f"--project={project_id}",
                "--data-file=-",
            ],
            stdin_text=value,
        )
        require_ok(res, f"gcloud secrets versions add {secret_id}")

    def bucket_exists(self, bucket_name: str, project_id: str) -> bool:
        res = self._runner.run(
            [
                "gcloud",
                "storage",
                "buckets",
                "describe",
                f"gs://{bucket_name}",
                f"--project={project_id}",
            ]
        )
        return res.returncode == 0

    def create_bucket(self, bucket_name: str, project_id: str, region: str) -> None:
        res = self._runner.run(
            [
                "gcloud",
                "storage",
                "buckets",
                "create",
                f"gs://{bucket_name}",
                f"--project={project_id}",
                f"--location={region}",
                "--uniform-bucket-level-access",
                "--public-access-prevention",
            ]
        )
        require_ok(res, f"create bucket gs://{bucket_name}")

    def gs_exists(self, gcs_uri: str) -> bool:
        return self._runner.run(["gcloud", "storage", "ls", gcs_uri]).returncode == 0

    def gs_read_bytes(self, gcs_uri: str) -> bytes:
        res = self._runner.run(["gcloud", "storage", "cat", gcs_uri])
        return require_ok(res, f"read {gcs_uri}").encode("utf-8")

    def gs_write_bytes(
        self,
        gcs_uri: str,
        data: bytes,
        *,
        if_generation_match: int | None = None,
        content_type: str = "application/json",
    ) -> None:
        cmd = ["gcloud", "storage", "cp", "-", gcs_uri, f"--content-type={content_type}"]
        if if_generation_match is not None:
            cmd.append(f"--if-generation-match={if_generation_match}")
        res = self._runner.run(cmd, stdin_text=data.decode("utf-8"))
        if res.returncode != 0 and if_generation_match == 0:
            raise LockError(f"Object {gcs_uri} already exists ({res.stderr.strip()})")
        require_ok(res, f"write {gcs_uri}")

    def gs_delete(self, gcs_uri: str) -> None:
        if not gcs_uri.startswith("gs://") or any(ch in gcs_uri for ch in "*?["):
            raise CloudToolError(f"Refusing unsafe gs_delete URI: {gcs_uri!r}")
        parts = gcs_uri[5:].split("/", 1)
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
            raise CloudToolError(f"gs_delete requires gs://<bucket>/<object>, got {gcs_uri!r}")
        require_ok(
            self._runner.run(["gcloud", "storage", "rm", gcs_uri, "--quiet"]),
            f"delete {gcs_uri}",
        )

    def gs_list(self, prefix_uri: str) -> list[str]:
        res = self._runner.run(["gcloud", "storage", "ls", f"{prefix_uri.rstrip('/')}/**"])
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip()
            low = detail.lower()
            if any(
                marker in low
                for marker in (
                    "matched no objects",
                    "no urls matched",
                    "not found",
                    "notfound",
                    "404",
                )
            ):
                return []
            raise CloudToolError(f"gcloud storage ls failed for {prefix_uri}: {detail}")
        return [
            line.strip()
            for line in res.stdout.splitlines()
            if line.strip() and not line.endswith(":")
        ]

    def gs_rsync_upload(self, local_dir: Path, gcs_uri: str) -> None:
        require_ok(
            self._runner.run(
                ["gcloud", "storage", "rsync", "-r", str(local_dir), gcs_uri.rstrip("/")]
            ),
            f"rsync upload to {gcs_uri}",
        )

    def gs_rsync_download(self, gcs_uri: str, local_dir: Path) -> None:
        local_dir.mkdir(parents=True, exist_ok=True)
        require_ok(
            self._runner.run(
                ["gcloud", "storage", "rsync", "-r", gcs_uri.rstrip("/"), str(local_dir)]
            ),
            f"rsync download from {gcs_uri}",
        )

    def terraform_init(self, infra_dir: Path, state_bucket: str, state_prefix: str) -> None:
        require_ok(
            self._runner.run(
                [
                    "terraform",
                    f"-chdir={infra_dir}",
                    "init",
                    "-input=false",
                    "-reconfigure",
                    f"-backend-config=bucket={state_bucket}",
                    f"-backend-config=prefix={state_prefix}",
                ]
            ),
            "terraform init",
        )

    def terraform_plan(self, infra_dir: Path, tf_vars: dict[str, Any]) -> str:
        cmd = ["terraform", f"-chdir={infra_dir}", "plan", "-input=false", *_tf_var_args(tf_vars)]
        return require_ok(self._runner.run(cmd), "terraform plan")

    def terraform_apply(self, infra_dir: Path, tf_vars: dict[str, Any]) -> str:
        cmd = [
            "terraform",
            f"-chdir={infra_dir}",
            "apply",
            "-input=false",
            "-auto-approve",
            *_tf_var_args(tf_vars),
        ]
        return require_ok(self._runner.run(cmd), "terraform apply")

    def terraform_destroy(self, infra_dir: Path, tf_vars: dict[str, Any]) -> str:
        cmd = [
            "terraform",
            f"-chdir={infra_dir}",
            "destroy",
            "-input=false",
            "-auto-approve",
            *_tf_var_args(tf_vars),
        ]
        return require_ok(self._runner.run(cmd), "terraform destroy")

    def terraform_output(self, infra_dir: Path) -> dict[str, Any]:
        res = self._runner.run(["terraform", f"-chdir={infra_dir}", "output", "-json"])
        raw = json.loads(require_ok(res, "terraform output"))
        if not isinstance(raw, dict):
            return {}
        return {
            str(k): v["value"] if isinstance(v, dict) and "value" in v else v
            for k, v in raw.items()
        }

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
        cmd = [
            "gcloud",
            "compute",
            "instances",
            "create",
            name,
            f"--project={project_id}",
            f"--zone={zone}",
            f"--source-instance-template={source_template}",
            "--format=json",
        ]
        if request_valid_for_duration is not None and request_valid_for_duration >= 0:
            cmd.append(f"--request-valid-for-duration={request_valid_for_duration}s")
        if metadata:
            cmd.append("--metadata=" + ",".join(f"{k}={v}" for k, v in sorted(metadata.items())))
        if metadata_from_file:
            pairs = ",".join(f"{k}={v}" for k, v in sorted(metadata_from_file.items()))
            cmd.append(f"--metadata-from-file={pairs}")
        if labels:
            cmd.append("--labels=" + ",".join(f"{k}={v}" for k, v in sorted(labels.items())))
        res = self._runner.run(cmd)
        if res.returncode != 0:
            err = res.stderr.strip() or res.stdout.strip()
            markers = (
                "STOCKOUT",
                "ZONE_RESOURCE_POOL_EXHAUSTED",
                "CAPACITY",
                "EXPIRED",
                "QUOTA_EXCEEDED",
                "RESOURCE_EXHAUSTED",
                "DOES NOT EXIST IN ZONE",
                "UNAVAILABLE",
                "ANOTHER ZONE",
                "DIFFERENT ZONE",
                "TRY AGAIN",
                "INTERNAL ERROR",
                "BACKEND ERROR",
                "RATE LIMIT",
            )
            retryable = quota_error_scope(err) is not None or any(
                tok in err.upper() for tok in markers
            )
            raise ProvisioningError(
                f"Failed to create VM {name} ({provisioning}): {err}",
                retryable_fallback=retryable,
            )
        parsed = json.loads(res.stdout)
        item = parsed[0] if isinstance(parsed, list) and parsed else parsed
        return VMInstance(
            name=str(item.get("name", name)),
            zone=str(item.get("zone", zone)).rsplit("/", 1)[-1],
            machine_type=str(item.get("machineType", "")).rsplit("/", 1)[-1],
            status=str(item.get("status", "RUNNING")),
            provisioning=provisioning,
            labels=dict(item.get("labels", labels)),
            creation_timestamp=str(item.get("creationTimestamp", "")),
        )

    def list_vms(self, project_id: str, *, name_prefix: str = "ocrbench-") -> list[VMInstance]:
        if not name_prefix or not name_prefix.strip():
            raise CloudToolError("list_vms requires a non-empty name_prefix")
        res = self._runner.run(
            [
                "gcloud",
                "compute",
                "instances",
                "list",
                f"--project={project_id}",
                f"--filter=name~'^{name_prefix}'",
                "--format=json",
            ]
        )
        out = require_ok(res, "gcloud compute instances list")
        items = json.loads(out) if out.strip() else []
        vms: list[VMInstance] = []
        for item in items:
            sched = item.get("scheduling") or {}
            vms.append(
                VMInstance(
                    name=str(item["name"]),
                    zone=str(item.get("zone", "")).rsplit("/", 1)[-1],
                    machine_type=str(item.get("machineType", "")).rsplit("/", 1)[-1],
                    status=str(item.get("status", "UNKNOWN")),
                    provisioning=str(sched.get("provisioningModel", "STANDARD")).lower(),
                    labels=dict(item.get("labels") or {}),
                    creation_timestamp=str(item.get("creationTimestamp", "")),
                )
            )
        return vms

    def delete_vm(self, project_id: str, zone: str, name: str) -> None:
        if not project_id.strip() or not zone.strip() or not name.startswith("ocrbench-"):
            raise CloudToolError(
                f"Refusing delete_vm for non-ocrbench or empty target: "
                f"project={project_id!r}, zone={zone!r}, name={name!r}"
            )
        require_ok(
            self._runner.run(
                [
                    "gcloud",
                    "compute",
                    "instances",
                    "delete",
                    name,
                    f"--project={project_id}",
                    f"--zone={zone}",
                    "--quiet",
                ]
            ),
            f"delete VM {name}",
        )

    def _list_managed_routers(self, project_id: str, name_prefix: str) -> list[dict[str, Any]]:
        res = self._runner.run(
            [
                "gcloud",
                "compute",
                "routers",
                "list",
                f"--project={project_id}",
                f"--filter=name~'^{name_prefix}-router-'",
                "--format=json(name,region,nats)",
            ]
        )
        if res.returncode != 0 or not res.stdout.strip():
            return []
        try:
            items = json.loads(res.stdout)
        except json.JSONDecodeError:
            return []
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    def _delete_router_and_nats(
        self, project_id: str, router_name: str, region: str, nat_names: list[str]
    ) -> None:
        for nat_name in nat_names:
            require_ok(
                self._runner.run(
                    [
                        "gcloud",
                        "compute",
                        "routers",
                        "nats",
                        "delete",
                        nat_name,
                        f"--router={router_name}",
                        f"--region={region}",
                        f"--project={project_id}",
                        "--quiet",
                    ]
                ),
                f"delete Cloud NAT {nat_name} in {region}",
            )
        require_ok(
            self._runner.run(
                [
                    "gcloud",
                    "compute",
                    "routers",
                    "delete",
                    router_name,
                    f"--region={region}",
                    f"--project={project_id}",
                    "--quiet",
                ]
            ),
            f"delete Cloud Router {router_name} in {region}",
        )

    def ensure_region_nat(
        self,
        project_id: str,
        region: str,
        *,
        network: str = "ocrbench-vpc",
        subnet: str = "",
        name_prefix: str = "ocrbench",
    ) -> None:
        router_name = f"{name_prefix}-router-{region}"
        nat_name = f"{name_prefix}-nat-{region}"
        subnet_name = subnet or f"{name_prefix}-subnet-{region}"

        desc_router = self._runner.run(
            [
                "gcloud",
                "compute",
                "routers",
                "describe",
                router_name,
                f"--region={region}",
                f"--project={project_id}",
                "--quiet",
            ]
        )
        if desc_router.returncode != 0:
            existing = self._list_managed_routers(project_id, name_prefix)
            if len(existing) >= 8:
                busy_regions = {
                    vm.zone.rsplit("-", 1)[0]
                    for vm in self.list_vms(project_id, name_prefix=f"{name_prefix}-")
                    if vm.status not in {"TERMINATED", "STOPPED"} and "-" in vm.zone
                }
                remaining = len(existing)
                for entry in existing:
                    if remaining < 8:
                        break
                    r_name = str(entry.get("name", ""))
                    r_reg = str(entry.get("region", "")).rsplit("/", 1)[-1]
                    if not r_name or not r_reg or r_reg == region or r_reg in busy_regions:
                        continue
                    nats = [str(n["name"]) for n in (entry.get("nats") or []) if n.get("name")]
                    self._delete_router_and_nats(project_id, r_name, r_reg, nats)
                    remaining -= 1
            create_router = self._runner.run(
                [
                    "gcloud",
                    "compute",
                    "routers",
                    "create",
                    router_name,
                    f"--project={project_id}",
                    f"--region={region}",
                    f"--network={network}",
                ]
            )
            if (
                create_router.returncode != 0
                and "already exists" not in create_router.stderr.lower()
            ):
                require_ok(create_router, f"create Cloud Router {router_name} in {region}")

        desc_nat = self._runner.run(
            [
                "gcloud",
                "compute",
                "routers",
                "nats",
                "describe",
                nat_name,
                f"--router={router_name}",
                f"--region={region}",
                f"--project={project_id}",
                "--quiet",
            ]
        )
        if desc_nat.returncode != 0:
            create_nat = self._runner.run(
                [
                    "gcloud",
                    "compute",
                    "routers",
                    "nats",
                    "create",
                    nat_name,
                    f"--router={router_name}",
                    f"--region={region}",
                    f"--project={project_id}",
                    "--auto-allocate-nat-external-ips",
                    f"--nat-custom-subnet-ip-ranges={subnet_name}",
                    "--enable-logging",
                    "--log-filter=ERRORS_ONLY",
                ]
            )
            if create_nat.returncode != 0 and "already exists" not in create_nat.stderr.lower():
                require_ok(create_nat, f"create Cloud NAT {nat_name} in {region}")

    def cleanup_region_nats(self, project_id: str, *, name_prefix: str = "ocrbench") -> int:
        routers = self._list_managed_routers(project_id, name_prefix)
        deleted = 0
        for entry in routers:
            r_name = str(entry.get("name", ""))
            r_reg = str(entry.get("region", "")).rsplit("/", 1)[-1]
            if not r_name or not r_reg:
                continue
            nats = [str(n["name"]) for n in (entry.get("nats") or []) if n.get("name")]
            self._delete_router_and_nats(project_id, r_name, r_reg, nats)
            deleted += 1
        return deleted
