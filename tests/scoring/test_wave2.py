"""Hermetic tests for wave-2 datasets (MDPBench, BRESSAY, Portuguese) and their scorers."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from datasets._prepare_common import sha256_file
from datasets.bressay.prepare import prepare_bressay
from datasets.mdpbench.prepare import prepare_mdpbench
from datasets.portuguese.prepare import prepare_portuguese
from ocrbench.manifests import load_dataset_manifest, load_scorer_manifest
from scorers.bressay.score import score_bressay
from scorers.mdpbench.score_entrypoint import build_eval_config, stage_mdpbench_inputs
from scorers.portuguese.score import score_portuguese
from tests.scoring.test_prepare import _make_png_with_text_chunk

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_wave2_dataset_and_scorer_manifests_valid() -> None:
    expected = {
        "mdpbench": (2720, True),
        "bressay": (1000, True),
        "portuguese": (401, False),
    }
    for ds_id, (count, allow_out) in expected.items():
        ds_dir = REPO_ROOT / "datasets" / ds_id
        ds = load_dataset_manifest(ds_dir / "dataset.yaml")
        assert ds.id == ds_id
        assert ds.wave == 2
        assert ds.kind == "public"
        assert ds.enabled is True
        assert ds.page_count == count
        assert ds.allow_output_redistribution is allow_out
        assert ds.license.get("allow_image_redistribution") is False
        assert len(ds.manifest_sha256) == 64
        assert (ds_dir / "checksums.sha256").is_file()
        assert (REPO_ROOT / str(ds.source["prepare_script"])).is_file()

        sc = load_scorer_manifest(REPO_ROOT / "scorers" / ds_id / "scorer.yaml")
        assert sc.id == ds.scorer == ds_id

    sources = json.loads(
        (REPO_ROOT / "datasets" / "portuguese" / "sources.json").read_text(encoding="utf-8")
    )
    assert len(sources) == 88
    assert sum(int(item["pages"]) for item in sources) == 401


def test_prepare_mdpbench_and_checksum_error(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    img_dir = raw / "MDPBench_img_public"
    img_dir.mkdir(parents=True)
    png_bytes = _make_png_with_text_chunk("p", "1")
    (img_dir / "pt_sample_1.png").write_bytes(png_bytes)
    (img_dir / "zh_sample_2.png").write_bytes(png_bytes)
    gt_json = raw / "MDPBench_public.json"
    gt_json.write_text("[]\n", encoding="utf-8")

    chk = tmp_path / "checksums.sha256"
    chk.write_text(
        "\n".join(
            [
                f"{sha256_file(gt_json)}  MDPBench_public.json",
                f"{sha256_file(img_dir / 'pt_sample_1.png')}  MDPBench_img_public/pt_sample_1.png",
                f"{sha256_file(img_dir / 'zh_sample_2.png')}  MDPBench_img_public/zh_sample_2.png",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    out = tmp_path / "prepared"
    summary = prepare_mdpbench(raw, out, chk, skip_download=True)
    assert summary["page_count"] == 2
    assert (out / "ground_truth" / "MDPBench_public.json").is_file()
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    doc_types = {p["page_id"]: p["doc_type"] for p in manifest["pages"]}
    assert doc_types == {"pt_sample_1": "pt", "zh_sample_2": "zh"}

    bad_chk = tmp_path / "bad.sha256"
    bad_chk.write_text(("0" * 64) + "  MDPBench_public.json\n", encoding="utf-8")
    with pytest.raises(ValueError, match="MDPBench verification failed"):
        prepare_mdpbench(raw, tmp_path / "bad_out", bad_chk, skip_download=True)


def test_prepare_bressay_and_checksum_error(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    zp = raw / "bressay.zip"
    png_bytes = _make_png_with_text_chunk("b", "1")
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("bressay/sets/test.txt", "0001-001\n")
        zf.writestr("bressay/sets/training.txt", "0002-002\n")
        zf.writestr("bressay/data/pages/0001-001/0001-001.png", png_bytes)
        zf.writestr("bressay/data/pages/0001-001/0001-001.txt", "Texto de teste.\n")
        zf.writestr("bressay/data/pages/0002-002/0002-002.png", png_bytes)
        zf.writestr("bressay/data/pages/0002-002/0002-002.txt", "Texto de treino.\n")

    chk = tmp_path / "checksums.sha256"
    chk.write_text(f"{sha256_file(zp)}  bressay.zip\n", encoding="utf-8")

    out = tmp_path / "prepared"
    summary = prepare_bressay(raw, out, chk, skip_download=True)
    assert summary["page_count"] == 2
    assert (out / "ground_truth" / "0001-001.txt").read_text(
        encoding="utf-8"
    ) == "Texto de teste.\n"
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert {p["page_id"]: p["doc_type"] for p in manifest["pages"]} == {
        "0001-001": "test",
        "0002-002": "training",
    }

    bad_chk = tmp_path / "bad.sha256"
    bad_chk.write_text(("0" * 64) + "  bressay.zip\n", encoding="utf-8")
    with pytest.raises(ValueError, match="BRESSAY verification failed"):
        prepare_bressay(raw, tmp_path / "bad_out", bad_chk, skip_download=True)


def test_prepare_portuguese_and_checksum_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datasets.portuguese.prepare as pt_prep

    raw = tmp_path / "raw"
    raw.mkdir()
    pdf = raw / "pl_1.pdf"
    pdf.write_bytes(b"%PDF-1.4 dummy\n")
    chk = tmp_path / "checksums.sha256"
    chk.write_text(f"{sha256_file(pdf)}  pl_1.pdf\n", encoding="utf-8")
    sources = tmp_path / "sources.json"
    sources.write_text(
        json.dumps(
            [
                {
                    "doc_id": "camara_pl_2024_1",
                    "filename": "pl_1.pdf",
                    "url": "https://example.invalid/pl_1.pdf",
                    "sha256": sha256_file(pdf),
                    "pages": 2,
                    "doc_type": "camara_pl",
                }
            ]
        ),
        encoding="utf-8",
    )

    fake_png = _make_png_with_text_chunk("pt", "1")

    def fake_render(pdf_path: Path, output_png: Path, dpi: int = 200, page_num: int = 1) -> Path:
        assert dpi == 200
        output_png.parent.mkdir(parents=True, exist_ok=True)
        output_png.write_bytes(fake_png)
        return output_png

    monkeypatch.setattr(pt_prep, "render_pdf_page_to_png", fake_render)
    monkeypatch.setattr(pt_prep, "_extract_pdf_page_text", lambda p, n: f"Art. {n}º Texto.\n")

    out = tmp_path / "prepared"
    summary = prepare_portuguese(raw, out, chk, sources, dpi=200, skip_download=True)
    assert summary["page_count"] == 2
    assert (out / "ground_truth" / "camara_pl_2024_1_p0001.txt").read_text(
        encoding="utf-8"
    ) == "Art. 1º Texto.\n"
    assert (out / "model_manifest.json").is_file()

    bad_chk = tmp_path / "bad.sha256"
    bad_chk.write_text(("0" * 64) + "  pl_1.pdf\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Portuguese verification failed"):
        prepare_portuguese(raw, tmp_path / "bad_out", bad_chk, sources, skip_download=True)


def test_bressay_and_portuguese_scorers_exact_partial_empty(tmp_path: Path) -> None:
    gt = tmp_path / "gt"
    gt.mkdir()
    (gt / "p1.txt").write_text("Redação em português.", encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"pages": [{"page_id": "p1", "doc_type": "test"}]}),
        encoding="utf-8",
    )

    exact = tmp_path / "exact"
    (exact / "pages").mkdir(parents=True)
    (exact / "pages" / "p1.md").write_text("Redação em português.", encoding="utf-8")

    partial = tmp_path / "partial"
    (partial / "pages").mkdir(parents=True)
    (partial / "pages" / "p1.md").write_text("## Redação em portugues", encoding="utf-8")

    empty = tmp_path / "empty"
    (empty / "pages").mkdir(parents=True)

    for fn in (score_bressay, score_portuguese):
        res_exact = fn(exact, gt, manifest)
        assert res_exact["overall"] == 100.0
        res_partial = fn(partial, gt, manifest)
        assert 0.0 < res_partial["overall"] < 100.0
        res_empty = fn(empty, gt, manifest)
        assert res_empty["overall"] == 0.0
        assert "test" in res_exact["by_doc_type"]


def test_mdpbench_scorer_staging_and_config(tmp_path: Path) -> None:
    gt_dir = tmp_path / "gt"
    gt_dir.mkdir()
    (gt_dir / "MDPBench_public.json").write_text(
        json.dumps(
            [
                {"page_info": {"image_path": "pt_doc_1.png"}},
                {"page_info": {"image_path": "zh_doc_2.jpg"}},
            ]
        ),
        encoding="utf-8",
    )
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "pages": [
                    {"page_id": "pt_doc_1", "rel_image_path": "pt_doc_1.png"},
                    {"page_id": "zh_doc_2", "rel_image_path": "zh_doc_2.jpg"},
                ]
            }
        ),
        encoding="utf-8",
    )
    preds = tmp_path / "preds"
    (preds / "pages").mkdir(parents=True)
    (preds / "pages" / "pt_doc_1.md").write_text("# Olá", encoding="utf-8")

    staged = tmp_path / "staged"
    gt_json = stage_mdpbench_inputs(preds, gt_dir, staged, manifest_path=manifest)
    assert gt_json == gt_dir / "MDPBench_public.json"
    assert (staged / "pt_doc_1.md").read_text(encoding="utf-8") == "# Olá"
    assert (staged / "zh_doc_2.md").read_text(encoding="utf-8") == ""

    cfg = build_eval_config(gt_json, staged)
    assert cfg["end2end_eval"]["dataset"]["match_method"] == "quick_match"
    assert "CDM" in cfg["end2end_eval"]["metrics"]["display_formula"]["metric"]
