"""HTML renderers for Overview (index.html) and Cost Calculator (calculator.html)."""

from collections.abc import Mapping
from typing import Any

from ocrbench.constants import SECONDS_PER_HOUR, VALID_MODEL_KINDS, VALID_PRICE_TIERS
from ocrbench.cost import cost_per_1k_pages, estimate_job_seconds, job_cost_usd
from ocrbench.site.render_common import (
    KIND_LABELS,
    TIER_LABELS,
    as_mapping,
    badge,
    commercial_badge,
    fmt_num,
    fmt_usd,
    tier_options_html,
)
from ocrbench.site.security import esc, safe_model_slug

DEFAULT_CALC_PAGES = 10_000


def _collect_shapes(data: Mapping[str, Any]) -> list[str]:
    shapes: set[str] = set()
    for row in data.get("speed_cost_matrix", []):
        if isinstance(row, Mapping) and row.get("shape"):
            shapes.add(str(row["shape"]))
    for model in data.get("models", []):
        if not isinstance(model, Mapping):
            continue
        head = model.get("headline")
        if isinstance(head, Mapping) and head.get("shape"):
            shapes.add(str(head["shape"]))
    return sorted(shapes)


def _render_validation_summary(data: Mapping[str, Any]) -> str:
    gate = data.get("validation_gate")
    if not isinstance(gate, Mapping):
        return ""
    passed = bool(gate.get("passed"))
    checks = gate.get("checks") or []
    req = gate.get("required_count", 2)
    tol = gate.get("tolerance_points", 1.5)
    pill = (
        badge("Validation gate: passed", "ok")
        if passed
        else badge("Validation gate: pending", "warn")
    )
    return (
        '<div class="summary-strip">'
        f"{pill} "
        f'<span class="muted">({esc(len(checks))} check(s); requires &ge; {esc(req)} '
        f"within &plusmn;{esc(tol)} pts)</span>"
        "</div>"
    )


def _headline_rows_html(data: Mapping[str, Any]) -> str:
    rows: list[str] = []
    for model in data.get("models", []):
        if not isinstance(model, Mapping):
            continue
        mid = str(model.get("id", ""))
        slug = safe_model_slug(mid)
        name = str(model.get("name", mid))
        kind = str(model.get("kind", ""))
        lic = as_mapping(model.get("license"))
        comm = str(lic.get("commercial_use", "unknown"))
        spdx = str(lic.get("spdx", ""))
        head = as_mapping(model.get("headline"))
        shape = str(head.get("shape") or "—")
        pps = head.get("pages_per_second")
        acc = head.get("accuracy_score")
        acc_ds = head.get("accuracy_dataset")
        c1k_map = as_mapping(head.get("cost_per_1k_pages_usd"))
        c1k = c1k_map.get("on_demand")
        cpu_tag = f" {badge('CPU-bound', 'warn')}" if head.get("cpu_bound") else ""
        acc_label = fmt_num(acc, 2) + (
            f' <span class="muted">({esc(acc_ds)})</span>' if acc_ds else ""
        )

        rows.append(
            f'<tr data-model="{esc(mid)}" data-kind="{esc(kind)}" '
            f'data-commercial="{esc(comm)}" data-shape="{esc(shape)}">'
            f'<td><a href="./models/{esc(slug)}.html">{esc(name)}</a></td>'
            f"<td>{esc(KIND_LABELS.get(kind, kind))}</td>"
            f"<td>{esc(spdx)} {commercial_badge(comm)}</td>"
            f"<td><code>{esc(shape)}</code>{cpu_tag}</td>"
            f'<td class="num" data-col="accuracy">{acc_label}</td>'
            f'<td class="num" data-col="speed">{esc(fmt_num(pps, 2))}</td>'
            f'<td class="num" data-col="cost">{esc(fmt_usd(c1k, 4))}</td>'
            "</tr>"
        )
    if not rows:
        return '<tr><td colspan="7" class="empty-cell">No model results available.</td></tr>'
    return "\n".join(rows)


def render_overview_page(data: Mapping[str, Any]) -> str:
    """Render Overview (index.html) with filters, price tier switcher, chart, and table."""
    shapes = _collect_shapes(data)
    kind_opts = "".join(
        f'<option value="{esc(k)}">{esc(KIND_LABELS.get(k, k))}</option>' for k in VALID_MODEL_KINDS
    )
    shape_opts = "".join(f'<option value="{esc(s)}">{esc(s)}</option>' for s in shapes)

    controls = (
        '<section class="card" aria-label="Filters and pricing controls">'
        '<div class="controls-grid">'
        '<div class="control">'
        '<label for="overview-tier">Price tier</label>'
        f'<select id="overview-tier">{tier_options_html("on_demand")}</select>'
        "</div>"
        '<div class="control">'
        '<label for="filter-kind">Model kind</label>'
        f'<select id="filter-kind"><option value="">All kinds</option>{kind_opts}</select>'
        "</div>"
        '<div class="control">'
        '<label for="filter-commercial">License</label>'
        '<select id="filter-commercial">'
        '<option value="">All licenses</option>'
        '<option value="yes">Commercial: yes</option>'
        '<option value="restricted">Commercial: restricted</option>'
        '<option value="no">Commercial: no</option>'
        "</select>"
        "</div>"
        '<div class="control">'
        '<label for="filter-shape">Machine shape</label>'
        f'<select id="filter-shape"><option value="">All shapes</option>{shape_opts}</select>'
        "</div>"
        "</div>"
        f"{_render_validation_summary(data)}"
        "</section>"
    )

    chart_section = (
        '<section class="card" aria-labelledby="chart-heading">'
        '<div class="section-head">'
        '<h2 id="chart-heading">Cost vs. Accuracy</h2>'
        '<p class="muted">Lower cost per 1,000 pages and higher accuracy are better. '
        "Hover or focus any point for details; the table below has the same numbers.</p>"
        "</div>"
        '<div id="cost-accuracy-chart" class="chart-box" role="region" '
        'aria-label="Cost versus accuracy scatter plot"></div>'
        '<div id="chart-detail" class="chart-detail" aria-live="polite">'
        "Select or hover a model point to inspect version, machine shape, and speed."
        "</div>"
        "</section>"
    )

    sort_headers = (
        ("model", "Model"),
        ("kind", "Kind"),
        ("license", "License"),
        ("shape", "Cheapest Shape"),
        ("accuracy", "Accuracy"),
        ("speed", "Speed (p/s)"),
        ("cost", "Cost / 1k pages"),
    )
    ths = "".join(
        f'<th scope="col" aria-sort="none">'
        f'<button type="button" class="sort-btn" data-sort-key="{esc(key)}">{esc(label)}</button>'
        "</th>"
        for key, label in sort_headers
    )

    table_section = (
        '<section class="card" aria-labelledby="headline-heading">'
        '<h2 id="headline-heading">Headline Comparison</h2>'
        '<p class="muted" id="overview-count"></p>'
        '<div class="table-wrap">'
        '<table id="headline-table">'
        f"<thead><tr>{ths}</tr></thead>"
        f'<tbody id="headline-tbody">{_headline_rows_html(data)}</tbody>'
        "</table></div>"
        "</section>"
    )

    return (
        "<h1>OCR Benchmark Overview</h1>"
        '<p class="lead">Reproducible cost per 1,000 pages, throughput, and accuracy '
        "for open OCR models on Google Cloud.</p>"
        f"{controls}{chart_section}{table_section}"
    )


def render_calculator_page(data: Mapping[str, Any]) -> str:
    """Render Cost Calculator (calculator.html) with precomputed baseline and live JS form."""
    shapes = _collect_shapes(data)
    shape_opts = "".join(f'<option value="{esc(s)}">{esc(s)}</option>' for s in shapes)

    rows: list[str] = []
    for entry in data.get("speed_cost_matrix", []):
        if not isinstance(entry, Mapping):
            continue
        if entry.get("status") != "finished" or entry.get("valid") is False:
            continue
        pps = entry.get("pages_per_second_median")
        if not isinstance(pps, (int, float)) or pps <= 0:
            continue
        startup = float(entry.get("startup_seconds") or 0.0)
        hourly_map = entry.get("hourly_usd") or {}
        hourly = hourly_map.get("on_demand") if isinstance(hourly_map, Mapping) else None
        if isinstance(hourly, (int, float)) and hourly >= 0:
            c1k = cost_per_1k_pages(float(hourly), float(pps))
            jcost = job_cost_usd(float(hourly), float(pps), DEFAULT_CALC_PAGES, startup)
            hours = estimate_job_seconds(float(pps), DEFAULT_CALC_PAGES, startup) / SECONDS_PER_HOUR
        else:
            c1k = None
            jcost = None
            hours = estimate_job_seconds(float(pps), DEFAULT_CALC_PAGES, startup) / SECONDS_PER_HOUR

        mid = str(entry.get("model", ""))
        slug = safe_model_slug(mid)
        name = str(entry.get("model_name", mid))
        shape = str(entry.get("shape", ""))
        rows.append(
            f'<tr data-model="{esc(mid)}" data-shape="{esc(shape)}">'
            f'<td><a href="./models/{esc(slug)}.html">{esc(name)}</a></td>'
            f"<td><code>{esc(shape)}</code></td>"
            f'<td class="num">{esc(fmt_num(pps, 2))}</td>'
            f'<td class="num">{esc(fmt_num(startup, 1, "s"))}</td>'
            f'<td class="num" data-col="hourly">{esc(fmt_usd(hourly, 4))}</td>'
            f'<td class="num" data-col="c1k">{esc(fmt_usd(c1k, 4))}</td>'
            f'<td class="num" data-col="hours">{esc(fmt_num(hours, 3, " h"))}</td>'
            f'<td class="num" data-col="job-cost">{esc(fmt_usd(jcost, 4))}</td>'
            "</tr>"
        )

    empty_calc = (
        '<tr><td colspan="8" class="empty-cell">No measured speed entries available yet.</td></tr>'
    )
    tbody = "\n".join(rows) if rows else empty_calc

    tier_note = ", ".join(TIER_LABELS[t] for t in VALID_PRICE_TIERS)
    return (
        "<h1>Cost Calculator</h1>"
        '<p class="lead">Estimate total machine-hours and job cost for <code>N</code> pages '
        "using <code>hourly_price * (startup_seconds + N / pages_per_second) / 3600</code>.</p>"
        '<section class="card" aria-label="Calculator inputs">'
        '<div class="controls-grid">'
        '<div class="control">'
        '<label for="calc-pages">Page count (N)</label>'
        f'<input id="calc-pages" type="number" min="0" step="100" value="{DEFAULT_CALC_PAGES}">'
        "</div>"
        '<div class="control">'
        '<label for="calc-tier">Price tier</label>'
        f'<select id="calc-tier">{tier_options_html("on_demand")}</select>'
        "</div>"
        '<div class="control">'
        '<label for="calc-shape">Machine shape</label>'
        f'<select id="calc-shape"><option value="">All shapes</option>{shape_opts}</select>'
        "</div>"
        "</div>"
        f'<p class="muted" id="calc-status">Showing baseline for {DEFAULT_CALC_PAGES:,} pages '
        f"at On-demand prices (available tiers: {esc(tier_note)}).</p>"
        "</section>"
        '<section class="card" aria-labelledby="calc-table-heading">'
        '<h2 id="calc-table-heading">Estimated Cost &amp; Machine-Hours</h2>'
        '<div class="table-wrap"><table id="calc-table">'
        "<thead><tr>"
        '<th scope="col">Model</th><th scope="col">Shape</th>'
        '<th scope="col">Speed (p/s)</th><th scope="col">Startup</th>'
        '<th scope="col">Hourly USD</th><th scope="col">Cost / 1k pages</th>'
        '<th scope="col">Machine-hours</th><th scope="col">Job cost</th>'
        "</tr></thead>"
        f'<tbody id="calc-tbody">{tbody}</tbody>'
        "</table></div>"
        "</section>"
    )
