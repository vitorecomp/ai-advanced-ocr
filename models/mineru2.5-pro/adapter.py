"""OCR adapter for MinerU2.5-Pro (2605-1.2B) using mineru-vl-utils + vllm-engine."""

from __future__ import annotations

import importlib.metadata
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
        self._json2md: Any = None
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
        try:
            from mineru_vl_utils import MinerUClient, MinerULogitsProcessor
            from mineru_vl_utils.post_process import json2md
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
        self._json2md = json2md
        self._pil_image_mod = Image

    def _to_page_result(self, content_list: Sequence[Any]) -> PageResult:
        assert self._json2md is not None
        markdown = str(self._json2md(content_list))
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
