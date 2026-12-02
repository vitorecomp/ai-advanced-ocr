"""Resource monitoring, digest computation, and latency/throughput statistics."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import statistics
import subprocess
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def sha256_bytes(data: bytes) -> str:
    """Return lowercase SHA-256 hex digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def compute_input_manifest_sha256(pages: Sequence[tuple[str, str]]) -> str:
    """Compute canonical SHA-256 digest over ordered (page_id, image_sha256) pairs."""
    items = [{"page_id": pid, "sha256": sha} for pid, sha in pages]
    payload = json.dumps(items, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def percentile(values: Sequence[float], q: float) -> float:
    """Compute linear-interpolated percentile (0 <= q <= 100) for non-empty values."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    pos = (len(ordered) - 1) * (q / 100.0)
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    frac = pos - lo
    return float(ordered[lo] * (1.0 - frac) + ordered[hi] * frac)


def compute_latency_stats(latencies: Sequence[float]) -> tuple[float, float]:
    """Return (median_seconds, p95_seconds) rounded to 6 decimal places."""
    if not latencies:
        return 0.0, 0.0
    med = round(float(statistics.median(latencies)), 6)
    p95 = round(percentile(latencies, 95.0), 6)
    return med, p95


def _read_proc_stat_cpu() -> tuple[int, int] | None:
    """Return (idle_jiffies, total_jiffies) from /proc/stat if available."""
    stat_path = Path("/proc/stat")
    if not stat_path.is_file():
        return None
    try:
        first_line = stat_path.read_text(encoding="utf-8").splitlines()[0]
    except OSError:
        return None
    parts = first_line.split()
    if len(parts) < 5 or parts[0] != "cpu":
        return None
    vals = [int(x) for x in parts[1:]]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return idle, sum(vals)


def _query_nvidia_smi() -> tuple[float, float] | None:
    """Return (used_mem_mb, gpu_util_pct) via nvidia-smi if a GPU is present."""
    if shutil.which("nvidia-smi") is None:
        return None
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    mem_total = 0.0
    utils: list[float] = []
    for line in proc.stdout.strip().splitlines():
        cols = [c.strip() for c in line.split(",")]
        if len(cols) >= 2:
            try:
                mem_total += float(cols[0])
                utils.append(float(cols[1]))
            except ValueError:
                continue
    if not utils:
        return None
    return mem_total, sum(utils) / len(utils)


@dataclass(frozen=True)
class ResourceSummary:
    """Aggregated CPU and GPU utilization measurements over a span."""

    peak_gpu_mem_mb: float
    cpu_util_pct: float
    gpu_util_pct: float


class ResourceMonitor:
    """Background sampler for CPU utilization, GPU utilization, and peak GPU memory."""

    def __init__(self, interval_seconds: float = 0.5, *, enable_gpu: bool = True) -> None:
        self._interval = interval_seconds
        self._enable_gpu = enable_gpu
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._peak_gpu_mem_mb = 0.0
        self._gpu_utils: list[float] = []
        self._cpu_utils: list[float] = []
        self._prev_cpu = _read_proc_stat_cpu()
        self._prev_times = os.times()
        self._prev_wall = time.monotonic()

    def __enter__(self) -> ResourceMonitor:
        self.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop()

    def start(self) -> None:
        """Start background sampling thread."""
        self.sample_once()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> ResourceSummary:
        """Stop background sampling and return summary."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.sample_once()
        return self.summary()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            self.sample_once()

    def sample_once(self) -> None:
        """Collect one CPU/GPU sample."""
        cpu_pct: float | None = None
        cur_cpu = _read_proc_stat_cpu()
        if cur_cpu is not None and self._prev_cpu is not None:
            idle_delta = cur_cpu[0] - self._prev_cpu[0]
            total_delta = cur_cpu[1] - self._prev_cpu[1]
            if total_delta > 0:
                cpu_pct = max(0.0, min(100.0, (1.0 - idle_delta / total_delta) * 100.0))
            self._prev_cpu = cur_cpu
        else:
            cur_times = os.times()
            cur_wall = time.monotonic()
            wall_delta = cur_wall - self._prev_wall
            if wall_delta > 0:
                proc_delta = (cur_times.user - self._prev_times.user) + (
                    cur_times.system - self._prev_times.system
                )
                ncpu = os.cpu_count() or 1
                cpu_pct = max(0.0, min(100.0, (proc_delta / (wall_delta * ncpu)) * 100.0))
            self._prev_times = cur_times
            self._prev_wall = cur_wall

        gpu_sample = _query_nvidia_smi() if self._enable_gpu else None
        with self._lock:
            if cpu_pct is not None:
                self._cpu_utils.append(cpu_pct)
            if gpu_sample is not None:
                mem_mb, util_pct = gpu_sample
                self._peak_gpu_mem_mb = max(self._peak_gpu_mem_mb, mem_mb)
                self._gpu_utils.append(util_pct)

    def summary(self) -> ResourceSummary:
        """Return current aggregated CPU/GPU metrics."""
        with self._lock:
            cpu_mean = sum(self._cpu_utils) / len(self._cpu_utils) if self._cpu_utils else 0.0
            gpu_mean = sum(self._gpu_utils) / len(self._gpu_utils) if self._gpu_utils else 0.0
            return ResourceSummary(
                peak_gpu_mem_mb=round(self._peak_gpu_mem_mb, 2),
                cpu_util_pct=round(cpu_mean, 2),
                gpu_util_pct=round(gpu_mean, 2),
            )


def is_cpu_bound(summary: ResourceSummary) -> bool:
    """Flag GPU runs where CPU saturation stalls GPU utilization."""
    return (
        summary.peak_gpu_mem_mb > 0 and summary.cpu_util_pct >= 80.0 and summary.gpu_util_pct < 50.0
    )
