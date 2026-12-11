"""Hermetic unit tests for ocrbench.runner using deterministic fake adapters."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ocrbench.runner import (
    AdapterBase,
    ModelRuntimeConfig,
    PageInput,
    PageResult,
    SpeedConfig,
    detect_repetition_loop,
    run_benchmark,
)
from ocrbench.runner.metrics import compute_input_manifest_sha256


class FakeClock:
    """Deterministic monotonic clock controlled by fake adapters."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, delta: float) -> None:
        self.now += delta


_ACTIVE_CLOCK = FakeClock()


class _BaseFakeAdapter(AdapterBase):
    def load(self) -> None:
        _ACTIVE_CLOCK.advance(1.5)

    def warmup(self, sample_pages: Sequence[PageInput]) -> None:
        _ACTIVE_CLOCK.advance(0.5)

    def engine_version(self) -> str:
        return "fake-engine-1.0"

    def library_versions(self) -> dict[str, str]:
        return {"fake_lib": "1.0.0"}


class FakeSuccessAdapter(_BaseFakeAdapter):
    """Fake adapter supporting accuracy boxes, page failures, and loop detection."""

    def infer_page(self, page: PageInput) -> PageResult:
        _ACTIVE_CLOCK.advance(0.1)
        if page.page_id.startswith("fail_"):
            raise RuntimeError("Simulated per-page OCR error")
        if page.page_id.startswith("loop_"):
            return PageResult(markdown=("repeat-token-" * 80))
        return PageResult(
            markdown=f"# {page.page_id}\n\nParsed text.",
            boxes=[{"bbox": [0, 0, 100, 50], "label": "text"}],
        )


class FakeThroughputDropAdapter(_BaseFakeAdapter):
    """Peaks at pif=4 and degrades at pif=8 so sweep halts."""

    def infer_batch(self, pages: Sequence[PageInput]) -> list[PageResult]:
        pif = len(pages)
        per_batch_time = {1: 0.2, 2: 0.25, 4: 0.3, 8: 2.0}.get(pif, 2.0)
        _ACTIVE_CLOCK.advance(per_batch_time)
        return [PageResult(markdown=f"# {p.page_id}") for p in pages]

    def infer_page(self, page: PageInput) -> PageResult:
        _ACTIVE_CLOCK.advance(0.2)
        return PageResult(markdown=f"# {page.page_id}")


class FakeOomAt4Adapter(_BaseFakeAdapter):
    """Succeeds at pif=1..2 and throws CUDA OOM at pif=4."""

    def infer_batch(self, pages: Sequence[PageInput]) -> list[PageResult]:
        if len(pages) >= 4:
            raise RuntimeError("CUDA out of memory while allocating tensor")
        _ACTIVE_CLOCK.advance(0.1)
        return [PageResult(markdown=f"# {p.page_id}") for p in pages]

    def infer_page(self, page: PageInput) -> PageResult:
        _ACTIVE_CLOCK.advance(0.1)
        return PageResult(markdown=f"# {page.page_id}")


class FakeOomAt1Adapter(_BaseFakeAdapter):
    """Throws CUDA OOM immediately at pif=1."""

    def infer_page(self, page: PageInput) -> PageResult:
        raise RuntimeError("CUDA out of memory at pif=1")


class FakeHighFailureAdapter(_BaseFakeAdapter):
    """Fails 25% of pages (>1% threshold)."""

    def infer_page(self, page: PageInput) -> PageResult:
        _ACTIVE_CLOCK.advance(0.05)
        if page.page_id.endswith("1"):
            raise RuntimeError("Simulated page decode failure")
        return PageResult(markdown=f"# {page.page_id}")


_RECORDED_PAGE_IDS: list[str] = []


class FakeRecordingAdapter(_BaseFakeAdapter):
    """Records every page_id passed to infer_page."""

    def infer_page(self, page: PageInput) -> PageResult:
        _ACTIVE_CLOCK.advance(0.1)
        _RECORDED_PAGE_IDS.append(page.page_id)
        return PageResult(
            markdown=f"# {page.page_id}\n\nFresh text.",
            boxes=[{"bbox": [1, 2, 3, 4], "label": "text"}],
        )


class FakeDeadEngineAdapter(_BaseFakeAdapter):
    """Succeeds on first 5 pages, then fails every subsequent page with EngineDeadError."""

    def infer_page(self, page: PageInput) -> PageResult:
        _ACTIVE_CLOCK.advance(0.05)
        _RECORDED_PAGE_IDS.append(page.page_id)
        idx = int(page.page_id.split("_")[-1])
        if idx >= 5:
            raise RuntimeError("EngineDeadError: HTTP 500 internal server error")
        return PageResult(markdown=f"# {page.page_id}\n\nGood text.")


class FakeHighRateFailureAdapter(_BaseFakeAdapter):
    """Fails 2 of every 3 pages (67% failure rate without 20 consecutive failures)."""

    def infer_page(self, page: PageInput) -> PageResult:
        _ACTIVE_CLOCK.advance(0.05)
        _RECORDED_PAGE_IDS.append(page.page_id)
        idx = int(page.page_id.split("_")[-1])
        if idx % 3 != 0:
            raise RuntimeError("HTTP 500 intermittent backend failure")
        return PageResult(markdown=f"# {page.page_id}\n\nOk text.")


def _write_test_workspace(
    root: Path,
    *,
    adapter_cls: str,
    page_ids: Sequence[str],
    returns_boxes: bool = True,
    max_pif: int = 16,
    missing_page_ids: set[str] | None = None,
) -> tuple[Path, Path, Path, str]:
    input_dir = root / "input"
    output_dir = root / "output"
    weights_dir = root / "weights"
    (input_dir / "pages").mkdir(parents=True)
    weights_dir.mkdir(parents=True)
    (weights_dir / "main").mkdir()

    manifest_pages: list[dict[str, str]] = []
    digest_pairs: list[tuple[str, str]] = []
    missing = missing_page_ids or set()
    for pid in page_ids:
        rel = f"{pid}.png"
        if pid in missing:
            sha = ""
        else:
            raw = f"PNG_BYTES_{pid}".encode()
            (input_dir / "pages" / rel).write_bytes(raw)
            sha = hashlib.sha256(raw).hexdigest()
        manifest_pages.append({"page_id": pid, "rel_image_path": rel})
        digest_pairs.append((pid, sha))

    (input_dir / "manifest.json").write_text(
        json.dumps({"dataset": "synth", "version": "1", "pages": manifest_pages}),
        encoding="utf-8",
    )
    cfg = {
        "model": "fake_ocr",
        "model_version": "0.1.0",
        "adapter": f"{__name__}:{adapter_cls}",
        "effective_settings": {"engine": "fake", "precision": "fp32", "prompt": None},
        "accuracy_pages_in_flight": 1,
        "max_pages_in_flight": max_pif,
        "returns_boxes": returns_boxes,
        "weights": [
            {
                "id": "main",
                "source": "none",
                "repo": "local/fake",
                "revision": "rev-1",
                "gated": False,
                "baked_in": False,
            }
        ],
    }
    cfg_path = input_dir / "model_config.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    return input_dir, output_dir, cfg_path, compute_input_manifest_sha256(digest_pairs)


class RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        _ACTIVE_CLOCK.now = 0.0

    def test_detect_repetition_loop(self) -> None:
        self.assertFalse(detect_repetition_loop("Normal short text."))
        self.assertTrue(detect_repetition_loop("abc1234567" * 90))

    def test_accuracy_mode_outputs_failures_boxes_and_offline_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_dir, out_dir, cfg_path, expected_sha = _write_test_workspace(
                root,
                adapter_cls="FakeSuccessAdapter",
                page_ids=["ok_1", "fail_2", "loop_3", "missing_4"],
                missing_page_ids={"missing_4"},
            )
            rc = run_benchmark(
                mode="accuracy",
                input_dir=in_dir,
                output_dir=out_dir,
                model_config_path=cfg_path,
                weights_dir=root / "weights",
                clock=_ACTIVE_CLOCK,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(os.environ.get("HF_HUB_OFFLINE"), "1")
            self.assertEqual(os.environ.get("TRANSFORMERS_OFFLINE"), "1")

            self.assertEqual((out_dir / "pages" / "ok_1.md").read_text(), "# ok_1\n\nParsed text.")
            # Failed and missing pages MUST produce 0-byte .md files and never be dropped.
            self.assertEqual((out_dir / "pages" / "fail_2.md").read_bytes(), b"")
            self.assertEqual((out_dir / "pages" / "missing_4.md").read_bytes(), b"")
            self.assertTrue((out_dir / "boxes" / "ok_1.json").is_file())
            self.assertFalse((out_dir / "boxes" / "fail_2.json").exists())

            timings = [
                json.loads(line)
                for line in (out_dir / "timings.jsonl").read_text().splitlines()
                if line.strip()
            ]
            self.assertEqual([t["status"] for t in timings], ["ok", "failed", "looped", "failed"])
            self.assertEqual(timings[1]["output_chars"], 0)

            meta = json.loads((out_dir / "run_meta.json").read_text())
            self.assertEqual(meta["status"], "finished")
            self.assertEqual(meta["manifest_sha256"], expected_sha)
            self.assertEqual(meta["engine_version"], "fake-engine-1.0")
            self.assertEqual(meta["library_versions"], {"fake_lib": "1.0.0"})
            self.assertEqual(meta["weights_resolved"][0]["revision"], "rev-1")
            self.assertAlmostEqual(meta["model_load_seconds"], 1.5, places=4)
            self.assertAlmostEqual(meta["warmup_seconds"], 0.5, places=4)

    def test_speed_sweep_stops_on_throughput_drop_and_repeats_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pages = [f"p_{i}" for i in range(16)]
            in_dir, out_dir, cfg_path, _ = _write_test_workspace(
                root, adapter_cls="FakeThroughputDropAdapter", page_ids=pages, max_pif=16
            )
            rc = run_benchmark(
                mode="speed",
                input_dir=in_dir,
                output_dir=out_dir,
                model_config_path=cfg_path,
                weights_dir=root / "weights",
                speed_config=SpeedConfig(
                    sweep_seconds=0.5,
                    min_pass_seconds=0.8,
                    max_pass_seconds=5.0,
                    monitor_interval_seconds=0.1,
                ),
                clock=_ACTIVE_CLOCK,
            )
            self.assertEqual(rc, 0)
            summary = json.loads((out_dir / "speed_summary.json").read_text())
            self.assertTrue(summary["valid"])
            self.assertEqual(summary["best_pages_in_flight"], 4)
            self.assertEqual([s["pages_in_flight"] for s in summary["sweep"]], [1, 2, 4, 8])
            self.assertEqual(summary["sweep"][-1]["status"], "throughput_drop")
            self.assertEqual(len(summary["passes"]), 3)
            # Each pass must finish full cycles until >= min_pass_seconds.
            for p in summary["passes"]:
                self.assertGreaterEqual(p["duration_seconds"], 0.8)
                self.assertEqual(p["pages_processed"] % len(pages), 0)
                self.assertTrue(p["valid"])
            self.assertGreater(summary["latency_p1_median_seconds"], 0.0)
            self.assertGreaterEqual(
                summary["latency_p1_p95_seconds"], summary["latency_p1_median_seconds"]
            )

    def test_speed_sweep_stops_on_oom_above_pif1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pages = [f"p_{i}" for i in range(4)]
            in_dir, out_dir, cfg_path, _ = _write_test_workspace(
                root, adapter_cls="FakeOomAt4Adapter", page_ids=pages, max_pif=16
            )
            rc = run_benchmark(
                mode="speed",
                input_dir=in_dir,
                output_dir=out_dir,
                model_config_path=cfg_path,
                speed_config=SpeedConfig(
                    sweep_seconds=0.2,
                    min_pass_seconds=0.2,
                    max_pass_seconds=2.0,
                    monitor_interval_seconds=0.1,
                ),
                clock=_ACTIVE_CLOCK,
            )
            self.assertEqual(rc, 0)
            summary = json.loads((out_dir / "speed_summary.json").read_text())
            self.assertEqual(summary["sweep"][-1]["status"], "oom")
            self.assertEqual(summary["sweep"][-1]["pages_in_flight"], 4)
            self.assertEqual(summary["best_pages_in_flight"], 2)

    def test_oom_at_pif1_returns_permanent_failure_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_dir, out_dir, cfg_path, _ = _write_test_workspace(
                root, adapter_cls="FakeOomAt1Adapter", page_ids=["p_0", "p_1"]
            )
            rc = run_benchmark(
                mode="accuracy",
                input_dir=in_dir,
                output_dir=out_dir,
                model_config_path=cfg_path,
                clock=_ACTIVE_CLOCK,
            )
            self.assertEqual(rc, 2)
            meta = json.loads((out_dir / "run_meta.json").read_text())
            self.assertEqual(meta["status"], "failed_permanent")
            self.assertEqual(meta["failure_reason"]["category"], "oom")

    def test_speed_invalid_when_failure_rate_exceeds_one_percent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_dir, out_dir, cfg_path, _ = _write_test_workspace(
                root, adapter_cls="FakeHighFailureAdapter", page_ids=["p_0", "p_1", "p_2", "p_3"]
            )
            rc = run_benchmark(
                mode="speed",
                input_dir=in_dir,
                output_dir=out_dir,
                model_config_path=cfg_path,
                speed_config=SpeedConfig(
                    sweep_seconds=0.1,
                    min_pass_seconds=0.1,
                    max_pass_seconds=1.0,
                    concurrency_levels=(1,),
                    monitor_interval_seconds=0.1,
                ),
                clock=_ACTIVE_CLOCK,
            )
            self.assertEqual(rc, 0)
            summary = json.loads((out_dir / "speed_summary.json").read_text())
            self.assertFalse(summary["valid"])
            self.assertIsNotNone(summary["invalid_reason"])

    def test_model_runtime_config_excludes_concurrency_in_speed_mode(self) -> None:
        raw: dict[str, Any] = {
            "id": "demo",
            "adapter": "x:Y",
            "serving": {
                "engine": "vllm",
                "precision": "bf16",
                "accuracy_pages_in_flight": 4,
                "max_pages_in_flight": 32,
            },
        }
        acc_cfg = ModelRuntimeConfig.from_mapping(raw, mode="accuracy")
        spd_cfg = ModelRuntimeConfig.from_mapping(raw, mode="speed")
        self.assertIn("accuracy_pages_in_flight", acc_cfg.effective_settings)
        self.assertNotIn("max_pages_in_flight", acc_cfg.effective_settings)
        self.assertNotIn("accuracy_pages_in_flight", spd_cfg.effective_settings)
        self.assertIn("max_pages_in_flight", spd_cfg.effective_settings)

    def test_cli_help_and_probe_subprocess(self) -> None:
        help_proc = subprocess.run(
            [sys.executable, "-m", "ocrbench.runner", "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(help_proc.returncode, 0)
        self.assertIn("--mode", help_proc.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_dir, out_dir, cfg_path, _ = _write_test_workspace(
                root, adapter_cls="FakeSuccessAdapter", page_ids=["probe_1"]
            )
            repo_root = Path(__file__).resolve().parents[2]
            sub_env = {
                **os.environ,
                "PYTHONPATH": f"{repo_root}{os.pathsep}{repo_root / 'tests'}",
            }
            run_proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "ocrbench.runner",
                    "--mode",
                    "probe",
                    "--input-dir",
                    str(in_dir),
                    "--output-dir",
                    str(out_dir),
                    "--model-config",
                    str(cfg_path),
                    "--weights-dir",
                    str(root / "weights"),
                ],
                env=sub_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(run_proc.returncode, 0, run_proc.stderr)
            self.assertTrue((out_dir / "pages" / "probe_1.md").is_file())

    def test_accuracy_and_probe_resume_skips_completed_and_merges_timings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            page_ids = ["p_0", "p_1", "p_2", "p_3", "p_4", "p_5"]
            in_dir, out_dir, cfg_path, _ = _write_test_workspace(
                root, adapter_cls="FakeRecordingAdapter", page_ids=page_ids
            )
            (out_dir / "pages").mkdir(parents=True)
            # p_0 ok, p_1 looped, p_2 previously failed (must re-run), p_3 legacy .md without timing
            (out_dir / "pages" / "p_0.md").write_text("# p_0\n\nOld text.", encoding="utf-8")
            (out_dir / "pages" / "p_1.md").write_text("# p_1\n\nLooped.", encoding="utf-8")
            (out_dir / "pages" / "p_2.md").write_text("", encoding="utf-8")
            (out_dir / "pages" / "p_3.md").write_text("# p_3\n\nLegacy text.", encoding="utf-8")
            prior_timings = [
                {
                    "page_id": "p_0",
                    "pass_index": 1,
                    "pages_in_flight": 1,
                    "status": "ok",
                    "inference_seconds": 1.25,
                    "input_bytes": 13,
                    "output_chars": 16,
                    "error": None,
                },
                {
                    "page_id": "p_1",
                    "pass_index": 1,
                    "pages_in_flight": 1,
                    "status": "looped",
                    "inference_seconds": 2.5,
                    "input_bytes": 13,
                    "output_chars": 14,
                    "error": None,
                },
                {
                    "page_id": "p_2",
                    "pass_index": 1,
                    "pages_in_flight": 1,
                    "status": "failed",
                    "inference_seconds": 0.1,
                    "input_bytes": 13,
                    "output_chars": 0,
                    "error": "transient error",
                },
            ]
            (out_dir / "timings.jsonl").write_text(
                "\n".join(json.dumps(r) for r in prior_timings) + "\n{truncated",
                encoding="utf-8",
            )

            _RECORDED_PAGE_IDS.clear()
            rc = run_benchmark(
                mode="accuracy",
                input_dir=in_dir,
                output_dir=out_dir,
                model_config_path=cfg_path,
                weights_dir=root / "weights",
                clock=_ACTIVE_CLOCK,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(_RECORDED_PAGE_IDS, ["p_2", "p_4", "p_5"])
            self.assertEqual((out_dir / "pages" / "p_0.md").read_text(), "# p_0\n\nOld text.")
            self.assertEqual((out_dir / "pages" / "p_2.md").read_text(), "# p_2\n\nFresh text.")
            timings = [
                json.loads(line)
                for line in (out_dir / "timings.jsonl").read_text().splitlines()
                if line.strip()
            ]
            self.assertEqual([t["page_id"] for t in timings], page_ids)
            self.assertEqual(timings[0]["inference_seconds"], 1.25)
            self.assertEqual(timings[1]["status"], "looped")
            self.assertEqual(timings[2]["status"], "ok")
            self.assertEqual(timings[3]["status"], "ok")

            # Re-running in probe mode when all pages are already completed infers 0 pages.
            _RECORDED_PAGE_IDS.clear()
            rc2 = run_benchmark(
                mode="probe",
                input_dir=in_dir,
                output_dir=out_dir,
                model_config_path=cfg_path,
                weights_dir=root / "weights",
                clock=_ACTIVE_CLOCK,
            )
            self.assertEqual(rc2, 0)
            self.assertEqual(_RECORDED_PAGE_IDS, [])

    def test_speed_mode_always_starts_fresh_without_resuming(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            page_ids = ["p_0", "p_1"]
            in_dir, out_dir, cfg_path, _ = _write_test_workspace(
                root, adapter_cls="FakeRecordingAdapter", page_ids=page_ids, max_pif=1
            )
            (out_dir / "pages").mkdir(parents=True)
            (out_dir / "pages" / "p_0.md").write_text("stale", encoding="utf-8")
            (out_dir / "timings.jsonl").write_text(
                json.dumps({"page_id": "p_0", "status": "ok", "inference_seconds": 9.9}) + "\n",
                encoding="utf-8",
            )
            _RECORDED_PAGE_IDS.clear()
            rc = run_benchmark(
                mode="speed",
                input_dir=in_dir,
                output_dir=out_dir,
                model_config_path=cfg_path,
                speed_config=SpeedConfig(
                    sweep_seconds=0.1,
                    min_pass_seconds=0.1,
                    max_pass_seconds=1.0,
                    concurrency_levels=(1,),
                    monitor_interval_seconds=0.1,
                ),
                clock=_ACTIVE_CLOCK,
            )
            self.assertEqual(rc, 0)
            self.assertIn("p_0", _RECORDED_PAGE_IDS)
            self.assertIn("p_1", _RECORDED_PAGE_IDS)

    def test_dead_engine_consecutive_failures_aborts_retryable_and_resumes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            page_ids = [f"p_{i}" for i in range(30)]
            in_dir, out_dir, cfg_path, _ = _write_test_workspace(
                root, adapter_cls="FakeDeadEngineAdapter", page_ids=page_ids
            )
            _RECORDED_PAGE_IDS.clear()
            rc = run_benchmark(
                mode="accuracy",
                input_dir=in_dir,
                output_dir=out_dir,
                model_config_path=cfg_path,
                weights_dir=root / "weights",
                clock=_ACTIVE_CLOCK,
            )
            self.assertEqual(rc, 1)
            # Stopped right after 5 good + 20 consecutive failures (did not run p_25..p_29).
            self.assertEqual(len(_RECORDED_PAGE_IDS), 25)
            meta = json.loads((out_dir / "run_meta.json").read_text())
            self.assertEqual(meta["status"], "failed_retryable")
            self.assertEqual(meta["failure_reason"]["category"], "crashed")
            self.assertIn("consecutive page failures", meta["failure_reason"]["message"])
            self.assertIn("EngineDeadError", meta["failure_reason"]["detail"])

            # Switch to a healthy adapter on the same output_dir: resumes from page 5.
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["adapter"] = f"{__name__}:FakeRecordingAdapter"
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
            _RECORDED_PAGE_IDS.clear()
            rc2 = run_benchmark(
                mode="accuracy",
                input_dir=in_dir,
                output_dir=out_dir,
                model_config_path=cfg_path,
                weights_dir=root / "weights",
                clock=_ACTIVE_CLOCK,
            )
            self.assertEqual(rc2, 0)
            self.assertEqual(_RECORDED_PAGE_IDS, [f"p_{i}" for i in range(5, 30)])
            timings = [
                json.loads(line)
                for line in (out_dir / "timings.jsonl").read_text().splitlines()
                if line.strip()
            ]
            self.assertEqual(len(timings), 30)
            self.assertTrue(all(t["status"] == "ok" for t in timings))

    def test_dead_engine_high_failure_rate_aborts_retryable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            page_ids = [f"p_{i}" for i in range(60)]
            in_dir, out_dir, cfg_path, _ = _write_test_workspace(
                root, adapter_cls="FakeHighRateFailureAdapter", page_ids=page_ids
            )
            _RECORDED_PAGE_IDS.clear()
            rc = run_benchmark(
                mode="accuracy",
                input_dir=in_dir,
                output_dir=out_dir,
                model_config_path=cfg_path,
                weights_dir=root / "weights",
                clock=_ACTIVE_CLOCK,
            )
            self.assertEqual(rc, 1)
            self.assertEqual(len(_RECORDED_PAGE_IDS), 50)
            meta = json.loads((out_dir / "run_meta.json").read_text())
            self.assertEqual(meta["status"], "failed_retryable")
            self.assertEqual(meta["failure_reason"]["category"], "crashed")
            self.assertIn("consecutive page failures", meta["failure_reason"]["message"])


if __name__ == "__main__":
    unittest.main()
