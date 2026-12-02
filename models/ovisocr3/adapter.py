"""OCR adapter for ATH-MaaS/OvisOCR3 via documented vllm==0.22.1 LLM engine."""

from __future__ import annotations

import importlib.metadata
import json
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

DEFAULT_DOCUMENT_MARKDOWN_PROMPT = (
    "Extract all readable content from the image in natural human reading order and "
    "output the result as a single Markdown document. Format formulas as LaTeX. "
    "Format tables as HTML: <table>...</table>. Transcribe all other text as standard Markdown."
)


def parse_ovisocr3_structured(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Parse OvisOCR3 document_structured JSON into Markdown + normalized boxes."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        items = json.loads(cleaned)
    except json.JSONDecodeError:
        return raw_text.strip(), []
    if not isinstance(items, list):
        return raw_text.strip(), []

    md_parts: list[str] = []
    boxes: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        bbox = item.get("bbox")
        cat = str(item.get("category") or "text")
        content = str(item.get("content") or "").strip()
        if isinstance(bbox, list) and len(bbox) == 4:
            boxes.append({"label": cat, "bbox": [float(v) for v in bbox], "text": content})
        if content:
            md_parts.append(content)
    return "\n\n".join(md_parts), boxes


class OvisOCR3Adapter(AdapterBase):
    """In-process vLLM LLM adapter matching ATH-MaaS/OvisOCR3 model card."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._llm: Any = None
        self._tokenizer: Any = None
        self._sampling_params: Any = None
        self._pil_image_mod: Any = None
        self._prompt: str = DEFAULT_DOCUMENT_MARKDOWN_PROMPT
        self._weights_source = "unloaded"

    def _resolve_model_dir(self) -> Path:
        if self.weights_dir is None:
            raise PermanentFailureError("model_error", "OvisOCR3Adapter requires weights_dir")
        sub = self.weights_dir / "ovisocr3"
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
            from PIL import Image
            from vllm import LLM, SamplingParams
        except Exception as exc:
            raise PermanentFailureError(
                "model_error", "Failed to import vllm/PIL dependencies", str(exc)
            ) from exc

        prompt_name = (
            "document_structured.txt" if self.config.returns_boxes else "document_markdown.txt"
        )
        prompt_file = model_dir / "prompts" / prompt_name
        if self.config.effective_settings.get("prompt"):
            self._prompt = str(self.config.effective_settings["prompt"])
        elif prompt_file.is_file():
            self._prompt = prompt_file.read_text(encoding="utf-8").strip()

        settings = self.config.effective_settings
        self._llm = LLM(
            model=str(model_dir),
            tensor_parallel_size=1,
            gpu_memory_utilization=0.8,
            gdn_prefill_backend="triton",
            limit_mm_per_prompt={"image": 2},
        )
        self._tokenizer = self._llm.get_tokenizer()
        self._sampling_params = SamplingParams(
            max_tokens=int(settings.get("max_tokens", 16384)),
            temperature=float(settings.get("temperature", 0.0)),
        )
        self._pil_image_mod = Image

    def _build_request(self, page: PageInput) -> dict[str, Any]:
        assert self._tokenizer is not None and self._pil_image_mod is not None
        img_cfg = dict(self.config.effective_settings.get("image_settings") or {})
        min_pixels = int(img_cfg.get("min_pixels", 448 * 448))
        max_pixels = int(img_cfg.get("max_pixels", 2880 * 2880))
        with self._pil_image_mod.open(BytesIO(page.image_bytes)) as img:
            rgb = img.convert("RGB")
        prompt = self._tokenizer.apply_chat_template(
            [
                {
                    "role": "user",
                    "content": [{"type": "image"}, {"type": "text", "text": self._prompt}],
                }
            ],
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=bool(self.config.effective_settings.get("enable_thinking", False)),
        )
        return {
            "prompt": prompt,
            "multi_modal_data": {"image": [rgb]},
            "mm_processor_kwargs": {
                "images_kwargs": {"min_pixels": min_pixels, "max_pixels": max_pixels}
            },
        }

    def infer_page(self, page: PageInput) -> PageResult:
        return self.infer_batch([page])[0]

    def infer_batch(self, pages: Sequence[PageInput]) -> list[PageResult]:
        if self._llm is None or self._sampling_params is None:
            raise PermanentFailureError("model_error", "OvisOCR3Adapter.load() was not called")
        requests = [self._build_request(p) for p in pages]
        raw_outputs = self._llm.generate(requests, self._sampling_params)
        results: list[PageResult] = []
        for item in raw_outputs:
            out = item.outputs[0]
            status = "cutoff" if getattr(out, "finish_reason", None) == "length" else "ok"
            text = str(getattr(out, "text", "") or "").strip()
            if self.config.returns_boxes:
                md, boxes = parse_ovisocr3_structured(text)
                results.append(PageResult(markdown=md, boxes=boxes, status=status))
            else:
                results.append(PageResult(markdown=text, boxes=None, status=status))
        return results

    def cleanup(self) -> None:
        self._llm = None
        self._tokenizer = None
        self._sampling_params = None

    def engine_version(self) -> str:
        return f"vllm-{self.library_versions().get('vllm', 'unknown')}"

    def library_versions(self) -> dict[str, str]:
        versions: dict[str, str] = {}
        for pkg in ("vllm", "transformers"):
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
