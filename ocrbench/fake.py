"""Fake OCR model, PNG tEXt payload codec, local prepare, and local baseline scorer."""

import hashlib
import json
import shutil
import struct
import sys
import time
import zlib
from collections import defaultdict
from collections.abc import Mapping
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from ocrbench.errors import ValidationError
from ocrbench.identity import normalize_model_settings
from ocrbench.manifests import (
    DatasetManifest,
    ModelManifest,
    ScorerManifest,
    canonical_pages_sha256,
)
from ocrbench.results import is_speed_slice_valid

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def make_synthetic_png(text_payload: str, width: int = 32, height: int = 32) -> bytes:
    """Create a valid minimal RGB PNG carrying an ocrbench_text tEXt chunk."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\x00" + (b"\xff\xff\xff" * width)
    idat = zlib.compress(row * height)
    text_chunk = b"ocrbench_text\x00" + text_payload.encode("utf-8")
    return (
        _PNG_SIGNATURE
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"tEXt", text_chunk)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def extract_png_text(image_bytes: bytes) -> str | None:
    """Extract the ocrbench_text tEXt chunk from PNG bytes, or None if absent."""
    if not image_bytes.startswith(_PNG_SIGNATURE):
        return None
    pos = len(_PNG_SIGNATURE)
    while pos + 12 <= len(image_bytes):
        length = struct.unpack(">I", image_bytes[pos : pos + 4])[0]
        ctype = image_bytes[pos + 4 : pos + 8]
        data_start = pos + 8
        data_end = data_start + length
        if data_end + 4 > len(image_bytes):
            break
        if ctype == b"tEXt":
            payload = image_bytes[data_start:data_end]
            if b"\x00" in payload:
                key, val = payload.split(b"\x00", 1)
                if key == b"ocrbench_text":
                    return val.decode("utf-8", errors="replace")
        if ctype == b"IEND":
            break
        pos = data_end + 4
    return None


def sha256_file(path: Path) -> str:
    """Compute lowercase SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_expected_hashes(dataset_dir: Path, dataset: DatasetManifest) -> dict[str, str]:
    files_map = dataset.hashes.get("files")
    if isinstance(files_map, Mapping):
        return {str(k): str(v) for k, v in files_map.items()}
    checksums_rel = dataset.hashes.get("checksums_file")
    if isinstance(checksums_rel, str) and checksums_rel:
        cpath = dataset_dir / checksums_rel
        if not cpath.is_file():
            raise ValidationError(f"Missing checksums file: {cpath}")
        expected: dict[str, str] = {}
        for line in cpath.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(maxsplit=1)
            if len(parts) != 2:
                raise ValidationError(f"Malformed checksum line in {cpath}: {line!r}")
            expected[parts[1].strip()] = parts[0].strip()
        return expected
    return {}


def prepare_local_dataset(
    dataset_dir: Path,
    prepared_root: Path,
    dataset: DatasetManifest,
) -> Path:
    """Verify checksums and write local manifest.json + minimal model_manifest.json."""
    manifest_src = dataset_dir / "manifest.json"
    if not manifest_src.is_file():
        raise ValidationError(f"Dataset directory {dataset_dir} missing manifest.json")
    manifest_data = json.loads(manifest_src.read_text(encoding="utf-8"))
    pages = manifest_data.get("pages")
    if not isinstance(pages, list):
        raise ValidationError(f"Manifest {manifest_src} missing 'pages' list")

    expected_manifest_sha = dataset.hashes.get("manifest_sha256")
    if isinstance(expected_manifest_sha, str) and len(expected_manifest_sha) == 64:
        actual_sha = canonical_pages_sha256(pages)
        if actual_sha != expected_manifest_sha:
            raise ValidationError(
                f"Manifest page-list hash mismatch for {manifest_src}: "
                f"expected {expected_manifest_sha}, got {actual_sha}"
            )

    expected_hashes = _load_expected_hashes(dataset_dir, dataset)
    for rel_path, expected_sha in sorted(expected_hashes.items()):
        target = dataset_dir / rel_path
        if not target.is_file():
            raise ValidationError(f"Dataset {dataset.id} missing hashed file {target}")
        actual = sha256_file(target)
        if actual != expected_sha:
            raise ValidationError(
                f"Hash mismatch for {target}: expected {expected_sha}, got {actual}"
            )

    dest = prepared_root / dataset.id / dataset.version
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(manifest_src, dest / "manifest.json")

    model_manifest = {
        "dataset": manifest_data.get("dataset", dataset.id),
        "version": manifest_data.get("version", dataset.version),
        "pages": [
            {"page_id": str(p["page_id"]), "rel_image_path": str(p["rel_image_path"])}
            for p in pages
        ],
    }
    (dest / "model_manifest.json").write_text(
        json.dumps(model_manifest, indent=2) + "\n", encoding="utf-8"
    )

    for subdir in ("pages", "ground_truth"):
        src_sub = dataset_dir / subdir
        if src_sub.is_dir():
            shutil.copytree(src_sub, dest / subdir)
    return dest


def _run_fake_pass(
    *,
    pass_idx: int,
    pages: list[dict[str, Any]],
    input_dir: Path,
    pages_out: Path,
    timings_lines: list[str],
) -> tuple[dict[str, Any], str]:
    pass_start = time.perf_counter()
    failed_in_pass = 0
    digest_entries: list[dict[str, str]] = []
    for page in pages:
        page_id = str(page["page_id"])
        img_path = input_dir / "pages" / str(page["rel_image_path"])
        t0 = time.perf_counter()
        raw_bytes = img_path.read_bytes() if img_path.is_file() else b""
        digest_entries.append({"page_id": page_id, "sha256": hashlib.sha256(raw_bytes).hexdigest()})
        extracted = extract_png_text(raw_bytes) if raw_bytes else None
        if not raw_bytes or page_id.startswith("fail_") or extracted == "__FAIL__":
            (pages_out / f"{page_id}.md").write_text("", encoding="utf-8")
            status = "failed"
            error: str | None = "Simulated empty/failed page"
            out_chars = 0
            failed_in_pass += 1
        else:
            text = extracted if extracted is not None else f"# {page_id}\n\nFake OCR output.\n"
            (pages_out / f"{page_id}.md").write_text(text, encoding="utf-8")
            status = "ok"
            error = None
            out_chars = len(text)
        elapsed = max(time.perf_counter() - t0, 1e-6)
        timings_lines.append(
            json.dumps(
                {
                    "page_id": page_id,
                    "pass_index": pass_idx,
                    "pages_in_flight": 1,
                    "status": status,
                    "inference_seconds": round(elapsed, 6),
                    "input_bytes": len(raw_bytes),
                    "output_chars": out_chars,
                    "error": error,
                }
            )
        )
    pass_dur = max(time.perf_counter() - pass_start, 1e-6)
    pass_meta = {
        "pass_index": pass_idx,
        "pages_in_flight": 1,
        "pages_processed": len(pages),
        "failed_pages": failed_in_pass,
        "valid": is_speed_slice_valid(len(pages), failed_in_pass),
        "duration_seconds": round(pass_dur, 6),
        "pages_per_second": round(len(pages) / pass_dur, 3) if pages else 0.0,
        "peak_gpu_mem_mb": 0.0,
        "cpu_util_pct": 10.0,
        "gpu_util_pct": 0.0,
    }
    return pass_meta, canonical_pages_sha256(digest_entries)


def _write_fake_speed_summary(
    output_dir: Path,
    passes_meta: list[dict[str, Any]],
    page_count: int,
    wall_seconds: float,
    pass_count: int,
) -> None:
    all_valid = all(bool(p["valid"]) for p in passes_meta)
    summary = {
        "best_pages_in_flight": 1,
        "sweep": [
            {
                "pages_in_flight": 1,
                "duration_seconds": passes_meta[0]["duration_seconds"],
                "pages_processed": page_count,
                "failed_pages": passes_meta[0]["failed_pages"],
                "valid": passes_meta[0]["valid"],
                "pages_per_second": passes_meta[0]["pages_per_second"],
                "peak_gpu_mem_mb": 0.0,
                "cpu_util_pct": 10.0,
                "gpu_util_pct": 0.0,
                "status": "ok" if passes_meta[0]["valid"] else "invalid",
            }
        ],
        "passes": passes_meta,
        "valid": all_valid,
        "invalid_reason": None if all_valid else "More than 1% failed pages",
        "latency_p1_median_seconds": round(wall_seconds / max(page_count * pass_count, 1), 6),
        "latency_p1_p95_seconds": round(wall_seconds / max(page_count * pass_count, 1), 6),
        "cpu_bound": False,
    }
    (output_dir / "speed_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


def run_fake_model(
    *,
    mode: str,
    input_dir: Path,
    output_dir: Path,
    model: ModelManifest,
) -> int:
    """Run the deterministic fake OCR model following the docs/design.md adapter contract."""
    if mode not in ("accuracy", "speed", "probe"):
        raise ValueError(f"Unsupported mode {mode!r}")

    model_manifest = input_dir / "model_manifest.json"
    manifest_path = model_manifest if model_manifest.is_file() else (input_dir / "manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pages: list[dict[str, Any]] = list(manifest.get("pages", []))

    config_path = input_dir / "model_config.json"
    if config_path.is_file():
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
        effective_settings = dict(cfg.get("effective_settings", {}))
    else:
        effective_settings = normalize_model_settings(model, kind=mode)

    pages_out = output_dir / "pages"
    pages_out.mkdir(parents=True, exist_ok=True)
    wall_start = time.perf_counter()
    timings_lines: list[str] = []
    pass_count = 3 if mode == "speed" else 1
    pass_results = [
        _run_fake_pass(
            pass_idx=pass_idx,
            pages=pages,
            input_dir=input_dir,
            pages_out=pages_out,
            timings_lines=timings_lines,
        )
        for pass_idx in range(1, pass_count + 1)
    ]
    passes_meta = [pr[0] for pr in pass_results]
    computed_manifest_sha = pass_results[0][1] if pass_results else canonical_pages_sha256([])

    wall_seconds = max(time.perf_counter() - wall_start, 1e-6)
    (output_dir / "timings.jsonl").write_text("\n".join(timings_lines) + "\n", encoding="utf-8")
    run_meta = {
        "mode": mode,
        "model": model.id,
        "status": "finished",
        "failure_reason": None,
        "model_load_seconds": 0.001,
        "warmup_seconds": 0.001,
        "wall_seconds": round(wall_seconds, 6),
        "peak_gpu_mem_mb": 0.0,
        "cpu_util_pct": 10.0,
        "gpu_util_pct": 0.0,
        "effective_settings": effective_settings,
        "weights_resolved": [
            {"id": w["id"], "revision": w["revision"], "source_used": "local_fake"}
            for w in model.weights_revisions
        ],
        "manifest_sha256": computed_manifest_sha,
        "engine_version": "fake-0.1.0",
        "library_versions": {"python": sys.version.split()[0]},
    }
    (output_dir / "run_meta.json").write_text(json.dumps(run_meta, indent=2), encoding="utf-8")
    if mode == "speed":
        _write_fake_speed_summary(output_dir, passes_meta, len(pages), wall_seconds, pass_count)
    return 0


def _similarity(pred: str, truth: str) -> float:
    norm_pred = " ".join(pred.split())
    norm_truth = " ".join(truth.split())
    if not norm_truth and not norm_pred:
        return 100.0
    return SequenceMatcher(None, norm_pred, norm_truth).ratio() * 100.0


def score_local_outputs(
    *,
    predictions_dir: Path,
    ground_truth_dir: Path,
    manifest: Mapping[str, Any],
    scorer: ScorerManifest,
    scorer_image_digest: str,
) -> dict[str, Any]:
    """Deterministic stdlib scorer for local synthetic tests (never drops failed pages)."""
    pages = manifest.get("pages", [])
    by_type_scores: dict[str, list[float]] = defaultdict(list)
    all_scores: list[float] = []
    exact_matches = 0

    for page in pages:
        page_id = str(page["page_id"])
        doc_type = str(page.get("doc_type", "unknown"))
        pred_file = predictions_dir / f"{page_id}.md"
        gt_file = ground_truth_dir / f"{page_id}.md"
        pred_text = pred_file.read_text(encoding="utf-8") if pred_file.is_file() else ""
        gt_text = gt_file.read_text(encoding="utf-8") if gt_file.is_file() else ""
        sim = _similarity(pred_text, gt_text)
        all_scores.append(sim)
        by_type_scores[doc_type].append(sim)
        if pred_text.strip() == gt_text.strip():
            exact_matches += 1

    overall = round(sum(all_scores) / len(all_scores), 2) if all_scores else 0.0
    exact_rate = round((exact_matches / len(all_scores)) * 100.0, 2) if all_scores else 0.0
    by_doc_type = {
        dtype: {"similarity": round(sum(vals) / len(vals), 2), "pages": len(vals)}
        for dtype, vals in sorted(by_type_scores.items())
    }
    return {
        "scorer": scorer.id,
        "scorer_version": scorer.version,
        "scorer_commit": str(scorer.upstream["commit"]),
        "scorer_image_digest": scorer_image_digest,
        "scored_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "overall": overall,
        "metrics": {
            "normalized_similarity": overall,
            "exact_match_rate": exact_rate,
            "pages_scored": len(all_scores),
        },
        "by_doc_type": by_doc_type,
    }
