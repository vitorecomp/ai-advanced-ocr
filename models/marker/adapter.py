"""OCR adapter for Marker 2.2.0 using in-process PdfConverter + Surya/Indra predictors."""

from __future__ import annotations

import importlib.metadata
import os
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


def _polygon_to_bbox(poly: Any) -> list[float] | None:
    if not isinstance(poly, list) or not poly:
        return None
    xs = [float(pt[0]) for pt in poly if isinstance(pt, (list, tuple)) and len(pt) >= 2]
    ys = [float(pt[1]) for pt in poly if isinstance(pt, (list, tuple)) and len(pt) >= 2]
    if not xs:
        return None
    return [min(xs), min(ys), max(xs), max(ys)]


def extract_marker_boxes(json_payload: Any) -> list[dict[str, Any]]:
    """Flatten Marker JSON output tree into normalized bounding-box dicts."""
    boxes: list[dict[str, Any]] = []

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item)
            return
        if not isinstance(node, dict):
            return
        bbox = _polygon_to_bbox(node.get("polygon"))
        btype = node.get("block_type")
        if bbox is not None and btype and btype not in ("Document", "Page"):
            boxes.append({"label": str(btype), "bbox": bbox})
        children = node.get("children")
        if children:
            _walk(children)

    _walk(json_payload)
    return boxes


class MarkerAdapter(AdapterBase):
    """In-process Marker 2.2.0 adapter loading Surya + Indra weights once in load()."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._model_dict: dict[str, Any] | None = None
        self._converter: Any = None
        self._md_renderer: Any = None
        self._json_renderer: Any = None
        self._shutdown_fn: Any = None
        self._weights_source = "unloaded"

    def _resolve_sub_dir(self, asset_id: str) -> Path:
        if self.weights_dir is None:
            raise PermanentFailureError("model_error", "MarkerAdapter requires weights_dir")
        sub = self.weights_dir / asset_id
        if sub.is_dir() and any(sub.iterdir()):
            self._weights_source = "weights_dir"
            return sub
        raise PermanentFailureError(
            "model_error", f"Marker weight dir missing for {asset_id} in {self.weights_dir}"
        )

    def load(self) -> None:
        surya_dir = self._resolve_sub_dir("surya_ocr_2_5")
        indra_dir = self._resolve_sub_dir("indra_ocr")
        os.environ["SURYA_MODEL_CHECKPOINT"] = str(surya_dir)
        mode = str(self.config.effective_settings.get("mode", "balanced"))
        backend = "vllm" if mode == "vllm" else None

        try:
            from marker.converters.pdf import PdfConverter
            from marker.models import create_model_dict, shutdown_models
            from marker.ocr import IndraRecognitionPredictor
            from marker.renderers.json import JSONRenderer
            from marker.renderers.markdown import MarkdownRenderer
        except Exception as exc:
            raise PermanentFailureError(
                "model_error", "Failed to import marker-pdf SDK dependencies", str(exc)
            ) from exc

        model_dict = create_model_dict(inference_backend=backend, load_indra=False)
        indra = IndraRecognitionPredictor(model_path=str(indra_dir))
        model_dict["layout_model"] = indra
        model_dict["fast_layout_model"] = indra
        model_dict["indra_model"] = indra

        self._model_dict = model_dict
        self._shutdown_fn = shutdown_models
        self._converter = PdfConverter(artifact_dict=model_dict, config={"mode": mode})
        self._md_renderer = MarkdownRenderer()
        self._json_renderer = JSONRenderer()

    def infer_page(self, page: PageInput) -> PageResult:
        if self._converter is None or self._md_renderer is None:
            raise PermanentFailureError("model_error", "MarkerAdapter.load() was not called")
        with tempfile.TemporaryDirectory(prefix="marker_") as tmp_dir:
            img_path = Path(tmp_dir) / f"{page.page_id}.png"
            img_path.write_bytes(page.image_bytes)
            document = self._converter.build_document(str(img_path))
        md_rendered = self._md_renderer(document)
        markdown = str(getattr(md_rendered, "markdown", "") or "")
        boxes: list[dict[str, Any]] | None = None
        if self.config.returns_boxes and self._json_renderer is not None:
            json_rendered = self._json_renderer(document)
            payload = (
                json_rendered.model_dump()
                if hasattr(json_rendered, "model_dump")
                else json_rendered
            )
            boxes = extract_marker_boxes(payload)
        return PageResult(markdown=markdown, boxes=boxes, status="ok")

    def cleanup(self) -> None:
        if self._model_dict is not None and self._shutdown_fn is not None:
            try:
                self._shutdown_fn(self._model_dict)
            except Exception:
                pass
        self._model_dict = None
        self._converter = None

    def engine_version(self) -> str:
        return f"marker-{self.library_versions().get('marker-pdf', 'unknown')}"

    def library_versions(self) -> dict[str, str]:
        versions: dict[str, str] = {}
        for pkg in ("marker-pdf", "surya-ocr", "indra-ocr"):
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
