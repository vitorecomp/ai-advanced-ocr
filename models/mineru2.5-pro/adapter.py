"""OCR adapter for MinerU2.5-Pro (2605-1.2B) using mineru-vl-utils + vllm-engine."""

from __future__ import annotations

import importlib.metadata
import os
import re
from collections.abc import Sequence
from io import BytesIO
from pathlib import Path
from typing import Any

from ocrbench.runner.contract import (
    AdapterBase,
    ModelRuntimeConfig,
    PageInput,
    PageResult,
    PermanentFailureError,
)

SKIP_BLOCK_TYPES = frozenset({"page_number", "header", "footer", "page_header", "page_footer"})
TITLE_BLOCK_TYPES = frozenset({"title", "section_header", "subtitle"})
_ATX_HEADING_RE = re.compile(r"^#{1,6}\s+")
_DECIMAL_SUBSECTION_RE = re.compile(r"^(\d+(?:\.\d+)+)\.?(?:\s+|$)")
_ALPHA_SUBSECTION_RE = re.compile(r"^[A-Z]\.\s+")


def _block_field(block: Any, key: str) -> Any:
    if isinstance(block, dict):
        return block.get(key)
    return getattr(block, key, None)


def _heading_level(block: Any, block_type: str, text: str) -> int:
    for attr in ("level", "text_level"):
        raw = _block_field(block, attr)
        if isinstance(raw, int) and not isinstance(raw, bool) and 1 <= raw <= 6:
            return raw
    if block_type in ("section_header", "subtitle"):
        return 2
    match = _DECIMAL_SUBSECTION_RE.match(text)
    if match:
        return min(len(match.group(1).split(".")), 6)
    if _ALPHA_SUBSECTION_RE.match(text):
        return 2
    return 1


def format_mineru_markdown(content_list: Sequence[Any]) -> str:
    """Render MinerU content_list blocks to Markdown with headings and without chrome."""
    parts: list[str] = []
    for block in content_list:
        block_type = str(_block_field(block, "type") or "text").strip().lower()
        if block_type in SKIP_BLOCK_TYPES:
            continue
        raw_content = _block_field(block, "content")
        if raw_content is None:
            continue
        text = str(raw_content).strip()
        if not text:
            continue
        if block_type in TITLE_BLOCK_TYPES:
            clean_title = " ".join(text.split())
            if _ATX_HEADING_RE.match(clean_title):
                parts.append(clean_title)
            else:
                level = _heading_level(block, block_type, clean_title)
                parts.append(f"{'#' * level} {clean_title}")
        elif block_type == "code":
            if text.startswith("```"):
                parts.append(text)
            else:
                parts.append(f"```\n{text}\n```")
        else:
            parts.append(text)
    return "\n\n".join(parts)


def extract_mineru_boxes(content_list: Sequence[Any]) -> list[dict[str, Any]]:
    """Extract normalized bounding boxes from MinerU content_list blocks."""
    boxes: list[dict[str, Any]] = []
    for block in content_list:
        if isinstance(block, dict):
            block_type = block.get("type")
            bbox = block.get("bbox")
            content = block.get("content")
        else:
            block_type = getattr(block, "type", None)
            bbox = getattr(block, "bbox", None)
            content = getattr(block, "content", None)
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            continue
        boxes.append(
            {
                "label": str(block_type or "text"),
                "bbox": [float(v) for v in bbox],
                "text": str(content or ""),
            }
        )
    return boxes


class MinerU25ProAdapter(AdapterBase):
    """In-process vllm-engine adapter via mineru-vl-utils MinerUClient."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._llm: Any = None
        self._client: Any = None
        self._pil_image_mod: Any = None
        self._weights_source = "unloaded"

    def _resolve_model_dir(self) -> Path:
        if self.weights_dir is None:
            raise PermanentFailureError("model_error", "MinerU25ProAdapter requires weights_dir")
        sub = self.weights_dir / "mineru2_5_pro"
        if sub.is_dir() and any(sub.iterdir()):
            self._weights_source = "weights_dir"
            return sub
        if (self.weights_dir / "config.json").is_file():
            self._weights_source = "weights_dir"
            return self.weights_dir
        raise PermanentFailureError(
            "model_error", f"Model weights not found under {self.weights_dir}"
        )

    def load(self) -> None:
        model_dir = self._resolve_model_dir()
        # Avoid FlashInfer JIT on Blackwell (sm_120) where check_cuda_arch() fails;
        # L4 (sm_89) already uses FLASH_ATTN for attention and works with PyTorch sampling.
        os.environ.setdefault("VLLM_ATTENTION_BACKEND", "FLASH_ATTN")
        os.environ.setdefault("VLLM_USE_FLASHINFER_SAMPLER", "0")
        try:
            from mineru_vl_utils import MinerUClient, MinerULogitsProcessor
            from PIL import Image
            from vllm import LLM
        except Exception as exc:
            raise PermanentFailureError(
                "model_error", "Failed to import mineru-vl-utils / vllm dependencies", str(exc)
            ) from exc

        prec = str(self.config.effective_settings.get("precision", "bf16")).lower()
        dtype = "float16" if prec in ("fp16", "float16") else "bfloat16"

        self._llm = LLM(
            model=str(model_dir),
            dtype=dtype,
            logits_processors=[MinerULogitsProcessor],
        )
        image_analysis = bool(self.config.effective_settings.get("image_analysis", False))
        self._client = MinerUClient(
            backend="vllm-engine",
            vllm_llm=self._llm,
            image_analysis=image_analysis,
            use_tqdm=False,
        )
        self._pil_image_mod = Image

    def _to_page_result(self, content_list: Sequence[Any]) -> PageResult:
        markdown = format_mineru_markdown(content_list)
        boxes = extract_mineru_boxes(content_list) if self.config.returns_boxes else None
        return PageResult(markdown=markdown, boxes=boxes, status="ok")

    def infer_page(self, page: PageInput) -> PageResult:
        if self._client is None or self._pil_image_mod is None:
            raise PermanentFailureError("model_error", "MinerU25ProAdapter.load() was not called")
        with self._pil_image_mod.open(BytesIO(page.image_bytes)) as img:
            content_list = self._client.two_step_extract(img.convert("RGB"))
        return self._to_page_result(content_list)

    def infer_batch(self, pages: Sequence[PageInput]) -> list[PageResult]:
        if self._client is None or self._pil_image_mod is None:
            raise PermanentFailureError("model_error", "MinerU25ProAdapter.load() was not called")
        images = []
        for page in pages:
            with self._pil_image_mod.open(BytesIO(page.image_bytes)) as img:
                images.append(img.convert("RGB"))
        batch_lists = self._client.batch_two_step_extract(images)
        return [self._to_page_result(cl) for cl in batch_lists]

    def cleanup(self) -> None:
        self._client = None
        self._llm = None
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def engine_version(self) -> str:
        return f"vllm-{self.library_versions().get('vllm', 'unknown')}"

    def library_versions(self) -> dict[str, str]:
        versions: dict[str, str] = {}
        for pkg in ("mineru-vl-utils", "vllm", "transformers"):
            try:
                versions[pkg] = importlib.metadata.version(pkg)
            except importlib.metadata.PackageNotFoundError:
                versions[pkg] = "not-installed"
        return versions

    def resolved_weights(self) -> list[dict[str, str]]:
        return [
            {
                "id": w.id,
                "revision": w.revision,
                "source_used": self._weights_source,
            }
            for w in self.config.weights
        ]
