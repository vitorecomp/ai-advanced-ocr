"""Adapter base contract, configuration dataclasses, and failure types."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

VALID_FAILURE_CATEGORIES = frozenset(
    {"oom", "unsupported_shape", "model_error", "crashed", "timeout_exceeded", "bad_output"}
)
VALID_MODES = frozenset({"accuracy", "speed", "probe"})
VALID_PAGE_STATUSES = frozenset({"ok", "failed", "cutoff", "looped"})


class RunnerError(Exception):
    """Base error for transient runner failures (exit code 1)."""


class RetryableFailureError(RunnerError):
    """Retryable failure with structured reason (exit code 1)."""

    def __init__(self, category: str, message: str, detail: str = "") -> None:
        if category not in VALID_FAILURE_CATEGORIES:
            raise ValueError(f"Invalid failure category {category!r}")
        super().__init__(message)
        self.category = category
        self.message = message
        self.detail = detail

    def to_dict(self) -> dict[str, str]:
        """Serialize failure reason for run_meta.json."""
        return {
            "category": self.category,
            "message": self.message,
            "detail": self.detail,
        }


class PermanentFailureError(RunnerError):
    """Lasting failure that must not be retried (exit code 2)."""

    def __init__(self, category: str, message: str, detail: str = "") -> None:
        if category not in VALID_FAILURE_CATEGORIES:
            raise ValueError(f"Invalid failure category {category!r}")
        super().__init__(message)
        self.category = category
        self.message = message
        self.detail = detail

    def to_dict(self) -> dict[str, str]:
        """Serialize failure reason for run_meta.json."""
        return {
            "category": self.category,
            "message": self.message,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class WeightAsset:
    """One pinned weight asset declared by the model configuration."""

    id: str
    source: str
    repo: str
    revision: str
    gated: bool = False
    size_gb: float = 0.0
    baked_in: bool = False

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> WeightAsset:
        """Build a WeightAsset from JSON config mapping."""
        return cls(
            id=str(raw["id"]),
            source=str(raw.get("source", "huggingface")),
            repo=str(raw.get("repo", "")),
            revision=str(raw["revision"]),
            gated=bool(raw.get("gated", False)),
            size_gb=float(raw.get("size_gb", 0.0)),
            baked_in=bool(raw.get("baked_in", False)),
        )


@dataclass(frozen=True)
class ModelRuntimeConfig:
    """Runtime model configuration mounted at /work/input/model_config.json."""

    model: str
    model_version: str
    adapter: str
    effective_settings: dict[str, Any]
    weights: tuple[WeightAsset, ...] = ()
    returns_boxes: bool = False
    accuracy_pages_in_flight: int = 1
    max_pages_in_flight: int = 64

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any], *, mode: str) -> ModelRuntimeConfig:
        """Parse mounted model_config.json (supports effective_settings or serving)."""
        model = str(raw.get("model") or raw.get("id") or "").strip()
        if not model:
            raise PermanentFailureError("model_error", "model_config missing 'model' or 'id'")
        adapter = str(raw.get("adapter") or "").strip()
        if not adapter:
            raise PermanentFailureError("model_error", "model_config missing 'adapter'")
        model_version = str(raw.get("model_version") or "unknown")

        settings_raw = raw.get("effective_settings")
        if not isinstance(settings_raw, Mapping):
            serving_raw = raw.get("serving")
            settings_raw = serving_raw if isinstance(serving_raw, Mapping) else {}

        effective_settings = dict(settings_raw)
        acc_pif = int(
            raw.get(
                "accuracy_pages_in_flight",
                effective_settings.get("accuracy_pages_in_flight", 1),
            )
        )
        max_pif = int(
            raw.get(
                "max_pages_in_flight",
                effective_settings.get("max_pages_in_flight", 64),
            )
        )
        excluded = (
            ("pages_in_flight", "accuracy_pages_in_flight")
            if mode == "speed"
            else ("pages_in_flight", "max_pages_in_flight")
        )
        for key in excluded:
            effective_settings.pop(key, None)

        weights_raw = raw.get("weights") or []
        weights = tuple(WeightAsset.from_mapping(w) for w in weights_raw if isinstance(w, Mapping))
        caps = raw.get("capabilities")
        returns_boxes = bool(
            raw.get(
                "returns_boxes",
                caps.get("returns_boxes", False) if isinstance(caps, Mapping) else False,
            )
        )
        return cls(
            model=model,
            model_version=model_version,
            adapter=adapter,
            effective_settings=effective_settings,
            weights=weights,
            returns_boxes=returns_boxes,
            accuracy_pages_in_flight=max(1, acc_pif),
            max_pages_in_flight=max(1, max_pif),
        )


@dataclass(frozen=True)
class PageInput:
    """In-memory page image payload passed to an adapter."""

    page_id: str
    rel_image_path: str
    image_bytes: bytes
    image_sha256: str


@dataclass(frozen=True)
class PageResult:
    """Normalized adapter output for one page."""

    markdown: str
    boxes: list[dict[str, Any]] | None = None
    status: str = "ok"
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in VALID_PAGE_STATUSES:
            raise ValueError(f"Invalid page status {self.status!r}")


def detect_repetition_loop(
    text: str,
    *,
    min_text_len: int = 800,
    min_unit: int = 8,
    max_unit: int = 160,
    min_repeats: int = 8,
) -> bool:
    """Return True if text ends with a long degenerate repeating tail."""
    n = len(text)
    if n < min_text_len:
        return False
    upper = min(max_unit, n // min_repeats)
    for unit_len in range(min_unit, upper + 1):
        unit = text[n - unit_len : n]
        if not unit.strip():
            continue
        repeats = 1
        pos = n - unit_len
        while pos >= unit_len and text[pos - unit_len : pos] == unit:
            repeats += 1
            pos -= unit_len
            if repeats >= min_repeats:
                return True
    return False


class AdapterBase(ABC):
    """Interface implemented by every OCR model adapter."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        self.config = config
        self.weights_dir = weights_dir

    @abstractmethod
    def load(self) -> None:
        """Load model weights and initialize engine offline."""

    def warmup(self, sample_pages: Sequence[PageInput]) -> None:
        """Run optional warmup inference on up to a few sample pages."""
        if sample_pages:
            self.infer_page(sample_pages[0])

    @abstractmethod
    def infer_page(self, page: PageInput) -> PageResult:
        """Convert one in-memory page image into Markdown (and optional boxes)."""

    def infer_batch(self, pages: Sequence[PageInput]) -> list[PageResult]:
        """Convert a batch of pages; adapters may override for native batching."""
        return [self.infer_page(page) for page in pages]

    def cleanup(self) -> None:
        """Release model/server resources before exit."""
        return None

    def engine_version(self) -> str:
        """Return serving engine name and version string."""
        return str(self.config.effective_settings.get("engine", "unknown"))

    def library_versions(self) -> dict[str, str]:
        """Return key runtime library versions."""
        return {}

    def resolved_weights(self) -> list[dict[str, str]]:
        """Return exact pinned weight revisions used at runtime."""
        resolved: list[dict[str, str]] = []
        for asset in self.config.weights:
            if asset.baked_in:
                source_used = "baked_in"
            elif self.weights_dir is not None and (self.weights_dir / asset.id).exists():
                source_used = str(self.weights_dir / asset.id)
            elif self.weights_dir is not None:
                source_used = str(self.weights_dir)
            else:
                source_used = "local"
            resolved.append(
                {
                    "id": asset.id,
                    "revision": asset.revision,
                    "source_used": source_used,
                }
            )
        return resolved


def is_oom_exception(exc: BaseException) -> bool:
    """Return True if an exception message indicates GPU/host out-of-memory."""
    msg = str(exc).lower()
    return any(
        needle in msg
        for needle in (
            "out of memory",
            "cuda out of memory",
            "cuda oom",
            "cublas_status_alloc_failed",
            "hip out of memory",
            "std::bad_alloc",
        )
    )
