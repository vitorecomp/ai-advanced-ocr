"""Static site builder implementing SitePlugin.build_site."""

import json
import shutil
from pathlib import Path
from typing import Any

from ocrbench.errors import ConfigError
from ocrbench.site.data_export import build_results_csv, load_report_data
from ocrbench.site.render_benchmarks import (
    render_accuracy_page,
    render_features_page,
    render_speed_page,
)
from ocrbench.site.render_common import render_page_shell
from ocrbench.site.render_meta import render_data_page, render_method_page, render_model_page
from ocrbench.site.render_overview import render_calculator_page, render_overview_page
from ocrbench.site.security import safe_model_slug


def _clean_stale_html(directory: Path) -> None:
    if not directory.is_dir():
        return
    for item in directory.glob("*.html"):
        item.unlink()


def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def build_site(*, data_json_path: Path, site_dir: Path, output_dir: Path) -> Path:
    """Build static website files from data.json; return output_dir."""
    template_path = site_dir / "templates" / "base.html"
    assets_src = site_dir / "assets"
    if not template_path.is_file():
        raise ConfigError(f"Site base template not found: {template_path}")
    if not assets_src.is_dir():
        raise ConfigError(f"Site assets directory not found: {assets_src}")

    data = load_report_data(data_json_path)

    output_dir.mkdir(parents=True, exist_ok=True)
    _clean_stale_html(output_dir)
    models_dir = output_dir / "models"
    _clean_stale_html(models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)

    assets_dst = output_dir / "assets"
    if assets_dst.exists():
        shutil.rmtree(assets_dst)
    shutil.copytree(assets_src, assets_dst)

    _write_text(output_dir / ".nojekyll", "")
    _write_text(output_dir / "data.json", json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    _write_text(output_dir / "results.csv", build_results_csv(data))

    valid_speed = [
        entry
        for entry in data.get("speed_cost_matrix", [])
        if isinstance(entry, dict)
        and entry.get("status") == "finished"
        and entry.get("valid") is not False
    ]
    overview_data: dict[str, Any] = {
        "models": data.get("models", []),
        "speed_cost_matrix": valid_speed,
    }
    calc_data: dict[str, Any] = {
        "speed_cost_matrix": valid_speed,
    }

    pages: tuple[tuple[str, str, str, str, dict[str, Any] | None, tuple[str, ...]], ...] = (
        (
            "index.html",
            "Overview",
            "overview",
            render_overview_page(data),
            overview_data,
            ("common.js", "chart.js", "overview.js"),
        ),
        (
            "calculator.html",
            "Cost Calculator",
            "calculator",
            render_calculator_page(data),
            calc_data,
            ("common.js", "calculator.js"),
        ),
        ("speed.html", "Speed & Cost", "speed", render_speed_page(data), None, ()),
        ("accuracy.html", "Accuracy", "accuracy", render_accuracy_page(data), None, ()),
        ("features.html", "Features", "features", render_features_page(data), None, ()),
        ("method.html", "Method", "method", render_method_page(data), None, ()),
        ("data.html", "Data", "data", render_data_page(data), None, ()),
    )

    for filename, title, nav_id, body_html, embedded, scripts in pages:
        html_doc = render_page_shell(
            template_path=template_path,
            title=title,
            active_nav=nav_id,
            root_prefix=".",
            data=data,
            content_html=body_html,
            embedded_data=embedded,
            scripts=scripts,
        )
        _write_text(output_dir / filename, html_doc)

    for model in data.get("models", []):
        if not isinstance(model, dict) or not model.get("id"):
            continue
        slug = safe_model_slug(str(model["id"]))
        mname = str(model.get("name", slug))
        model_html = render_page_shell(
            template_path=template_path,
            title=mname,
            active_nav="overview",
            root_prefix="..",
            data=data,
            content_html=render_model_page(model, data),
            embedded_data=None,
            scripts=(),
        )
        _write_text(models_dir / f"{slug}.html", model_html)

    return output_dir
