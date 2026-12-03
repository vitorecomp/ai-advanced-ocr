"""Local gitignored configuration management (.bench.local.yaml and .env)."""

import os
import re
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ocrbench.constants import DEFAULT_REFERENCE_REGION, DEFAULT_REGIONS
from ocrbench.errors import ConfigError

LOCAL_CONFIG_FILENAME = ".bench.local.yaml"
ENV_FILENAME = ".env"
ENV_FILE_VAR = "OCRBENCH_ENV_FILE"
_REGION_RE = re.compile(r"^[a-z]+-[a-z]+[0-9]+$")
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_INLINE_COMMENT_RE = re.compile(r"\s+#.*$")
_DOUBLE_QUOTE_ESCAPE_RE = re.compile(r'\\(["\\nt])')
_DOUBLE_QUOTE_ESCAPES = {'"': '"', "\\": "\\", "n": "\n", "t": "\t"}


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
    zones_by_shape: dict[str, dict[str, list[str]]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize settings into a plain dictionary suitable for YAML."""
        data: dict[str, Any] = {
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
        if self.zones_by_shape:
            data["zones_by_shape"] = {
                shape_id: {reg: list(zs) for reg, zs in region_map.items()}
                for shape_id, region_map in sorted(self.zones_by_shape.items())
            }
        return data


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

    zones_by_shape_raw = raw.get("zones_by_shape") or {}
    if not isinstance(zones_by_shape_raw, dict):
        raise ConfigError(f"zones_by_shape in {path} must be a mapping")
    zones_by_shape: dict[str, dict[str, list[str]]] = {}
    for shape_id, reg_map in zones_by_shape_raw.items():
        if not isinstance(reg_map, dict):
            raise ConfigError(f"zones_by_shape[{shape_id!r}] in {path} must be a mapping")
        parsed_map: dict[str, list[str]] = {}
        for reg, zs in reg_map.items():
            if not isinstance(zs, list):
                raise ConfigError(f"zones_by_shape[{shape_id!r}][{reg!r}] in {path} must be a list")
            cleaned_zs = [str(z).strip() for z in zs if str(z).strip()]
            if cleaned_zs:
                parsed_map[str(reg).strip()] = cleaned_zs
        if parsed_map:
            zones_by_shape[str(shape_id)] = parsed_map

    return LocalConfig(
        project_id=str(raw.get("project_id", "")),
        region=str(raw.get("region", DEFAULT_REFERENCE_REGION)),
        zone=str(raw.get("zone", "us-central1-b")),
        regions=regions,
        working_bucket=str(raw.get("working_bucket", "")),
        state_bucket=str(raw.get("state_bucket", "")),
        private_datasets=private_datasets,
        zones_by_shape=zones_by_shape,
    )


def save_local_config(path: Path, config: LocalConfig) -> None:
    """Write local config YAML to path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(config.to_dict(), sort_keys=False), encoding="utf-8")


def _parse_dotenv_value(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        return _DOUBLE_QUOTE_ESCAPE_RE.sub(lambda m: _DOUBLE_QUOTE_ESCAPES[m.group(1)], val[1:-1])
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1]
    if val.startswith("#"):
        return ""
    return _INLINE_COMMENT_RE.sub("", val).strip()


def parse_dotenv(text: str, *, source: str = ENV_FILENAME) -> dict[str, str]:
    """Parse KEY=VALUE pairs from a .env file without executing shell syntax."""
    parsed: dict[str, str] = {}
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(("export ", "export\t")):
            line = line[6:].lstrip()
        if "=" not in line:
            raise ConfigError(f"Invalid line {lineno} in {source}: expected KEY=VALUE")
        key, raw_val = line.split("=", 1)
        key = key.strip()
        if not _ENV_KEY_RE.match(key):
            raise ConfigError(f"Invalid variable name {key!r} on line {lineno} in {source}")
        parsed[key] = _parse_dotenv_value(raw_val)
    return parsed


def resolve_dotenv_path(
    repo_root: Path, *, environ: Mapping[str, str] | None = None
) -> Path | None:
    """Resolve the .env file path, honoring OCRBENCH_ENV_FILE (empty string disables loading)."""
    env = os.environ if environ is None else environ
    if ENV_FILE_VAR in env:
        override = env[ENV_FILE_VAR].strip()
        return Path(override) if override else None
    return repo_root / ENV_FILENAME


def load_dotenv(
    path: Path | None, *, environ: MutableMapping[str, str] | None = None
) -> dict[str, str]:
    """Load non-empty KEY=VALUE pairs from path into environ without overriding existing values."""
    if path is None or not path.is_file():
        return {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"Failed to read env file {path}: {exc}") from exc

    parsed = parse_dotenv(text, source=str(path))
    target = os.environ if environ is None else environ
    loaded: dict[str, str] = {}
    for key, value in parsed.items():
        if value and not target.get(key):
            target[key] = value
            loaded[key] = value
    return loaded
