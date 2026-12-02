"""Local gitignored configuration management (.bench.local.yaml)."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ocrbench.constants import DEFAULT_REFERENCE_REGION, DEFAULT_REGIONS
from ocrbench.errors import ConfigError

LOCAL_CONFIG_FILENAME = ".bench.local.yaml"
_REGION_RE = re.compile(r"^[a-z]+-[a-z]+[0-9]+$")


def parse_regions(raw: str | Sequence[str], *, label: str = "regions") -> list[str]:
    """Parse comma-separated and/or repeated GCP region values into deduplicated order."""
    tokens: list[str] = []
    if isinstance(raw, str):
        tokens.extend(part.strip() for part in raw.split(","))
    elif isinstance(raw, Sequence):
        for item in raw:
            if not isinstance(item, str):
                raise ConfigError(f"{label} entries must be strings, got {item!r}")
            tokens.extend(part.strip() for part in item.split(","))
    else:
        raise ConfigError(f"{label} must be a region string or list of region strings")

    if not tokens or any(not tok for tok in tokens):
        raise ConfigError(f"{label} must contain non-empty GCP region names")
    deduped: list[str] = []
    for tok in tokens:
        if not _REGION_RE.match(tok):
            raise ConfigError(f"Invalid GCP region {tok!r} in {label} (expected e.g. us-central1)")
        if tok not in deduped:
            deduped.append(tok)
    return deduped


@dataclass(frozen=True)
class PrivateDatasetRef:
    """Runtime reference to a private dataset stored outside the public repository."""

    name: str
    manifest: str
    bucket_uri: str = ""


@dataclass
class LocalConfig:
    """User-local benchmark settings stored in .bench.local.yaml (never committed)."""

    project_id: str = ""
    region: str = DEFAULT_REFERENCE_REGION
    zone: str = "us-central1-b"
    regions: list[str] = field(default_factory=lambda: list(DEFAULT_REGIONS))
    working_bucket: str = ""
    state_bucket: str = ""
    private_datasets: dict[str, PrivateDatasetRef] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize settings into a plain dictionary suitable for YAML."""
        return {
            "project_id": self.project_id,
            "region": self.region,
            "zone": self.zone,
            "regions": list(self.regions),
            "working_bucket": self.working_bucket,
            "state_bucket": self.state_bucket,
            "private_datasets": {
                name: {
                    "manifest": ref.manifest,
                    "bucket_uri": ref.bucket_uri,
                }
                for name, ref in sorted(self.private_datasets.items())
            },
        }


def default_config_path(repo_root: Path) -> Path:
    """Return the default path to .bench.local.yaml inside repo_root."""
    return repo_root / LOCAL_CONFIG_FILENAME


def load_local_config(path: Path) -> LocalConfig:
    """Load local config from YAML, returning defaults if the file does not exist."""
    if not path.exists():
        return LocalConfig()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"Failed to read local config {path}: {exc}") from exc

    if raw is None:
        return LocalConfig()
    if not isinstance(raw, dict):
        raise ConfigError(f"Local config {path} must be a YAML mapping")

    private_raw = raw.get("private_datasets") or {}
    if not isinstance(private_raw, dict):
        raise ConfigError(f"private_datasets in {path} must be a mapping")

    private_datasets: dict[str, PrivateDatasetRef] = {}
    for name, entry in private_raw.items():
        if not isinstance(entry, dict) or not entry.get("manifest"):
            raise ConfigError(f"Private dataset {name!r} in {path} requires 'manifest'")
        private_datasets[str(name)] = PrivateDatasetRef(
            name=str(name),
            manifest=str(entry["manifest"]),
            bucket_uri=str(entry.get("bucket_uri", "")),
        )

    regions_raw = raw.get("regions")
    if regions_raw is None:
        regions = list(DEFAULT_REGIONS)
    else:
        if not isinstance(regions_raw, list):
            raise ConfigError(f"regions in {path} must be a list of GCP region names")
        regions = parse_regions(regions_raw, label=f"regions in {path}")

    return LocalConfig(
        project_id=str(raw.get("project_id", "")),
        region=str(raw.get("region", DEFAULT_REFERENCE_REGION)),
        zone=str(raw.get("zone", "us-central1-b")),
        regions=regions,
        working_bucket=str(raw.get("working_bucket", "")),
        state_bucket=str(raw.get("state_bucket", "")),
        private_datasets=private_datasets,
    )


def save_local_config(path: Path, config: LocalConfig) -> None:
    """Write local config YAML to path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(config.to_dict(), sort_keys=False), encoding="utf-8")
