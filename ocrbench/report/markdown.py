"""Markdown report and README headline table renderers for ocrbench.report."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ocrbench.report.markdown_sections import (
    fmt_num,
    md_table,
    render_examples_section,
    render_features_section,
    render_method_section,
    render_robustness_section,
)
from ocrbench.report.validity import format_accuracy_status, is_accuracy_row_valid

_README_START = "<!-- BENCHMARK_HEADLINE_START -->"
_README_END = "<!-- BENCHMARK_HEADLINE_END -->"


def render_headline_table(data: Mapping[str, Any]) -> str:
    """Render the headline benchmark table shared by report.md and README.md."""
    lines: list[str] = []
    cov = data.get("coverage") or {}
    gate = data.get("validation_gate") or {}
    if cov.get("is_partial"):
        lines.append(
            f"> **Partial Coverage Notice:** {cov.get('models_done', 0)} of "
            f"{cov.get('models_total', 0)} configured models have complete wave "
            f"{cov.get('wave', 1)} results."
        )
        lines.append("")

    gate_status = "PASSED" if gate.get("passed") else "NOT PASSED"
    req_cnt = gate.get("required_count", 2)
    tol_pts = gate.get("tolerance_points", 1.5)
    lines.append(
        f"**Results date:** `{data.get('results_date')}` | "
        f"**Price date:** `{data.get('price_date')}` (`{data.get('price_region')}`) | "
        f"**Validation gate:** {gate_status} (>= {req_cnt} models within {tol_pts} pts)"
    )
    lines.append("")

    rows: list[list[str]] = []
    for model in data.get("models", []):
        lic = model.get("license") or {}
        hl = model.get("headline") or {}
        costs = hl.get("cost_per_1k_pages_usd") or {}
        acc_str = fmt_num(hl.get("accuracy_score"), 2)
        if hl.get("accuracy_dataset") and hl.get("accuracy_score") is not None:
            acc_str = f"{acc_str} ({hl['accuracy_dataset']})"
        rows.append(
            [
                str(model.get("name", model.get("id"))),
                str(model.get("kind", "unknown")),
                str(lic.get("spdx", "unknown")),
                str(lic.get("commercial_use", "unknown")),
                acc_str,
                str(hl.get("shape") or "—"),
                fmt_num(hl.get("pages_per_second"), 2),
                fmt_num(costs.get("on_demand"), 4, prefix="$"),
            ]
        )

    lines.append(
        md_table(
            [
                "Model",
                "Kind",
                "License",
                "Commercial Use",
                "Headline Accuracy",
                "Cheapest Shape",
                "Pages/s",
                "Cost / 1k Pages (On-Demand)",
            ],
            rows,
        )
    )
    return "\n".join(lines)


def _render_speed_cost_section(data: Mapping[str, Any]) -> str:
    lines = ["## 3. Speed and Cost by Machine Shape", ""]
    lines.append("![Throughput by Machine Shape](charts/speed_by_shape.svg)")
    lines.append("")
    matrix = data.get("speed_cost_matrix", [])
    rows: list[list[str]] = []
    for r in matrix:
        costs = r.get("cost_per_1k_pages_usd") or {}
        pps_med = fmt_num(r.get("pages_per_second_median"), 2)
        if r.get("pages_per_second_min") is not None and r.get("pages_per_second_max") is not None:
            pps_str = (
                f"{pps_med} ({fmt_num(r.get('pages_per_second_min'), 2)}-"
                f"{fmt_num(r.get('pages_per_second_max'), 2)})"
            )
        else:
            pps_str = pps_med
        lat_str = (
            f"{fmt_num(r.get('latency_p1_median_seconds'), 3)}s / "
            f"{fmt_num(r.get('latency_p1_p95_seconds'), 3)}s"
        )
        status_raw = str(r.get("status"))
        status_str = (
            "finished (invalid: >1% failed)"
            if status_raw == "finished" and not r.get("valid")
            else status_raw
        )
        rows.append(
            [
                str(r.get("model_name", r.get("model"))),
                f"{r.get('shape')} ({r.get('machine_type')})",
                status_str,
                str(r.get("best_pages_in_flight") or "—"),
                pps_str,
                lat_str,
                fmt_num(r.get("startup_seconds"), 1, suffix="s"),
                "YES" if r.get("cpu_bound") else "no",
                fmt_num(costs.get("on_demand"), 4, prefix="$"),
                fmt_num(costs.get("flex_start"), 4, prefix="$"),
                fmt_num(costs.get("spot"), 4, prefix="$"),
                fmt_num(costs.get("cud_1y"), 4, prefix="$"),
                fmt_num(costs.get("cud_3y"), 4, prefix="$"),
            ]
        )

    lines.append(
        md_table(
            [
                "Model",
                "Shape",
                "Status",
                "Best PIF",
                "Pages/s (Median / Range)",
                "Latency p1 (Med / p95)",
                "Startup",
                "CPU-Bound",
                "On-Demand / 1k",
                "Flex-Start / 1k",
                "Spot / 1k",
                "1y CUD / 1k",
                "3y CUD / 1k",
            ],
            rows,
        )
    )

    extra_regions = [
        reg for reg in data.get("available_regions", []) if reg != data.get("price_region")
    ]
    if extra_regions and matrix:
        lines.append("### Regional Cost Comparison")
        lines.append("")
        reg_rows: list[list[str]] = []
        for r in matrix:
            by_reg = r.get("by_region") or {}
            for reg in extra_regions:
                rp = by_reg.get(reg) or {}
                c = rp.get("cost_per_1k_pages_usd") or {}
                reg_rows.append(
                    [
                        str(r.get("model_name", r.get("model"))),
                        str(r.get("shape")),
                        reg,
                        "yes" if rp.get("available") else "no",
                        fmt_num(c.get("on_demand"), 4, prefix="$"),
                        fmt_num(c.get("flex_start"), 4, prefix="$"),
                        fmt_num(c.get("spot"), 4, prefix="$"),
                    ]
                )
        headers = [
            "Model",
            "Shape",
            "Region",
            "Available",
            "On-Demand / 1k",
            "Flex / 1k",
            "Spot / 1k",
        ]
        lines.append(md_table(headers, reg_rows))
    return "\n".join(lines)


def _format_attribution_line(attr: Mapping[str, Any] | None) -> str | None:
    if not isinstance(attr, Mapping):
        return None
    ds_name = str(attr.get("dataset_name") or attr.get("dataset") or "")
    lic_spdx = str(attr.get("license_spdx") or "none")
    lic_name = str(attr.get("license_name") or "").strip()
    lic_label = f"{lic_spdx} ({lic_name})" if lic_name and lic_name != lic_spdx else lic_spdx
    parts = [f"Output attribution: **{ds_name}** — License: `{lic_label}`"]
    if attr.get("license_url"):
        parts.append(f"License URL: `{attr['license_url']}`")
    if attr.get("source_url"):
        parts.append(f"Source: `{attr['source_url']}`")
    return " | ".join(parts)


def _render_accuracy_section(data: Mapping[str, Any]) -> str:
    lines = ["## 4. Accuracy by Dataset", ""]
    datasets_map = data.get("accuracy_by_dataset") or {}
    if not datasets_map:
        lines.append("_No accuracy results recorded yet._\n")
        return "\n".join(lines)

    for ds_id, block in datasets_map.items():
        lines.append(f"### {block.get('name', ds_id)} (`{ds_id}` v{block.get('version', '')})")
        lines.append("")
        dir_label = "higher is better" if block.get("higher_is_better", True) else "lower is better"
        lines.append(f"Headline metric: `{block.get('headline_metric', 'overall')}` ({dir_label})")
        attr_line = _format_attribution_line(block.get("attribution"))
        if attr_line:
            lines.append("")
            lines.append(attr_line)
        lines.append("")
        rows: list[list[str]] = []
        doc_rows: list[list[str]] = []
        for res in block.get("results", []):
            pages = res.get("pages") or {}
            metrics = res.get("metrics") or {}
            extra_m = ", ".join(
                f"{k}={fmt_num(v, 2) if isinstance(v, float) else v}"
                for k, v in sorted(metrics.items())
            )
            rows.append(
                [
                    str(res.get("model_name", res.get("model"))),
                    format_accuracy_status(res),
                    fmt_num(res.get("overall"), 2),
                    extra_m or "—",
                    f"{pages.get('succeeded', 0)}/{pages.get('total', 0)}",
                ]
            )
            if not is_accuracy_row_valid(res):
                continue
            for dtype, dval in sorted((res.get("by_doc_type") or {}).items()):
                summary = (
                    ", ".join(f"{k}={v}" for k, v in sorted(dval.items()))
                    if isinstance(dval, Mapping)
                    else str(dval)
                )
                doc_rows.append([str(res.get("model_name", res.get("model"))), str(dtype), summary])
        lines.append(md_table(["Model", "Status", "Overall", "Metrics", "Pages (OK/Total)"], rows))
        if doc_rows:
            lines.append("#### Breakdown by Document Type")
            lines.append("")
            lines.append(md_table(["Model", "Doc Type", "Metrics"], doc_rows))
    return "\n".join(lines)


def render_markdown_report(data: Mapping[str, Any]) -> str:
    """Render the complete 8-section Markdown report purely from canonical data.json."""
    sections = [
        "# OCR Benchmark Report\n",
        "## 1. Headline Table\n",
        render_headline_table(data),
        "## 2. Main Cost-vs-Accuracy Chart\n",
        "![Cost vs. Accuracy](charts/cost_vs_accuracy.svg)\n",
        _render_speed_cost_section(data),
        _render_accuracy_section(data),
        render_features_section(data),
        render_robustness_section(data),
        render_examples_section(data),
        render_method_section(data),
    ]
    return "\n\n".join(s.strip("\n") for s in sections) + "\n"


def update_readme_headline(readme_path: Path, data: Mapping[str, Any]) -> None:
    """Update only the benchmark headline section in README.md cleanly."""
    if not readme_path.is_file():
        return
    original = readme_path.read_text(encoding="utf-8")
    block = "\n".join(
        [
            _README_START,
            "## Benchmark Headline",
            "",
            render_headline_table(data).rstrip("\n"),
            "",
            (
                "See the [full benchmark report](reports/latest/report.md) for speed, "
                "cost by shape, accuracy breakdowns, features, and methodology."
            ),
            _README_END,
        ]
    )
    if _README_START in original and _README_END in original:
        before, rest = original.split(_README_START, 1)
        _, after = rest.split(_README_END, 1)
        updated = before + block + after
    elif "## 🧭 Quick Navigation" in original:
        nav_heading = "## 🧭 Quick Navigation"
        updated = original.replace(nav_heading, block + "\n\n---\n\n" + nav_heading, 1)
    else:
        updated = original.rstrip("\n") + "\n\n" + block + "\n"
    readme_path.write_text(updated, encoding="utf-8")
