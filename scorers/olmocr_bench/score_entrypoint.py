#!/usr/bin/env python3
"""Container entrypoint wrapping olmOCR-bench's pinned olmocr.bench.benchmark scorer."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

SCORER_ID = "olmocr_bench"
SCORER_VERSION = "0.4.x"
SCORER_COMMIT = "f7cfe4c22098b154c76b6ec950d1c0a464eecf8d"

_OVERALL_RE = re.compile(
    r"^candidate\s*:\s*Average Score:\s*([0-9.]+)%\s*(?:±\s*([0-9.]+)%)?",
    re.MULTILINE,
)
_TYPE_RE = re.compile(
    r"^\s{4}([a-zA-Z0-9_]+)\s*:\s*([0-9.]+)%\s*average pass rate over\s*(\d+)\s*tests",
    re.MULTILINE,
)
_JSONL_RE = re.compile(
    r"^\s{8}([^\s:]+)\s*:\s*([0-9.]+)%\s*\((\d+)/(\d+)\s*tests\)",
    re.MULTILINE,
)


def _resolve_prediction_file(predictions_dir: Path, page_id: str) -> Path | None:
    for candidate in (
        predictions_dir / "pages" / f"{page_id}.md",
        predictions_dir / f"{page_id}.md",
    ):
        if candidate.is_file():
            return candidate
    return None


def stage_olmocr_inputs(
    predictions_dir: Path,
    ground_truth_dir: Path,
    staged_dir: Path,
    manifest_path: Path | None = None,
) -> Path:
    """Stage JSONLs, pdfs/, and candidate/<split>/<stem>_pg<page>_repeat1.md files."""
    staged_dir.mkdir(parents=True, exist_ok=True)
    pdfs_src = ground_truth_dir / "pdfs"
    if not pdfs_src.is_dir():
        raise FileNotFoundError(f"pdfs/ directory not found in {ground_truth_dir}")
    (staged_dir / "pdfs").symlink_to(pdfs_src.resolve())

    jsonl_files = sorted(ground_truth_dir.glob("*.jsonl"))
    if not jsonl_files:
        raise FileNotFoundError(f"No .jsonl test files found in {ground_truth_dir}")
    for jf in jsonl_files:
        (staged_dir / jf.name).symlink_to(jf.resolve())

    candidate_dir = staged_dir / "candidate"
    candidate_dir.mkdir(parents=True, exist_ok=True)

    if manifest_path is not None and manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = manifest.get("pages", [])
    else:
        entries = []
        for p in sorted(pdfs_src.rglob("*.pdf")):
            rel = p.relative_to(pdfs_src)
            split_name = rel.parts[0] if len(rel.parts) > 1 else "default"
            entries.append(
                {
                    "page_id": f"{split_name}__{rel.stem}",
                    "doc_id": rel.as_posix(),
                    "page_index": 1,
                }
            )

    for entry in entries:
        page_id = str(entry["page_id"])
        doc_rel = str(entry["doc_id"])
        page_idx = int(entry.get("page_index", 1))
        rel_no_ext = Path(doc_rel).with_suffix("")
        out_md = candidate_dir / f"{rel_no_ext.as_posix()}_pg{page_idx}_repeat1.md"
        out_md.parent.mkdir(parents=True, exist_ok=True)

        pred_src = _resolve_prediction_file(predictions_dir, page_id)
        content = pred_src.read_text(encoding="utf-8") if pred_src is not None else ""
        out_md.write_text(content, encoding="utf-8")

    return candidate_dir


def parse_benchmark_stdout(stdout: str) -> dict[str, Any]:
    """Parse olmocr.bench.benchmark summary output into standardized schema."""
    overall_match = _OVERALL_RE.search(stdout)
    if not overall_match:
        raise ValueError(
            "Could not parse candidate Average Score from olmocr.bench.benchmark output"
        )

    overall = float(overall_match.group(1))
    ci_half = float(overall_match.group(2)) if overall_match.group(2) else None

    by_test_type: dict[str, dict[str, Any]] = {}
    for m in _TYPE_RE.finditer(stdout):
        by_test_type[m.group(1)] = {
            "pass_rate": float(m.group(2)),
            "tests": int(m.group(3)),
        }

    by_doc_type: dict[str, dict[str, Any]] = {}
    for m in _JSONL_RE.finditer(stdout):
        name = m.group(1).removesuffix(".jsonl")
        by_doc_type[name] = {
            "overall": float(m.group(2)),
            "passed": int(m.group(3)),
            "total": int(m.group(4)),
        }

    return {
        "scorer": SCORER_ID,
        "scorer_version": SCORER_VERSION,
        "scorer_commit": SCORER_COMMIT,
        "overall": overall,
        "metrics": {
            "overall_pass_rate": overall,
            "ci95_half_width": ci_half,
            "by_test_type": by_test_type,
        },
        "by_doc_type": by_doc_type,
    }


def run_olmocr_scorer(
    predictions_dir: Path,
    ground_truth_dir: Path,
    output_json: Path,
    manifest_path: Path | None = None,
    skip_baseline: bool = False,
    runner_cmd: list[str] | None = None,
) -> dict[str, Any]:
    """Stage predictions, run olmocr.bench.benchmark, and emit standardized JSON."""
    with tempfile.TemporaryDirectory(prefix="olmocr_score_") as tmpdir:
        tmp_path = Path(tmpdir)
        staged_dir = tmp_path / "bench_data"
        stage_olmocr_inputs(
            predictions_dir=predictions_dir,
            ground_truth_dir=ground_truth_dir,
            staged_dir=staged_dir,
            manifest_path=manifest_path,
        )
        cmd = list(runner_cmd) if runner_cmd else [sys.executable, "-m", "olmocr.bench.benchmark"]
        cmd.extend(["--dir", str(staged_dir), "--candidate", "candidate"])
        if skip_baseline:
            cmd.append("--skip_baseline")

        home_dir = tmp_path / "home"
        home_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["HOME"] = str(home_dir)
        env["XDG_CACHE_HOME"] = str(home_dir / ".cache")

        proc = subprocess.run(cmd, check=False, capture_output=True, text=True, env=env)
        if proc.returncode != 0:
            raise RuntimeError(
                f"olmocr.bench.benchmark exited {proc.returncode}:\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        parsed = parse_benchmark_stdout(proc.stdout)
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(json.dumps(parsed, indent=2) + "\n", encoding="utf-8")
        return parsed


def main() -> int:
    parser = argparse.ArgumentParser(description="Run pinned olmOCR-bench scorer.")
    parser.add_argument("--predictions-dir", type=Path, required=True)
    parser.add_argument("--ground-truth-dir", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--skip-baseline", action="store_true")
    args = parser.parse_args()

    run_olmocr_scorer(
        predictions_dir=args.predictions_dir,
        ground_truth_dir=args.ground_truth_dir,
        output_json=args.output_json,
        manifest_path=args.manifest,
        skip_baseline=args.skip_baseline,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
