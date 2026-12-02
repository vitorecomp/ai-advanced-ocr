#!/usr/bin/env python3
"""Container entrypoint wrapping MDPBench's pinned MultimodalOCR/MDPBench scorer."""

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

SCORER_ID = "mdpbench"
SCORER_VERSION = "1.0"
SCORER_COMMIT = "5770b5c93855027207b3d6511f11d108853a18c3"

LATIN_LANGS = ("DE", "EN", "ES", "FR", "ID", "IT", "NL", "PT", "VI")
NON_LATIN_LANGS = ("AR", "HI", "JP", "KO", "RU", "TH", "ZH", "ZH-T")


def _resolve_prediction_file(predictions_dir: Path, page_id: str) -> Path | None:
    for candidate in (
        predictions_dir / "pages" / f"{page_id}.md",
        predictions_dir / f"{page_id}.md",
    ):
        if candidate.is_file():
            return candidate
    return None


def _find_gt_json(ground_truth_dir: Path) -> Path:
    for name in ("MDPBench_public.json", "MDPBench_demo.json"):
        cand = ground_truth_dir / name
        if cand.is_file():
            return cand
    json_files = sorted(ground_truth_dir.glob("*.json"))
    if json_files:
        return json_files[0]
    raise FileNotFoundError(f"MDPBench JSON ground truth not found in {ground_truth_dir}")


def stage_mdpbench_inputs(
    predictions_dir: Path,
    ground_truth_dir: Path,
    staged_pred_dir: Path,
    manifest_path: Path | None = None,
) -> Path:
    """Copy predicted markdowns into <image_stem>.md filenames, keeping empty outputs."""
    gt_json_path = _find_gt_json(ground_truth_dir)
    gt_pages = json.loads(gt_json_path.read_text(encoding="utf-8"))
    gt_stems = [Path(str(entry["page_info"]["image_path"])).stem for entry in gt_pages]

    stem_to_page: dict[str, str] = {}
    if manifest_path is not None and manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for entry in manifest.get("pages", []):
            pid = str(entry["page_id"])
            stem = Path(str(entry["rel_image_path"])).stem
            stem_to_page[stem] = pid
    else:
        for stem in gt_stems:
            stem_to_page[stem] = stem

    staged_pred_dir.mkdir(parents=True, exist_ok=True)
    for stem in gt_stems:
        pid = stem_to_page.get(stem, stem)
        src = _resolve_prediction_file(predictions_dir, pid)
        content = src.read_text(encoding="utf-8") if src is not None else ""
        (staged_pred_dir / f"{stem}.md").write_text(content, encoding="utf-8")
    return gt_json_path


def build_eval_config(gt_json_path: Path, staged_pred_dir: Path) -> dict[str, Any]:
    """Build MDPBench end2end_eval YAML config dictionary."""
    return {
        "end2end_eval": {
            "metrics": {
                "text_block": {"metric": ["Edit_dist"]},
                "display_formula": {"metric": ["Edit_dist", "CDM"]},
                "table": {"metric": ["TEDS", "Edit_dist"]},
                "reading_order": {"metric": ["Edit_dist"]},
            },
            "dataset": {
                "dataset_name": "end2end_dataset",
                "ground_truth": {"data_path": str(gt_json_path)},
                "prediction": {"data_path": str(staged_pred_dir)},
                "match_method": "quick_match",
            },
        }
    }


def parse_mdpbench_results(
    result_folder: Path,
    mdpbench_root: Path = Path("/opt/multimodalocr/MDPBench"),
) -> dict[str, Any]:
    """Compute scheme2 overall and per-language metrics via MDPBench calculate_scores."""
    tools_dir = mdpbench_root / "tools"
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    from calculate_scores import (  # type: ignore[import-not-found]
        compute_present_tasks_overall,
        lang_from_img_id,
        load_formula_scores_and_counts,
        load_table_scores_and_counts,
        load_text_scores_and_counts,
    )

    prefix = result_folder.name
    split_overalls: dict[str, float | None] = {}
    by_doc_type: dict[str, dict[str, Any]] = {}

    for split in ("All", "digit", "photo"):
        text_s, n_text = load_text_scores_and_counts(
            result_folder=result_folder, ocr_prefix=prefix, split_tag=split
        )
        formula_s, n_formula = load_formula_scores_and_counts(
            result_folder=result_folder, ocr_prefix=prefix, split_tag=split
        )
        table_s, n_table = load_table_scores_and_counts(
            result_folder=result_folder, ocr_prefix=prefix, split_tag=split, metric="TEDS"
        )
        frames = [
            df.join(cnt, how="outer")
            for df, cnt in ((text_s, n_text), (formula_s, n_formula), (table_s, n_table))
            if not df.empty
        ]
        if not frames:
            split_overalls[split] = 0.0 if split == "All" else None
            continue
        pages = frames[0]
        for extra in frames[1:]:
            pages = pages.join(extra, how="outer")
        pages.index.name = "img_id"
        pages["lang"] = [lang_from_img_id(str(idx)) for idx in pages.index]
        scored = compute_present_tasks_overall(pages, empty_policy="nan")
        split_val = scored["overall_i_scheme2"].mean(skipna=True)
        split_overalls[split] = (
            round(float(split_val) * 100.0, 4) if split_val == split_val else 0.0
        )

        if split == "All":
            for lang, grp in scored.groupby("lang"):
                lang_key = str(lang)
                mean_val = grp["overall_i_scheme2"].mean(skipna=True)
                by_doc_type[lang_key] = {
                    "overall": round(float(mean_val) * 100.0, 4) if mean_val == mean_val else 0.0,
                    "pages": int(len(grp)),
                }

    latin_vals = [
        by_doc_type[k.lower()]["overall"] for k in LATIN_LANGS if k.lower() in by_doc_type
    ]
    non_latin_vals = []
    for k in NON_LATIN_LANGS:
        raw_k = "zh-CHT" if k == "ZH-T" else k.lower()
        if raw_k in by_doc_type:
            non_latin_vals.append(by_doc_type[raw_k]["overall"])

    return {
        "scorer": SCORER_ID,
        "scorer_version": SCORER_VERSION,
        "scorer_commit": SCORER_COMMIT,
        "overall": split_overalls.get("All", 0.0),
        "metrics": {
            "digit_overall": split_overalls.get("digit"),
            "photo_overall": split_overalls.get("photo"),
            "latin_avg": round(sum(latin_vals) / len(latin_vals), 4) if latin_vals else None,
            "non_latin_avg": (
                round(sum(non_latin_vals) / len(non_latin_vals), 4) if non_latin_vals else None
            ),
            "pt_overall": (by_doc_type.get("pt") or {}).get("overall"),
        },
        "by_doc_type": by_doc_type,
    }


def run_mdpbench_scorer(
    predictions_dir: Path,
    ground_truth_dir: Path,
    output_json: Path,
    manifest_path: Path | None = None,
    mdpbench_root: Path = Path("/opt/multimodalocr/MDPBench"),
) -> dict[str, Any]:
    """Stage predictions, run MDPBench pdf_validation.py --slim, and emit score JSON."""
    with tempfile.TemporaryDirectory(prefix="mdpbench_score_") as tmpdir:
        tmp = Path(tmpdir)
        staged_preds = tmp / "predictions"
        gt_json_path = stage_mdpbench_inputs(
            predictions_dir=predictions_dir,
            ground_truth_dir=ground_truth_dir,
            staged_pred_dir=staged_preds,
            manifest_path=manifest_path,
        )
        cfg_path = tmp / "eval.yaml"
        cfg_path.write_text(
            yaml.safe_dump(build_eval_config(gt_json_path, staged_preds), sort_keys=False),
            encoding="utf-8",
        )
        work_cwd = tmp / "run_cwd"
        work_cwd.mkdir(parents=True, exist_ok=True)
        for item in ("dataset", "metrics", "registry", "task", "utils", "pdf_validation.py"):
            src = mdpbench_root / item
            if src.exists():
                (work_cwd / item).symlink_to(src)

        home_dir = tmp / "home"
        home_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["HOME"] = str(home_dir)
        env["MPLCONFIGDIR"] = str(home_dir / ".mpl")

        proc = subprocess.run(
            [
                sys.executable,
                str(work_cwd / "pdf_validation.py"),
                "--config",
                str(cfg_path),
                "--slim",
            ],
            cwd=work_cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"MDPBench pdf_validation.py exited {proc.returncode}:\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        result_folder = work_cwd / "result" / "predictions_result"
        if not result_folder.is_dir():
            raise RuntimeError(f"Expected MDPBench result folder missing: {result_folder}")
        parsed = parse_mdpbench_results(result_folder, mdpbench_root=mdpbench_root)
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(json.dumps(parsed, indent=2) + "\n", encoding="utf-8")
        return parsed


def main() -> int:
    parser = argparse.ArgumentParser(description="Run pinned MDPBench scorer.")
    parser.add_argument("--predictions-dir", type=Path, required=True)
    parser.add_argument("--ground-truth-dir", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--mdpbench-root", type=Path, default=Path("/opt/multimodalocr/MDPBench"))
    args = parser.parse_args()

    run_mdpbench_scorer(
        predictions_dir=args.predictions_dir,
        ground_truth_dir=args.ground_truth_dir,
        output_json=args.output_json,
        manifest_path=args.manifest,
        mdpbench_root=args.mdpbench_root,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
