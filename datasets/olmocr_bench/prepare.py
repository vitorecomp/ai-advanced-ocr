#!/usr/bin/env python3
"""Prepare olmOCR-bench: download, verify hashes, render PDFs at fixed DPI, emit manifests."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from datasets._prepare_common import (  # noqa: E402
    download_hf_manifest_files,
    load_checksums,
    render_pdf_page_to_png,
    sha256_file,
    verify_checksums,
    write_prepared_manifests,
)

DEFAULT_REPO = "allenai/olmOCR-bench"
DEFAULT_REVISION = "54a96a6fb6a2bd3b297e59869491db4d3625b711"
DEFAULT_VERSION = "2025.02"
DEFAULT_DPI = 200


def _render_entry(
    raw_pdfs: Path,
    pages_out: Path,
    pdf_rel: Path,
    dpi: int,
) -> dict[str, Any]:
    split_name = pdf_rel.parts[0] if len(pdf_rel.parts) > 1 else "default"
    page_id = f"{split_name}__{pdf_rel.stem}"
    rel_img = f"{split_name}/{pdf_rel.stem}.png"
    out_png = pages_out / rel_img
    if not out_png.is_file():
        render_pdf_page_to_png(raw_pdfs / pdf_rel, out_png, dpi=dpi, page_num=1)
    return {
        "page_id": page_id,
        "rel_image_path": rel_img,
        "doc_id": pdf_rel.as_posix(),
        "page_index": 1,
        "doc_type": split_name,
        "sha256": sha256_file(out_png),
    }


def prepare_olmocr_bench(
    raw_dir: Path,
    output_dir: Path,
    checksums_path: Path,
    hf_repo: str = DEFAULT_REPO,
    revision: str = DEFAULT_REVISION,
    version: str = DEFAULT_VERSION,
    dpi: int = DEFAULT_DPI,
    skip_download: bool = False,
    workers: int = 4,
) -> dict[str, Any]:
    """Download/verify olmOCR-bench, render PDFs to PNGs at fixed DPI, and stage GT locally."""
    expected = load_checksums(checksums_path)
    if not skip_download:
        download_hf_manifest_files(hf_repo, revision, expected, raw_dir, workers=workers)

    errors = verify_checksums(raw_dir, expected)
    if errors:
        preview = "; ".join(errors[:5])
        raise ValueError(f"olmOCR-bench verification failed ({len(errors)} errors): {preview}")

    bench_src = raw_dir / "bench_data"
    pdfs_src = bench_src / "pdfs"
    pages_out = output_dir / "pages"
    gt_out = output_dir / "ground_truth"
    gt_pdfs_out = gt_out / "pdfs"
    pages_out.mkdir(parents=True, exist_ok=True)
    gt_pdfs_out.mkdir(parents=True, exist_ok=True)

    for jsonl_file in sorted(bench_src.glob("*.jsonl")):
        shutil.copy2(jsonl_file, gt_out / jsonl_file.name)

    pdf_rels = sorted(p.relative_to(pdfs_src) for p in pdfs_src.rglob("*.pdf"))
    for rel in pdf_rels:
        dst_pdf = gt_pdfs_out / rel
        dst_pdf.parent.mkdir(parents=True, exist_ok=True)
        if not dst_pdf.is_file():
            shutil.copy2(pdfs_src / rel, dst_pdf)

    capped_workers = max(1, min(workers, 8))
    with ThreadPoolExecutor(max_workers=capped_workers) as pool:
        manifest_pages = list(
            pool.map(lambda rel: _render_entry(pdfs_src, pages_out, rel, dpi), pdf_rels)
        )

    manifest_pages.sort(key=lambda item: str(item["page_id"]))
    full_sha, model_sha = write_prepared_manifests(
        output_dir=output_dir,
        dataset_id="olmocr_bench",
        version=version,
        pages=manifest_pages,
    )
    return {
        "dataset": "olmocr_bench",
        "version": version,
        "dpi": dpi,
        "page_count": len(manifest_pages),
        "manifest_sha256": full_sha,
        "model_manifest_sha256": model_sha,
    }


def main() -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Prepare olmOCR-bench dataset.")
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=None,
        help="Cache directory for raw HF files (default: sibling _olmocr_bench_raw).",
    )
    parser.add_argument("--output-dir", type=Path, required=True, help="Prepared output directory.")
    parser.add_argument(
        "--checksums",
        type=Path,
        default=here / "checksums.sha256",
        help="Path to SHA-256 checksums file.",
    )
    parser.add_argument("--hf-repo", default=DEFAULT_REPO, help="Hugging Face dataset repo.")
    parser.add_argument("--revision", default=DEFAULT_REVISION, help="Pinned HF commit SHA.")
    parser.add_argument("--version", default=DEFAULT_VERSION, help="Dataset version string.")
    parser.add_argument(
        "--dpi", type=int, default=DEFAULT_DPI, help="Fixed render DPI (default: 200)."
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Skip downloading and use files already present in --raw-dir.",
    )
    parser.add_argument("--workers", type=int, default=4, help="Parallel workers (max 8).")
    args = parser.parse_args()

    raw_dir = (
        args.raw_dir if args.raw_dir is not None else args.output_dir.parent / "_olmocr_bench_raw"
    )
    summary = prepare_olmocr_bench(
        raw_dir=raw_dir,
        output_dir=args.output_dir,
        checksums_path=args.checksums,
        hf_repo=args.hf_repo,
        revision=args.revision,
        version=args.version,
        dpi=args.dpi,
        skip_download=args.skip_download,
        workers=args.workers,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
