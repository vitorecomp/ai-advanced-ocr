"""Machine shape manifest loader (infra/shapes.yaml)."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ocrbench.constants import SCHEMA_VERSION
from ocrbench.errors import ManifestError

SHAPE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


@dataclass(frozen=True)
class ShapeSpec:
    """One unambiguous hardware shape definition from infra/shapes.yaml."""

    id: str
    description: str
    machine_type: str
    vcpus: int
    memory_gb: float
    gpu: dict[str, Any] | None
    boot_disk: dict[str, Any]
    provisioning_order: tuple[str, ...]
    flex_start_wait_seconds: int
    max_run_seconds: int

    @property
    def gpu_type(self) -> str | None:
        """GPU accelerator type or None for CPU-only shapes."""
        return str(self.gpu["type"]) if self.gpu else None

    @property
    def gpu_count(self) -> int:
        """Number of GPUs attached (0 for CPU-only shapes)."""
        return int(self.gpu["count"]) if self.gpu else 0


@dataclass(frozen=True)
class ShapesConfig:
    """Parsed infra/shapes.yaml."""

    shapes: dict[str, ShapeSpec]
    path: Path | None = None


def _validate_boot_disk(boot_disk: Any, ctx: str) -> dict[str, Any]:
    if not isinstance(boot_disk, dict):
        raise ManifestError(f"{ctx}: boot_disk must be a mapping")
    disk_type = boot_disk.get("type")
    size_gb = boot_disk.get("size_gb")
    if not isinstance(disk_type, str) or not disk_type.strip():
        raise ManifestError(f"{ctx}.boot_disk: requires string 'type'")
    if isinstance(size_gb, bool) or not isinstance(size_gb, int) or size_gb <= 0:
        raise ManifestError(f"{ctx}.boot_disk: requires integer size_gb > 0")
    for opt_int in ("provisioned_iops", "provisioned_throughput_mbps"):
        val = boot_disk.get(opt_int)
        if val is not None and (isinstance(val, bool) or not isinstance(val, int) or val <= 0):
            raise ManifestError(f"{ctx}.boot_disk: {opt_int} must be int > 0 when set")
    return dict(boot_disk)


def load_shapes_config(path: Path) -> ShapesConfig:
    """Load and validate infra/shapes.yaml."""
    ctx = str(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ManifestError(f"Failed to load shapes config {path}: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("schema_version") != SCHEMA_VERSION:
        raise ManifestError(f"{ctx} requires YAML mapping with schema_version={SCHEMA_VERSION}")

    shapes_raw = raw.get("shapes")
    if not isinstance(shapes_raw, dict) or not shapes_raw:
        raise ManifestError(f"{ctx}: shapes mapping cannot be empty")

    specs: dict[str, ShapeSpec] = {}
    for shape_id, entry in shapes_raw.items():
        sid = str(shape_id)
        if not SHAPE_ID_RE.match(sid):
            raise ManifestError(f"{ctx}: invalid shape id {sid!r}")
        if not isinstance(entry, dict):
            raise ManifestError(f"{ctx}.{sid}: must be a mapping")
        machine_type = entry.get("machine_type")
        if not isinstance(machine_type, str) or not machine_type.strip():
            raise ManifestError(f"{ctx}.{sid}: requires string 'machine_type'")
        vcpus = entry.get("vcpus")
        mem = entry.get("memory_gb")
        max_run = entry.get("max_run_seconds")
        if isinstance(vcpus, bool) or not isinstance(vcpus, int) or vcpus <= 0:
            raise ManifestError(f"{ctx}.{sid}: vcpus must be int > 0")
        if isinstance(mem, bool) or not isinstance(mem, (int, float)) or mem <= 0:
            raise ManifestError(f"{ctx}.{sid}: memory_gb must be > 0")
        if isinstance(max_run, bool) or not isinstance(max_run, int) or max_run <= 0:
            raise ManifestError(f"{ctx}.{sid}: max_run_seconds must be int > 0")
        prov = entry.get("provisioning_order")
        if not isinstance(prov, list) or not prov:
            raise ManifestError(f"{ctx}.{sid}: provisioning_order must be non-empty list")
        gpu = entry.get("gpu")
        if gpu is not None:
            if not isinstance(gpu, dict) or not gpu.get("type"):
                raise ManifestError(f"{ctx}.{sid}.gpu: requires mapping with 'type'")
            count = gpu.get("count")
            if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
                raise ManifestError(f"{ctx}.{sid}.gpu: requires integer count > 0")
        specs[sid] = ShapeSpec(
            id=sid,
            description=str(entry.get("description", "")),
            machine_type=machine_type,
            vcpus=vcpus,
            memory_gb=float(mem),
            gpu=dict(gpu) if isinstance(gpu, dict) else None,
            boot_disk=_validate_boot_disk(entry.get("boot_disk"), f"{ctx}.{sid}"),
            provisioning_order=tuple(str(p) for p in prov),
            flex_start_wait_seconds=int(entry.get("flex_start_wait_seconds", 0)),
            max_run_seconds=max_run,
        )
    return ShapesConfig(shapes=specs, path=path)
