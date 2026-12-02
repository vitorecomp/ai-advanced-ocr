#!/usr/bin/env python3
"""Prepare OmniDocBench: download, verify SHA-256 hashes, stage images, and emit manifests."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from datasets._prepare_common import (  # noqa: E402
    download_hf_manifest_files,
    load_checksums,
    sha256_file,
    verify_checksums,
    write_prepared_manifests,
)

DEFAULT_REPO = "opendatalab/OmniDocBench"
DEFAULT_REVISION = "aa1ee96d106dbe53d0ae59474d75c6e6d9b53fec"
DEFAULT_VERSION = "v1.6_full"


def prepare_omnidocbench(
    raw_dir: Path,
    output_dir: Path,
    checksums_path: Path,
    hf_repo: str = DEFAULT_REPO,
    revision: str = DEFAULT_REVISION,
    version: str = DEFAULT_VERSION,
    skip_download: bool = False,
    workers: int = 4,
) -> dict[str, Any]:
    """Download/verify OmniDocBench and build prepared pages/, ground_truth/, and manifests."""
    expected = load_checksums(checksums_path)
    if not skip_download:
        download_hf_manifest_files(hf_repo, revision, expected, raw_dir, workers=workers)

    errors = verify_checksums(raw_dir, expected)
    if errors:
        preview = "; ".join(errors[:5])
        raise ValueError(f"OmniDocBench verification failed ({len(errors)} errors): {preview}")

    gt_src = raw_dir / "OmniDocBench.json"
    gt_records = json.loads(gt_src.read_text(encoding="utf-8"))

    pages_out = output_dir / "pages"
    gt_out = output_dir / "ground_truth"
    pages_out.mkdir(parents=True, exist_ok=True)
    gt_out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(gt_src, gt_out / "OmniDocBench.json")

    manifest_pages: list[dict[str, Any]] = []
    for entry in gt_records:
        page_info = entry.get("page_info", {})
        img_name = Path(str(page_info["image_path"])).name
        src_img = raw_dir / "images" / img_name
        if not src_img.is_file():
            raise FileNotFoundError(f"Image referenced in OmniDocBench.json missing: {src_img}")
        dst_img = pages_out / img_name
        if not dst_img.exists() or sha256_file(dst_img) != expected[f"images/{img_name}"]:
            shutil.copy2(src_img, dst_img)

        page_id = Path(img_name).stem
        doc_type = str(page_info.get("page_attribute", {}).get("data_source", "unknown"))
        manifest_pages.append(
            {
                "page_id": page_id,
                "rel_image_path": img_name,
                "doc_id": page_id,
                "page_index": int(page_info.get("page_no", 0)) or 1,
                "doc_type": doc_type,
                "sha256": expected[f"images/{img_name}"],
            }
        )

    manifest_pages.sort(key=lambda item: str(item["page_id"]))
    full_sha, model_sha = write_prepared_manifests(
        output_dir=output_dir,
        dataset_id="omnidocbench",
        version=version,
        pages=manifest_pages,
    )
    return {
        "dataset": "omnidocbench",
        "version": version,
        "page_count": len(manifest_pages),
        "manifest_sha256": full_sha,
        "model_manifest_sha256": model_sha,
    }


def main() -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Prepare OmniDocBench dataset.")
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=None,
        help="Cache directory for raw HF files (default: sibling _omnidocbench_raw).",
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
        "--skip-download",
        action="store_true",
        help="Skip downloading and use files already present in --raw-dir.",
    )
    parser.add_argument("--workers", type=int, default=4, help="Parallel download threads (max 8).")
    args = parser.parse_args()

    raw_dir = (
        args.raw_dir if args.raw_dir is not None else args.output_dir.parent / "_omnidocbench_raw"
    )
    summary = prepare_omnidocbench(
        raw_dir=raw_dir,
        output_dir=args.output_dir,
        checksums_path=args.checksums,
        hf_repo=args.hf_repo,
        revision=args.revision,
        version=args.version,
        skip_download=args.skip_download,
        workers=args.workers,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
