#!/usr/bin/env python3
"""Generate the five synthetic sample pages, manifests, and ground truth for local tests."""

from __future__ import annotations

import argparse
import json
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path
from typing import Any

import yaml

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from datasets._prepare_common import canonical_pages_sha256, sha256_file  # noqa: E402
from datasets.sample._pages import PAGES  # noqa: E402

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

TEX_TEMPLATE = r"""\documentclass[11pt,a4paper]{{article}}
\usepackage[utf8]{{inputenc}}
\usepackage[margin=2.2cm]{{geometry}}
\usepackage{{amsmath}}
\usepackage{{booktabs}}
\usepackage{{multicol}}
\pagestyle{{empty}}
\begin{{document}}
{body}
\end{{document}}
"""


def _inject_png_text_chunk(png_bytes: bytes, key: str, value: str) -> bytes:
    """Insert a tEXt metadata chunk into valid PNG bytes right before IEND."""
    if not png_bytes.startswith(_PNG_SIGNATURE):
        raise ValueError("Invalid PNG header")
    iend_pos = png_bytes.rfind(b"IEND")
    if iend_pos < 4:
        raise ValueError("PNG missing IEND chunk")
    chunk_start = iend_pos - 4
    payload = key.encode("latin-1") + b"\x00" + value.encode("utf-8")
    crc = zlib.crc32(b"tEXt" + payload) & 0xFFFFFFFF
    text_chunk = struct.pack(">I", len(payload)) + b"tEXt" + payload + struct.pack(">I", crc)
    return png_bytes[:chunk_start] + text_chunk + png_bytes[chunk_start:]


def render_latex_to_png(
    latex_body: str, output_png: Path, dpi: int, embedded_text: str | None = None
) -> None:
    """Compile a minimal LaTeX body to PDF and rasterize page 1 as PNG."""
    output_png.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sample_gen_") as tmpdir:
        tmp = Path(tmpdir)
        tex_path = tmp / "page.tex"
        tex_path.write_text(TEX_TEMPLATE.format(body=latex_body), encoding="utf-8")
        subprocess.run(
            ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "page.tex"],
            cwd=tmp,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        prefix = tmp / "page"
        subprocess.run(
            ["pdftoppm", "-png", "-r", str(dpi), "-singlefile", "page.pdf", str(prefix)],
            cwd=tmp,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        raw_png = (tmp / "page.png").read_bytes()
        if embedded_text is not None:
            raw_png = _inject_png_text_chunk(raw_png, "ocrbench_text", embedded_text)
        output_png.write_bytes(raw_png)


def _build_dataset_yaml(
    dpi: int, full_pages: list[dict[str, Any]], file_hashes: dict[str, str]
) -> dict[str, Any]:
    """Build the dataset.yaml mapping for the synthetic sample dataset."""
    return {
        "schema_version": 1,
        "id": "sample",
        "name": "Synthetic 5-Page Sample Dataset",
        "wave": 1,
        "kind": "synthetic",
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
            "url_or_repo": "datasets/sample/generate.py",
            "revision": "1.0.0",
            "prepare_script": None,
        },
        "render": {"dpi": dpi, "format": "png", "color": "rgb"},
        "page_count": len(full_pages),
        "doc_types": [spec.doc_type for spec in PAGES],
        "hashes": {
            "manifest_sha256": canonical_pages_sha256(full_pages),
            "files": file_hashes,
        },
        "scorer": "sample",
        "metrics": {
            "headline": "overall",
            "higher_is_better": True,
            "fields": ["overall", "edit_similarity", "substring_recall"],
        },
        "feature_mapping": ["heading_hierarchy", "tables", "formulas"],
    }


def generate_sample_dataset(output_dir: Path, dpi: int = 150) -> dict[str, Any]:
    """Generate synthetic images, ground truth, manifests, and dataset.yaml."""
    pages_dir = output_dir / "pages"
    gt_dir = output_dir / "ground_truth"
    pages_dir.mkdir(parents=True, exist_ok=True)
    gt_dir.mkdir(parents=True, exist_ok=True)

    full_pages: list[dict[str, Any]] = []
    model_pages: list[dict[str, str]] = []
    gt_records: dict[str, dict[str, Any]] = {}
    file_hashes: dict[str, str] = {}

    for spec in PAGES:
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
                "page_index": spec.page_index,
                "doc_type": spec.doc_type,
                "sha256": png_sha,
            }
        )
        model_pages.append({"page_id": spec.page_id, "rel_image_path": rel_path})
        gt_records[spec.page_id] = {
            "page_id": spec.page_id,
            "doc_id": spec.doc_id,
            "page_index": spec.page_index,
            "doc_type": spec.doc_type,
            "markdown_file": f"{spec.page_id}.md",
            "expected_markdown": spec.expected_markdown,
            "required_substrings": list(spec.required_substrings),
        }

    manifest = {"dataset": "sample", "version": "1", "pages": full_pages}
    model_manifest = {"dataset": "sample", "version": "1", "pages": model_pages}

    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / "model_manifest.json").write_text(
        json.dumps(model_manifest, indent=2) + "\n", encoding="utf-8"
    )
    gt_json_path = gt_dir / "sample_gt.json"
    gt_json_path.write_text(
        json.dumps({"dataset": "sample", "version": "1", "pages": gt_records}, indent=2) + "\n",
        encoding="utf-8",
    )
    file_hashes["ground_truth/sample_gt.json"] = sha256_file(gt_json_path)

    dataset_yaml = _build_dataset_yaml(dpi, full_pages, file_hashes)
    (output_dir / "dataset.yaml").write_text(
        yaml.safe_dump(dataset_yaml, sort_keys=False), encoding="utf-8"
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate five synthetic sample pages and ground truth."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Target directory for synthetic sample dataset (default: script directory).",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=150,
        help="Rasterization DPI for synthetic pages (default: 150).",
    )
    args = parser.parse_args()
    manifest = generate_sample_dataset(args.output_dir, dpi=args.dpi)
    print(f"Generated {len(manifest['pages'])} synthetic sample pages in {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
