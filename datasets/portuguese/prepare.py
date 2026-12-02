#!/usr/bin/env python3
"""Prepare Portuguese born-digital dataset from Câmara dos Deputados PDFs."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from datasets._prepare_common import (  # noqa: E402
    download_url,
    load_checksums,
    render_pdf_page_to_png,
    sha256_file,
    verify_checksums,
    write_prepared_manifests,
)

DEFAULT_VERSION = "2024_camara_401"
DEFAULT_DPI = 200


def _extract_pdf_page_text(pdf_path: Path, page_num: int) -> str:
    """Extract UTF-8 embedded text for one 1-indexed page via pdftotext."""
    if shutil.which("pdftotext") is None:
        raise RuntimeError("pdftotext binary not found on PATH; install poppler-utils")
    proc = subprocess.run(
        ["pdftotext", "-f", str(page_num), "-l", str(page_num), str(pdf_path), "-"],
        check=True,
        capture_output=True,
    )
    return proc.stdout.decode("utf-8", errors="replace").strip() + "\n"


def _load_sources(sources_path: Path) -> list[dict[str, Any]]:
    """Load curated source PDF metadata list."""
    raw = json.loads(sources_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"Expected non-empty list in {sources_path}")
    return [dict(item) for item in raw]


def _download_sources(
    sources: list[dict[str, Any]],
    raw_dir: Path,
    workers: int,
) -> None:
    """Download all source PDFs listed in sources.json with bounded concurrency."""
    capped = max(1, min(workers, 8))
    with ThreadPoolExecutor(max_workers=capped) as pool:
        futures = [
            pool.submit(
                download_url,
                str(row["url"]),
                raw_dir / str(row["filename"]),
                expected_sha256=str(row["sha256"]),
                label=str(row["filename"]),
            )
            for row in sources
        ]
        for fut in futures:
            fut.result()


def _prepare_one_doc(
    row: dict[str, Any],
    raw_dir: Path,
    pages_out: Path,
    gt_out: Path,
    dpi: int,
) -> list[dict[str, Any]]:
    """Render all pages of one PDF and write per-page ground truth text."""
    pdf_path = raw_dir / str(row["filename"])
    doc_id = str(row["doc_id"])
    doc_type = str(row["doc_type"])
    num_pages = int(row["pages"])
    entries: list[dict[str, Any]] = []
    for page_num in range(1, num_pages + 1):
        page_id = f"{doc_id}_p{page_num:04d}"
        img_name = f"{page_id}.png"
        png_path = pages_out / img_name
        render_pdf_page_to_png(pdf_path, png_path, dpi=dpi, page_num=page_num)
        gt_text = _extract_pdf_page_text(pdf_path, page_num)
        (gt_out / f"{page_id}.txt").write_text(gt_text, encoding="utf-8")
        entries.append(
            {
                "page_id": page_id,
                "rel_image_path": img_name,
                "doc_id": doc_id,
                "page_index": page_num,
                "doc_type": doc_type,
                "sha256": sha256_file(png_path),
            }
        )
    return entries


def prepare_portuguese(
    raw_dir: Path,
    output_dir: Path,
    checksums_path: Path,
    sources_path: Path,
    dpi: int = DEFAULT_DPI,
    version: str = DEFAULT_VERSION,
    skip_download: bool = False,
    workers: int = 4,
) -> dict[str, Any]:
    """Download/verify Portuguese PDFs, render PNGs, extract GT text, and write manifests."""
    sources = _load_sources(sources_path)
    expected = load_checksums(checksums_path)
    if not skip_download:
        _download_sources(sources, raw_dir, workers=workers)

    errors = verify_checksums(raw_dir, expected)
    if errors:
        preview = "; ".join(errors[:5])
        raise ValueError(f"Portuguese verification failed ({len(errors)} errors): {preview}")

    pages_out = output_dir / "pages"
    gt_out = output_dir / "ground_truth"
    pages_out.mkdir(parents=True, exist_ok=True)
    gt_out.mkdir(parents=True, exist_ok=True)

    capped = max(1, min(workers, 8))
    manifest_pages: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=capped) as pool:
        futures = [
            pool.submit(_prepare_one_doc, row, raw_dir, pages_out, gt_out, dpi)
            for row in sorted(sources, key=lambda item: str(item["doc_id"]))
        ]
        for fut in futures:
            manifest_pages.extend(fut.result())

    manifest_pages.sort(key=lambda item: str(item["page_id"]))
    full_sha, model_sha = write_prepared_manifests(
        output_dir=output_dir,
        dataset_id="portuguese",
        version=version,
        pages=manifest_pages,
    )
    return {
        "dataset": "portuguese",
        "version": version,
        "page_count": len(manifest_pages),
        "manifest_sha256": full_sha,
        "model_manifest_sha256": model_sha,
    }


def main() -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Prepare Portuguese legislative PDF dataset.")
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=None,
        help="Cache directory for raw PDFs (default: sibling _portuguese_raw).",
    )
    parser.add_argument("--output-dir", type=Path, required=True, help="Prepared output directory.")
    parser.add_argument(
        "--checksums",
        type=Path,
        default=here / "checksums.sha256",
        help="Path to SHA-256 checksums file.",
    )
    parser.add_argument(
        "--sources",
        type=Path,
        default=here / "sources.json",
        help="Path to curated sources.json manifest.",
    )
    parser.add_argument("--dpi", type=int, default=DEFAULT_DPI, help="Render DPI (fixed at 200).")
    parser.add_argument("--version", default=DEFAULT_VERSION, help="Dataset version string.")
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Skip downloading and use PDFs already present in --raw-dir.",
    )
    parser.add_argument("--workers", type=int, default=4, help="Parallel threads (max 8).")
    args = parser.parse_args()

    raw_dir = (
        args.raw_dir if args.raw_dir is not None else args.output_dir.parent / "_portuguese_raw"
    )
    summary = prepare_portuguese(
        raw_dir=raw_dir,
        output_dir=args.output_dir,
        checksums_path=args.checksums,
        sources_path=args.sources,
        dpi=args.dpi,
        version=args.version,
        skip_download=args.skip_download,
        workers=args.workers,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
