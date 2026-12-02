"""Shared HTML layout shell, navigation, badges, and formatting helpers."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from string import Template
from typing import Any

from ocrbench.constants import VALID_PRICE_TIERS
from ocrbench.site.security import CSP_POLICY, esc, safe_href, safe_json_for_html

NAV_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("overview", "Overview", "index.html"),
    ("calculator", "Cost Calculator", "calculator.html"),
    ("speed", "Speed & Cost", "speed.html"),
    ("accuracy", "Accuracy", "accuracy.html"),
    ("features", "Features", "features.html"),
    ("method", "Method", "method.html"),
    ("data", "Data", "data.html"),
)

TIER_LABELS: dict[str, str] = {
    "on_demand": "On-demand",
    "flex_start": "Flex-start",
    "spot": "Spot",
    "cud_1y": "1Y CUD",
    "cud_3y": "3Y CUD",
}

KIND_LABELS: dict[str, str] = {
    "ocr_vlm": "OCR VLM",
    "pipeline": "Pipeline",
    "cpu_classic": "Classic CPU",
    "general_vlm": "General VLM",
}


def as_mapping(obj: Any) -> Mapping[str, Any]:
    """Return obj as a Mapping if it is one, else an empty dict."""
    return obj if isinstance(obj, Mapping) else {}


def as_list(obj: Any) -> list[Any]:
    """Return obj as a list if it is one, else an empty list."""
    return obj if isinstance(obj, list) else []


def fmt_num(value: Any, decimals: int = 2, suffix: str = "") -> str:
    """Format an optional float/int or return em-dash."""
    if value is None or isinstance(value, bool):
        return "—"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "—"
    return f"{num:.{decimals}f}{suffix}"


def fmt_usd(value: Any, decimals: int = 4) -> str:
    """Format an optional USD value or return em-dash."""
    if value is None or isinstance(value, bool):
        return "—"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "—"
    return f"${num:.{decimals}f}"


def fmt_int(value: Any) -> str:
    """Format an optional integer or return em-dash."""
    if value is None or isinstance(value, bool):
        return "—"
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "—"


def badge(text: str, tone: str = "neutral") -> str:
    """Render an escaped semantic status pill."""
    return f'<span class="badge badge-{esc(tone)}">{esc(text)}</span>'


def commercial_badge(flag: Any) -> str:
    """Render a commercial-use license badge."""
    val = str(flag or "unknown")
    tone = {"yes": "ok", "restricted": "warn", "no": "danger"}.get(val, "neutral")
    return badge(f"commercial: {val}", tone)


def provenance_badge(provenance: Any) -> str:
    """Render a measured vs declared provenance badge."""
    val = str(provenance or "declared")
    tone = "ok" if val == "measured" else "info"
    return badge(val, tone)


def render_link(label: str, url: Any) -> str:
    """Render a sanitized external or local link, or plain escaped text if unsafe."""
    href = safe_href(url)
    if href is None:
        return esc(label)
    return f'<a href="{href}" rel="noopener noreferrer">{esc(label)}</a>'


def render_partial_banner(data: Mapping[str, Any]) -> str:
    """Render the partial-coverage banner when coverage.is_partial is true."""
    cov = data.get("coverage")
    if not isinstance(cov, Mapping) or not cov.get("is_partial"):
        return ""
    done = cov.get("models_done", 0)
    total = cov.get("models_total", 0)
    wave = cov.get("wave", 1)
    return (
        '<aside class="banner banner-warn" role="status" aria-label="Coverage notice">'
        f"<strong>Partial coverage (Wave {esc(wave)}):</strong> "
        f"{esc(done)} of {esc(total)} planned models have benchmark results so far."
        "</aside>"
    )


def render_table(
    headers: Sequence[str], rows: Sequence[Sequence[str]], *, table_id: str = ""
) -> str:
    """Render an accessible responsive HTML table from pre-escaped cells."""
    id_attr = f' id="{esc(table_id)}"' if table_id else ""
    ths = "".join(f'<th scope="col">{esc(h)}</th>' for h in headers)
    if not rows:
        body = (
            f'<tr><td colspan="{len(headers)}" class="empty-cell">No records available.</td></tr>'
        )
    else:
        body = "".join(
            "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows
        )
    return (
        f'<div class="table-wrap"><table{id_attr}>'
        f"<thead><tr>{ths}</tr></thead>"
        f"<tbody>{body}</tbody>"
        "</table></div>"
    )


def tier_options_html(selected: str = "on_demand") -> str:
    """Render <option> tags for all valid GCP price tiers."""
    parts: list[str] = []
    for tier in VALID_PRICE_TIERS:
        sel = " selected" if tier == selected else ""
        parts.append(
            f'<option value="{esc(tier)}"{sel}>{esc(TIER_LABELS.get(tier, tier))}</option>'
        )
    return "".join(parts)


def render_page_shell(
    *,
    template_path: Path,
    title: str,
    active_nav: str,
    root_prefix: str,
    data: Mapping[str, Any],
    content_html: str,
    embedded_data: Mapping[str, Any] | None = None,
    scripts: Sequence[str] = (),
) -> str:
    """Render a full HTML document using the base template with CSP and metadata."""
    tpl = Template(template_path.read_text(encoding="utf-8"))
    nav_links = []
    for nav_id, label, href in NAV_ITEMS:
        cls = (
            ' class="nav-link active" aria-current="page"'
            if nav_id == active_nav
            else ' class="nav-link"'
        )
        nav_links.append(f'<a href="{esc(root_prefix)}/{esc(href)}"{cls}>{esc(label)}</a>')

    results_date = esc(data.get("results_date", "unknown"))
    price_date = esc(data.get("price_date", "unknown"))
    price_region = esc(data.get("price_region", "us-central1"))

    embedded_block = ""
    if embedded_data is not None:
        embedded_block = (
            '<script id="bench-data" type="application/json">'
            + safe_json_for_html(embedded_data)
            + "</script>"
        )

    script_tags = "\n  ".join(
        f'<script defer src="{esc(root_prefix)}/assets/{esc(src)}"></script>' for src in scripts
    )

    return tpl.substitute(
        csp=esc(CSP_POLICY),
        title=esc(f"{title} — ai-advanced-ocr"),
        root=esc(root_prefix),
        nav_links="\n        ".join(nav_links),
        results_date=results_date,
        price_date=price_date,
        price_region=price_region,
        partial_banner=render_partial_banner(data),
        content=content_html,
        embedded_data=embedded_block,
        scripts=script_tags,
    )
