"""Hermetic tests for READoc dataset preparation, READoc scorer, and synthetic probes."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from datasets._prepare_common import sha256_file
from datasets.readoc.prepare import prepare_readoc
from ocrbench.manifests import (
    canonical_pages_sha256,
    load_dataset_manifest,
    load_scorer_manifest,
)
from scorers.readoc.score_entrypoint import join_predictions_by_doc, run_readoc_scorer
from tests.scoring.test_prepare import _make_png_with_text_chunk

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_probes_and_readoc_manifests_valid() -> None:
    readoc_ds = load_dataset_manifest(REPO_ROOT / "datasets" / "readoc" / "dataset.yaml")
    assert readoc_ds.id == "readoc"
    assert readoc_ds.page_count == 1311
    assert readoc_ds.scorer == "readoc"
    assert readoc_ds.allow_output_redistribution is True
    assert readoc_ds.license.get("allow_image_redistribution") is False
    assert len(readoc_ds.manifest_sha256) == 64

    probes_dir = REPO_ROOT / "datasets" / "probes"
    ds = load_dataset_manifest(probes_dir / "dataset.yaml")
    assert ds.id == "probes"
    assert ds.kind == "probe"
    assert ds.wave == 1
    assert ds.scorer is None
    assert ds.allow_output_redistribution is True
    assert ds.license.get("allow_image_redistribution") is True
    assert ds.source.get("prepare_script") is None
    assert ds.page_count == 3

    manifest = json.loads((probes_dir / "manifest.json").read_text(encoding="utf-8"))
    assert ds.manifest_sha256 == canonical_pages_sha256(manifest["pages"])
    for entry in manifest["pages"]:
        assert (probes_dir / "pages" / entry["rel_image_path"]).is_file()
        assert (probes_dir / "ground_truth" / f"{entry['page_id']}.md").is_file()


def _write_fake_readoc_raw(raw_dir: Path) -> Path:
    raw_dir.mkdir(parents=True, exist_ok=True)
    chk_lines: list[str] = []
    for split, zip_name, gt_sub, count in (
        ("arxiv", "arxiv.zip", "arxiv_ground_truth", 55),
        ("github", "github.zip", "github_ground_truth", 75),
    ):
        zp = raw_dir / zip_name
        (raw_dir / gt_sub).mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zp, "w") as zf:
            for i in range(count):
                stem = f"{split}_doc_{i:03d}"
                zf.writestr(f"{split}/pdf/{stem}.pdf", f"%PDF-1.4 {stem}\n".encode())
                gt_file = raw_dir / gt_sub / f"{stem}.md"
                gt_file.write_text(f"# Heading {stem}\n\nBody text.", encoding="utf-8")
                chk_lines.append(f"{sha256_file(gt_file)}  {gt_sub}/{stem}.md")
        chk_lines.append(f"{sha256_file(zp)}  {zip_name}")

    chk_path = raw_dir / "checksums.sha256"
    chk_path.write_text("\n".join(sorted(chk_lines)) + "\n", encoding="utf-8")
    return chk_path


def test_prepare_readoc_seeded_sampling_and_checksum_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datasets.readoc.prepare as readoc_prep

    raw = tmp_path / "raw"
    chk = _write_fake_readoc_raw(raw)
    fake_png = _make_png_with_text_chunk("p", "1")

    def fake_render(pdf_bytes: bytes, doc_pages_dir: Path, dpi: int = 200) -> list[Path]:
        assert dpi == 200
        doc_pages_dir.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []
        for idx in (1, 2):
            out = doc_pages_dir / f"page_{idx:04d}.png"
            out.write_bytes(fake_png)
            paths.append(out)
        return paths

    monkeypatch.setattr(readoc_prep, "render_pdf_all_pages", fake_render)

    out_dir = tmp_path / "prepared"
    summary = prepare_readoc(raw, out_dir, chk, dpi=200, seed=20261202, skip_download=True)
    assert summary["doc_count"] == 130
    assert summary["page_count"] == 260
    assert (out_dir / "manifest.json").is_file()
    assert (out_dir / "model_manifest.json").is_file()
    assert len(list((out_dir / "ground_truth" / "arxiv").glob("*.md"))) == 55
    assert len(list((out_dir / "ground_truth" / "github").glob("*.md"))) == 75

    bad_chk = tmp_path / "bad.sha256"
    bad_chk.write_text(("0" * 64) + "  arxiv.zip\n", encoding="utf-8")
    with pytest.raises(ValueError, match="READoc verification failed"):
        prepare_readoc(raw, tmp_path / "bad_out", bad_chk, skip_download=True)


def test_readoc_scorer_joins_multipage_outputs_and_maps_metrics(tmp_path: Path) -> None:
    sc = load_scorer_manifest(REPO_ROOT / "scorers" / "readoc" / "scorer.yaml")
    assert sc.id == "readoc"

    gt_dir = tmp_path / "gt"
    (gt_dir / "arxiv").mkdir(parents=True)
    (gt_dir / "github").mkdir(parents=True)
    (gt_dir / "arxiv" / "docA.md").write_text("# A1\n\n## A2", encoding="utf-8")
    (gt_dir / "github" / "docB.md").write_text("# B1", encoding="utf-8")

    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "pages": [
                    {
                        "page_id": "arxiv__docA__p0002",
                        "doc_id": "docA",
                        "page_index": 2,
                        "doc_type": "arxiv",
                    },
                    {
                        "page_id": "arxiv__docA__p0001",
                        "doc_id": "docA",
                        "page_index": 1,
                        "doc_type": "arxiv",
                    },
                    {
                        "page_id": "github__docB__p0001",
                        "doc_id": "docB",
                        "page_index": 1,
                        "doc_type": "github",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    preds = tmp_path / "preds"
    (preds / "pages").mkdir(parents=True)
    (preds / "pages" / "arxiv__docA__p0001.md").write_text("# A1", encoding="utf-8")
    (preds / "pages" / "arxiv__docA__p0002.md").write_text("## A2", encoding="utf-8")
    (preds / "pages" / "github__docB__p0001.md").write_text("# B1", encoding="utf-8")

    joined = join_predictions_by_doc(preds, gt_dir, manifest)
    assert joined[("arxiv", "docA")] == "# A1\n\n## A2"
    assert joined[("github", "docB")] == "# B1"

    seen_calls: list[tuple[str, str]] = []

    def fake_eval(gold_md: str, pred_md: str) -> dict[str, Any]:
        seen_calls.append((gold_md, pred_md))
        score = 1.0 if gold_md == pred_md else 0.0
        return {
            "plain": SimpleNamespace(
                metric_dict={"metrics": {"edit_dist_sim": score, "f_measure": score}}
            ),
            "head": SimpleNamespace(
                metric_dict={"concated": {"edit_dist_sim": score}, "logical": {"teds": score}}
            ),
            "table": SimpleNamespace(metric_dict={"mapped": {"teds_min": score}}),
            "order": SimpleNamespace(
                metric_dict={"segment": {"kendall_tau": score}, "word": {"kendall_tau": score}}
            ),
        }

    out_json = tmp_path / "score.json"
    res = run_readoc_scorer(preds, gt_dir, out_json, manifest_path=manifest, evaluator=fake_eval)
    assert len(seen_calls) == 2
    assert res["overall"] == 100.0
    assert res["metrics"]["head_teds"] == 100.0
    assert res["by_doc_type"]["arxiv"]["overall"] == 100.0
    assert res["by_doc_type"]["github"]["overall"] == 100.0
