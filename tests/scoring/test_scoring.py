"""Hermetic unit and scorer-check tests for datasets, scorers, and ocrbench.scoring."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_speed_set_prefix_balance() -> None:
    data = yaml.safe_load((REPO_ROOT / "datasets" / "speed_set.yaml").read_text(encoding="utf-8"))
    assert data["page_count"] == 500
    pages = data["pages"]
    assert len(pages) == 500
    assert len({p["page_id"] for p in pages}) == 500

    totals: dict[str, int] = {}
    for p in pages:
        totals[p["doc_type"]] = totals.get(p["doc_type"], 0) + 1
        assert len(p["sha256"]) == 64
    assert len(totals) == 10

    counts: dict[str, int] = dict.fromkeys(totals, 0)
    for k, p in enumerate(pages, start=1):
        counts[p["doc_type"]] += 1
        for dt, target in totals.items():
            assert abs(counts[dt] - k * (target / 500.0)) < 1.0


def test_sample_scorer_known_inputs(tmp_path: Path) -> None:
    from scorers.sample.score import score_sample

    sample_dir = REPO_ROOT / "datasets" / "sample"
    perfect_out = score_sample(
        predictions_dir=sample_dir / "ground_truth",
        ground_truth_dir=sample_dir / "ground_truth",
        manifest_path=sample_dir / "manifest.json",
    )
    assert perfect_out["overall"] == 100.0
    assert perfect_out["metrics"]["pages_total"] == 5
    assert perfect_out["metrics"]["pages_nonempty"] == 5

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    zero_out = score_sample(
        predictions_dir=empty_dir,
        ground_truth_dir=sample_dir / "ground_truth",
        manifest_path=sample_dir / "manifest.json",
    )
    assert zero_out["overall"] == 0.0
    assert zero_out["metrics"]["pages_nonempty"] == 0

    partial_dir = tmp_path / "partial"
    partial_dir.mkdir()
    shutil.copy2(sample_dir / "ground_truth" / "sample_01.md", partial_dir / "sample_01.md")
    (partial_dir / "sample_02.md").write_text("", encoding="utf-8")
    partial_out = score_sample(
        predictions_dir=partial_dir,
        ground_truth_dir=sample_dir / "ground_truth",
        manifest_path=sample_dir / "manifest.json",
    )
    assert partial_out["overall"] == pytest.approx(20.0, abs=0.01)
    assert partial_out["metrics"]["pages_nonempty"] == 1


def test_omnidoc_scorer_staging_and_known_output(tmp_path: Path) -> None:
    from scorers.omnidocbench.score_entrypoint import (
        build_eval_config,
        run_omnidoc_scorer,
        stage_omnidoc_inputs,
    )

    eval_cfg = build_eval_config(tmp_path / "gt.json", tmp_path / "preds", workers=16)
    end2end = eval_cfg["end2end_eval"]
    assert end2end["metrics"]["display_formula"]["cdm_workers"] == 16
    assert end2end["metrics"]["table"]["teds_workers"] == 1
    assert end2end["dataset"]["match_workers"] == 1

    gt_dir = tmp_path / "gt"
    gt_dir.mkdir()
    gt_json = [
        {"page_info": {"image_path": "p1.png", "page_attribute": {"data_source": "book"}}},
        {"page_info": {"image_path": "p2.jpg", "page_attribute": {"data_source": "note"}}},
    ]
    (gt_dir / "OmniDocBench.json").write_text(json.dumps(gt_json), encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "pages": [
                    {"page_id": "id_1", "rel_image_path": "p1.png"},
                    {"page_id": "id_2", "rel_image_path": "p2.jpg"},
                ]
            }
        ),
        encoding="utf-8",
    )
    preds = tmp_path / "preds"
    preds.mkdir()
    (preds / "id_1.md").write_text("# Hello", encoding="utf-8")
    staged = tmp_path / "staged"
    stage_omnidoc_inputs(preds, gt_dir, staged, manifest_path=manifest)
    assert (staged / "p1.md").read_text(encoding="utf-8") == "# Hello"
    assert (staged / "p2.md").read_text(encoding="utf-8") == ""

    fake_root = tmp_path / "fake_omni"
    fake_root.mkdir()
    (fake_root / "pdf_validation.py").write_text(
        """import json, pathlib
res = pathlib.Path("result")
res.mkdir(exist_ok=True)
(res / "predictions_quick_match_run_summary.json").write_text(json.dumps({
    "notebook_metric_summary": {
        "overall_notebook": 85.0,
        "metrics": {
            "text_block_Edit_dist": {"notebook_value": 0.1},
            "display_formula_CDM": {"notebook_value": 80.0},
            "table_TEDS": {"notebook_value": 85.0},
            "table_TEDS_structure_only": {"notebook_value": 90.0},
            "reading_order_Edit_dist": {"notebook_value": 0.12},
        }
    }
}))
(res / "predictions_quick_match_metric_result.json").write_text(json.dumps({
    "text_block": {"page": {"Edit_dist": {"data_source: book": 0.1}}},
    "display_formula": {"page": {"CDM": {"data_source: book": 0.8}}},
    "table": {"page": {"TEDS": {"data_source: book": 0.85}}},
    "reading_order": {"page": {"Edit_dist": {"data_source: book": 0.12}}},
}))
""",
        encoding="utf-8",
    )
    out_json = tmp_path / "omni_score.json"
    parsed = run_omnidoc_scorer(
        preds, gt_dir, out_json, manifest_path=manifest, workers=1, omnidoc_root=fake_root
    )
    assert parsed["overall"] == 85.0
    assert parsed["by_doc_type"]["book"]["overall"] == pytest.approx(85.0, abs=0.01)


def test_olmocr_scorer_staging_and_known_output(tmp_path: Path) -> None:
    from scorers.olmocr_bench.score_entrypoint import run_olmocr_scorer, stage_olmocr_inputs

    gt_dir = tmp_path / "gt"
    (gt_dir / "pdfs" / "arxiv_math").mkdir(parents=True)
    (gt_dir / "pdfs" / "arxiv_math" / "paper1.pdf").write_bytes(b"%PDF-1.4\n")
    (gt_dir / "arxiv_math.jsonl").write_text('{"id":"1"}\n', encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "pages": [
                    {
                        "page_id": "arxiv_math__paper1",
                        "doc_id": "arxiv_math/paper1.pdf",
                        "page_index": 1,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    preds = tmp_path / "preds"
    preds.mkdir()
    (preds / "arxiv_math__paper1.md").write_text("Equation $x=1$", encoding="utf-8")

    staged = tmp_path / "staged"
    cand = stage_olmocr_inputs(preds, gt_dir, staged, manifest_path=manifest)
    got_md = (cand / "arxiv_math" / "paper1_pg1_repeat1.md").read_text(encoding="utf-8")
    assert got_md == "Equation $x=1$"

    staged_nom = tmp_path / "staged_no_manifest"
    cand_nom = stage_olmocr_inputs(preds, gt_dir, staged_nom, manifest_path=None)
    assert (cand_nom / "arxiv_math" / "paper1_pg1_repeat1.md").read_text(
        encoding="utf-8"
    ) == "Equation $x=1$"

    fake_script = tmp_path / "fake_bench.py"
    fake_script.write_text(
        """print('''Final Summary with 95% Confidence Intervals:
candidate            : Average Score: 82.4% ± 1.1% (average of per-JSONL scores)
    math    : 83.0% average pass rate over 10 tests

    Results by JSONL file:
        arxiv_math.jsonl              : 83.0% (83/100 tests)
        baseline                      : 99.7% (10/10 tests)
''')
""",
        encoding="utf-8",
    )
    out_json = tmp_path / "olm_score.json"
    res = run_olmocr_scorer(
        preds,
        gt_dir,
        out_json,
        manifest_path=manifest,
        runner_cmd=[sys.executable, str(fake_script)],
    )
    assert res["overall"] == 82.4
    assert res["metrics"]["ci95_half_width"] == 1.1
    assert res["by_doc_type"]["arxiv_math"]["passed"] == 83


def test_prepare_checksum_mismatch_raises(tmp_path: Path) -> None:
    from datasets.omnidocbench.prepare import prepare_omnidocbench

    raw = tmp_path / "raw"
    (raw / "images").mkdir(parents=True)
    (raw / "OmniDocBench.json").write_text("[]", encoding="utf-8")
    chk = tmp_path / "checksums.sha256"
    chk.write_text(("0" * 64) + "  OmniDocBench.json\n", encoding="utf-8")
    with pytest.raises(ValueError, match="verification failed"):
        prepare_omnidocbench(raw, tmp_path / "out", chk, skip_download=True)


def test_scoring_plugin_local_and_container() -> None:
    from ocrbench.images import ImagesLock
    from ocrbench.manifests import load_dataset_manifest, load_scorer_manifest
    from ocrbench.scoring import score_outputs

    dataset = load_dataset_manifest(REPO_ROOT / "datasets" / "sample" / "dataset.yaml")
    scorer = load_scorer_manifest(REPO_ROOT / "scorers" / "sample" / "scorer.yaml")
    sample_dir = REPO_ROOT / "datasets" / "sample"

    scored = score_outputs(
        predictions_dir=sample_dir / "ground_truth",
        ground_truth_dir=sample_dir / "ground_truth",
        dataset=dataset,
        scorer=scorer,
        local=True,
    )
    assert scored["overall"] == 100.0
    assert scored["scorer"] == "sample"

    omni_scorer = load_scorer_manifest(REPO_ROOT / "scorers" / "omnidocbench" / "scorer.yaml")
    captured_cmds: list[list[str]] = []

    def fake_runner(cmd: Any, cwd: Path | None) -> None:
        cmd_list = list(cmd)
        captured_cmds.append(cmd_list)
        for idx, tok in enumerate(cmd_list):
            if tok == "-v" and ":/work/output:rw" in cmd_list[idx + 1]:
                host_out = Path(cmd_list[idx + 1].split(":/work/output:rw")[0])
                (host_out / "score.json").write_text(
                    json.dumps(
                        {
                            "scorer": "omnidocbench",
                            "scorer_version": "1.6.0",
                            "scorer_commit": omni_scorer.upstream["commit"],
                            "overall": 91.5,
                            "metrics": {"text_edit_dist": 0.05},
                            "by_doc_type": {},
                        }
                    ),
                    encoding="utf-8",
                )

    c_res = score_outputs(
        predictions_dir=sample_dir / "ground_truth",
        ground_truth_dir=sample_dir / "ground_truth",
        dataset=dataset,
        scorer=omni_scorer,
        local=False,
        # An explicit empty lock keeps this test independent of the repo's images.lock.yaml.
        images_lock=ImagesLock(registry="ghcr.io/example/repo", models={}, scorers={}),
        container_runtime="podman",
        command_runner=fake_runner,
    )
    assert c_res["overall"] == 91.5
    assert "--network=none" in captured_cmds[0]
    assert "--pids-limit" in captured_cmds[0]
    assert "MAGICK_THREAD_LIMIT=1" in captured_cmds[0]
    assert "OMP_NUM_THREADS=1" in captured_cmds[0]
    assert "--workers" not in captured_cmds[0]
    ep_idx = captured_cmds[0].index("--entrypoint")
    assert captured_cmds[0][ep_idx + 1] == ""
    assert captured_cmds[0][ep_idx + 2] == str(omni_scorer.container["image_name"])

    c_res_workers = score_outputs(
        predictions_dir=sample_dir / "ground_truth",
        ground_truth_dir=sample_dir / "ground_truth",
        dataset=dataset,
        scorer=omni_scorer,
        local=False,
        images_lock=ImagesLock(registry="ghcr.io/example/repo", models={}, scorers={}),
        container_runtime="podman",
        command_runner=fake_runner,
        workers=16,
    )
    assert c_res_workers["overall"] == 91.5
    w_idx = captured_cmds[1].index("--workers")
    assert captured_cmds[1][w_idx + 1] == "16"


def test_score_stage_cli(tmp_path: Path) -> None:
    from ocrbench.identity import compute_test_key
    from ocrbench.scoring import score_stage

    sample_dir = REPO_ROOT / "datasets" / "sample"
    res_dir = tmp_path / "results"
    (res_dir / "tests" / "accuracy").mkdir(parents=True)
    work_dir = tmp_path / "work"
    identity = {"kind": "accuracy"}
    test_key = compute_test_key(identity)
    arch_dir = work_dir / "archives" / test_key / "pages"
    arch_dir.mkdir(parents=True)
    for md in (sample_dir / "ground_truth").glob("*.md"):
        shutil.copy2(md, arch_dir / md.name)

    res_file = res_dir / "tests" / "accuracy" / f"fake__sample__{test_key[:12]}.json"
    res_payload = {
        "schema_version": 1,
        "test_key": test_key,
        "identity": identity,
        "kind": "accuracy",
        "status": "finished",
        "failure_reason": None,
        "model": "fake_ocr",
        "model_version": "1",
        "weights_revisions": [],
        "image_digest": "sha256:" + ("b" * 64),
        "harness_version": "1",
        "created_at": "2026-12-02T00:00:00Z",
        "run_id": "20261202T000000Z_12345678",
        "execution": {
            "shape": "cpu16",
            "machine_type": "c4-standard-16",
            "provisioning": "local",
            "startup_seconds": 0.1,
            "wall_seconds": 0.2,
            "peak_gpu_mem_mb": 0.0,
            "cpu_util_pct": 1.0,
            "gpu_util_pct": 0.0,
        },
        "dataset": "sample",
        "dataset_version": "1",
        "pages": {"total": 5, "succeeded": 5, "failed": 0, "cutoff": 0, "looped": 0},
        "timings_summary": {
            "total_inference_seconds": 0.1,
            "median_page_seconds": 0.02,
            "p95_page_seconds": 0.02,
        },
        "raw_outputs": {
            "archive_name": None,
            "archive_sha256": None,
            "archive_tag": None,
            "publishable": True,
        },
        "scoring": None,
    }
    res_file.write_text(json.dumps(res_payload), encoding="utf-8")

    rc = score_stage(
        {
            "repo_root": str(REPO_ROOT),
            "results_dir": str(res_dir),
            "datasets_dir": str(REPO_ROOT / "datasets"),
            "scorers_dir": str(REPO_ROOT / "scorers"),
            "work_dir": str(work_dir),
            "local": True,
        }
    )
    assert rc == 0
    updated = json.loads(res_file.read_text(encoding="utf-8"))
    assert updated["scoring"]["overall"] == 100.0


def test_score_stage_concurrency_planner_and_parallel_execution(tmp_path: Path) -> None:
    import threading

    from ocrbench.errors import BenchError
    from ocrbench.identity import compute_test_key
    from ocrbench.manifests import load_dataset_manifest, load_scorer_manifest
    from ocrbench.scoring import score_stage
    from ocrbench.scoring.stage import _resolve_concurrency, _ScoreJob

    omni_ds = load_dataset_manifest(REPO_ROOT / "datasets" / "omnidocbench" / "dataset.yaml")
    omni_sc = load_scorer_manifest(REPO_ROOT / "scorers" / "omnidocbench" / "scorer.yaml")
    readoc_ds = load_dataset_manifest(REPO_ROOT / "datasets" / "readoc" / "dataset.yaml")
    readoc_sc = load_scorer_manifest(REPO_ROOT / "scorers" / "readoc" / "scorer.yaml")

    def _job(idx: int, ds: Any, sc: Any) -> _ScoreJob:
        return _ScoreJob(
            res_path=tmp_path / f"job_{idx}.json",
            res_data={},
            ds_id=ds.id,
            dataset=ds,
            scorer=sc,
            digest="sha256:" + ("0" * 64),
        )

    mixed_jobs = [_job(i, omni_ds, omni_sc) for i in range(4)] + [
        _job(10 + i, readoc_ds, readoc_sc) for i in range(12)
    ]
    assert _resolve_concurrency(
        mixed_jobs, requested_jobs=None, requested_workers=None, cpu_count=128
    ) == (16, 29)
    assert _resolve_concurrency(
        mixed_jobs[:4], requested_jobs=None, requested_workers=None, cpu_count=128
    ) == (4, 32)
    assert _resolve_concurrency(
        mixed_jobs[:8], requested_jobs=None, requested_workers=None, cpu_count=16
    ) == (8, 3)
    assert _resolve_concurrency(
        mixed_jobs, requested_jobs=6, requested_workers=10, cpu_count=128
    ) == (6, 10)
    with pytest.raises(BenchError, match="--jobs"):
        _resolve_concurrency(mixed_jobs, requested_jobs=0, requested_workers=None, cpu_count=8)
    with pytest.raises(BenchError, match="--workers"):
        _resolve_concurrency(mixed_jobs, requested_jobs=None, requested_workers=0, cpu_count=8)

    # Prove two pending accuracy tests actually execute concurrently in score_stage.
    sample_dir = REPO_ROOT / "datasets" / "sample"
    res_dir = tmp_path / "results"
    (res_dir / "tests" / "accuracy").mkdir(parents=True)
    work_dir = tmp_path / "work"
    res_files: list[Path] = []
    for tag in ("m1", "m2", "m3"):
        identity = {"kind": "accuracy", "model": tag}
        test_key = compute_test_key(identity)
        pages_dir = work_dir / "collect" / test_key / "outputs" / "pages"
        pages_dir.mkdir(parents=True)
        for md in (sample_dir / "ground_truth").glob("*.md"):
            shutil.copy2(md, pages_dir / md.name)
        rf = res_dir / "tests" / "accuracy" / f"{tag}__sample__{test_key[:12]}.json"
        rf.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "test_key": test_key,
                    "identity": identity,
                    "kind": "accuracy",
                    "status": "finished",
                    "failure_reason": None,
                    "model": tag,
                    "model_version": "1",
                    "weights_revisions": [],
                    "image_digest": "sha256:" + ("b" * 64),
                    "harness_version": "1",
                    "created_at": "2026-12-02T00:00:00Z",
                    "run_id": "20261202T000000Z_12345678",
                    "execution": {
                        "shape": "cpu16",
                        "machine_type": "c4-standard-16",
                        "provisioning": "local",
                        "startup_seconds": 0.1,
                        "wall_seconds": 0.2,
                        "peak_gpu_mem_mb": 0.0,
                        "cpu_util_pct": 1.0,
                        "gpu_util_pct": 0.0,
                    },
                    "dataset": "sample",
                    "dataset_version": "1",
                    "pages": {"total": 5, "succeeded": 5, "failed": 0, "cutoff": 0, "looped": 0},
                    "timings_summary": {
                        "total_inference_seconds": 0.1,
                        "median_page_seconds": 0.02,
                        "p95_page_seconds": 0.02,
                    },
                    "raw_outputs": {
                        "archive_name": None,
                        "archive_sha256": None,
                        "archive_tag": None,
                        "publishable": True,
                    },
                    "scoring": None,
                }
            ),
            encoding="utf-8",
        )
        res_files.append(rf)

    barrier = threading.Barrier(3, timeout=5.0)

    def parallel_runner(cmd: Any, cwd: Path | None) -> None:
        barrier.wait()
        cmd_list = list(cmd)
        out_path = Path(cmd_list[cmd_list.index("--output-json") + 1])
        out_path.write_text(
            json.dumps(
                {
                    "scorer": "sample",
                    "scorer_version": "1.0.0",
                    "scorer_commit": "local",
                    "overall": 99.0,
                    "metrics": {"edit_similarity": 99.0},
                    "by_doc_type": {},
                }
            ),
            encoding="utf-8",
        )

    rc = score_stage(
        {
            "repo_root": str(REPO_ROOT),
            "results_dir": str(res_dir),
            "datasets_dir": str(REPO_ROOT / "datasets"),
            "scorers_dir": str(REPO_ROOT / "scorers"),
            "work_dir": str(work_dir),
            "local": True,
            "jobs": 3,
        },
        command_runner=parallel_runner,
    )
    assert rc == 0
    for rf in res_files:
        assert json.loads(rf.read_text(encoding="utf-8"))["scoring"]["overall"] == 99.0
