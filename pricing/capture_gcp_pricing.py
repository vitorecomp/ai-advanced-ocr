#!/usr/bin/env python3
"""Capture dated Google Cloud pricing snapshots into pricing/gcp/<YYYY-MM-DD>.yaml.

Supports two capture methods:
- public_pricing_pages (default, zero cloud credentials): parses Google Cloud's
  official public pricing pages (or cached local HTML snapshots via --html-dir).
- cloud_billing_catalog_api (requires --api-key or GCP_BILLING_API_KEY): fails
  loudly until live Billing Catalog SKU aggregation is implemented.
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import re
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PUBLIC_PRICING_URLS: dict[str, str] = {
    "pricing_acc": "https://cloud.google.com/products/compute/pricing/accelerator-optimized",
    "pricing_gp": "https://cloud.google.com/products/compute/pricing/general-purpose",
    "spot_pricing": "https://cloud.google.com/spot-vms/pricing",
    "disks_image_pricing": "https://cloud.google.com/compute/disks-image-pricing",
}

REGION_MACHINE_AVAILABILITY: dict[str, set[str]] = {
    "us-central1": {"c4-standard-16", "g2-standard-8", "g4-standard-48", "a2-highgpu-1g"},
    "southamerica-east1": {"c4-standard-16", "g4-standard-48"},
}

FLEX_START_SUPPORTED_PREFIXES = ("g2-", "g4-", "a2-", "a3-", "a4-")
FLEX_START_DISCOUNT_PREFIXES = ("g4-", "a2-", "a3-", "a4-")
DISK_LABEL_MAP: dict[str, str] = {
    "hyperdisk-balanced": "Hyperdisk Balanced provisioned space",
    "pd-balanced": "Balanced provisioned space",
}

PRICE_RE = re.compile(r"\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:/\s*1\s*(?:hour|gibibyte\s+hour))")
AF_BLOCK_RE = re.compile(
    r"AF_initDataCallback\(\{key:\s*'[^']+',\s*hash:\s*'[^']+',\s*data:(.*?), sideChannel:",
    re.S,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    p = argparse.ArgumentParser(
        description="Capture dated GCP hourly pricing into pricing/gcp/<YYYY-MM-DD>.yaml."
    )
    p.add_argument(
        "--shapes-file", type=Path, default=Path("infra/shapes.yaml"), help="Shapes YAML."
    )
    p.add_argument(
        "--regions", default="us-central1,southamerica-east1", help="Comma-separated regions."
    )
    p.add_argument("--reference-region", default="us-central1", help="Reference region.")
    p.add_argument(
        "--method",
        choices=("public_pricing_pages", "cloud_billing_catalog_api"),
        default="public_pricing_pages",
        help="Pricing source method.",
    )
    p.add_argument("--html-dir", type=Path, default=None, help="Cached pricing HTML dir.")
    p.add_argument("--api-key", default="", help="Cloud Billing Catalog API key.")
    p.add_argument(
        "--effective-date",
        default=datetime.now(UTC).strftime("%Y-%m-%d"),
        help="Effective date YYYY-MM-DD.",
    )
    p.add_argument("--output", type=Path, default=None, help="Output YAML path.")
    p.add_argument("--dry-run", action="store_true", help="Print YAML to stdout without writing.")
    return p.parse_args(argv)


def load_shapes_minimal(path: Path) -> dict[str, dict[str, Any]]:
    """Load shape machine_type and boot_disk fields from infra/shapes.yaml."""
    try:
        import yaml  # type: ignore[import-untyped]

        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return dict(data["shapes"])
    except ImportError:
        pass

    shapes: dict[str, dict[str, Any]] = {}
    cur_shape: str | None = None
    in_boot_disk = False
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        stripped = line.strip()
        if indent == 2 and stripped.endswith(":"):
            cur_shape = stripped[:-1]
            shapes[cur_shape] = {"boot_disk": {}}
            in_boot_disk = False
        elif cur_shape and indent == 4:
            in_boot_disk = stripped == "boot_disk:"
            if stripped.startswith("machine_type:"):
                shapes[cur_shape]["machine_type"] = stripped.split(":", 1)[1].strip().strip("\"'")
        elif cur_shape and in_boot_disk and indent == 6:
            key, _, val = stripped.partition(":")
            clean = val.strip().strip("\"'")
            shapes[cur_shape]["boot_disk"][key.strip()] = int(clean) if clean.isdigit() else clean
    return shapes


def _extract_cell_text(cell: Any) -> str:
    parts: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, str):
            text = re.sub(r"<[^>]+>", " ", node)
            text = re.sub(r"\s+", " ", html_lib.unescape(text)).strip()
            if text and not text.startswith("http"):
                parts.append(text)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(cell)
    return " ".join(parts)


def _parse_hourly_usd(text: str) -> float | None:
    if not text or "N/A" in text or "month" in text.lower():
        return None
    normalized = re.sub(r"\$\s*([0-9]+)\s*\.", r"$\1.", text)
    match = PRICE_RE.search(normalized)
    return float(match.group(1).replace(",", "")) if match else None


def _extract_region_tables(
    raw_html: str,
    regions: set[str],
) -> list[tuple[str, list[str], list[list[str]]]]:
    match = AF_BLOCK_RE.search(raw_html)
    if not match:
        raise ValueError("Could not locate embedded AF_initDataCallback pricing JSON.")
    payload = json.loads(match.group(1))
    tables: list[tuple[str, list[str], list[list[str]]]] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            if len(node) >= 3 and isinstance(node[2], str):
                matched_reg = next((r for r in regions if f"({r})" in node[2]), None)
                if matched_reg and isinstance(node[0], list) and isinstance(node[1], list):
                    thead, tbody = node[0], node[1]
                    hrow = (
                        thead[0][0] if (thead and isinstance(thead[0], list) and thead[0]) else []
                    )
                    hdrs = [_extract_cell_text(c) for c in hrow] if isinstance(hrow, list) else []
                    rows: list[list[str]] = []
                    for rwrap in tbody:
                        if not isinstance(rwrap, list) or not rwrap:
                            continue
                        row = rwrap[0] if isinstance(rwrap[0], list) else rwrap
                        rows.append([_extract_cell_text(c) for c in row])
                    tables.append((matched_reg, hdrs, rows))
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            for val in node.values():
                walk(val)

    walk(payload)
    return tables


def _fetch_html(name: str, html_dir: Path | None) -> str:
    if html_dir is not None:
        candidate = html_dir / f"{name}.raw"
        if not candidate.exists():
            candidate = html_dir / f"{name}.html"
        return candidate.read_text(encoding="utf-8")
    req = urllib.request.Request(PUBLIC_PRICING_URLS[name], headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _parse_compute_prices(
    raw_pages: dict[str, str],
    regions: set[str],
    machine_types: set[str],
) -> dict[str, dict[str, dict[str, float | None]]]:
    result: dict[str, dict[str, dict[str, float | None]]] = {r: {} for r in regions}
    col_map = {
        "on_demand": ("Price (USD)",),
        "flex_start": ("DWS Flex-start price",),
        "spot": ("Current Spot pricing",),
        "cud_1y": ("Compute Resource CUDs - 1 Year",),
        "cud_3y": ("Compute Resource CUDs - 3 Year",),
        "cud_flexible_1y": ("Compute Flexible CUD - 1 Year",),
        "cud_flexible_3y": ("Compute Flexible CUD - 3 Year",),
    }

    for page_key in ("pricing_acc", "pricing_gp", "spot_pricing"):
        for reg, headers, rows in _extract_region_tables(raw_pages[page_key], regions):
            for row in rows:
                if not row or row[0] not in machine_types:
                    continue
                entry = result[reg].setdefault(row[0], {})
                for header, val in zip(headers, row, strict=False):
                    price = _parse_hourly_usd(val)
                    if price is None:
                        continue
                    for tier, prefixes in col_map.items():
                        if any(header.startswith(p) for p in prefixes):
                            entry.setdefault(tier, price)
    return result


def _parse_disk_prices(raw_disk_html: str, regions: set[str]) -> dict[str, dict[str, float]]:
    disk_rates: dict[str, dict[str, float]] = {r: {} for r in regions}
    label_to_type = {v: k for k, v in DISK_LABEL_MAP.items()}
    for reg, _headers, rows in _extract_region_tables(raw_disk_html, regions):
        for row in rows:
            if len(row) < 2 or row[0] not in label_to_type:
                continue
            rate = _parse_hourly_usd(row[1])
            if rate is not None:
                disk_rates[reg].setdefault(label_to_type[row[0]], rate)
    return disk_rates


def _add_disk(val: float | None, disk_hr: float) -> float | None:
    return round(val + disk_hr, 6) if val is not None else None


def _build_region_snapshot(
    region: str,
    shapes: dict[str, dict[str, Any]],
    compute_prices: dict[str, dict[str, float | None]],
    disk_rates: dict[str, float],
) -> dict[str, Any]:
    region_out: dict[str, Any] = {}
    avail_set = REGION_MACHINE_AVAILABILITY.get(region)
    for shape_id, spec in shapes.items():
        mt = str(spec["machine_type"])
        available = (mt in avail_set) if avail_set is not None else (mt in compute_prices)
        if not available:
            region_out[shape_id] = {"available": False, "machine_type": mt, "hourly_usd": None}
            continue
        raw_tiers = compute_prices.get(mt)
        if not raw_tiers or raw_tiers.get("on_demand") is None:
            raise RuntimeError(f"Missing on-demand price for {mt} in {region}")
        disk_type = str(spec["boot_disk"]["type"])
        disk_gb = int(spec["boot_disk"]["size_gb"])
        if disk_type not in disk_rates:
            raise RuntimeError(f"Missing hourly GiB rate for disk {disk_type} in {region}")
        disk_hr = round(disk_rates[disk_type] * disk_gb, 7)

        on_demand_base = float(raw_tiers["on_demand"])
        flex_supported = mt.startswith(FLEX_START_SUPPORTED_PREFIXES)
        flex_discounted = mt.startswith(FLEX_START_DISCOUNT_PREFIXES)
        flex_base = raw_tiers.get("flex_start")
        if flex_supported and flex_base is None:
            flex_base = on_demand_base

        hourly: dict[str, float | None] = {
            "on_demand": _add_disk(on_demand_base, disk_hr),
            "flex_start": _add_disk(flex_base, disk_hr) if flex_supported else None,
            "spot": _add_disk(raw_tiers.get("spot"), disk_hr),
            "cud_1y": _add_disk(raw_tiers.get("cud_1y"), disk_hr),
            "cud_3y": _add_disk(raw_tiers.get("cud_3y"), disk_hr),
        }
        if raw_tiers.get("cud_flexible_1y") is not None:
            hourly["cud_flexible_1y"] = _add_disk(raw_tiers["cud_flexible_1y"], disk_hr)
        if raw_tiers.get("cud_flexible_3y") is not None:
            hourly["cud_flexible_3y"] = _add_disk(raw_tiers["cud_flexible_3y"], disk_hr)

        region_out[shape_id] = {
            "available": True,
            "machine_type": mt,
            "flex_start_discount_eligible": flex_discounted,
            "hourly_usd": hourly,
            "components": {
                "compute_and_gpu_on_demand_usd": round(on_demand_base, 6),
                "boot_disk_usd": round(disk_hr, 6),
            },
        }
    return region_out


def capture_from_catalog_api(api_key: str) -> None:
    """Fail loudly for unimplemented Catalog API capture (requires project credentials)."""
    if not api_key:
        raise SystemExit(
            "Error: --method cloud_billing_catalog_api requires --api-key or GCP_BILLING_API_KEY "
            "(the Cloud Billing Catalog API cannot be read without project credentials)."
        )
    raise SystemExit(
        "Error: --method cloud_billing_catalog_api is not implemented yet; "
        "use --method public_pricing_pages (requires no cloud credentials)."
    )


def _format_yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    text = str(value)
    if (
        re.search(r"[:#\[\]{}&*!|>'\"%@`\n]", text)
        or re.match(r"^\d{4}-\d{2}-\d{2}$", text)
        or text in ("", "null", "true", "false")
    ):
        return json.dumps(text)
    return text


def dump_yaml(data: Any, indent: int = 0) -> str:
    """Serialize simple nested dicts/scalars to clean, deterministic YAML."""
    lines: list[str] = []
    prefix = " " * indent
    if isinstance(data, dict):
        for key, val in data.items():
            if isinstance(val, dict) and val:
                lines.append(f"{prefix}{key}:")
                lines.append(dump_yaml(val, indent + 2))
            else:
                lines.append(f"{prefix}{key}: {_format_yaml_scalar(val)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Entry point for GCP pricing capture."""
    args = parse_args(argv)
    if args.method == "cloud_billing_catalog_api":
        capture_from_catalog_api(args.api_key or os.environ.get("GCP_BILLING_API_KEY", ""))

    regions = [r.strip() for r in args.regions.split(",") if r.strip()]
    if args.reference_region not in regions:
        raise SystemExit(f"Error: reference region {args.reference_region!r} must be in --regions.")

    shapes = load_shapes_minimal(args.shapes_file)
    machine_types = {str(s["machine_type"]) for s in shapes.values()}
    raw_pages = {key: _fetch_html(key, args.html_dir) for key in PUBLIC_PRICING_URLS}
    compute_prices = _parse_compute_prices(raw_pages, set(regions), machine_types)
    disk_rates = _parse_disk_prices(raw_pages["disks_image_pricing"], set(regions))

    doc: dict[str, Any] = {
        "schema_version": 1,
        "effective_date": args.effective_date,
        "currency": "USD",
        "reference_region": args.reference_region,
        "source": {
            "method": args.method,
            "catalog_captured_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "notes": (
                "Captured from official Google Cloud public pricing pages "
                "(accelerator-optimized, general-purpose, spot-vms, disks-image-pricing). "
                "hourly_usd includes compute + GPU + 100 GiB boot disk (baseline Hyperdisk "
                "within free 3,000 IOPS / 140 MiB/s). cud_1y/cud_3y are Compute Resource CUDs."
            ),
        },
        "regions": {
            reg: _build_region_snapshot(reg, shapes, compute_prices[reg], disk_rates[reg])
            for reg in regions
        },
    }

    yaml_text = dump_yaml(doc) + "\n"
    if args.dry_run:
        sys.stdout.write(yaml_text)
        return 0

    out_path = args.output or Path("pricing/gcp") / f"{args.effective_date}.yaml"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(yaml_text, encoding="utf-8")
    print(f"Wrote {out_path} ({len(regions)} regions, {len(shapes)} shapes).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
