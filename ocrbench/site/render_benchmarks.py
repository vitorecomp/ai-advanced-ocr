"""HTML renderers for Speed & Cost, Accuracy (+ Robustness/Examples), and Features."""

from collections.abc import Mapping
from typing import Any

from ocrbench.constants import VALID_PRICE_TIERS
from ocrbench.report.validity import format_accuracy_invalid_label, is_accuracy_row_valid
from ocrbench.site.render_common import (
    TIER_LABELS,
    as_mapping,
    badge,
    fmt_int,
    fmt_num,
    fmt_usd,
    provenance_badge,
    render_link,
    render_table,
)
from ocrbench.site.security import esc, safe_model_slug


def render_speed_page(data: Mapping[str, Any]) -> str:
    """Render Speed & Cost by machine shape (speed.html)."""
    headers = [
        "Model",
        "Shape",
        "Machine Type",
        "Status",
        "Best PIF",
        "Median (p/s)",
        "Range (p/s)",
        "P1 Latency (med / p95)",
        "Startup",
        "Peak GPU MB",
        "CPU / GPU %",
        *[f"{TIER_LABELS[t]} / 1k" for t in VALID_PRICE_TIERS],
    ]
    rows: list[list[str]] = []
    for entry in data.get("speed_cost_matrix", []):
        if not isinstance(entry, Mapping):
            continue
        mid = str(entry.get("model", ""))
        slug = safe_model_slug(mid)
        name = str(entry.get("model_name", mid))
        status = str(entry.get("status", ""))
        status_html = badge(status, "ok" if status == "finished" else "danger")
        if entry.get("cpu_bound"):
            status_html += " " + badge("CPU-bound", "warn")
        if status == "finished" and entry.get("valid") is False:
            status_html += " " + badge("invalid >1% fail", "danger")

        pmin = fmt_num(entry.get("pages_per_second_min"), 2)
        pmax = fmt_num(entry.get("pages_per_second_max"), 2)
        rng = f"{pmin} – {pmax}" if entry.get("pages_per_second_min") is not None else "—"
        lat_med = fmt_num(entry.get("latency_p1_median_seconds"), 3, "s")
        lat_p95 = fmt_num(entry.get("latency_p1_p95_seconds"), 3, "s")
        startup_str = fmt_num(entry.get("startup_seconds"), 1, "s")
        sb = entry.get("startup_breakdown")
        if isinstance(sb, Mapping):
            startup_str += (
                f' <span class="muted">(pull {esc(fmt_num(sb.get("image_pull_seconds"), 1))}s, '
                f"dl {esc(fmt_num(sb.get('weight_download_seconds'), 1))}s, "
                f"load {esc(fmt_num(sb.get('model_load_seconds'), 1))}s)</span>"
            )
        cpu_gpu = (
            f"{fmt_num(entry.get('cpu_util_pct'), 0)}% / {fmt_num(entry.get('gpu_util_pct'), 0)}%"
        )
        c1k_map = entry.get("cost_per_1k_pages_usd") or {}
        tier_cells = [
            esc(fmt_usd(c1k_map.get(t) if isinstance(c1k_map, Mapping) else None, 4))
            for t in VALID_PRICE_TIERS
        ]
        rows.append(
            [
                f'<a href="./models/{esc(slug)}.html">{esc(name)}</a>',
                f"<code>{esc(entry.get('shape', ''))}</code>",
                f"<code>{esc(entry.get('machine_type', ''))}</code>",
                status_html,
                esc(fmt_int(entry.get("best_pages_in_flight"))),
                esc(fmt_num(entry.get("pages_per_second_median"), 2)),
                esc(rng),
                esc(f"{lat_med} / {lat_p95}"),
                startup_str,
                esc(fmt_num(entry.get("peak_gpu_mem_mb"), 0)),
                esc(cpu_gpu),
                *tier_cells,
            ]
        )

    return (
        "<h1>Speed &amp; Cost by Machine Shape</h1>"
        '<p class="lead">Sustained batch throughput (median and range across 3 passes), '
        "single-page latency, startup overhead, and cost per 1,000 pages across pricing tiers.</p>"
        f'<section class="card">{render_table(headers, rows, table_id="speed-table")}</section>'
    )


def _render_dataset_section(ds_id: str, ds: Mapping[str, Any]) -> str:
    name = str(ds.get("name", ds_id))
    version = str(ds.get("version", ""))
    headline_metric = str(ds.get("headline_metric", "overall"))
    higher = "higher is better" if ds.get("higher_is_better", True) else "lower is better"
    results = ds.get("results") or []

    metric_keys: list[str] = []
    for res in results:
        if isinstance(res, Mapping) and isinstance(res.get("metrics"), Mapping):
            for key in res["metrics"]:
                if key not in metric_keys:
                    metric_keys.append(str(key))

    headers = [
        "Model",
        "Status",
        f"Overall ({headline_metric})",
        *metric_keys,
        "Pages (ok / total)",
        "Scorer",
    ]
    rows: list[list[str]] = []
    for res in results:
        if not isinstance(res, Mapping):
            continue
        mid = str(res.get("model", ""))
        slug = safe_model_slug(mid)
        mname = str(res.get("model_name", mid))
        status = str(res.get("status", ""))
        status_html = badge(status, "ok" if status == "finished" else "danger")
        if status == "finished" and not is_accuracy_row_valid(res):
            status_html += " " + badge(format_accuracy_invalid_label(res), "danger")
        metrics = as_mapping(res.get("metrics"))
        pages = as_mapping(res.get("pages"))
        scorer = res.get("scorer")
        scorer_map = as_mapping(scorer) if scorer else None
        scorer_txt = (
            f"{scorer_map.get('scorer', '')}@{str(scorer_map.get('scorer_commit', ''))[:8]}"
            if scorer_map
            else "—"
        )
        rows.append(
            [
                f'<a href="./models/{esc(slug)}.html">{esc(mname)}</a>',
                status_html,
                esc(fmt_num(res.get("overall"), 2)),
                *[esc(fmt_num(metrics.get(k), 2)) for k in metric_keys],
                esc(f"{pages.get('succeeded', 0)} / {pages.get('total', 0)}"),
                f"<code>{esc(scorer_txt)}</code>",
            ]
        )

    doc_types = [str(dt) for dt in (ds.get("doc_types") or [])]
    dt_rows: list[list[str]] = []
    for res in results:
        if not isinstance(res, Mapping) or not is_accuracy_row_valid(res):
            continue
        by_dt = res.get("by_doc_type")
        if not isinstance(by_dt, Mapping) or not by_dt:
            continue
        for dt_key in by_dt:
            if str(dt_key) not in doc_types:
                doc_types.append(str(dt_key))
    for res in results:
        if not isinstance(res, Mapping) or not is_accuracy_row_valid(res):
            continue
        by_dt = res.get("by_doc_type")
        if not isinstance(by_dt, Mapping) or not by_dt:
            continue
        mid = str(res.get("model", ""))
        mname = str(res.get("model_name", mid))
        cells: list[str] = []
        for dt in doc_types:
            val = by_dt.get(dt)
            if isinstance(val, Mapping):
                score_val = val.get(headline_metric, val.get("overall"))
                cells.append(esc(fmt_num(score_val, 2)))
            else:
                cells.append(esc(fmt_num(val, 2)))
        dt_rows.append([esc(mname), *cells])

    dt_html = ""
    if dt_rows and doc_types:
        dt_html = "<h3>Breakdown by Document Type</h3>" + render_table(
            ["Model", *doc_types], dt_rows
        )

    return (
        f'<section class="card" id="dataset-{esc(ds_id)}">'
        f'<h2>{esc(name)} <span class="muted">v{esc(version)} ({esc(higher)})</span></h2>'
        f"{render_table(headers, rows)}"
        f"{dt_html}"
        "</section>"
    )


def _render_robustness_and_examples(data: Mapping[str, Any]) -> str:
    rob_headers = [
        "Model",
        "Target",
        "Test Kind",
        "Status",
        "Total",
        "Failed",
        "Cutoff",
        "Looped",
        "Failure Rate",
        "Flags",
    ]
    rob_rows: list[list[str]] = []
    for item in data.get("robustness", []):
        if not isinstance(item, Mapping):
            continue
        mid = str(item.get("model", ""))
        slug = safe_model_slug(mid)
        mname = str(item.get("model_name", mid))
        flags = badge("CPU-bound", "warn") if item.get("cpu_bound") else "—"
        rate = item.get("failed_rate")
        rate_str = f"{float(rate) * 100:.2f}%" if isinstance(rate, (int, float)) else "—"
        rob_rows.append(
            [
                f'<a href="./models/{esc(slug)}.html">{esc(mname)}</a>',
                f"<code>{esc(item.get('target', ''))}</code>",
                esc(item.get("test_kind", "")),
                badge(
                    str(item.get("status", "")),
                    "ok" if item.get("status") == "finished" else "danger",
                ),
                esc(fmt_int(item.get("pages_total"))),
                esc(fmt_int(item.get("pages_failed"))),
                esc(fmt_int(item.get("pages_cutoff"))),
                esc(fmt_int(item.get("pages_looped"))),
                esc(rate_str),
                flags,
            ]
        )

    rob_html = (
        '<section class="card" id="robustness">'
        "<h2>Robustness</h2>"
        '<p class="muted">Failed, truncated (cutoff), and looping pages observed during runs.</p>'
        f"{render_table(rob_headers, rob_rows)}"
        "</section>"
    )

    ex_items: list[str] = []
    for ex in data.get("examples", []):
        if not isinstance(ex, Mapping):
            continue
        ex_items.append(
            '<article class="example-card">'
            f"<h3>{esc(ex.get('model_name', ex.get('model', '')))} — "
            f"{esc(ex.get('dataset', ''))} / <code>{esc(ex.get('page_id', ''))}</code> "
            f'<span class="muted">({esc(ex.get("doc_type", ""))})</span></h3>'
            f'<p class="muted">{esc(ex.get("notes", ""))}</p>'
            '<div class="example-grid">'
            "<div><h4>Ground Truth</h4>"
            f"<pre><code>{esc(ex.get('ground_truth', ''))}</code></pre></div>"
            "<div><h4>Model Output (escaped)</h4>"
            f"<pre><code>{esc(ex.get('prediction', ''))}</code></pre></div>"
            "</div></article>"
        )
    ex_body = (
        "\n".join(ex_items)
        if ex_items
        else '<p class="muted">No redistributable examples included.</p>'
    )
    ex_html = (
        '<section class="card" id="examples">'
        "<h2>Redistributable Output Examples</h2>"
        '<p class="muted">Shown strictly for datasets that allow output and image redistribution. '
        "All model outputs are HTML-escaped and treated as untrusted text.</p>"
        f"{ex_body}</section>"
    )
    return rob_html + ex_html


def render_accuracy_page(data: Mapping[str, Any]) -> str:
    """Render Accuracy by dataset, document type breakdowns, robustness, and examples."""
    acc_map = data.get("accuracy_by_dataset") or {}
    sections = [
        _render_dataset_section(str(k), acc_map[k])
        for k in sorted(acc_map.keys())
        if isinstance(acc_map[k], Mapping)
    ]
    empty_msg = '<section class="card"><p class="empty-cell">No accuracy results yet.</p></section>'
    body = "\n".join(sections) if sections else empty_msg
    return (
        "<h1>Accuracy by Dataset</h1>"
        '<p class="lead">Official scorer metrics per dataset and document type, '
        "followed by robustness metrics and redistributable output samples.</p>"
        f"{body}{_render_robustness_and_examples(data)}"
    )


def render_features_page(data: Mapping[str, Any]) -> str:
    """Render Features comparison table with measured vs declared provenance badges."""
    feat = as_mapping(data.get("features"))
    caveat = str(feat.get("caveat", ""))
    cols = [c for c in (feat.get("columns") or []) if isinstance(c, Mapping)]
    col_ids = [str(c.get("id", "")) for c in cols]
    headers = ["Model", *[str(c.get("label", c.get("id", ""))) for c in cols]]

    rows: list[list[str]] = []
    for row in feat.get("rows", []):
        if not isinstance(row, Mapping):
            continue
        mid = str(row.get("model", ""))
        slug = safe_model_slug(mid)
        mname = str(row.get("model_name", mid))
        cells_map = as_mapping(row.get("cells"))
        row_cells = [f'<a href="./models/{esc(slug)}.html">{esc(mname)}</a>']
        for cid in col_ids:
            cell = cells_map.get(cid)
            if not isinstance(cell, Mapping):
                row_cells.append("—")
                continue
            val = esc(cell.get("value", "—"))
            prov = provenance_badge(cell.get("provenance"))
            notes = str(cell.get("notes") or "")
            note_html = f'<div class="cell-note">{esc(notes)}</div>' if notes else ""
            ev_urls = cell.get("evidence_urls") or []
            ev_links = " ".join(render_link(f"[{i + 1}]", u) for i, u in enumerate(ev_urls))
            ev_html = f'<div class="cell-note">{ev_links}</div>' if ev_links else ""
            row_cells.append(
                f'<div class="feat-cell"><span>{val}</span> {prov}{note_html}{ev_html}</div>'
            )
        rows.append(row_cells)

    caveat_html = f'<aside class="banner banner-info">{esc(caveat)}</aside>' if caveat else ""
    return (
        "<h1>Capabilities &amp; Features</h1>"
        '<p class="lead">Every cell carries a <code>measured</code> or <code>declared</code> '
        "provenance label so claims are never confused with measurements.</p>"
        f"{caveat_html}"
        f'<section class="card">{render_table(headers, rows, table_id="features-table")}</section>'
    )
