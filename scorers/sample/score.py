#!/usr/bin/env python3
"""Hermetic scorer for the five-page synthetic sample dataset."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def levenshtein_distance(a: str, b: str) -> int:
    """Compute Levenshtein edit distance between two strings."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ch_a in enumerate(a, start=1):
        curr = [i]
        for j, ch_b in enumerate(b, start=1):
            cost = 0 if ch_a == ch_b else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def normalized_similarity(pred: str, gt: str) -> float:
    """Return 1 - normalized Levenshtein distance in [0.0, 1.0]."""
    if not pred and not gt:
        return 1.0
    denom = max(len(pred), len(gt))
    if denom == 0:
        return 1.0
    return max(0.0, 1.0 - (levenshtein_distance(pred, gt) / denom))


def normalize_whitespace(text: str) -> str:
    """Collapse runs of whitespace to single spaces for stable matching."""
    return " ".join(text.split())


def score_page(pred_text: str, gt_record: dict[str, Any]) -> dict[str, float]:
    """Score one predicted page against its ground-truth record."""
    expected_md = str(gt_record.get("expected_markdown", ""))
    required = [str(s) for s in gt_record.get("required_substrings", [])]

    pred_norm = normalize_whitespace(pred_text)
    gt_norm = normalize_whitespace(expected_md)
    edit_sim = normalized_similarity(pred_norm, gt_norm)

    if not required:
        substr_recall = 1.0 if pred_norm else 0.0
    else:
        hits = sum(1 for sub in required if sub in pred_text)
        substr_recall = hits / len(required)

    page_score = ((0.7 * edit_sim) + (0.3 * substr_recall)) * 100.0
    return {
        "edit_similarity": edit_sim,
        "substring_recall": substr_recall,
        "overall": page_score,
        "nonempty": 1.0 if pred_text.strip() else 0.0,
    }


def _load_manifest_pages(
    manifest_path: Path | None, gt_pages: dict[str, Any]
) -> list[tuple[str, str]]:
    """Return ordered list of (page_id, doc_type) pairs."""
    if manifest_path is not None and manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        out: list[tuple[str, str]] = []
        for entry in manifest.get("pages", []):
            pid = str(entry["page_id"])
            dtype = str(entry.get("doc_type") or gt_pages.get(pid, {}).get("doc_type", "unknown"))
            out.append((pid, dtype))
        return out
    return [(pid, str(rec.get("doc_type", "unknown"))) for pid, rec in sorted(gt_pages.items())]


def score_sample(
    predictions_dir: Path,
    ground_truth_dir: Path,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Score all pages in the synthetic sample dataset."""
    gt_file = ground_truth_dir / "sample_gt.json"
    if not gt_file.is_file():
        raise FileNotFoundError(f"Sample ground truth not found: {gt_file}")
    gt_data = json.loads(gt_file.read_text(encoding="utf-8"))
    gt_pages: dict[str, Any] = gt_data.get("pages", {})
    page_entries = _load_manifest_pages(manifest_path, gt_pages)
    if not page_entries:
        raise ValueError("No pages found to score in sample dataset")

    pred_pages_dir = (
        predictions_dir / "pages" if (predictions_dir / "pages").is_dir() else predictions_dir
    )

    per_type: dict[str, list[dict[str, float]]] = {}
    all_scores: list[dict[str, float]] = []

    for page_id, doc_type in page_entries:
        if page_id not in gt_pages:
            raise KeyError(f"Missing ground truth for sample page_id: {page_id}")
        pred_file = pred_pages_dir / f"{page_id}.md"
        pred_text = pred_file.read_text(encoding="utf-8") if pred_file.is_file() else ""
        page_res = score_page(pred_text, gt_pages[page_id])
        all_scores.append(page_res)
        per_type.setdefault(doc_type, []).append(page_res)

    n = len(all_scores)
    overall = sum(s["overall"] for s in all_scores) / n
    edit_sim = sum(s["edit_similarity"] for s in all_scores) / n
    substr_recall = sum(s["substring_recall"] for s in all_scores) / n
    nonempty = int(sum(s["nonempty"] for s in all_scores))

    by_doc_type = {
        dtype: {
            "overall": round(sum(x["overall"] for x in items) / len(items), 4),
            "edit_similarity": round(sum(x["edit_similarity"] for x in items) / len(items), 4),
            "substring_recall": round(sum(x["substring_recall"] for x in items) / len(items), 4),
            "pages": len(items),
        }
        for dtype, items in sorted(per_type.items())
    }

    return {
        "scorer": "sample",
        "scorer_version": "1.0.0",
        "scorer_commit": "local",
        "overall": round(overall, 4),
        "metrics": {
            "edit_similarity": round(edit_sim, 4),
            "substring_recall": round(substr_recall, 4),
            "pages_total": n,
            "pages_nonempty": nonempty,
        },
        "by_doc_type": by_doc_type,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Score model outputs on the five-page synthetic sample dataset."
    )
    parser.add_argument(
        "--predictions-dir",
        type=Path,
        required=True,
        help="Directory containing predicted <page_id>.md files (or pages/<page_id>.md).",
    )
    parser.add_argument(
        "--ground-truth-dir",
        type=Path,
        required=True,
        help="Directory containing sample_gt.json.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Optional path to dataset manifest.json.",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        required=True,
        help="Path to write standardized score JSON.",
    )
    args = parser.parse_args()

    result = score_sample(
        predictions_dir=args.predictions_dir,
        ground_truth_dir=args.ground_truth_dir,
        manifest_path=args.manifest,
    )
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
