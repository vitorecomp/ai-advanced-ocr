"""Report data loading, validation, and CSV export helpers."""

import csv
import io
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ocrbench.constants import VALID_PRICE_TIERS
from ocrbench.errors import ValidationError
from ocrbench.report.validity import format_accuracy_status

_REQUIRED_TOP_LEVEL = (
    "schema_version",
    "results_date",
    "price_date",
    "price_region",
    "coverage",
    "validation_gate",
    "models",
    "speed_cost_matrix",
    "accuracy_by_dataset",
    "features",
    "robustness",
    "examples",
    "method",
)

CSV_COLUMNS = (
    "record_type",
    "model",
    "model_name",
    "kind",
    "commercial_use",
    "shape",
    "machine_type",
    "dataset",
    "dataset_version",
    "status",
    "overall_score",
    "headline_metric",
    "pages_per_second",
    "latency_p1_median_s",
    "latency_p1_p95_s",
    "startup_seconds",
    "cpu_bound",
    "hourly_on_demand_usd",
    "cost_per_1k_on_demand_usd",
    "cost_per_1k_flex_start_usd",
    "cost_per_1k_spot_usd",
    "cost_per_1k_cud_1y_usd",
    "cost_per_1k_cud_3y_usd",
    "results_date",
    "price_date",
    "price_region",
)


def load_report_data(data_json_path: Path) -> dict[str, Any]:
    """Load and validate canonical report data.json."""
    if not data_json_path.is_file():
        raise ValidationError(f"Report data.json not found: {data_json_path}")
    try:
        raw = json.loads(data_json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"Failed to parse {data_json_path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValidationError(f"Report data {data_json_path} must be a JSON object")
    for key in _REQUIRED_TOP_LEVEL:
        if key not in raw:
            raise ValidationError(f"Report data {data_json_path} missing top-level key {key!r}")
    if not isinstance(raw["models"], list):
        raise ValidationError("Report data 'models' must be a list")
    if not isinstance(raw["speed_cost_matrix"], list):
        raise ValidationError("Report data 'speed_cost_matrix' must be a list")
    if not isinstance(raw["accuracy_by_dataset"], Mapping):
        raise ValidationError("Report data 'accuracy_by_dataset' must be a mapping")
    return raw


def _csv_val(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    return str(val)


def _tier_map(obj: Any, key: str) -> dict[str, Any]:
    val = obj.get(key) if isinstance(obj, Mapping) else None
    return dict(val) if isinstance(val, Mapping) else {}


def _empty_csv_row(record_type: str, rdate: str, pdate: str, pregion: str) -> dict[str, str]:
    row = {col: "" for col in CSV_COLUMNS}
    row["record_type"] = record_type
    row["results_date"] = rdate
    row["price_date"] = pdate
    row["price_region"] = pregion
    return row


def _append_headline_rows(
    rows: list[dict[str, str]],
    data: Mapping[str, Any],
    rdate: str,
    pdate: str,
    pregion: str,
) -> dict[str, Mapping[str, Any]]:
    models_by_id: dict[str, Mapping[str, Any]] = {}
    for model in data.get("models", []):
        if not isinstance(model, Mapping):
            continue
        mid = str(model.get("id", ""))
        models_by_id[mid] = model
        head = model.get("headline")
        if not isinstance(head, Mapping):
            continue
        lic = model.get("license") or {}
        hourly = _tier_map(head, "hourly_usd")
        c1k = _tier_map(head, "cost_per_1k_pages_usd")
        row = _empty_csv_row("headline", rdate, pdate, pregion)
        row.update(
            {
                "model": mid,
                "model_name": _csv_val(model.get("name")),
                "kind": _csv_val(model.get("kind")),
                "commercial_use": _csv_val(lic.get("commercial_use")),
                "shape": _csv_val(head.get("shape")),
                "machine_type": _csv_val(head.get("machine_type")),
                "dataset": _csv_val(head.get("accuracy_dataset")),
                "status": "finished",
                "overall_score": _csv_val(head.get("accuracy_score")),
                "pages_per_second": _csv_val(head.get("pages_per_second")),
                "startup_seconds": _csv_val(head.get("startup_seconds")),
                "cpu_bound": _csv_val(head.get("cpu_bound")),
                "hourly_on_demand_usd": _csv_val(hourly.get("on_demand")),
                **{
                    f"cost_per_1k_{tier}_usd": _csv_val(c1k.get(tier)) for tier in VALID_PRICE_TIERS
                },
            }
        )
        rows.append(row)
    return models_by_id


def _append_speed_rows(
    rows: list[dict[str, str]],
    data: Mapping[str, Any],
    rdate: str,
    pdate: str,
    pregion: str,
) -> None:
    for entry in data.get("speed_cost_matrix", []):
        if not isinstance(entry, Mapping):
            continue
        hourly = _tier_map(entry, "hourly_usd")
        c1k = _tier_map(entry, "cost_per_1k_pages_usd")
        row = _empty_csv_row("speed_cost", rdate, pdate, pregion)
        row.update(
            {
                "model": _csv_val(entry.get("model")),
                "model_name": _csv_val(entry.get("model_name")),
                "kind": _csv_val(entry.get("kind")),
                "commercial_use": _csv_val(entry.get("commercial_use")),
                "shape": _csv_val(entry.get("shape")),
                "machine_type": _csv_val(entry.get("machine_type")),
                "status": _csv_val(entry.get("status")),
                "pages_per_second": _csv_val(entry.get("pages_per_second_median")),
                "latency_p1_median_s": _csv_val(entry.get("latency_p1_median_seconds")),
                "latency_p1_p95_s": _csv_val(entry.get("latency_p1_p95_seconds")),
                "startup_seconds": _csv_val(entry.get("startup_seconds")),
                "cpu_bound": _csv_val(entry.get("cpu_bound")),
                "hourly_on_demand_usd": _csv_val(hourly.get("on_demand")),
                **{
                    f"cost_per_1k_{tier}_usd": _csv_val(c1k.get(tier)) for tier in VALID_PRICE_TIERS
                },
            }
        )
        rows.append(row)


def _append_accuracy_rows(
    rows: list[dict[str, str]],
    data: Mapping[str, Any],
    models_by_id: Mapping[str, Mapping[str, Any]],
    rdate: str,
    pdate: str,
    pregion: str,
) -> None:
    acc_map = data.get("accuracy_by_dataset", {})
    for ds_id in sorted(acc_map.keys()):
        ds = acc_map[ds_id]
        if not isinstance(ds, Mapping):
            continue
        for res in ds.get("results", []):
            if not isinstance(res, Mapping):
                continue
            mid = str(res.get("model", ""))
            model_info = models_by_id.get(mid, {})
            lic = model_info.get("license") or {}
            row = _empty_csv_row("accuracy", rdate, pdate, pregion)
            row.update(
                {
                    "model": mid,
                    "model_name": _csv_val(res.get("model_name") or model_info.get("name")),
                    "kind": _csv_val(model_info.get("kind")),
                    "commercial_use": _csv_val(lic.get("commercial_use")),
                    "dataset": _csv_val(ds.get("id", ds_id)),
                    "dataset_version": _csv_val(ds.get("version")),
                    "status": _csv_val(format_accuracy_status(res)),
                    "overall_score": _csv_val(res.get("overall")),
                    "headline_metric": _csv_val(ds.get("headline_metric")),
                }
            )
            rows.append(row)


def build_results_csv(data: Mapping[str, Any]) -> str:
    """Build deterministic CSV rows covering headline, speed_cost, and accuracy results."""
    rdate = _csv_val(data.get("results_date"))
    pdate = _csv_val(data.get("price_date"))
    pregion = _csv_val(data.get("price_region"))
    rows: list[dict[str, str]] = []
    models_by_id = _append_headline_rows(rows, data, rdate, pdate, pregion)
    _append_speed_rows(rows, data, rdate, pdate, pregion)
    _append_accuracy_rows(rows, data, models_by_id, rdate, pdate, pregion)

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(CSV_COLUMNS), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()
