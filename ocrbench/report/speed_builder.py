"""Speed and multi-region cost matrix builder for ocrbench.report."""

from typing import Any

from ocrbench.constants import VALID_PRICE_TIERS
from ocrbench.cost import cost_per_1k_pages, job_cost_usd
from ocrbench.pricing import PriceFile
from ocrbench.report.features import model_display_name, model_kind
from ocrbench.report.loader import ReportInputs

_JOB_COST_PAGE_COUNTS = (1000, 10000, 100000)


def _compute_region_pricing(
    price_file: PriceFile,
    shape_id: str,
    region: str,
    pps: float | None,
    startup_seconds: float,
    valid_for_cost: bool,
) -> dict[str, Any]:
    region_shapes = price_file.regions.get(region, {})
    shape_price = region_shapes.get(shape_id)
    available = shape_price is not None and shape_price.available
    hourly_usd: dict[str, float | None] = {}
    cost_1k: dict[str, float | None] = {}
    job_costs: dict[str, dict[str, float | None]] = {str(n): {} for n in _JOB_COST_PAGE_COUNTS}

    for tier in VALID_PRICE_TIERS:
        hourly = shape_price.get_tier(tier) if (available and shape_price is not None) else None
        hourly_usd[tier] = hourly
        if valid_for_cost and hourly is not None and pps is not None and pps > 0:
            cost_1k[tier] = round(cost_per_1k_pages(hourly, pps), 4)
            for n_pages in _JOB_COST_PAGE_COUNTS:
                job_costs[str(n_pages)][tier] = round(
                    job_cost_usd(hourly, pps, n_pages, startup_seconds),
                    4,
                )
        else:
            cost_1k[tier] = None
            for n_pages in _JOB_COST_PAGE_COUNTS:
                job_costs[str(n_pages)][tier] = None

    return {
        "available": available,
        "hourly_usd": hourly_usd,
        "cost_per_1k_pages_usd": cost_1k,
        "job_costs_usd": job_costs,
    }


def build_speed_cost_matrix(
    inputs: ReportInputs,
    price_region: str,
    available_regions: list[str],
) -> list[dict[str, Any]]:
    """Build speed and multi-tier, multi-region cost rows using ocrbench.cost."""
    rows: list[dict[str, Any]] = []
    for (model_id, shape_id), res in sorted(inputs.speed_results.items()):
        summary = res.get("summary") or {}
        startup = res.get("startup") or {}
        execution = res.get("execution") or {}
        status = str(res.get("status", "finished"))
        valid = bool(summary.get("valid", False)) and status == "finished"

        pps_raw = summary.get("pages_per_second_median")
        pps = float(pps_raw) if isinstance(pps_raw, (int, float)) else None
        startup_raw = (
            startup.get("total_seconds")
            if isinstance(startup, dict) and "total_seconds" in startup
            else execution.get("startup_seconds", 0.0)
        )
        startup_seconds = float(startup_raw) if isinstance(startup_raw, (int, float)) else 0.0
        valid_for_cost = valid and pps is not None and pps > 0

        by_region = {
            reg: _compute_region_pricing(
                inputs.price_file, shape_id, reg, pps, startup_seconds, valid_for_cost
            )
            for reg in available_regions
        }
        ref_pricing = by_region[price_region]
        model_obj = inputs.models.get(model_id)
        comm_use = model_obj.license.get("commercial_use", "unknown") if model_obj else "unknown"
        shape_spec = inputs.shapes.shapes.get(shape_id)
        machine_type = (
            str(execution.get("machine_type"))
            if execution.get("machine_type")
            else (shape_spec.machine_type if shape_spec else "")
        )
        startup_bd = dict(startup) if isinstance(startup, dict) and startup else None

        rows.append(
            {
                "model": model_id,
                "model_name": model_display_name(inputs.models, model_id),
                "kind": model_kind(inputs.models, model_id),
                "commercial_use": str(comm_use),
                "shape": shape_id,
                "machine_type": machine_type,
                "status": status,
                "failure_reason": res.get("failure_reason"),
                "valid": valid,
                "best_pages_in_flight": res.get("best_pages_in_flight"),
                "pages_per_second_median": pps,
                "pages_per_second_min": summary.get("pages_per_second_min"),
                "pages_per_second_max": summary.get("pages_per_second_max"),
                "latency_p1_median_seconds": summary.get("latency_p1_median_seconds"),
                "latency_p1_p95_seconds": summary.get("latency_p1_p95_seconds"),
                "startup_seconds": round(startup_seconds, 4),
                "startup_breakdown": startup_bd,
                "peak_gpu_mem_mb": execution.get("peak_gpu_mem_mb"),
                "cpu_util_pct": execution.get("cpu_util_pct"),
                "gpu_util_pct": execution.get("gpu_util_pct"),
                "cpu_bound": bool(summary.get("cpu_bound", False)),
                "hourly_usd": ref_pricing["hourly_usd"],
                "cost_per_1k_pages_usd": ref_pricing["cost_per_1k_pages_usd"],
                "job_costs_usd": ref_pricing["job_costs_usd"],
                "by_region": by_region,
            }
        )
    return rows
