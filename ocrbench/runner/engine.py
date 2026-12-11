"""Core execution engine for accuracy, probe, and speed benchmark runs."""

from __future__ import annotations

import importlib
import json
import os
import sys
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ocrbench.runner.artifacts import (
    format_timing,
    load_pages_in_memory,
    load_resumed_outputs,
    write_page_artifacts,
    write_run_meta,
    write_timings_file,
)
from ocrbench.runner.contract import (
    VALID_MODES,
    AdapterBase,
    ModelRuntimeConfig,
    PageInput,
    PageResult,
    PermanentFailureError,
    RetryableFailureError,
    detect_repetition_loop,
    is_oom_exception,
)
from ocrbench.runner.metrics import ResourceMonitor
from ocrbench.runner.speed import SpeedConfig, run_speed_protocol

DEAD_ENGINE_CONSECUTIVE_FAILURES = 20
DEAD_ENGINE_MIN_PAGES_FOR_RATE = 50
DEAD_ENGINE_MAX_FAILURE_RATE = 0.5


def _enforce_offline_env(env_overrides: dict[str, Any]) -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"
    for key, val in env_overrides.items():
        if val is not None:
            os.environ[str(key)] = str(val)


def load_adapter(
    adapter_spec: str,
    config: ModelRuntimeConfig,
    weights_dir: Path | None,
    *,
    extra_sys_path: Path | None = None,
) -> AdapterBase:
    """Import and instantiate an AdapterBase subclass from '<module>:<ClassName>'."""
    if ":" not in adapter_spec:
        raise PermanentFailureError(
            "model_error", f"Adapter spec must be 'module:ClassName', got {adapter_spec!r}"
        )
    mod_name, cls_name = adapter_spec.split(":", 1)
    if extra_sys_path is not None and str(extra_sys_path) not in sys.path:
        sys.path.insert(0, str(extra_sys_path))
    try:
        module = importlib.import_module(mod_name)
        target = getattr(module, cls_name)
    except Exception as exc:
        raise PermanentFailureError(
            "model_error", f"Failed to import adapter {adapter_spec!r}", str(exc)
        ) from exc
    if not isinstance(target, type) or not issubclass(target, AdapterBase):
        raise PermanentFailureError(
            "model_error", f"Adapter {adapter_spec!r} must subclass AdapterBase"
        )
    return target(config, weights_dir=weights_dir)


def _normalize_result(raw: PageResult) -> PageResult:
    if raw.status == "ok" and detect_repetition_loop(raw.markdown):
        return PageResult(
            markdown=raw.markdown,
            boxes=raw.boxes,
            status="looped",
            error=raw.error,
            extra=raw.extra,
        )
    return raw


def _run_one_page(adapter: AdapterBase, page: PageInput) -> tuple[PageResult, float]:
    if not page.image_bytes:
        return PageResult(markdown="", status="failed", error="Missing or empty image file"), 1e-6
    t0 = time.perf_counter()
    try:
        res = adapter.infer_page(page)
        elapsed = max(time.perf_counter() - t0, 1e-6)
        return _normalize_result(res), elapsed
    except PermanentFailureError:
        raise
    except Exception as exc:
        if is_oom_exception(exc):
            raise PermanentFailureError(
                "oom", "Out of memory during page inference", str(exc)
            ) from exc
        elapsed = max(time.perf_counter() - t0, 1e-6)
        return PageResult(markdown="", status="failed", error=str(exc)), elapsed


def _run_chunk(
    adapter: AdapterBase,
    chunk: Sequence[PageInput],
    pages_in_flight: int,
) -> list[tuple[PageInput, PageResult, float]]:
    if not chunk:
        return []
    uses_custom_batch = type(adapter).infer_batch is not AdapterBase.infer_batch
    if pages_in_flight > 1 and uses_custom_batch:
        valid_pages = [p for p in chunk if p.image_bytes]
        t0 = time.perf_counter()
        try:
            batch_out = adapter.infer_batch(valid_pages) if valid_pages else []
        except PermanentFailureError:
            raise
        except Exception as exc:
            if is_oom_exception(exc):
                raise PermanentFailureError(
                    "oom", "Out of memory in infer_batch", str(exc)
                ) from exc
            elapsed = max(time.perf_counter() - t0, 1e-6) / len(chunk)
            return [
                (p, PageResult(markdown="", status="failed", error=str(exc)), elapsed)
                for p in chunk
            ]
        elapsed = max(time.perf_counter() - t0, 1e-6) / max(len(valid_pages), 1)
        by_id = {
            p.page_id: _normalize_result(r) for p, r in zip(valid_pages, batch_out, strict=False)
        }
        out: list[tuple[PageInput, PageResult, float]] = []
        for p in chunk:
            if not p.image_bytes:
                fail_res = PageResult(markdown="", status="failed", error="Missing image")
                out.append((p, fail_res, 1e-6))
            elif p.page_id in by_id:
                out.append((p, by_id[p.page_id], elapsed))
            else:
                miss_res = PageResult(markdown="", status="failed", error="Missing batch output")
                out.append((p, miss_res, elapsed))
        return out

    if pages_in_flight <= 1 or len(chunk) == 1:
        return [(p, *_run_one_page(adapter, p)) for p in chunk]

    with ThreadPoolExecutor(max_workers=pages_in_flight) as pool:
        results = list(pool.map(lambda p: _run_one_page(adapter, p), chunk))
    return [(p, res, dt) for p, (res, dt) in zip(chunk, results, strict=True)]


def _run_accuracy_or_probe(
    *,
    adapter: AdapterBase,
    config: ModelRuntimeConfig,
    pages: Sequence[PageInput],
    output_dir: Path,
    timings_by_id: dict[str, str],
) -> None:
    pif = config.accuracy_pages_in_flight
    consecutive_failures = 0
    attempt_pages = 0
    attempt_failures = 0
    last_error = ""
    timings_path = output_dir / "timings.jsonl"
    with timings_path.open("a", encoding="utf-8") as timings_fh:
        for start in range(0, len(pages), pif):
            chunk = pages[start : start + pif]
            for page, res, dt in _run_chunk(adapter, chunk, pif):
                write_page_artifacts(output_dir, config, page, res)
                line = format_timing(page, 1, pif, res, dt)
                timings_by_id[page.page_id] = line
                timings_fh.write(line + "\n")
                timings_fh.flush()
                attempt_pages += 1
                if res.status == "failed":
                    consecutive_failures += 1
                    attempt_failures += 1
                    if res.error:
                        last_error = str(res.error)
                else:
                    consecutive_failures = 0
                if consecutive_failures >= DEAD_ENGINE_CONSECUTIVE_FAILURES:
                    raise RetryableFailureError(
                        "crashed",
                        (
                            f"Aborted after {consecutive_failures} consecutive page failures "
                            "(engine appears dead)"
                        ),
                        detail=last_error,
                    )
                if (
                    attempt_pages >= DEAD_ENGINE_MIN_PAGES_FOR_RATE
                    and (attempt_failures / attempt_pages) > DEAD_ENGINE_MAX_FAILURE_RATE
                ):
                    raise RetryableFailureError(
                        "crashed",
                        (
                            f"Aborted due to high failure rate: {attempt_failures}/{attempt_pages} "
                            f"pages failed ({consecutive_failures} consecutive page failures)"
                        ),
                        detail=last_error,
                    )


def _init_and_warmup(
    *,
    adapter: AdapterBase,
    sample_pages: Sequence[PageInput],
    clock: Callable[[], float],
) -> tuple[float, float]:
    t_load = clock()
    try:
        adapter.load()
    except PermanentFailureError:
        raise
    except Exception as exc:
        cat = "oom" if is_oom_exception(exc) else "model_error"
        raise PermanentFailureError(cat, "Adapter load failed", str(exc)) from exc
    load_s = max(clock() - t_load, 1e-6)

    t_warm = clock()
    try:
        adapter.warmup(sample_pages)
    except PermanentFailureError:
        raise
    except Exception as exc:
        cat = "oom" if is_oom_exception(exc) else "model_error"
        raise PermanentFailureError(cat, "Warmup failed", str(exc)) from exc
    warmup_s = max(clock() - t_warm, 1e-6)
    return load_s, warmup_s


def _safe_cleanup(adapter: AdapterBase | None) -> None:
    if adapter is not None:
        try:
            adapter.cleanup()
        except Exception:
            pass


def _finalize_run(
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
    timings_lines: list[str],
    write_empty_timings: bool,
) -> None:
    if timings_lines or write_empty_timings:
        write_timings_file(output_dir, timings_lines)
    write_run_meta(
        output_dir=output_dir,
        mode=mode,
        config=config,
        status=status,
        failure_reason=failure_reason,
        model_load_seconds=model_load_seconds,
        warmup_seconds=warmup_seconds,
        wall_seconds=wall_seconds,
        resources=resources,
        manifest_sha256=manifest_sha256,
        adapter=adapter,
    )


def run_benchmark(
    *,
    mode: str,
    input_dir: Path,
    output_dir: Path,
    model_config_path: Path,
    weights_dir: Path | None = None,
    speed_config: SpeedConfig | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> int:
    """Execute one model run against the adapter contract; returns exit code 0, 1, or 2."""
    if mode not in VALID_MODES:
        raise ValueError(f"Unsupported mode {mode!r}")
    output_dir.mkdir(parents=True, exist_ok=True)
    speed_cfg = speed_config or SpeedConfig()

    raw_cfg = json.loads(model_config_path.read_text(encoding="utf-8"))
    config = ModelRuntimeConfig.from_mapping(raw_cfg, mode=mode)
    _enforce_offline_env(dict(config.effective_settings.get("env") or {}))

    pages, manifest_sha256 = load_pages_in_memory(input_dir)
    timings_lines: list[str] = []
    timings_by_id: dict[str, str] = {}
    remaining_pages = pages
    if mode in ("accuracy", "probe"):
        completed_ids, kept_timings = load_resumed_outputs(output_dir, pages, config)
        timings_by_id = dict(kept_timings)
        remaining_pages = [p for p in pages if p.page_id not in completed_ids]
        # Rewrite timings.jsonl with only kept (non-failed) resumed entries before appending.
        if timings_by_id or (output_dir / "timings.jsonl").is_file():
            kept_ordered = [timings_by_id[p.page_id] for p in pages if p.page_id in timings_by_id]
            write_timings_file(output_dir, kept_ordered)

    adapter: AdapterBase | None = None
    load_s = 0.0
    warmup_s = 0.0
    wall_start = clock()

    def _ordered_timings() -> list[str]:
        if mode in ("accuracy", "probe"):
            return [timings_by_id[p.page_id] for p in pages if p.page_id in timings_by_id]
        return timings_lines

    with ResourceMonitor(interval_seconds=speed_cfg.monitor_interval_seconds) as overall_mon:
        try:
            adapter = load_adapter(config.adapter, config, weights_dir, extra_sys_path=Path("/app"))
            warmup_sample = (
                remaining_pages[: speed_cfg.warmup_pages]
                if mode in ("accuracy", "probe")
                else pages[: speed_cfg.warmup_pages]
            )
            load_s, warmup_s = _init_and_warmup(
                adapter=adapter,
                sample_pages=warmup_sample,
                clock=clock,
            )
            if mode in ("accuracy", "probe"):
                if remaining_pages:
                    _run_accuracy_or_probe(
                        adapter=adapter,
                        config=config,
                        pages=remaining_pages,
                        output_dir=output_dir,
                        timings_by_id=timings_by_id,
                    )
            else:
                summary = run_speed_protocol(
                    adapter=adapter,
                    config=config,
                    pages=pages,
                    output_dir=output_dir,
                    speed_cfg=speed_cfg,
                    timings_lines=timings_lines,
                    clock=clock,
                    run_chunk=_run_chunk,
                    write_artifacts=write_page_artifacts,
                    format_timing=format_timing,
                )
                (output_dir / "speed_summary.json").write_text(
                    json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
                )
        except PermanentFailureError as exc:
            rs = overall_mon.stop()
            _finalize_run(
                output_dir=output_dir,
                mode=mode,
                config=config,
                status="failed_permanent",
                failure_reason=exc.to_dict(),
                model_load_seconds=load_s,
                warmup_seconds=warmup_s,
                wall_seconds=max(clock() - wall_start, 1e-6),
                resources=(rs.peak_gpu_mem_mb, rs.cpu_util_pct, rs.gpu_util_pct),
                manifest_sha256=manifest_sha256,
                adapter=adapter,
                timings_lines=_ordered_timings(),
                write_empty_timings=False,
            )
            return 2
        except RetryableFailureError as exc:
            rs = overall_mon.stop()
            _finalize_run(
                output_dir=output_dir,
                mode=mode,
                config=config,
                status="failed_retryable",
                failure_reason=exc.to_dict(),
                model_load_seconds=load_s,
                warmup_seconds=warmup_s,
                wall_seconds=max(clock() - wall_start, 1e-6),
                resources=(rs.peak_gpu_mem_mb, rs.cpu_util_pct, rs.gpu_util_pct),
                manifest_sha256=manifest_sha256,
                adapter=adapter,
                timings_lines=_ordered_timings(),
                write_empty_timings=False,
            )
            return 1
        finally:
            _safe_cleanup(adapter)

    rs = overall_mon.summary()
    _finalize_run(
        output_dir=output_dir,
        mode=mode,
        config=config,
        status="finished",
        failure_reason=None,
        model_load_seconds=load_s,
        warmup_seconds=warmup_s,
        wall_seconds=max(clock() - wall_start, 1e-6),
        resources=(rs.peak_gpu_mem_mb, rs.cpu_util_pct, rs.gpu_util_pct),
        manifest_sha256=manifest_sha256,
        adapter=adapter,
        timings_lines=_ordered_timings(),
        write_empty_timings=True,
    )
    return 0
