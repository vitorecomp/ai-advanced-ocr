#!/usr/bin/env python3
"""Container entrypoint wrapping READoc's pinned src/evaluation suite."""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

SCORER_ID = "readoc"
SCORER_VERSION = "0.1"
SCORER_COMMIT = "afa047715184ac319046ce0230a6109cd270e6fc"

EvaluatorFn = Callable[[str, str], dict[str, Any]]


def _resolve_prediction_file(predictions_dir: Path, page_id: str) -> Path | None:
    for candidate in (
        predictions_dir / "pages" / f"{page_id}.md",
        predictions_dir / f"{page_id}.md",
    ):
        if candidate.is_file():
            return candidate
    return None


def _collect_gt_docs(ground_truth_dir: Path) -> list[tuple[str, str, Path]]:
    docs: list[tuple[str, str, Path]] = []
    for split in ("arxiv", "github"):
        split_dir = ground_truth_dir / split
        if split_dir.is_dir():
            for md_path in sorted(split_dir.glob("*.md")):
                docs.append((split, md_path.stem, md_path))
    if not docs:
        for md_path in sorted(ground_truth_dir.glob("*.md")):
            docs.append(("default", md_path.stem, md_path))
    if not docs:
        raise FileNotFoundError(f"No READoc GT .md files found in {ground_truth_dir}")
    return docs


def join_predictions_by_doc(
    predictions_dir: Path,
    ground_truth_dir: Path,
    manifest_path: Path | None = None,
) -> dict[tuple[str, str], str]:
    """Assemble per-document prediction Markdown by joining pages in page_index order."""
    if manifest_path is not None and manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        grouped: dict[tuple[str, str], list[tuple[int, str]]] = defaultdict(list)
        for entry in manifest.get("pages", []):
            doc_type = str(entry.get("doc_type", "default"))
            doc_id = str(entry["doc_id"])
            page_idx = int(entry.get("page_index", 1))
            page_id = str(entry["page_id"])
            grouped[(doc_type, doc_id)].append((page_idx, page_id))

        joined: dict[tuple[str, str], str] = {}
        for key, items in grouped.items():
            parts: list[str] = []
            for _idx, pid in sorted(items, key=lambda pair: (pair[0], pair[1])):
                pred_file = _resolve_prediction_file(predictions_dir, pid)
                if pred_file is not None:
                    text = pred_file.read_text(encoding="utf-8").strip()
                    if text:
                        parts.append(text)
            joined[key] = "\n\n".join(parts)
        return joined

    joined = {}
    for split, stem, _gt_path in _collect_gt_docs(ground_truth_dir):
        direct = _resolve_prediction_file(predictions_dir, stem)
        if direct is not None:
            joined[(split, stem)] = direct.read_text(encoding="utf-8").strip()
            continue
        pattern = f"{split}__{stem}__p*.md"
        candidates = sorted((predictions_dir / "pages").glob(pattern)) or sorted(
            predictions_dir.glob(pattern)
        )
        parts = [p.read_text(encoding="utf-8").strip() for p in candidates]
        joined[(split, stem)] = "\n\n".join(part for part in parts if part)
    return joined


def _load_upstream_evaluator(readoc_root: Path) -> EvaluatorFn:
    eval_dir = readoc_root / "src" / "evaluation"
    if str(eval_dir) not in sys.path:
        sys.path.insert(0, str(eval_dir))
    from suite_e2e import file_evaluate  # type: ignore[import-not-found]

    return file_evaluate  # type: ignore[no-any-return]


def _extract_doc_metrics(eval_res: MappingLike) -> dict[str, float]:
    plain = eval_res["plain"].metric_dict.get("metrics", {})
    head = eval_res["head"].metric_dict
    order = eval_res["order"].metric_dict
    table_mapped = eval_res["table"].metric_dict.get("mapped", {})

    out: dict[str, float] = {}
    if "edit_dist_sim" in plain:
        out["text_eds"] = float(plain["edit_dist_sim"]) * 100.0
    if "f_measure" in plain:
        out["text_f1"] = float(plain["f_measure"]) * 100.0
    if "edit_dist_sim" in head.get("concated", {}):
        out["head_eds"] = float(head["concated"]["edit_dist_sim"]) * 100.0
    if "teds" in head.get("logical", {}):
        out["head_teds"] = float(head["logical"]["teds"]) * 100.0
    if "teds_min" in table_mapped:
        out["table_teds"] = float(table_mapped["teds_min"]) * 100.0
    if "kendall_tau" in order.get("segment", {}):
        out["seg_kt"] = float(order["segment"]["kendall_tau"])
    if "kendall_tau" in order.get("word", {}):
        out["word_kt"] = float(order["word"]["kendall_tau"])
    return out


MappingLike = Any


def _mean_metrics(records: list[dict[str, float]]) -> dict[str, float | None]:
    keys = ("head_teds", "head_eds", "text_eds", "text_f1", "table_teds", "seg_kt", "word_kt")
    summary: dict[str, float | None] = {}
    for k in keys:
        vals = [r[k] for r in records if k in r]
        summary[k] = round(sum(vals) / len(vals), 4) if vals else None
    return summary


def run_readoc_scorer(
    predictions_dir: Path,
    ground_truth_dir: Path,
    output_json: Path,
    manifest_path: Path | None = None,
    readoc_root: Path = Path("/opt/readoc"),
    evaluator: EvaluatorFn | None = None,
) -> dict[str, Any]:
    """Run READoc evaluation per document and emit standardized score.json."""
    gt_docs = _collect_gt_docs(ground_truth_dir)
    pred_map = join_predictions_by_doc(predictions_dir, ground_truth_dir, manifest_path)
    eval_fn = evaluator or _load_upstream_evaluator(readoc_root)

    all_records: list[dict[str, float]] = []
    by_split: dict[str, list[dict[str, float]]] = defaultdict(list)

    for split, stem, gt_path in gt_docs:
        gold_md = gt_path.read_text(encoding="utf-8")
        pred_md = pred_map.get((split, stem), "")
        raw_res = eval_fn(gold_md, pred_md)
        doc_metrics = _extract_doc_metrics(raw_res)
        all_records.append(doc_metrics)
        by_split[split].append(doc_metrics)

    overall_summary = _mean_metrics(all_records)
    by_doc_type: dict[str, dict[str, Any]] = {}
    for split, recs in sorted(by_split.items()):
        split_summary = _mean_metrics(recs)
        by_doc_type[split] = {
            "overall": split_summary["head_teds"],
            "docs": len(recs),
            **split_summary,
        }

    result = {
        "scorer": SCORER_ID,
        "scorer_version": SCORER_VERSION,
        "scorer_commit": SCORER_COMMIT,
        "overall": overall_summary["head_teds"],
        "metrics": overall_summary,
        "by_doc_type": by_doc_type,
    }
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Run pinned READoc scorer.")
    parser.add_argument("--predictions-dir", type=Path, required=True)
    parser.add_argument("--ground-truth-dir", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--readoc-root", type=Path, default=Path("/opt/readoc"))
    args = parser.parse_args()

    run_readoc_scorer(
        predictions_dir=args.predictions_dir,
        ground_truth_dir=args.ground_truth_dir,
        output_json=args.output_json,
        manifest_path=args.manifest,
        readoc_root=args.readoc_root,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
