#!/usr/bin/env python3
"""Born-digital Portuguese document scorer (micro-averaged char & word accuracy)."""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import Any

try:
    from rapidfuzz.distance.Levenshtein import (  # type: ignore[import-not-found]
        distance as _rf_distance,
    )
except ImportError:  # pragma: no cover - host fallback without rapidfuzz
    _rf_distance = None

SCORER_ID = "portuguese"
SCORER_VERSION = "1.0.0"
SCORER_COMMIT = "portuguese-born-digital-v1"


def _normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"```[a-zA-Z0-9_-]*\n?", "", text)
    text = re.sub(r"[#*_`>|]+", " ", text)
    return " ".join(text.split())


def _levenshtein_seq(a: Sequence[str], b: Sequence[str]) -> int:
    if _rf_distance is not None:
        return int(_rf_distance(a, b))
    if len(a) < len(b):
        a, b = b, a
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, item_a in enumerate(a, start=1):
        curr = [i]
        for j, item_b in enumerate(b, start=1):
            cost = 0 if item_a == item_b else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def _resolve_gt_file(gt_dir: Path, page_id: str) -> Path | None:
    for ext in (".txt", ".md"):
        cand = gt_dir / f"{page_id}{ext}"
        if cand.is_file():
            return cand
    return None


def _resolve_pred_file(pred_dir: Path, page_id: str) -> Path | None:
    for cand in (pred_dir / "pages" / f"{page_id}.md", pred_dir / f"{page_id}.md"):
        if cand.is_file():
            return cand
    return None


def _build_by_doc_type(
    by_doc_type_stats: dict[str, list[int]],
) -> dict[str, dict[str, Any]]:
    by_doc_type: dict[str, dict[str, Any]] = {}
    for dt, (tc, tce, tw, twe, cnt) in sorted(by_doc_type_stats.items()):
        dt_cer = min(1.0, tce / max(tc, 1))
        dt_wer = min(1.0, twe / max(tw, 1))
        dt_c_acc = max(0.0, (1.0 - dt_cer) * 100.0)
        dt_w_acc = max(0.0, (1.0 - dt_wer) * 100.0)
        by_doc_type[dt] = {
            "overall": round(0.5 * (dt_c_acc + dt_w_acc), 4),
            "char_accuracy": round(dt_c_acc, 4),
            "word_accuracy": round(dt_w_acc, 4),
            "cer": round(dt_cer, 6),
            "wer": round(dt_wer, 6),
            "pages": cnt,
        }
    return by_doc_type


def score_portuguese(
    predictions_dir: Path,
    ground_truth_dir: Path,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Score born-digital Portuguese predictions via micro-averaged char & word accuracy."""
    pages_meta: list[tuple[str, str]] = []
    if manifest_path is not None and manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for entry in manifest.get("pages", []):
            pages_meta.append((str(entry["page_id"]), str(entry.get("doc_type", "camara"))))
    else:
        for gt_path in sorted([*ground_truth_dir.glob("*.txt"), *ground_truth_dir.glob("*.md")]):
            pages_meta.append((gt_path.stem, "camara"))

    if not pages_meta:
        raise FileNotFoundError(f"No Portuguese ground-truth files found in {ground_truth_dir}")

    total_chars = total_char_edits = total_words = total_word_edits = nonempty = 0
    by_doc_type_stats: dict[str, list[int]] = {}

    for page_id, doc_type in pages_meta:
        gt_file = _resolve_gt_file(ground_truth_dir, page_id)
        if gt_file is None:
            raise FileNotFoundError(f"Missing Portuguese ground truth for {page_id}")
        gt_norm = _normalize_text(gt_file.read_text(encoding="utf-8"))
        pred_file = _resolve_pred_file(predictions_dir, page_id)
        pred_norm = _normalize_text(
            pred_file.read_text(encoding="utf-8") if pred_file is not None else ""
        )
        if pred_norm:
            nonempty += 1

        c_edits = _levenshtein_seq(pred_norm, gt_norm)
        gt_words = gt_norm.split()
        w_edits = _levenshtein_seq(pred_norm.split(), gt_words)
        total_chars += len(gt_norm)
        total_char_edits += c_edits
        total_words += len(gt_words)
        total_word_edits += w_edits
        stats = by_doc_type_stats.setdefault(doc_type, [0, 0, 0, 0, 0])
        stats[0] += len(gt_norm)
        stats[1] += c_edits
        stats[2] += len(gt_words)
        stats[3] += w_edits
        stats[4] += 1

    cer = min(1.0, total_char_edits / max(total_chars, 1))
    wer = min(1.0, total_word_edits / max(total_words, 1))
    char_acc = max(0.0, (1.0 - cer) * 100.0)
    word_acc = max(0.0, (1.0 - wer) * 100.0)
    overall = 0.5 * (char_acc + word_acc)
    return {
        "scorer": SCORER_ID,
        "scorer_version": SCORER_VERSION,
        "scorer_commit": SCORER_COMMIT,
        "overall": round(overall, 4),
        "metrics": {
            "char_accuracy": round(char_acc, 4),
            "word_accuracy": round(word_acc, 4),
            "cer": round(cer, 6),
            "wer": round(wer, 6),
            "pages_total": len(pages_meta),
            "pages_nonempty": nonempty,
        },
        "by_doc_type": _build_by_doc_type(by_doc_type_stats),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Portuguese born-digital scorer.")
    parser.add_argument("--predictions-dir", type=Path, required=True)
    parser.add_argument("--ground-truth-dir", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--output-json", type=Path, required=True)
    args = parser.parse_args()

    result = score_portuguese(args.predictions_dir, args.ground_truth_dir, args.manifest)
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
