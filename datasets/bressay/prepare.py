#!/usr/bin/env python3
"""Prepare BRESSAY full-page Brazilian Portuguese handwritten essays dataset."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from datasets._prepare_common import (  # noqa: E402
    download_url,
    load_checksums,
    verify_checksums,
    write_prepared_manifests,
)

DEFAULT_URL = "https://zenodo.org/api/records/11637681/files/bressay.zip/content"
DEFAULT_VERSION = "zenodo_11637681"


def _read_split_map(zf: zipfile.ZipFile) -> dict[str, str]:
    """Map page_id -> split name ('test', 'validation', 'training') from sets/*.txt."""
    split_map: dict[str, str] = {}
    name_set = set(zf.namelist())
    for split in ("training", "validation", "test"):
        member = f"bressay/sets/{split}.txt"
        if member not in name_set:
            continue
        for line in zf.read(member).decode("utf-8", errors="replace").splitlines():
            pid = line.strip()
            if pid:
                split_map[pid] = split
    return split_map


def prepare_bressay(
    raw_dir: Path,
    output_dir: Path,
    checksums_path: Path,
    source_url: str = DEFAULT_URL,
    version: str = DEFAULT_VERSION,
    skip_download: bool = False,
    workers: int = 1,
) -> dict[str, Any]:
    """Download/verify bressay.zip, extract full pages + .txt GT, and emit manifests."""
    _ = workers  # Single archive download/extraction; kept for uniform prepare CLI contract.
    expected = load_checksums(checksums_path)
    zip_sha = expected.get("bressay.zip")
    if not skip_download:
        download_url(source_url, raw_dir / "bressay.zip", expected_sha256=zip_sha, timeout=300)

    errors = verify_checksums(raw_dir, expected)
    if errors:
        preview = "; ".join(errors[:5])
        raise ValueError(f"BRESSAY verification failed ({len(errors)} errors): {preview}")

    zip_path = raw_dir / "bressay.zip"
    pages_out = output_dir / "pages"
    gt_out = output_dir / "ground_truth"
    pages_out.mkdir(parents=True, exist_ok=True)
    gt_out.mkdir(parents=True, exist_ok=True)

    manifest_pages: list[dict[str, Any]] = []
    with zipfile.ZipFile(zip_path) as zf:
        split_map = _read_split_map(zf)
        names = set(zf.namelist())
        page_pngs = sorted(
            n for n in names if n.startswith("bressay/data/pages/") and n.endswith(".png")
        )
        for png_member in page_pngs:
            page_id = Path(png_member).stem
            txt_member = f"{png_member[:-4]}.txt"
            if txt_member not in names:
                raise FileNotFoundError(f"Missing transcription {txt_member} in {zip_path}")
            png_bytes = zf.read(png_member)
            txt_bytes = zf.read(txt_member)
            img_name = f"{page_id}.png"
            (pages_out / img_name).write_bytes(png_bytes)
            (gt_out / f"{page_id}.txt").write_bytes(txt_bytes)
            manifest_pages.append(
                {
                    "page_id": page_id,
                    "rel_image_path": img_name,
                    "doc_id": page_id,
                    "page_index": 1,
                    "doc_type": split_map.get(page_id, "essay"),
                    "sha256": hashlib.sha256(png_bytes).hexdigest(),
                }
            )

    manifest_pages.sort(key=lambda item: str(item["page_id"]))
    full_sha, model_sha = write_prepared_manifests(
        output_dir=output_dir,
        dataset_id="bressay",
        version=version,
        pages=manifest_pages,
    )
    return {
        "dataset": "bressay",
        "version": version,
        "page_count": len(manifest_pages),
        "manifest_sha256": full_sha,
        "model_manifest_sha256": model_sha,
    }


def main() -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Prepare BRESSAY handwritten essays dataset.")
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=None,
        help="Cache directory for bressay.zip (default: sibling _bressay_raw).",
    )
    parser.add_argument("--output-dir", type=Path, required=True, help="Prepared output directory.")
    parser.add_argument(
        "--checksums",
        type=Path,
        default=here / "checksums.sha256",
        help="Path to SHA-256 checksums file.",
    )
    parser.add_argument("--source-url", default=DEFAULT_URL, help="BRESSAY zip download URL.")
    parser.add_argument("--version", default=DEFAULT_VERSION, help="Dataset version string.")
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Skip downloading and use bressay.zip already present in --raw-dir.",
    )
    parser.add_argument("--workers", type=int, default=1, help="Unused; kept for CLI uniformity.")
    args = parser.parse_args()

    raw_dir = args.raw_dir if args.raw_dir is not None else args.output_dir.parent / "_bressay_raw"
    summary = prepare_bressay(
        raw_dir=raw_dir,
        output_dir=args.output_dir,
        checksums_path=args.checksums,
        source_url=args.source_url,
        version=args.version,
        skip_download=args.skip_download,
        workers=args.workers,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
