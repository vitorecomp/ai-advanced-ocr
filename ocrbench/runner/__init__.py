"""Shared container runner library for OCR benchmark models."""

from ocrbench.runner.contract import (
    AdapterBase,
    ModelRuntimeConfig,
    PageInput,
    PageResult,
    PermanentFailureError,
    RetryableFailureError,
    RunnerError,
    WeightAsset,
    detect_repetition_loop,
)
from ocrbench.runner.engine import SpeedConfig, load_adapter, run_benchmark

__all__ = [
    "AdapterBase",
    "ModelRuntimeConfig",
    "PageInput",
    "PageResult",
    "PermanentFailureError",
    "RetryableFailureError",
    "RunnerError",
    "SpeedConfig",
    "WeightAsset",
    "detect_repetition_loop",
    "load_adapter",
    "run_benchmark",
]
