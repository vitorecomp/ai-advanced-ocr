#!/usr/bin/env python3
"""Container entrypoint wrapping OmniDocBench's pinned pdf_validation.py scorer."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

SCORER_ID = "omnidocbench"
SCORER_VERSION = "1.6.0"
SCORER_COMMIT = "3b9b0bb6c778fff2a28c9123e2616443f1888296"


def _resolve_prediction_file(predictions_dir: Path, page_id: str) -> Path | None:
    for candidate in (
        predictions_dir / "pages" / f"{page_id}.md",
        predictions_dir / f"{page_id}.md",
    ):
        if candidate.is_file():
            return candidate
    return None


def stage_omnidoc_inputs(
    predictions_dir: Path,
    ground_truth_dir: Path,
    staged_pred_dir: Path,
    manifest_path: Path | None = None,
) -> Path:
    """Copy predicted markdowns into <image_stem>.md filenames, keeping empty outputs."""
    gt_json_path = ground_truth_dir / "OmniDocBench.json"
    if not gt_json_path.is_file():
        raise FileNotFoundError(f"OmniDocBench.json not found in {ground_truth_dir}")

    gt_pages = json.loads(gt_json_path.read_text(encoding="utf-8"))
    gt_stems = [Path(str(entry["page_info"]["image_path"])).stem for entry in gt_pages]

    page_to_stem: dict[str, str] = {}
    if manifest_path is not None and manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for entry in manifest.get("pages", []):
            pid = str(entry["page_id"])
            stem = Path(str(entry["rel_image_path"])).stem
            page_to_stem[pid] = stem
    else:
        for stem in gt_stems:
            page_to_stem[stem] = stem

    staged_pred_dir.mkdir(parents=True, exist_ok=True)
    stem_to_page = {stem: pid for pid, stem in page_to_stem.items()}
    for stem in gt_stems:
        pid = stem_to_page.get(stem, stem)
        src = _resolve_prediction_file(predictions_dir, pid)
        content = src.read_text(encoding="utf-8") if src is not None else ""
        (staged_pred_dir / f"{stem}.md").write_text(content, encoding="utf-8")

    return gt_json_path


def build_eval_config(
    gt_json_path: Path,
    staged_pred_dir: Path,
    workers: int,
    enable_cdm: bool = True,
) -> dict[str, Any]:
    """Build OmniDocBench end2end_eval YAML config dictionary."""
    formula_metrics = ["Edit_dist", "CDM"] if enable_cdm else ["Edit_dist"]
    formula_cfg: dict[str, Any] = {"metric": formula_metrics}
    if enable_cdm:
        formula_cfg["cdm_workers"] = workers
    return {
        "end2end_eval": {
            "metrics": {
                "text_block": {"metric": ["Edit_dist"]},
                "display_formula": formula_cfg,
                # Keep TEDS and quick_match single-threaded: upstream OmniDocBench spawns
                # forked multiprocessing.Process workers inside ThreadPoolExecutor when >1,
                # causing GIL contention and POSIX fork-in-threads futex deadlocks.
                # CDM uses ProcessPoolExecutor cleanly and scales with cdm_workers.
                "table": {"metric": ["TEDS", "Edit_dist"], "teds_workers": 1},
                "reading_order": {"metric": ["Edit_dist"]},
            },
            "dataset": {
                "dataset_name": "end2end_dataset",
                "ground_truth": {"data_path": str(gt_json_path)},
                "prediction": {"data_path": str(staged_pred_dir)},
                "match_method": "quick_match",
                "match_workers": 1,
                "quick_match_truncated_timeout_sec": 300,
                "match_timeout_sec": 420,
                "timeout_fallback_max_chunk_span": 10,
                "timeout_fallback_order_penalty": 0.10,
            },
        }
    }


def parse_omnidoc_outputs(run_summary_path: Path, metric_result_path: Path) -> dict[str, Any]:
    """Convert OmniDocBench result JSONs into the standardized scorer schema."""
    summary = json.loads(run_summary_path.read_text(encoding="utf-8"))
    metric_res = json.loads(metric_result_path.read_text(encoding="utf-8"))
    nb = summary.get("notebook_metric_summary", {})
    nb_metrics = nb.get("metrics", {})

    def _val(key: str) -> float | None:
        item = nb_metrics.get(key)
        return item.get("notebook_value") if isinstance(item, dict) else None

    overall = nb.get("overall_notebook")
    text_edit = _val("text_block_Edit_dist")
    formula_cdm = _val("display_formula_CDM")
    table_teds = _val("table_TEDS")
    table_teds_s = _val("table_TEDS_structure_only")
    read_order = _val("reading_order_Edit_dist")

    by_doc_type: dict[str, dict[str, float | None]] = {}
    text_pages = metric_res.get("text_block", {}).get("page", {}).get("Edit_dist", {})
    cdm_pages = metric_res.get("display_formula", {}).get("page", {}).get("CDM", {})
    teds_pages = metric_res.get("table", {}).get("page", {}).get("TEDS", {})
    ro_pages = metric_res.get("reading_order", {}).get("page", {}).get("Edit_dist", {})

    doc_types = {
        k.split("data_source: ", 1)[1]
        for mapping in (text_pages, cdm_pages, teds_pages, ro_pages)
        for k in mapping
        if k.startswith("data_source: ")
    }
    for dt in sorted(doc_types):
        key = f"data_source: {dt}"
        t_ed = text_pages.get(key)
        f_cdm = cdm_pages.get(key)
        tb_teds = teds_pages.get(key)
        ro_ed = ro_pages.get(key)
        dt_overall = (
            ((1.0 - t_ed) * 100.0 + (f_cdm * 100.0) + (tb_teds * 100.0)) / 3.0
            if t_ed is not None and f_cdm is not None and tb_teds is not None
            else None
        )
        by_doc_type[dt] = {
            "overall": round(dt_overall, 4) if dt_overall is not None else None,
            "text_edit_dist": t_ed,
            "formula_cdm": round(f_cdm * 100.0, 4) if f_cdm is not None else None,
            "table_teds": round(tb_teds * 100.0, 4) if tb_teds is not None else None,
            "reading_order_edit_dist": ro_ed,
        }

    return {
        "scorer": SCORER_ID,
        "scorer_version": SCORER_VERSION,
        "scorer_commit": SCORER_COMMIT,
        "overall": round(overall, 4) if overall is not None else None,
        "metrics": {
            "text_edit_dist": text_edit,
            "formula_cdm": formula_cdm,
            "table_teds": table_teds,
            "table_teds_s": table_teds_s,
            "reading_order_edit_dist": read_order,
        },
        "by_doc_type": by_doc_type,
    }


def run_omnidoc_scorer(
    predictions_dir: Path,
    ground_truth_dir: Path,
    output_json: Path,
    manifest_path: Path | None = None,
    workers: int = 2,
    enable_cdm: bool = True,
    omnidoc_root: Path = Path("/opt/omnidocbench"),
) -> dict[str, Any]:
    """Stage predictions, invoke pdf_validation.py, and write standardized output JSON."""
    with tempfile.TemporaryDirectory(prefix="omnidoc_score_") as tmpdir:
        tmp = Path(tmpdir)
        staged_preds = tmp / "predictions"
        gt_json_path = stage_omnidoc_inputs(
            predictions_dir=predictions_dir,
            ground_truth_dir=ground_truth_dir,
            staged_pred_dir=staged_preds,
            manifest_path=manifest_path,
        )
        cfg_path = tmp / "eval.yaml"
        cfg_path.write_text(
            yaml.safe_dump(
                build_eval_config(
                    gt_json_path, staged_preds, workers=workers, enable_cdm=enable_cdm
                ),
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        work_cwd = tmp / "run_cwd"
        work_cwd.mkdir(parents=True, exist_ok=True)
        for item in ("src", "metrics", "pdf_validation.py", "pyproject.toml"):
            src_item = omnidoc_root / item
            if src_item.exists():
                (work_cwd / item).symlink_to(src_item)

        home_dir = tmp / "home"
        home_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["HOME"] = str(home_dir)
        env["MPLCONFIGDIR"] = str(home_dir / ".mpl")

        proc = subprocess.run(
            [sys.executable, str(work_cwd / "pdf_validation.py"), "--config", str(cfg_path)],
            cwd=work_cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"pdf_validation.py exited {proc.returncode}:\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        result_dir = work_cwd / "result"
        summary_files = sorted(result_dir.glob("*_run_summary.json"))
        metric_files = sorted(result_dir.glob("*_metric_result.json"))
        if not summary_files or not metric_files:
            raise RuntimeError(f"Expected OmniDocBench outputs missing in {result_dir}")
        parsed = parse_omnidoc_outputs(summary_files[0], metric_files[0])
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(json.dumps(parsed, indent=2) + "\n", encoding="utf-8")
        return parsed


def main() -> int:
    parser = argparse.ArgumentParser(description="Run pinned OmniDocBench scorer.")
    parser.add_argument("--predictions-dir", type=Path, required=True)
    parser.add_argument("--ground-truth-dir", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--disable-cdm", action="store_true")
    parser.add_argument("--omnidoc-root", type=Path, default=Path("/opt/omnidocbench"))
    args = parser.parse_args()

    run_omnidoc_scorer(
        predictions_dir=args.predictions_dir,
        ground_truth_dir=args.ground_truth_dir,
        output_json=args.output_json,
        manifest_path=args.manifest,
        workers=args.workers,
        enable_cdm=not args.disable_cdm,
        omnidoc_root=args.omnidoc_root,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
