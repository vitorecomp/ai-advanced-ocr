"""Deterministic SVG chart generators for ocrbench.report."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

_KIND_COLORS: dict[str, str] = {
    "ocr_vlm": "#2563eb",
    "pipeline": "#059669",
    "cpu_classic": "#d97706",
    "general_vlm": "#7c3aed",
    "unknown": "#475569",
}


def _svg_header(width: int, height: int, title: str, desc: str) -> list[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img">',
        f"  <title>{escape(title)}</title>",
        f"  <desc>{escape(desc)}</desc>",
        f'  <rect width="{width}" height="{height}" fill="#ffffff" rx="8"/>',
    ]


def _render_empty_svg(width: int, height: int, title: str, message: str) -> str:
    lines = _svg_header(width, height, title, message)
    lines.extend(
        [
            f'  <text x="{width // 2}" y="{height // 2 - 10}" text-anchor="middle" '
            'font-family="sans-serif" font-size="16" font-weight="600" fill="#1e293b">'
            f"{escape(title)}</text>",
            f'  <text x="{width // 2}" y="{height // 2 + 16}" text-anchor="middle" '
            'font-family="sans-serif" font-size="13" fill="#64748b">'
            f"{escape(message)}</text>",
            "</svg>",
        ]
    )
    return "\n".join(lines) + "\n"


def _extract_scatter_points(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    points: list[dict[str, Any]] = []
    for model in data.get("models", []):
        headline = model.get("headline")
        if not isinstance(headline, Mapping):
            continue
        acc = headline.get("accuracy_score")
        costs = headline.get("cost_per_1k_pages_usd") or {}
        cost = costs.get("on_demand") if isinstance(costs, Mapping) else None
        if isinstance(acc, (int, float)) and isinstance(cost, (int, float)):
            points.append(
                {
                    "id": str(model["id"]),
                    "name": str(model.get("name", model["id"])),
                    "kind": str(model.get("kind", "unknown")),
                    "shape": str(headline.get("shape", "")),
                    "x": float(cost),
                    "y": float(acc),
                }
            )
    return points


def _render_scatter_axes(
    lines: list[str],
    *,
    width: int,
    height: int,
    pad_l: int,
    pad_r: int,
    pad_t: int,
    plot_w: int,
    plot_h: int,
    x_min: float,
    x_max: float,
    y_lo: float,
    y_hi: float,
) -> None:
    for step in range(5):
        frac = step / 4.0
        yv = y_lo + frac * (y_hi - y_lo)
        yp = pad_t + plot_h - ((yv - y_lo) / (y_hi - y_lo)) * plot_h
        lines.append(
            f'  <line x1="{pad_l}" y1="{yp:.1f}" x2="{width - pad_r}" y2="{yp:.1f}" '
            'stroke="#e2e8f0" stroke-width="1"/>'
        )
        lines.append(
            f'  <text x="{pad_l - 8}" y="{yp + 4:.1f}" text-anchor="end" '
            f'font-family="sans-serif" font-size="11" fill="#475569">{yv:.1f}</text>'
        )

        xv = x_min + frac * (x_max - x_min)
        xp = pad_l + ((xv - x_min) / (x_max - x_min)) * plot_w
        lines.append(
            f'  <line x1="{xp:.1f}" y1="{pad_t}" x2="{xp:.1f}" y2="{pad_t + plot_h}" '
            'stroke="#e2e8f0" stroke-width="1"/>'
        )
        lines.append(
            f'  <text x="{xp:.1f}" y="{pad_t + plot_h + 18}" text-anchor="middle" '
            f'font-family="sans-serif" font-size="11" fill="#475569">${xv:.2f}</text>'
        )

    lines.extend(
        [
            f'  <line x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" y2="{pad_t + plot_h}" '
            'stroke="#64748b" stroke-width="1.5"/>',
            f'  <line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - pad_r}" '
            f'y2="{pad_t + plot_h}" stroke="#64748b" stroke-width="1.5"/>',
            f'  <text x="{pad_l + plot_w / 2:.1f}" y="{height - 18}" text-anchor="middle" '
            'font-family="sans-serif" font-size="12" fill="#334155">'
            "On-Demand Cost per 1,000 Pages (USD, lower is cheaper)</text>",
            f'  <text x="20" y="{pad_t + plot_h / 2:.1f}" text-anchor="middle" '
            f'transform="rotate(-90 20 {pad_t + plot_h / 2:.1f})" '
            'font-family="sans-serif" font-size="12" fill="#334155">Headline Accuracy Score</text>',
        ]
    )


def render_cost_vs_accuracy_svg(data: Mapping[str, Any]) -> str:
    """Render deterministic Cost per 1k Pages vs Headline Accuracy scatter SVG."""
    width, height = 760, 440
    points = _extract_scatter_points(data)
    if not points:
        return _render_empty_svg(
            width,
            height,
            "Cost vs. Accuracy",
            "No models have both accuracy and speed/cost measurements yet.",
        )

    pad_l, pad_r, pad_t, pad_b = 72, 36, 56, 74
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    xs = [float(p["x"]) for p in points]
    ys = [float(p["y"]) for p in points]
    x_min, x_max = 0.0, max(max(xs) * 1.15, 0.05)
    y_lo, y_hi = max(0.0, min(ys) - 5.0), min(100.0, max(ys) + 5.0)
    if y_hi <= y_lo:
        y_lo, y_hi = 0.0, 100.0

    lines = _svg_header(
        width,
        height,
        "Cost per 1,000 Pages vs. Accuracy",
        f"Scatter plot in {data.get('price_region', 'us-central1')} at on-demand prices.",
    )
    lines.append(
        f'  <text x="{pad_l}" y="30" font-family="sans-serif" font-size="16" '
        'font-weight="700" fill="#0f172a">Cost per 1,000 Pages vs. Accuracy (On-Demand)</text>'
    )
    _render_scatter_axes(
        lines,
        width=width,
        height=height,
        pad_l=pad_l,
        pad_r=pad_r,
        pad_t=pad_t,
        plot_w=plot_w,
        plot_h=plot_h,
        x_min=x_min,
        x_max=x_max,
        y_lo=y_lo,
        y_hi=y_hi,
    )

    for p in points:
        cx = pad_l + ((float(p["x"]) - x_min) / (x_max - x_min)) * plot_w
        cy = pad_t + plot_h - ((float(p["y"]) - y_lo) / (y_hi - y_lo)) * plot_h
        color = _KIND_COLORS.get(p["kind"], _KIND_COLORS["unknown"])
        label = f"{p['name']} ({p['y']:.1f}, ${p['x']:.2f})"
        anchor = "end" if cx > pad_l + plot_w * 0.72 else "start"
        dx = -9 if anchor == "end" else 9
        lines.append(
            f'  <circle cx="{cx:.1f}" cy="{cy:.1f}" r="6" fill="{color}" '
            'stroke="#ffffff" stroke-width="1.5"/>'
        )
        lines.append(
            f'  <text x="{cx + dx:.1f}" y="{cy + 4:.1f}" text-anchor="{anchor}" '
            f'font-family="sans-serif" font-size="11" fill="#0f172a">{escape(label)}</text>'
        )

    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def render_speed_by_shape_svg(data: Mapping[str, Any]) -> str:
    """Render deterministic horizontal bar chart of throughput (pages/s) by model and shape."""
    bars = [
        row
        for row in data.get("speed_cost_matrix", [])
        if row.get("valid") and isinstance(row.get("pages_per_second_median"), (int, float))
    ]
    width = 760
    if not bars:
        return _render_empty_svg(
            width,
            260,
            "Throughput by Machine Shape",
            "No valid speed benchmark measurements recorded yet.",
        )

    row_h = 34
    pad_l, pad_r, pad_t, pad_b = 220, 110, 52, 42
    height = max(220, pad_t + pad_b + len(bars) * row_h)
    plot_w = width - pad_l - pad_r
    max_pps = max(float(b["pages_per_second_median"]) for b in bars)
    x_max = max(max_pps * 1.15, 0.5)

    lines = _svg_header(
        width,
        height,
        "Throughput by Model and Machine Shape",
        "Median pages per second across measured machine shapes.",
    )
    lines.append(
        '  <text x="24" y="30" font-family="sans-serif" font-size="16" '
        'font-weight="700" fill="#0f172a">Throughput by Model and Machine Shape (pages/s)</text>'
    )

    for idx, bar in enumerate(bars):
        y = pad_t + idx * row_h
        pps = float(bar["pages_per_second_median"])
        bar_w = max(2.0, (pps / x_max) * plot_w)
        color = _KIND_COLORS.get(str(bar.get("kind", "unknown")), _KIND_COLORS["unknown"])
        label = f"{bar['model_name']} [{bar['shape']}]"
        suffix = f"{pps:.2f} p/s" + (" (CPU-bound)" if bar.get("cpu_bound") else "")
        lines.append(
            f'  <text x="{pad_l - 10}" y="{y + 18}" text-anchor="end" '
            f'font-family="sans-serif" font-size="11" fill="#1e293b">{escape(label)}</text>'
        )
        lines.append(
            f'  <rect x="{pad_l}" y="{y + 5}" width="{bar_w:.1f}" height="20" '
            f'rx="3" fill="{color}"/>'
        )
        lines.append(
            f'  <text x="{pad_l + bar_w + 8:.1f}" y="{y + 19}" '
            f'font-family="sans-serif" font-size="11" fill="#0f172a">{escape(suffix)}</text>'
        )

    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def write_charts(data: Mapping[str, Any], output_dir: Path) -> dict[str, Path]:
    """Write deterministic SVG charts under output_dir/charts/ and return their paths."""
    charts_dir = output_dir / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    cost_acc_path = charts_dir / "cost_vs_accuracy.svg"
    speed_path = charts_dir / "speed_by_shape.svg"
    cost_acc_path.write_text(render_cost_vs_accuracy_svg(data), encoding="utf-8")
    speed_path.write_text(render_speed_by_shape_svg(data), encoding="utf-8")
    return {
        "cost_vs_accuracy": cost_acc_path,
        "speed_by_shape": speed_path,
    }
