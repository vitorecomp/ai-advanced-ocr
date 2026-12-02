"""Speed sweep and measured-pass protocol for ocrbench.runner."""

from __future__ import annotations

import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ocrbench.runner.contract import (
    AdapterBase,
    ModelRuntimeConfig,
    PageInput,
    PageResult,
    PermanentFailureError,
)
from ocrbench.runner.metrics import ResourceMonitor, compute_latency_stats, is_cpu_bound

SWEEP_CONCURRENCY_LEVELS = (1, 2, 4, 8, 16, 32, 64)
FAILURE_RATE_LIMIT = 0.01

ChunkRunner = Callable[
    [AdapterBase, Sequence[PageInput], int],
    list[tuple[PageInput, PageResult, float]],
]
ArtifactWriter = Callable[[Path, ModelRuntimeConfig, PageInput, PageResult], None]
TimingFormatter = Callable[[PageInput, int, int, PageResult, float], str]


@dataclass(frozen=True)
class SpeedConfig:
    """Timing bounds for speed sweep and measured passes (injectable for tests)."""

    sweep_seconds: float = 120.0
    min_pass_seconds: float = 300.0
    max_pass_seconds: float = 1200.0
    concurrency_levels: tuple[int, ...] = SWEEP_CONCURRENCY_LEVELS
    warmup_pages: int = 3
    monitor_interval_seconds: float = 0.5


def is_valid_failure_rate(pages_processed: int, failed_pages: int) -> bool:
    """Return True iff failed pages are at most 1% of processed pages."""
    return pages_processed > 0 and (failed_pages / pages_processed) <= FAILURE_RATE_LIMIT


def _run_timed_cycle(
    *,
    adapter: AdapterBase,
    pages: Sequence[PageInput],
    pages_in_flight: int,
    pass_index: int,
    max_seconds: float,
    min_seconds: float,
    timings_lines: list[str],
    clock: Callable[[], float],
    run_chunk: ChunkRunner,
    write_artifacts: ArtifactWriter,
    format_timing: TimingFormatter,
    output_dir: Path | None = None,
    config: ModelRuntimeConfig | None = None,
) -> tuple[int, int, float, list[float]]:
    """Run full cycles across pages; only max_seconds interrupts mid-cycle."""
    t_start = clock()
    processed = 0
    failed = 0
    latencies: list[float] = []

    while True:
        for start in range(0, len(pages), pages_in_flight):
            elapsed_now = clock() - t_start
            if processed > 0 and elapsed_now >= max_seconds:
                return processed, failed, max(elapsed_now, 1e-6), latencies
            chunk = pages[start : start + pages_in_flight]
            for page, res, dt in run_chunk(adapter, chunk, pages_in_flight):
                processed += 1
                if res.status == "failed":
                    failed += 1
                latencies.append(dt)
                if output_dir is not None and config is not None:
                    write_artifacts(output_dir, config, page, res)
                timings_lines.append(format_timing(page, pass_index, pages_in_flight, res, dt))
        elapsed_now = clock() - t_start
        if not pages or elapsed_now >= max_seconds or elapsed_now >= min_seconds:
            return processed, failed, max(elapsed_now, 1e-6), latencies


def _run_sweep(
    *,
    adapter: AdapterBase,
    config: ModelRuntimeConfig,
    pages: Sequence[PageInput],
    speed_cfg: SpeedConfig,
    timings_lines: list[str],
    clock: Callable[[], float],
    run_chunk: ChunkRunner,
    write_artifacts: ArtifactWriter,
    format_timing: TimingFormatter,
) -> tuple[list[dict[str, Any]], int, list[float]]:
    levels = [lvl for lvl in speed_cfg.concurrency_levels if lvl <= config.max_pages_in_flight]
    if not levels:
        levels = [1]

    sweep_records: list[dict[str, Any]] = []
    p1_latencies: list[float] = []
    best_pif = 1
    best_pps = -1.0
    prev_valid_pps: float | None = None

    for pif in levels:
        with ResourceMonitor(interval_seconds=speed_cfg.monitor_interval_seconds) as step_mon:
            try:
                processed, failed, dur, lats = _run_timed_cycle(
                    adapter=adapter,
                    pages=pages,
                    pages_in_flight=pif,
                    pass_index=0,
                    max_seconds=speed_cfg.sweep_seconds,
                    min_seconds=speed_cfg.sweep_seconds,
                    timings_lines=timings_lines,
                    clock=clock,
                    run_chunk=run_chunk,
                    write_artifacts=write_artifacts,
                    format_timing=format_timing,
                )
            except PermanentFailureError as exc:
                if exc.category == "oom" and pif > 1:
                    rs = step_mon.summary()
                    sweep_records.append(
                        {
                            "pages_in_flight": pif,
                            "duration_seconds": 0.0,
                            "pages_processed": 0,
                            "failed_pages": 0,
                            "valid": False,
                            "pages_per_second": 0.0,
                            "peak_gpu_mem_mb": rs.peak_gpu_mem_mb,
                            "cpu_util_pct": rs.cpu_util_pct,
                            "gpu_util_pct": rs.gpu_util_pct,
                            "status": "oom",
                        }
                    )
                    break
                raise

        rs = step_mon.summary()
        if pif == 1:
            p1_latencies = lats
        pps = round(processed / dur, 4) if processed else 0.0
        step_valid = is_valid_failure_rate(processed, failed)
        dropped = prev_valid_pps is not None and pps < prev_valid_pps
        step_status = "ok" if step_valid else "invalid_failure_rate"
        if dropped and step_valid:
            step_status = "throughput_drop"

        sweep_records.append(
            {
                "pages_in_flight": pif,
                "duration_seconds": round(dur, 6),
                "pages_processed": processed,
                "failed_pages": failed,
                "valid": step_valid,
                "pages_per_second": pps,
                "peak_gpu_mem_mb": rs.peak_gpu_mem_mb,
                "cpu_util_pct": rs.cpu_util_pct,
                "gpu_util_pct": rs.gpu_util_pct,
                "status": step_status,
            }
        )
        if step_valid and pps > best_pps:
            best_pps = pps
            best_pif = pif
        if dropped:
            break
        if step_valid:
            prev_valid_pps = pps

    return sweep_records, best_pif, p1_latencies


def run_speed_protocol(
    *,
    adapter: AdapterBase,
    config: ModelRuntimeConfig,
    pages: Sequence[PageInput],
    output_dir: Path,
    speed_cfg: SpeedConfig,
    timings_lines: list[str],
    clock: Callable[[], float],
    run_chunk: ChunkRunner,
    write_artifacts: ArtifactWriter,
    format_timing: TimingFormatter,
) -> dict[str, Any]:
    """Execute sweep + 3 measured passes and return speed_summary.json payload."""
    sweep_records, best_pif, p1_latencies = _run_sweep(
        adapter=adapter,
        config=config,
        pages=pages,
        speed_cfg=speed_cfg,
        timings_lines=timings_lines,
        clock=clock,
        run_chunk=run_chunk,
        write_artifacts=write_artifacts,
        format_timing=format_timing,
    )

    passes_records: list[dict[str, Any]] = []
    pass_cpu_bounds: list[bool] = []
    for pass_idx in (1, 2, 3):
        with ResourceMonitor(interval_seconds=speed_cfg.monitor_interval_seconds) as pass_mon:
            processed, failed, dur, _ = _run_timed_cycle(
                adapter=adapter,
                pages=pages,
                pages_in_flight=best_pif,
                pass_index=pass_idx,
                max_seconds=speed_cfg.max_pass_seconds,
                min_seconds=speed_cfg.min_pass_seconds,
                timings_lines=timings_lines,
                clock=clock,
                run_chunk=run_chunk,
                write_artifacts=write_artifacts,
                format_timing=format_timing,
                output_dir=output_dir if pass_idx == 1 else None,
                config=config if pass_idx == 1 else None,
            )
        rs = pass_mon.summary()
        pass_cpu_bounds.append(is_cpu_bound(rs))
        passes_records.append(
            {
                "pass_index": pass_idx,
                "pages_in_flight": best_pif,
                "pages_processed": processed,
                "failed_pages": failed,
                "valid": is_valid_failure_rate(processed, failed),
                "duration_seconds": round(dur, 6),
                "pages_per_second": round(processed / dur, 4) if processed else 0.0,
                "peak_gpu_mem_mb": rs.peak_gpu_mem_mb,
                "cpu_util_pct": rs.cpu_util_pct,
                "gpu_util_pct": rs.gpu_util_pct,
            }
        )

    p1_med, p1_p95 = compute_latency_stats(p1_latencies)
    any_valid_sweep = any(bool(s["valid"]) for s in sweep_records)
    all_valid_passes = all(bool(p["valid"]) for p in passes_records)
    overall_valid = any_valid_sweep and all_valid_passes
    invalid_reason = None
    if not any_valid_sweep:
        invalid_reason = "No sweep step stayed within 1% page failure rate"
    elif not all_valid_passes:
        invalid_reason = "One or more measured passes exceeded 1% page failure rate"

    pass_pps = [float(p["pages_per_second"]) for p in passes_records]
    return {
        "best_pages_in_flight": best_pif,
        "valid": overall_valid,
        "invalid_reason": invalid_reason,
        "sweep": sweep_records,
        "passes": passes_records,
        "pages_per_second_median": round(float(statistics.median(pass_pps)), 4),
        "pages_per_second_min": round(min(pass_pps), 4),
        "pages_per_second_max": round(max(pass_pps), 4),
        "latency_p1_median_seconds": p1_med,
        "latency_p1_p95_seconds": p1_p95,
        "cpu_bound": any(pass_cpu_bounds),
    }
