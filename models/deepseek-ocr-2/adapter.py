"""OCR adapter for DeepSeek-OCR 2 via documented transformers AutoModel.infer."""

from __future__ import annotations

import importlib.metadata
import json
import re
import tempfile
from pathlib import Path
from typing import Any

from ocrbench.runner.contract import (
    AdapterBase,
    ModelRuntimeConfig,
    PageInput,
    PageResult,
    PermanentFailureError,
)

DEFAULT_GROUNDING_PROMPT = "<image>\n<|grounding|>Convert the document to markdown. "
_GROUNDING_TAG_RE = re.compile(
    r"<\|ref\|>(.*?)<\|/ref\|><\|det\|>(\[\[.*?\]\])<\|/det\|>", re.DOTALL
)


def parse_deepseek_grounding(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Strip grounding tags into Markdown and extract bounding box dicts."""
    boxes: list[dict[str, Any]] = []
    for match in _GROUNDING_TAG_RE.finditer(raw_text):
        label = match.group(1).strip() or "text"
        try:
            coords_list = json.loads(match.group(2))
        except json.JSONDecodeError:
            continue
        if isinstance(coords_list, list):
            for coords in coords_list:
                if isinstance(coords, list) and len(coords) == 4:
                    boxes.append({"label": label, "bbox": [float(v) for v in coords]})
    cleaned = _GROUNDING_TAG_RE.sub("", raw_text).strip()
    return cleaned, boxes


class DeepSeekOCR2Adapter(AdapterBase):
    """Transformers AutoModel.infer adapter for deepseek-ai/DeepSeek-OCR-2."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._tokenizer: Any = None
        self._model: Any = None
        self._weights_source = "unloaded"

    def _resolve_model_dir(self) -> Path:
        if self.weights_dir is None:
            raise PermanentFailureError("model_error", "DeepSeekOCR2Adapter requires weights_dir")
        sub = self.weights_dir / "deepseek_ocr_2"
        if sub.is_dir() and any(sub.iterdir()):
            self._weights_source = "weights_dir"
            return sub
        if (self.weights_dir / "config.json").is_file():
            self._weights_source = "weights_dir"
            return self.weights_dir
        raise PermanentFailureError("model_error", f"Weights not found under {self.weights_dir}")

    def load(self) -> None:
        model_dir = self._resolve_model_dir()
        try:
            import torch
            from transformers import AutoModel, AutoTokenizer
        except Exception as exc:
            raise PermanentFailureError(
                "model_error", "Failed to import torch/transformers", str(exc)
            ) from exc

        self._tokenizer = AutoTokenizer.from_pretrained(str(model_dir), trust_remote_code=True)
        model = AutoModel.from_pretrained(
            str(model_dir),
            trust_remote_code=True,
            use_safetensors=True,
        ).eval()
        if torch.cuda.is_available():
            model = model.cuda().to(torch.bfloat16)
        self._model = model

    def infer_page(self, page: PageInput) -> PageResult:
        if self._model is None or self._tokenizer is None:
            raise PermanentFailureError("model_error", "DeepSeekOCR2Adapter.load() was not called")
        settings = self.config.effective_settings
        img_cfg = dict(settings.get("image_settings") or {})
        prompt = str(settings.get("prompt") or DEFAULT_GROUNDING_PROMPT)
        with tempfile.TemporaryDirectory(prefix="dpsk2_") as tmp_dir:
            root = Path(tmp_dir)
            img_path = root / f"{page.page_id}.png"
            out_dir = root / "out"
            out_dir.mkdir()
            img_path.write_bytes(page.image_bytes)
            raw_res = self._model.infer(
                self._tokenizer,
                prompt=prompt,
                image_file=str(img_path),
                output_path=str(out_dir),
                base_size=int(img_cfg.get("base_size", 1024)),
                image_size=int(img_cfg.get("image_size", 768)),
                crop_mode=bool(img_cfg.get("crop_mode", True)),
                save_results=True,
            )
            mmd_files = sorted(out_dir.glob("*.mmd"))
            raw_text = mmd_files[0].read_text(encoding="utf-8") if mmd_files else str(raw_res or "")
        markdown, boxes = parse_deepseek_grounding(raw_text)
        return PageResult(
            markdown=markdown,
            boxes=boxes if self.config.returns_boxes else None,
            status="ok",
        )

    def cleanup(self) -> None:
        self._model = None
        self._tokenizer = None
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def engine_version(self) -> str:
        return f"transformers-{self.library_versions().get('transformers', 'unknown')}"

    def library_versions(self) -> dict[str, str]:
        versions: dict[str, str] = {}
        for pkg in ("transformers", "torch"):
            try:
                versions[pkg] = importlib.metadata.version(pkg)
            except importlib.metadata.PackageNotFoundError:
                versions[pkg] = "not-installed"
        return versions

    def resolved_weights(self) -> list[dict[str, str]]:
        return [
            {"id": w.id, "revision": w.revision, "source_used": self._weights_source}
            for w in self.config.weights
        ]
