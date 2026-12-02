#!/usr/bin/env python3
"""Generate three synthetic capability-probe pages for bounding boxes, figures, and forms."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from datasets._prepare_common import canonical_pages_sha256, sha256_file  # noqa: E402
from datasets.sample.generate import render_latex_to_png  # noqa: E402


@dataclass(frozen=True)
class ProbePageSpec:
    """Definition of one synthetic probe page."""

    page_id: str
    doc_id: str
    doc_type: str
    latex_body: str
    expected_markdown: str
    required_substrings: tuple[str, ...]


PROBE_PAGES: tuple[ProbePageSpec, ...] = (
    ProbePageSpec(
        page_id="probe_bbox",
        doc_id="probe_bbox_doc",
        doc_type="bounding_boxes",
        latex_body=r"""
\section*{Spatial Layout Calibration Page}
\noindent Top header block positioned above a two-region framed layout.

\vspace{0.5cm}
\noindent\fbox{\begin{minipage}{0.45\textwidth}
\textbf{Region A: Left Box}\\
Identifier: BBOX-NORTH-01\\
Expected content block inside left bounding region.
\end{minipage}}\hfill
\fbox{\begin{minipage}{0.45\textwidth}
\textbf{Region B: Right Box}\\
Identifier: BBOX-SOUTH-02\\
Expected content block inside right bounding region.
\end{minipage}}

\vspace{0.6cm}
\noindent Footer block: Anchor text verifying spatial separation across blocks.
""",
        expected_markdown=(
            "# Spatial Layout Calibration Page\n\n"
            "Top header block positioned above a two-region framed layout.\n\n"
            "**Region A: Left Box**\n"
            "Identifier: BBOX-NORTH-01\n"
            "Expected content block inside left bounding region.\n\n"
            "**Region B: Right Box**\n"
            "Identifier: BBOX-SOUTH-02\n"
            "Expected content block inside right bounding region.\n\n"
            "Footer block: Anchor text verifying spatial separation across blocks.\n"
        ),
        required_substrings=("BBOX-NORTH-01", "BBOX-SOUTH-02", "Anchor text"),
    ),
    ProbePageSpec(
        page_id="probe_chart",
        doc_id="probe_chart_doc",
        doc_type="figures_charts",
        latex_body=r"""
\section*{Synthetic Throughput Bar Chart}
Figure 1 displays measured throughput in pages per second for three synthetic profiles.

\vspace{0.6cm}
\noindent\setlength{\unitlength}{1mm}
\begin{picture}(140,70)
  \put(15,12){\line(1,0){115}}
  \put(15,12){\line(0,1){50}}
  \put(4,12){0}
  \put(2,37){50}
  \put(0,60){100}
  \put(28,12){\rule{16mm}{21mm}}
  \put(32,35){42}
  \put(29,5){Alpha}
  \put(63,12){\rule{16mm}{34mm}}
  \put(67,48){68}
  \put(65,5){Beta}
  \put(98,12){\rule{16mm}{41mm}}
  \put(102,55){82}
  \put(98,5){Gamma}
\end{picture}

\vspace{0.4cm}
\noindent\textbf{Series Values:} Alpha = 42, Beta = 68, Gamma = 82 pages per second.
""",
        expected_markdown=(
            "# Synthetic Throughput Bar Chart\n\n"
            "Figure 1 displays measured throughput in pages per second for three synthetic "
            "profiles.\n\n"
            "**Series Values:** Alpha = 42, Beta = 68, Gamma = 82 pages per second.\n"
        ),
        required_substrings=("Alpha = 42", "Beta = 68", "Gamma = 82"),
    ),
    ProbePageSpec(
        page_id="probe_form",
        doc_id="probe_form_doc",
        doc_type="forms",
        latex_body=r"""
\section*{Synthetic Intake Form}
\begin{tabular}{|p{4.5cm}|p{9.5cm}|}
\hline
\textbf{Field} & \textbf{Entered Value} \\
\hline
Applicant Name & Maria Silva \\
\hline
Reference Code & FRM-2026-0418 \\
\hline
Review Tier & [X] Priority Review \quad [ ] Standard Queue \\
\hline
Submission Date & 2026-12-01 \\
\hline
Total Fee (USD) & 125.00 \\
\hline
\end{tabular}
""",
        expected_markdown=(
            "# Synthetic Intake Form\n\n"
            "| Field | Entered Value |\n"
            "| --- | --- |\n"
            "| Applicant Name | Maria Silva |\n"
            "| Reference Code | FRM-2026-0418 |\n"
            "| Review Tier | [X] Priority Review [ ] Standard Queue |\n"
            "| Submission Date | 2026-12-01 |\n"
            "| Total Fee (USD) | 125.00 |\n"
        ),
        required_substrings=("Maria Silva", "FRM-2026-0418", "Priority Review", "125.00"),
    ),
)


def _build_probe_dataset_yaml(
    dpi: int, full_pages: list[dict[str, Any]], file_hashes: dict[str, str]
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "id": "probes",
        "name": "Synthetic Capability Probe Pages",
        "wave": 1,
        "kind": "probe",
        "enabled": True,
        "version": "1",
        "license": {
            "spdx": "CC0-1.0",
            "name": "Creative Commons Zero v1.0 Universal",
            "allow_output_redistribution": True,
            "allow_image_redistribution": True,
            "url": "https://creativecommons.org/publicdomain/zero/1.0/",
        },
        "source": {
            "type": "local_generator",
            "url_or_repo": "datasets/probes/generate.py",
            "revision": "1.0.0",
            "prepare_script": None,
        },
        "render": {"dpi": dpi, "format": "png", "color": "rgb"},
        "page_count": len(full_pages),
        "doc_types": [spec.doc_type for spec in PROBE_PAGES],
        "hashes": {
            "manifest_sha256": canonical_pages_sha256(full_pages),
            "files": file_hashes,
        },
        "scorer": None,
        "metrics": {
            "headline": "checks_passed",
            "higher_is_better": True,
            "fields": ["bounding_boxes", "figures_charts", "forms"],
        },
        "feature_mapping": ["bounding_boxes", "figures_charts", "forms"],
    }


def generate_probe_dataset(output_dir: Path, dpi: int = 150) -> dict[str, Any]:
    """Generate synthetic probe images, ground truth, manifests, and dataset.yaml."""
    pages_dir = output_dir / "pages"
    gt_dir = output_dir / "ground_truth"
    pages_dir.mkdir(parents=True, exist_ok=True)
    gt_dir.mkdir(parents=True, exist_ok=True)

    full_pages: list[dict[str, Any]] = []
    model_pages: list[dict[str, str]] = []
    gt_records: dict[str, dict[str, Any]] = {}
    file_hashes: dict[str, str] = {}

    for spec in PROBE_PAGES:
        rel_path = f"{spec.page_id}.png"
        png_path = pages_dir / rel_path
        render_latex_to_png(
            spec.latex_body, png_path, dpi=dpi, embedded_text=spec.expected_markdown
        )
        png_sha = sha256_file(png_path)
        file_hashes[f"pages/{rel_path}"] = png_sha

        gt_md_path = gt_dir / f"{spec.page_id}.md"
        gt_md_path.write_text(spec.expected_markdown, encoding="utf-8")
        file_hashes[f"ground_truth/{spec.page_id}.md"] = sha256_file(gt_md_path)

        full_pages.append(
            {
                "page_id": spec.page_id,
                "rel_image_path": rel_path,
                "doc_id": spec.doc_id,
                "page_index": 1,
                "doc_type": spec.doc_type,
                "sha256": png_sha,
            }
        )
        model_pages.append({"page_id": spec.page_id, "rel_image_path": rel_path})
        gt_records[spec.page_id] = {
            "page_id": spec.page_id,
            "doc_id": spec.doc_id,
            "doc_type": spec.doc_type,
            "markdown_file": f"{spec.page_id}.md",
            "expected_markdown": spec.expected_markdown,
            "required_substrings": list(spec.required_substrings),
        }

    manifest = {"dataset": "probes", "version": "1", "pages": full_pages}
    model_manifest = {"dataset": "probes", "version": "1", "pages": model_pages}
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / "model_manifest.json").write_text(
        json.dumps(model_manifest, indent=2) + "\n", encoding="utf-8"
    )
    gt_json_path = gt_dir / "probe_gt.json"
    gt_json_path.write_text(
        json.dumps({"dataset": "probes", "version": "1", "pages": gt_records}, indent=2) + "\n",
        encoding="utf-8",
    )
    file_hashes["ground_truth/probe_gt.json"] = sha256_file(gt_json_path)

    dataset_yaml = _build_probe_dataset_yaml(dpi, full_pages, file_hashes)
    (output_dir / "dataset.yaml").write_text(
        yaml.safe_dump(dataset_yaml, sort_keys=False), encoding="utf-8"
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate synthetic capability-probe pages.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Target directory for synthetic probe dataset (default: script directory).",
    )
    parser.add_argument("--dpi", type=int, default=150, help="Rasterization DPI (default: 150).")
    args = parser.parse_args()
    manifest = generate_probe_dataset(args.output_dir, dpi=args.dpi)
    print(f"Generated {len(manifest['pages'])} synthetic probe pages in {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
