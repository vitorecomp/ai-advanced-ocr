"""Report generator plugin implementing ocrbench.seams.ReportPlugin."""

import json
from pathlib import Path

from ocrbench.report.builder import build_report_data
from ocrbench.report.charts import write_charts
from ocrbench.report.markdown import render_markdown_report, update_readme_headline

__all__ = ["build_report", "build_report_data", "render_markdown_report", "update_readme_headline"]


def build_report(
    *,
    repo_root: Path,
    results_dir: Path,
    price_file: Path,
    output_dir: Path,
    region: str | None = None,
    update_readme: bool | None = None,
) -> Path:
    """Build canonical data.json, SVG charts, report.md, and optional README headline table."""
    data = build_report_data(
        repo_root=repo_root,
        results_dir=results_dir,
        price_file=price_file,
        region=region,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    data_json_path = output_dir / "data.json"
    data_json_path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    write_charts(data, output_dir)
    (output_dir / "report.md").write_text(render_markdown_report(data), encoding="utf-8")

    should_update_readme = (
        update_readme
        if update_readme is not None
        else output_dir.resolve() == (repo_root / "reports" / "latest").resolve()
    )
    if should_update_readme:
        update_readme_headline(repo_root / "README.md", data)

    return data_json_path
