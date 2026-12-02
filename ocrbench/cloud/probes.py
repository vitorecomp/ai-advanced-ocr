"""Scripted capability-probe evaluation against probe ground truth."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ocrbench.manifests import ModelManifest

_PROBE_CAPABILITIES: tuple[tuple[str, str], ...] = (
    ("bounding_boxes", "probe_bbox"),
    ("figures_charts", "probe_chart"),
    ("forms", "probe_form"),
)


def _find_probe_gt(dataset_path: Path | None, datasets_dir: Path | None) -> Path | None:
    candidates: list[Path] = []
    if dataset_path is not None:
        candidates.append(dataset_path.parent / "ground_truth" / "probe_gt.json")
    if datasets_dir is not None:
        candidates.append(datasets_dir / "probes" / "ground_truth" / "probe_gt.json")
    for path in candidates:
        if path.is_file():
            return path
    return None


def _resolve_gt_entry(
    gt_pages: dict[str, Any], cap_key: str, default_pid: str
) -> dict[str, Any] | None:
    for entry in gt_pages.values():
        if isinstance(entry, dict) and entry.get("doc_type") == cap_key:
            return entry
    fallback = gt_pages.get(default_pid)
    return fallback if isinstance(fallback, dict) else None


def _valid_nonempty_boxes(box_path: Path) -> bool:
    if not box_path.is_file():
        return False
    try:
        parsed = json.loads(box_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(parsed, (list, dict)) and bool(parsed)


def evaluate_probe_checks(
    model: ModelManifest,
    outputs_dir: Path,
    *,
    dataset_path: Path | None = None,
    datasets_dir: Path | None = None,
    status: str = "finished",
) -> dict[str, dict[str, Any]]:
    """Evaluate probe outputs against probe_gt.json when probe_checks.json is absent."""
    checks_path = outputs_dir / "probe_checks.json"
    if checks_path.is_file():
        raw = json.loads(checks_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}

    if status != "finished":
        return {}

    gt_path = _find_probe_gt(dataset_path, datasets_dir)
    if gt_path is None:
        return {}
    gt_pages = json.loads(gt_path.read_text(encoding="utf-8")).get("pages")
    if not isinstance(gt_pages, dict):
        return {}

    returns_boxes = bool(model.capabilities.get("returns_boxes", False))
    checks: dict[str, dict[str, Any]] = {}
    for cap_key, default_pid in _PROBE_CAPABILITIES:
        entry = _resolve_gt_entry(gt_pages, cap_key, default_pid)
        if entry is None:
            continue
        pid = str(entry.get("page_id") or default_pid)
        declared = model.capabilities.get(cap_key, "no")
        md_path = outputs_dir / "pages" / f"{pid}.md"
        md_text = md_path.read_text(encoding="utf-8") if md_path.is_file() else ""
        req = [str(s) for s in (entry.get("required_substrings") or [])]
        missing = [s for s in req if s not in md_text]
        text_ok = bool(md_text.strip()) and not missing

        check_boxes = cap_key == "bounding_boxes" and returns_boxes
        box_ok = (
            _valid_nonempty_boxes(outputs_dir / "boxes" / f"{pid}.json") if check_boxes else True
        )
        scripted_passed = text_ok and box_ok

        not_applicable = str(declared).lower() == "no" and not check_boxes
        if not_applicable:
            probe_status = "not_applicable"
            notes = "Capability declared as 'no'; probe check informational only."
        elif scripted_passed:
            probe_status = "confirmed"
            notes = "All scripted probe checks passed."
        else:
            probe_status = "contradicted"
            reasons: list[str] = []
            if not md_text.strip():
                reasons.append("empty markdown output")
            elif missing:
                reasons.append(f"missing substrings: {', '.join(missing)}")
            if check_boxes and not box_ok:
                reasons.append(f"missing or invalid boxes/{pid}.json")
            notes = "; ".join(reasons)

        evidence_parts = [f"pages/{pid}.md ({len(req) - len(missing)}/{len(req)} substrings)"]
        if check_boxes:
            evidence_parts.append(f"boxes/{pid}.json ({'valid' if box_ok else 'missing/invalid'})")
        checks[cap_key] = {
            "declared": declared,
            "probe_status": probe_status,
            "scripted_passed": scripted_passed,
            "evidence": "; ".join(evidence_parts),
            "notes": notes,
        }
    return checks
