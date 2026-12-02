#!/usr/bin/env python3
"""Prepare READoc: download, verify SHA-256 hashes, sample 130 docs, render at 200 DPI."""

from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from datasets._prepare_common import (  # noqa: E402
    download_hf_manifest_files,
    load_checksums,
    sha256_file,
    strip_png_metadata,
    verify_checksums,
    write_prepared_manifests,
)

DEFAULT_REPO = "lazyc/READoc"
DEFAULT_REVISION = "782bf954e4d9a31ae2bcfe14ff59f1f4b2467592"
DEFAULT_VERSION = "0.1"
DEFAULT_DPI = 200
DEFAULT_SEED = 20261202
SUBSETS: tuple[tuple[str, str, str, int], ...] = (
    ("arxiv", "arxiv.zip", "arxiv_ground_truth", 55),
    ("github", "github.zip", "github_ground_truth", 75),
)


def render_pdf_all_pages(
    pdf_bytes: bytes,
    doc_pages_dir: Path,
    dpi: int = DEFAULT_DPI,
) -> list[Path]:
    """Render every page of one PDF into deterministically stripped PNG files."""
    if shutil.which("pdftoppm") is None:
        raise RuntimeError("pdftoppm binary not found on PATH; install poppler-utils")
    doc_pages_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="readoc_pdf_") as tmpdir:
        tmp = Path(tmpdir)
        pdf_file = tmp / "doc.pdf"
        pdf_file.write_bytes(pdf_bytes)
        prefix = tmp / "p"
        subprocess.run(
            ["pdftoppm", "-png", "-r", str(dpi), str(pdf_file), str(prefix)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        rendered = sorted(tmp.glob("p-*.png"))
        if not rendered:
            raise FileNotFoundError(f"pdftoppm produced no pages in {doc_pages_dir}")
        out_paths: list[Path] = []
        for idx, src_png in enumerate(rendered, start=1):
            out_png = doc_pages_dir / f"page_{idx:04d}.png"
            out_png.write_bytes(strip_png_metadata(src_png.read_bytes()))
            out_paths.append(out_png)
        return out_paths


def _select_split_docs(zip_path: Path, count: int, seed: int) -> list[tuple[str, str]]:
    with zipfile.ZipFile(zip_path) as zf:
        pdfs = sorted(n for n in zf.namelist() if n.lower().endswith(".pdf"))
    chosen = random.Random(seed).sample(pdfs, count)
    return [(entry, Path(entry).stem) for entry in sorted(chosen)]


def _prepare_one_doc(
    *,
    zip_path: Path,
    entry_name: str,
    split: str,
    stem: str,
    pages_out: Path,
    dpi: int,
) -> list[dict[str, Any]]:
    doc_dir = pages_out / split / stem
    existing = sorted(doc_dir.glob("page_*.png"))
    if existing:
        out_paths = existing
    else:
        with zipfile.ZipFile(zip_path) as zf:
            pdf_bytes = zf.read(entry_name)
        out_paths = render_pdf_all_pages(pdf_bytes, doc_dir, dpi=dpi)

    entries: list[dict[str, Any]] = []
    for idx, png_path in enumerate(out_paths, start=1):
        rel_img = f"{split}/{stem}/{png_path.name}"
        entries.append(
            {
                "page_id": f"{split}__{stem}__p{idx:04d}",
                "rel_image_path": rel_img,
                "doc_id": stem,
                "page_index": idx,
                "doc_type": split,
                "sha256": sha256_file(png_path),
            }
        )
    return entries


def prepare_readoc(
    raw_dir: Path,
    output_dir: Path,
    checksums_path: Path,
    hf_repo: str = DEFAULT_REPO,
    revision: str = DEFAULT_REVISION,
    version: str = DEFAULT_VERSION,
    dpi: int = DEFAULT_DPI,
    seed: int = DEFAULT_SEED,
    skip_download: bool = False,
    workers: int = 4,
) -> dict[str, Any]:
    """Download/verify READoc, draw seeded 130-doc sample, render at 200 DPI, emit manifests."""
    expected = load_checksums(checksums_path)
    if not skip_download:
        download_hf_manifest_files(hf_repo, revision, expected, raw_dir, workers=workers)

    errors = verify_checksums(raw_dir, expected)
    if errors:
        preview = "; ".join(errors[:5])
        raise ValueError(f"READoc verification failed ({len(errors)} errors): {preview}")

    pages_out = output_dir / "pages"
    gt_out = output_dir / "ground_truth"
    pages_out.mkdir(parents=True, exist_ok=True)
    gt_out.mkdir(parents=True, exist_ok=True)

    jobs: list[tuple[Path, str, str, str]] = []
    for split, zip_name, gt_sub, count in SUBSETS:
        zip_path = raw_dir / zip_name
        split_gt = gt_out / split
        split_gt.mkdir(parents=True, exist_ok=True)
        for entry_name, stem in _select_split_docs(zip_path, count, seed):
            gt_src = raw_dir / gt_sub / f"{stem}.md"
            if not gt_src.is_file():
                raise FileNotFoundError(f"Missing READoc GT markdown: {gt_src}")
            shutil.copy2(gt_src, split_gt / f"{stem}.md")
            jobs.append((zip_path, entry_name, split, stem))

    capped_workers = max(1, min(workers, 8))
    manifest_pages: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=capped_workers) as pool:
        futs = [
            pool.submit(
                _prepare_one_doc,
                zip_path=zp,
                entry_name=en,
                split=sp,
                stem=st,
                pages_out=pages_out,
                dpi=dpi,
            )
            for zp, en, sp, st in jobs
        ]
        for fut in futs:
            manifest_pages.extend(fut.result())

    manifest_pages.sort(key=lambda item: str(item["page_id"]))
    full_sha, model_sha = write_prepared_manifests(
        output_dir=output_dir,
        dataset_id="readoc",
        version=version,
        pages=manifest_pages,
    )
    return {
        "dataset": "readoc",
        "version": version,
        "dpi": dpi,
        "seed": seed,
        "doc_count": len(jobs),
        "page_count": len(manifest_pages),
        "manifest_sha256": full_sha,
        "model_manifest_sha256": model_sha,
    }


def main() -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Prepare READoc hierarchy dataset.")
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=None,
        help="Cache directory for raw HF files (default: sibling _readoc_raw).",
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
        "--seed", type=int, default=DEFAULT_SEED, help="Sampling RNG seed (default: 20261202)."
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Skip downloading and use files already present in --raw-dir.",
    )
    parser.add_argument("--workers", type=int, default=4, help="Parallel workers (max 8).")
    args = parser.parse_args()

    raw_dir = args.raw_dir if args.raw_dir is not None else args.output_dir.parent / "_readoc_raw"
    summary = prepare_readoc(
        raw_dir=raw_dir,
        output_dir=args.output_dir,
        checksums_path=args.checksums,
        hf_repo=args.hf_repo,
        revision=args.revision,
        version=args.version,
        dpi=args.dpi,
        seed=args.seed,
        skip_download=args.skip_download,
        workers=args.workers,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
