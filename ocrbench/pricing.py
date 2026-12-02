"""GCP dated price file parsing and lookup."""

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from ocrbench.constants import DEFAULT_REFERENCE_REGION, SCHEMA_VERSION, VALID_PRICE_TIERS
from ocrbench.errors import ManifestError

_OPTIONAL_EXTRA_TIERS = ("cud_flexible_1y", "cud_flexible_3y")


@dataclass(frozen=True)
class ShapePrice:
    """Hourly pricing in USD (compute + GPU + boot disk) for one shape in one region."""

    shape: str
    available: bool
    machine_type: str
    hourly_usd: dict[str, float | None] | None
    components: dict[str, float] | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def get_tier(self, tier: str) -> float | None:
        """Return hourly USD price for the requested pricing tier."""
        allowed = VALID_PRICE_TIERS + _OPTIONAL_EXTRA_TIERS
        if tier not in allowed:
            raise ManifestError(f"Unknown price tier {tier!r}; expected one of {allowed}")
        if self.hourly_usd is None:
            return None
        return self.hourly_usd.get(tier)


@dataclass(frozen=True)
class PriceFile:
    """Parsed pricing/gcp/<YYYY-MM-DD>.yaml catalog snapshot."""

    effective_date: str
    currency: str
    reference_region: str
    source: dict[str, Any]
    regions: dict[str, dict[str, ShapePrice]]
    path: Path | None = None

    def get_shape_price(self, shape: str, region: str | None = None) -> ShapePrice:
        """Return ShapePrice for (region, shape), defaulting to reference_region."""
        target_region = region or self.reference_region
        if target_region not in self.regions:
            raise ManifestError(f"Region {target_region!r} missing from price file {self.path}")
        region_shapes = self.regions[target_region]
        if shape not in region_shapes:
            raise ManifestError(
                f"Shape {shape!r} missing in region {target_region!r} of {self.path}"
            )
        return region_shapes[shape]

    def get_hourly_usd(
        self,
        shape: str,
        region: str | None = None,
        tier: str = "on_demand",
    ) -> float | None:
        """Return hourly USD price for (region, shape, tier), or None if unavailable."""
        entry = self.get_shape_price(shape, region=region)
        if not entry.available:
            return None
        return entry.get_tier(tier)


def _parse_optional_price(value: Any, label: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ManifestError(f"{label} must be a non-negative number or null, got {value!r}")
    return float(value)


def _parse_shape_price(shape: str, raw: Any, context: str) -> ShapePrice:
    if not isinstance(raw, dict):
        raise ManifestError(f"{context} shape {shape!r} must be a mapping")
    available = raw.get("available")
    if not isinstance(available, bool):
        raise ManifestError(f"{context} shape {shape!r} requires boolean 'available'")
    machine_type = raw.get("machine_type", "")
    if not isinstance(machine_type, str) or (available and not machine_type):
        raise ManifestError(f"{context} shape {shape!r} requires string 'machine_type'")

    hourly_raw = raw.get("hourly_usd")
    hourly_usd: dict[str, float | None] | None = None
    if hourly_raw is None:
        if available:
            raise ManifestError(f"{context} available shape {shape!r} requires 'hourly_usd'")
    else:
        if not isinstance(hourly_raw, dict):
            raise ManifestError(f"{context} shape {shape!r} 'hourly_usd' must be mapping or null")
        hourly_usd = {}
        for tier in VALID_PRICE_TIERS + _OPTIONAL_EXTRA_TIERS:
            if tier in VALID_PRICE_TIERS or tier in hourly_raw:
                hourly_usd[tier] = _parse_optional_price(
                    hourly_raw.get(tier), f"{context}.{shape}.hourly_usd.{tier}"
                )
        if available and hourly_usd.get("on_demand") is None:
            raise ManifestError(f"{context} available shape {shape!r} requires 'on_demand' price")

    components_raw = raw.get("components")
    components: dict[str, float] | None = None
    if components_raw is not None:
        if not isinstance(components_raw, dict):
            raise ManifestError(f"{context} shape {shape!r} 'components' must be a mapping")
        components = {}
        for k, v in components_raw.items():
            parsed = _parse_optional_price(v, f"{context}.{shape}.components.{k}")
            if parsed is None:
                raise ManifestError(f"{context}.{shape}.components.{k} cannot be null")
            components[str(k)] = parsed

    extra = {
        k: v
        for k, v in raw.items()
        if k not in {"available", "machine_type", "hourly_usd", "components"}
    }
    return ShapePrice(
        shape=shape,
        available=available,
        machine_type=machine_type,
        hourly_usd=hourly_usd,
        components=components,
        extra=extra,
    )


def load_price_file(path: Path) -> PriceFile:
    """Load and validate a dated GCP price YAML file."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ManifestError(f"Failed to read price file {path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ManifestError(f"Price file {path} must be a YAML mapping")
    if raw.get("schema_version") != SCHEMA_VERSION:
        raise ManifestError(f"Price file {path} requires schema_version={SCHEMA_VERSION}")

    eff_raw = raw.get("effective_date")
    eff_str = eff_raw.isoformat() if isinstance(eff_raw, date) else str(eff_raw or "")
    try:
        date.fromisoformat(eff_str)
    except ValueError as exc:
        raise ManifestError(f"Price file {path} invalid effective_date {eff_raw!r}") from exc

    currency = raw.get("currency")
    if currency != "USD":
        raise ManifestError(f"Price file {path} requires currency='USD', got {currency!r}")

    ref_region = str(raw.get("reference_region") or DEFAULT_REFERENCE_REGION)
    source = raw.get("source") or {}
    if not isinstance(source, dict):
        raise ManifestError(f"Price file {path} 'source' must be a mapping")

    regions_raw = raw.get("regions")
    if not isinstance(regions_raw, dict) or not regions_raw:
        raise ManifestError(f"Price file {path} requires non-empty 'regions' mapping")

    regions: dict[str, dict[str, ShapePrice]] = {}
    for region_name, shapes_map in regions_raw.items():
        if not isinstance(shapes_map, dict):
            raise ManifestError(f"Price file {path} region {region_name!r} must be a mapping")
        regions[str(region_name)] = {
            str(shape_id): _parse_shape_price(
                str(shape_id), entry, f"{path.name}.regions.{region_name}"
            )
            for shape_id, entry in shapes_map.items()
        }

    if ref_region not in regions:
        raise ManifestError(f"Price file {path} missing reference_region {ref_region!r}")

    return PriceFile(
        effective_date=eff_str,
        currency=currency,
        reference_region=ref_region,
        source=dict(source),
        regions=regions,
        path=path,
    )


def find_latest_price_file(pricing_dir: Path) -> Path:
    """Return the latest YYYY-MM-DD.yaml price file under pricing_dir."""
    if not pricing_dir.is_dir():
        raise ManifestError(f"Pricing directory does not exist: {pricing_dir}")
    candidates = sorted(p for p in pricing_dir.glob("*.yaml") if p.is_file())
    if not candidates:
        raise ManifestError(f"No price YAML files found under {pricing_dir}")
    return candidates[-1]
