"""Hermetic tests for dataset preparation helpers and container metadata."""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path
from typing import Any

import pytest

from datasets._prepare_common import (
    canonical_pages_sha256,
    sha256_file,
    strip_png_metadata,
)
from datasets.olmocr_bench.prepare import prepare_olmocr_bench
from datasets.omnidocbench.prepare import prepare_omnidocbench


def _make_png_with_text_chunk(text_key: str, text_val: str) -> bytes:
    ihdr_data = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    raw_scanline = b"\x00\xff\x00\x00"
    idat_data = zlib.compress(raw_scanline)
    text_data = text_key.encode("latin-1") + b"\x00" + text_val.encode("latin-1")

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr_data)
        + chunk(b"tEXt", text_data)
        + chunk(b"IDAT", idat_data)
        + chunk(b"IEND", b"")
    )


def test_strip_png_metadata_makes_renders_deterministic() -> None:
    png_a = _make_png_with_text_chunk("Creation Time", "2026-01-01T00:00:00Z")
    png_b = _make_png_with_text_chunk("Creation Time", "2026-12-02T12:34:56Z")
    assert png_a != png_b
    assert strip_png_metadata(png_a) == strip_png_metadata(png_b)

    with pytest.raises(ValueError, match="valid PNG"):
        strip_png_metadata(b"not-a-png")


def test_canonical_pages_sha256_order_invariant_only_over_id_and_sha() -> None:
    p1 = [{"page_id": "a", "sha256": "11" * 32, "extra": 1}]
    p2 = [{"page_id": "a", "sha256": "11" * 32, "extra": 2}]
    assert canonical_pages_sha256(p1) == canonical_pages_sha256(p2)


def test_prepare_omnidocbench_happy_path(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    (raw / "images").mkdir(parents=True)
    img_bytes = strip_png_metadata(_make_png_with_text_chunk("k", "v"))
    img_path = raw / "images" / "book_01.png"
    img_path.write_bytes(img_bytes)

    gt = [
        {
            "page_info": {
                "image_path": "book_01.png",
                "page_no": 1,
                "page_attribute": {"data_source": "book", "language": "english"},
            },
            "layout_dets": [],
        }
    ]
    gt_path = raw / "OmniDocBench.json"
    gt_path.write_text(json.dumps(gt), encoding="utf-8")

    chk = tmp_path / "checksums.sha256"
    chk.write_text(
        f"{sha256_file(gt_path)}  OmniDocBench.json\n{sha256_file(img_path)}  images/book_01.png\n",
        encoding="utf-8",
    )

    out_dir = tmp_path / "prepared"
    summary = prepare_omnidocbench(raw, out_dir, chk, skip_download=True)
    assert summary["page_count"] == 1
    assert (out_dir / "pages" / "book_01.png").is_file()
    assert (out_dir / "ground_truth" / "OmniDocBench.json").is_file()
    assert (out_dir / "manifest.json").is_file()
    assert (out_dir / "model_manifest.json").is_file()


def test_prepare_olmocr_bench_happy_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import datasets.olmocr_bench.prepare as olm_prep

    raw = tmp_path / "raw"
    pdf_path = raw / "bench_data" / "pdfs" / "arxiv_math" / "paper_01.pdf"
    pdf_path.parent.mkdir(parents=True)
    pdf_path.write_bytes(b"%PDF-1.4\n")
    jsonl_path = raw / "bench_data" / "arxiv_math.jsonl"
    jsonl_path.write_text('{"id":"t1"}\n', encoding="utf-8")

    chk = tmp_path / "checksums.sha256"
    chk.write_text(
        f"{sha256_file(jsonl_path)}  bench_data/arxiv_math.jsonl\n"
        f"{sha256_file(pdf_path)}  bench_data/pdfs/arxiv_math/paper_01.pdf\n",
        encoding="utf-8",
    )

    fake_png = strip_png_metadata(_make_png_with_text_chunk("t", "1"))

    def fake_render(pdf_arg: Path, output_png: Path, dpi: int = 200, page_num: int = 1) -> Path:
        assert pdf_arg == pdf_path
        assert dpi == 200
        assert page_num == 1
        output_png.parent.mkdir(parents=True, exist_ok=True)
        output_png.write_bytes(fake_png)
        return output_png

    monkeypatch.setattr(olm_prep, "render_pdf_page_to_png", fake_render)

    out_dir = tmp_path / "prepared"
    summary: dict[str, Any] = prepare_olmocr_bench(
        raw, out_dir, chk, dpi=200, skip_download=True, workers=1
    )
    assert summary["page_count"] == 1
    assert summary["dpi"] == 200
    assert (out_dir / "pages" / "arxiv_math" / "paper_01.png").is_file()
    assert (out_dir / "ground_truth" / "arxiv_math.jsonl").is_file()
    assert (out_dir / "ground_truth" / "pdfs" / "arxiv_math" / "paper_01.pdf").is_file()


def test_repo_manifests_load_cleanly() -> None:
    from ocrbench.manifests import (
        load_dataset_manifest,
        load_scorer_manifest,
        load_speed_set_manifest,
    )

    repo_root = Path(__file__).resolve().parents[2]
    expected_redistribution = {
        "sample": (True, True),
        "omnidocbench": (False, False),
        "olmocr_bench": (True, False),
    }
    for ds, (allow_out, allow_img) in expected_redistribution.items():
        m = load_dataset_manifest(repo_root / "datasets" / ds / "dataset.yaml")
        assert len(m.manifest_sha256) == 64
        assert m.allow_output_redistribution is allow_out
        assert m.license.get("allow_image_redistribution") is allow_img

    speed_set = load_speed_set_manifest(repo_root / "datasets" / "speed_set.yaml")
    assert speed_set.page_count == 500
    assert len(speed_set.content_sha256) == 64

    for sc in ("sample", "omnidocbench", "olmocr_bench"):
        s = load_scorer_manifest(repo_root / "scorers" / sc / "scorer.yaml")
        assert s.id == sc

    sample_ds = load_dataset_manifest(repo_root / "datasets" / "sample" / "dataset.yaml")
    assert sample_ds.source.get("prepare_script") is None


def test_prepare_cli_defaults_raw_dir_to_sibling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    import datasets.olmocr_bench.prepare as olm_prep
    import datasets.omnidocbench.prepare as omni_prep

    seen: list[tuple[str, Path, Path]] = []

    def fake_omni(
        raw_dir: Path, output_dir: Path, checksums_path: Path, **kwargs: Any
    ) -> dict[str, Any]:
        seen.append(("omni", raw_dir, output_dir))
        return {"dataset": "omnidocbench", "page_count": 0}

    def fake_olm(
        raw_dir: Path, output_dir: Path, checksums_path: Path, **kwargs: Any
    ) -> dict[str, Any]:
        seen.append(("olm", raw_dir, output_dir))
        return {"dataset": "olmocr_bench", "page_count": 0}

    monkeypatch.setattr(omni_prep, "prepare_omnidocbench", fake_omni)
    monkeypatch.setattr(olm_prep, "prepare_olmocr_bench", fake_olm)

    out_omni = tmp_path / "prepared" / "omnidocbench" / "v1.6_full"
    monkeypatch.setattr(
        sys, "argv", ["prepare.py", "--output-dir", str(out_omni), "--skip-download"]
    )
    assert omni_prep.main() == 0

    out_olm = tmp_path / "prepared" / "olmocr_bench" / "2025.02"
    monkeypatch.setattr(
        sys, "argv", ["prepare.py", "--output-dir", str(out_olm), "--skip-download"]
    )
    assert olm_prep.main() == 0

    assert seen[0] == ("omni", out_omni.parent / "_omnidocbench_raw", out_omni)
    assert seen[1] == ("olm", out_olm.parent / "_olmocr_bench_raw", out_olm)


def test_download_hf_file_quotes_spaces_and_special_chars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datasets._prepare_common as prep_common

    seen_urls: list[str] = []

    def fake_download_url(
        url: str,
        dest_path: Path,
        expected_sha256: str | None = None,
        label: str | None = None,
        timeout: int = 120,
    ) -> Path:
        seen_urls.append(url)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(b"ok")
        return dest_path

    monkeypatch.setattr(prep_common, "download_url", fake_download_url)
    out = prep_common.download_hf_file(
        "opendatalab/OmniDocBench",
        "aa1ee96d",
        "images/PPT_13 fallacies #1 (2024).png",
        tmp_path / "img.png",
    )
    assert out.is_file()
    assert seen_urls == [
        "https://huggingface.co/datasets/opendatalab/OmniDocBench/resolve/"
        "aa1ee96d/images/PPT_13%20fallacies%20%231%20%282024%29.png"
    ]
