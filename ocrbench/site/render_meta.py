"""HTML renderers for per-model pages, Method page, and Data download page."""

import json
from collections.abc import Mapping
from typing import Any

from ocrbench.constants import VALID_PRICE_TIERS
from ocrbench.report.validity import format_accuracy_invalid_label, is_accuracy_row_valid
from ocrbench.site.data_export import CSV_COLUMNS
from ocrbench.site.render_common import (
    KIND_LABELS,
    TIER_LABELS,
    as_list,
    as_mapping,
    badge,
    commercial_badge,
    fmt_num,
    fmt_usd,
    render_link,
    render_table,
)
from ocrbench.site.security import esc, safe_model_slug


def _model_speed_acc_rows(
    mid: str, data: Mapping[str, Any]
) -> tuple[list[list[str]], list[list[str]]]:
    speed_rows: list[list[str]] = []
    for entry in data.get("speed_cost_matrix", []):
        if not isinstance(entry, Mapping) or entry.get("model") != mid:
            continue
        c1k_raw = entry.get("cost_per_1k_pages_usd")
        c1k = c1k_raw if isinstance(c1k_raw, Mapping) else {}
        speed_rows.append(
            [
                f"<code>{esc(entry.get('shape', ''))}</code>",
                badge(
                    str(entry.get("status", "")),
                    "ok" if entry.get("status") == "finished" else "danger",
                ),
                esc(fmt_num(entry.get("pages_per_second_median"), 2)),
                esc(fmt_num(entry.get("latency_p1_median_seconds"), 3, "s")),
                esc(fmt_num(entry.get("startup_seconds"), 1, "s")),
                *[esc(fmt_usd(c1k.get(t), 4)) for t in VALID_PRICE_TIERS],
            ]
        )

    acc_rows: list[list[str]] = []
    acc_map = data.get("accuracy_by_dataset") or {}
    for ds_id in sorted(acc_map.keys()):
        ds = acc_map[ds_id]
        if not isinstance(ds, Mapping):
            continue
        for res in ds.get("results", []):
            if not isinstance(res, Mapping) or res.get("model") != mid:
                continue
            pages = as_mapping(res.get("pages"))
            status = str(res.get("status", ""))
            status_html = badge(status, "ok" if status == "finished" else "danger")
            if status == "finished" and not is_accuracy_row_valid(res):
                status_html += " " + badge(format_accuracy_invalid_label(res), "danger")
            acc_rows.append(
                [
                    esc(ds.get("name", ds_id)),
                    esc(ds.get("version", "")),
                    status_html,
                    esc(ds.get("headline_metric", "")),
                    esc(fmt_num(res.get("overall"), 2)),
                    esc(f"{pages.get('succeeded', 0)} / {pages.get('total', 0)}"),
                ]
            )
    return speed_rows, acc_rows


def _format_attribution(attr: Any) -> str:
    """Render safe dataset attribution with optional source and license links."""
    attr_map = as_mapping(attr)
    if not attr_map:
        return "—"
    ds_label = str(attr_map.get("dataset_name") or attr_map.get("dataset") or "")
    lic_label = str(attr_map.get("license_spdx") or attr_map.get("license_name") or "")
    src_url = attr_map.get("source_url")
    lic_url = attr_map.get("license_url")
    parts: list[str] = []
    if ds_label:
        parts.append(render_link(ds_label, src_url) if src_url else esc(ds_label))
    if lic_label:
        lic_html = render_link(lic_label, lic_url) if lic_url else esc(lic_label)
        parts.append(f"({lic_html})")
    return " ".join(parts) if parts else "—"


def _model_raw_and_failures(model: Mapping[str, Any]) -> tuple[list[list[str]], str]:
    raw_rows: list[list[str]] = []
    for raw in model.get("raw_outputs") or []:
        if not isinstance(raw, Mapping):
            continue
        if bool(raw.get("publishable")):
            link_cell = render_link(
                str(raw.get("archive_name") or "Download raw outputs"),
                raw.get("url"),
            )
            status_pill = badge("publishable", "ok")
            attr_cell = _format_attribution(raw.get("attribution"))
        else:
            link_cell = "Restricted by dataset license — raw outputs are not published."
            status_pill = badge("not published", "warn")
            attr_cell = "—"
        raw_rows.append(
            [
                esc(raw.get("dataset", "")),
                esc(raw.get("dataset_version", "")),
                status_pill,
                link_cell,
                attr_cell,
                f"<code>{esc(raw.get('archive_sha256') or '—')}</code>",
            ]
        )

    failures_html = ""
    failures = [f for f in (model.get("failures") or []) if isinstance(f, Mapping)]
    if failures:
        fail_rows = [
            [
                esc(f.get("kind", "")),
                f"<code>{esc(f.get('target', ''))}</code>",
                badge(str(f.get("category", "")), "danger"),
                esc(f.get("message", "")),
            ]
            for f in failures
        ]
        fail_table = render_table(["Kind", "Target", "Category", "Message"], fail_rows)
        failures_html = f'<section class="card"><h2>Recorded Failures</h2>{fail_table}</section>'
    return raw_rows, failures_html


def render_model_page(model: Mapping[str, Any], data: Mapping[str, Any]) -> str:
    """Render one dedicated page per model (models/<id>.html)."""
    mid = str(model.get("id", ""))
    name = str(model.get("name", mid))
    kind = str(model.get("kind", ""))
    ver = str(model.get("model_version", ""))
    lic = as_mapping(model.get("license"))
    hw = as_mapping(model.get("hardware"))
    serving = as_mapping(model.get("serving"))

    lic_label = str(lic.get("name") or lic.get("spdx") or "Unknown")
    meta_rows = [
        ["Model ID", f"<code>{esc(mid)}</code>"],
        ["Kind", esc(KIND_LABELS.get(kind, kind))],
        ["Version", f"<code>{esc(ver)}</code>"],
        ["Wave", esc(model.get("wave", ""))],
        [
            "License",
            f"{render_link(lic_label, lic.get('url'))} "
            f"({esc(lic.get('spdx', ''))}) {commercial_badge(lic.get('commercial_use'))}",
        ],
        ["License Notes", esc(lic.get("notes") or "—")],
        ["Container Digest", f"<code>{esc(model.get('image_digest') or '—')}</code>"],
        ["Supported Shapes", esc(", ".join(str(s) for s in (hw.get("supported_shapes") or [])))],
        ["Accuracy Shape", f"<code>{esc(hw.get('accuracy_shape') or '—')}</code>"],
        ["Min GPU Memory", esc(fmt_num(hw.get("gpu_mem_min_gb"), 1, " GB"))],
    ]

    weights_rows = [
        [
            esc(w.get("id", "")),
            esc(w.get("source", "")),
            esc(w.get("repo", "")),
            f"<code>{esc(w.get('revision', ''))}</code>",
            esc("yes" if w.get("gated") else "no"),
            esc(fmt_num(w.get("size_gb"), 1, " GB")),
            esc("yes" if w.get("baked_in") else "no"),
        ]
        for w in (model.get("weights") or [])
        if isinstance(w, Mapping)
    ]

    serving_rows: list[list[str]] = []
    for k, v in sorted(serving.items(), key=lambda kv: str(kv[0])):
        val_txt = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
        serving_rows.append([f"<code>{esc(k)}</code>", f"<code>{esc(val_txt)}</code>"])

    speed_rows, acc_rows = _model_speed_acc_rows(mid, data)
    raw_rows, failures_html = _model_raw_and_failures(model)

    speed_cols = ["Shape", "Status", "Median (p/s)", "P1 Med", "Startup"] + [
        TIER_LABELS[t] for t in VALID_PRICE_TIERS
    ]
    weight_cols = ["ID", "Source", "Repo", "Revision", "Gated", "Size", "Baked"]
    acc_cols = ["Dataset", "Version", "Status", "Metric", "Overall", "Pages (ok/total)"]
    raw_cols = ["Dataset", "Version", "Policy", "Archive / Link", "Attribution", "SHA-256"]

    return (
        '<p class="breadcrumb"><a href="../index.html">&larr; Back to Overview</a></p>'
        f'<h1>{esc(name)} <span class="muted">v{esc(ver)}</span></h1>'
        f'<section class="card"><h2>Model Metadata</h2>'
        f"{render_table(['Field', 'Value'], meta_rows)}</section>"
        f'<section class="card"><h2>Weights Revisions</h2>'
        f"{render_table(weight_cols, weights_rows)}</section>"
        f'<section class="card"><h2>Serving Settings</h2>'
        f"{render_table(['Setting', 'Value'], serving_rows)}</section>"
        f'<section class="card"><h2>Speed &amp; Cost</h2>'
        f"{render_table(speed_cols, speed_rows)}</section>"
        f'<section class="card"><h2>Accuracy Results</h2>'
        f"{render_table(acc_cols, acc_rows)}</section>"
        f'<section class="card"><h2>Raw Outputs</h2>'
        f"{render_table(raw_cols, raw_rows)}</section>"
        f"{failures_html}"
    )


def render_method_page(data: Mapping[str, Any]) -> str:
    """Render Methodology, versions, known limits, and reproduction instructions (method.html)."""
    method = as_mapping(data.get("method"))
    shapes = as_mapping(method.get("shapes"))
    shape_rows = [
        [
            f"<code>{esc(sid)}</code>",
            f"<code>{esc(spec.get('machine_type', ''))}</code>",
            esc(spec.get("vcpus", "")),
            esc(spec.get("memory_gb", "")),
            esc(spec.get("gpu_summary") or "CPU-only"),
        ]
        for sid, spec in sorted(shapes.items())
        if isinstance(spec, Mapping)
    ]

    ds_list = as_list(method.get("datasets"))
    ds_rows: list[list[str]] = []
    for ds in ds_list:
        if not isinstance(ds, Mapping):
            continue
        ds_label = str(ds.get("name", ds.get("id", "")))
        src_url = ds.get("source_url")
        ds_cell = render_link(ds_label, src_url) if src_url else esc(ds_label)
        lic_label = str(ds.get("license_spdx") or ds.get("license_name") or "")
        lic_url = ds.get("license_url")
        if lic_label:
            lic_cell = render_link(lic_label, lic_url) if lic_url else esc(lic_label)
        else:
            lic_cell = "—"
        ds_rows.append(
            [
                ds_cell,
                esc(ds.get("version", "")),
                esc(ds.get("wave", "")),
                esc(ds.get("page_count", "")),
                esc(ds.get("headline_metric", "")),
                lic_cell,
                _format_attribution(ds.get("attribution")),
            ]
        )

    limits = "".join(f"<li>{esc(item)}</li>" for item in (method.get("known_limits") or []))
    cmds = "\n".join(str(c) for c in (method.get("reproduce_commands") or []))
    price_src = as_mapping(method.get("price_source"))

    default_cmds = "./bench run --local\n./bench report --serve"
    shapes_tbl = render_table(["Shape", "Machine Type", "vCPUs", "RAM (GB)", "GPU"], shape_rows)
    ds_tbl = render_table(
        ["Dataset", "Version", "Wave", "Pages", "Metric", "License", "Attribution"],
        ds_rows,
    )
    meta_tbl = render_table(
        ["Property", "Value"],
        [
            ["Harness version", f"<code>{esc(method.get('harness_version', ''))}</code>"],
            ["Results date", esc(data.get("results_date", ""))],
            ["Price date", esc(data.get("price_date", ""))],
            ["Price region", f"<code>{esc(data.get('price_region', ''))}</code>"],
            ["Price source", esc(price_src.get("method", "—"))],
        ],
    )
    return (
        "<h1>Methodology &amp; Reproduction</h1>"
        '<p class="lead">Every model sees the same rendered page images, uses one shared timing '
        "runner, and is scored by pinned official dataset scorers.</p>"
        f'<section class="card"><h2>Snapshot Metadata</h2>{meta_tbl}</section>'
        f'<section class="card"><h2>Machine Shapes</h2>{shapes_tbl}</section>'
        f'<section class="card"><h2>Datasets</h2>{ds_tbl}</section>'
        '<section class="card"><h2>Known Limits</h2>'
        f"<ul>{limits or '<li>See repository docs for dataset-specific caveats.</li>'}</ul>"
        "</section>"
        '<section class="card"><h2>Reproduce Locally or on GCP</h2>'
        f"<pre><code>{esc(cmds or default_cmds)}</code></pre>"
        "</section>"
    )


def render_data_page(data: Mapping[str, Any]) -> str:
    """Render Data download page (data.html) linking to data.json and results.csv."""
    models_count = len(data.get("models") or [])
    speed_count = len(data.get("speed_cost_matrix") or [])
    ds_count = len(data.get("accuracy_by_dataset") or {})
    cols_list = "".join(f"<li><code>{esc(col)}</code></li>" for col in CSV_COLUMNS)

    model_links = "".join(
        f'<li><a href="./models/{esc(safe_model_slug(str(m.get("id", ""))))}.html">'
        f"{esc(m.get('name', m.get('id', '')))}</a></li>"
        for m in (data.get("models") or [])
        if isinstance(m, Mapping) and m.get("id")
    )

    return (
        "<h1>Benchmark Data Downloads</h1>"
        '<p class="lead">Download the exact canonical JSON powering this website and the Markdown '
        "report, or grab the flat CSV table for spreadsheet analysis.</p>"
        '<section class="card">'
        "<h2>Files</h2>"
        '<div class="download-grid">'
        '<a class="btn-download" href="./data.json" download="data.json">Download data.json</a>'
        '<a class="btn-download" href="./results.csv" download="results.csv">'
        "Download results.csv</a>"
        "</div>"
        f'<p class="muted">Includes {models_count} model(s), {speed_count} speed/cost entries, '
        f"and {ds_count} dataset group(s).</p>"
        "</section>"
        '<section class="card"><h2>Model Pages</h2>'
        f'<ul class="cols-list">{model_links or "<li>No models recorded yet.</li>"}</ul>'
        "</section>"
        '<section class="card"><h2>CSV Columns</h2>'
        f'<ul class="cols-list">{cols_list}</ul>'
        "</section>"
    )
