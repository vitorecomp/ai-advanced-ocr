"""Input loading and output artifact serialization for ocrbench.runner."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ocrbench.runner.contract import (
    AdapterBase,
    ModelRuntimeConfig,
    PageInput,
    PageResult,
    PermanentFailureError,
)
from ocrbench.runner.metrics import compute_input_manifest_sha256, sha256_bytes


def load_pages_in_memory(input_dir: Path) -> tuple[list[PageInput], str]:
    """Read manifest and load all page images into memory before timing inference."""
    manifest_path = input_dir / "manifest.json"
    if not manifest_path.is_file():
        alt = input_dir / "model_manifest.json"
        if alt.is_file():
            manifest_path = alt
        else:
            raise PermanentFailureError("model_error", f"Missing manifest.json in {input_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_pages = manifest.get("pages")
    if not isinstance(raw_pages, list):
        raise PermanentFailureError("model_error", f"Manifest {manifest_path} missing 'pages' list")

    pages: list[PageInput] = []
    digest_pairs: list[tuple[str, str]] = []
    for entry in raw_pages:
        page_id = str(entry["page_id"])
        rel_path = str(entry["rel_image_path"])
        img_path = input_dir / "pages" / rel_path
        image_bytes = img_path.read_bytes() if img_path.is_file() else b""
        image_sha = sha256_bytes(image_bytes) if img_path.is_file() else ""
        pages.append(
            PageInput(
                page_id=page_id,
                rel_image_path=rel_path,
                image_bytes=image_bytes,
                image_sha256=image_sha,
            )
        )
        digest_pairs.append((page_id, image_sha))
    return pages, compute_input_manifest_sha256(digest_pairs)


def write_page_artifacts(
    output_dir: Path,
    config: ModelRuntimeConfig,
    page: PageInput,
    result: PageResult,
) -> None:
    """Write normalized per-page Markdown and optional boxes JSON."""
    pages_dir = output_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    md_text = "" if result.status == "failed" else result.markdown
    (pages_dir / f"{page.page_id}.md").write_text(md_text, encoding="utf-8")
    if config.returns_boxes and result.boxes is not None and result.status != "failed":
        boxes_dir = output_dir / "boxes"
        boxes_dir.mkdir(parents=True, exist_ok=True)
        (boxes_dir / f"{page.page_id}.json").write_text(
            json.dumps(result.boxes, ensure_ascii=False), encoding="utf-8"
        )


def format_timing(
    page: PageInput,
    pass_index: int,
    pages_in_flight: int,
    result: PageResult,
    inference_seconds: float,
) -> str:
    """Serialize one timings.jsonl record."""
    md_len = 0 if result.status == "failed" else len(result.markdown)
    return json.dumps(
        {
            "page_id": page.page_id,
            "pass_index": pass_index,
            "pages_in_flight": pages_in_flight,
            "status": result.status,
            "inference_seconds": round(inference_seconds, 6),
            "input_bytes": len(page.image_bytes),
            "output_chars": md_len,
            "error": result.error,
        },
        ensure_ascii=False,
    )


def load_resumed_outputs(
    output_dir: Path,
    pages: Sequence[PageInput],
    config: ModelRuntimeConfig,
) -> tuple[set[str], dict[str, str]]:
    """Inspect output_dir for already-completed pages from a prior attempt.

    Returns (completed_page_ids, kept_timing_lines_by_page_id). Pages previously recorded
    with status == 'failed' are NOT skipped so they are re-inferred on resume.
    """
    raw_by_id: dict[str, dict[str, Any]] = {}
    timings_path = output_dir / "timings.jsonl"
    if timings_path.is_file():
        for line in timings_path.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                rec = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict) and rec.get("page_id"):
                raw_by_id[str(rec["page_id"])] = rec

    completed_ids: set[str] = set()
    kept_timings: dict[str, str] = {}
    pages_dir = output_dir / "pages"
    for page in pages:
        md_path = pages_dir / f"{page.page_id}.md"
        if page.page_id in raw_by_id:
            rec = raw_by_id[page.page_id]
            if rec.get("status") != "failed" and md_path.is_file():
                completed_ids.add(page.page_id)
                kept_timings[page.page_id] = json.dumps(rec, ensure_ascii=False)
        elif md_path.is_file() and md_path.stat().st_size > 0:
            md_text = md_path.read_text(encoding="utf-8", errors="replace")
            completed_ids.add(page.page_id)
            kept_timings[page.page_id] = format_timing(
                page,
                1,
                config.accuracy_pages_in_flight,
                PageResult(markdown=md_text, status="ok"),
                0.0,
            )
    return completed_ids, kept_timings


def write_timings_file(output_dir: Path, lines: Sequence[str]) -> None:
    """Write timings.jsonl from an ordered sequence of serialized JSON lines."""
    (output_dir / "timings.jsonl").write_text(
        ("\n".join(lines) + "\n") if lines else "", encoding="utf-8"
    )


def write_run_meta(
    *,
    output_dir: Path,
    mode: str,
    config: ModelRuntimeConfig,
    status: str,
    failure_reason: dict[str, str] | None,
    model_load_seconds: float,
    warmup_seconds: float,
    wall_seconds: float,
    resources: tuple[float, float, float],
    manifest_sha256: str,
    adapter: AdapterBase | None,
) -> None:
    """Write run_meta.json recording timings, resource peaks, and provenance."""
    payload = {
        "mode": mode,
        "model": config.model,
        "status": status,
        "failure_reason": failure_reason,
        "model_load_seconds": round(model_load_seconds, 6),
        "warmup_seconds": round(warmup_seconds, 6),
        "wall_seconds": round(wall_seconds, 6),
        "peak_gpu_mem_mb": resources[0],
        "cpu_util_pct": resources[1],
        "gpu_util_pct": resources[2],
        "effective_settings": config.effective_settings,
        "weights_resolved": (
            adapter.resolved_weights()
            if adapter is not None
            else [
                {"id": w.id, "revision": w.revision, "source_used": "unloaded"}
                for w in config.weights
            ]
        ),
        "manifest_sha256": manifest_sha256,
        "engine_version": adapter.engine_version() if adapter is not None else "unknown",
        "library_versions": adapter.library_versions() if adapter is not None else {},
    }
    (output_dir / "run_meta.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
