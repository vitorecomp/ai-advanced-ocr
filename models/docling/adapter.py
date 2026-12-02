"""OCR adapter for Docling 2.155.0 DocumentConverter pipeline."""

from __future__ import annotations

import importlib.metadata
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


def extract_docling_boxes(doc_dict: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract normalized bounding boxes from exported DoclingDocument JSON."""
    boxes: list[dict[str, Any]] = []
    for section in ("texts", "tables", "pictures"):
        items = doc_dict.get(section)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or section[:-1])
            text = str(item.get("text") or "").strip()
            for prov in item.get("prov") or []:
                if not isinstance(prov, dict):
                    continue
                bbox = prov.get("bbox")
                if not isinstance(bbox, dict):
                    continue
                coords = [
                    float(bbox.get("l", 0.0)),
                    float(bbox.get("t", 0.0)),
                    float(bbox.get("r", 0.0)),
                    float(bbox.get("b", 0.0)),
                ]
                entry: dict[str, Any] = {
                    "label": label,
                    "bbox": coords,
                    "coord_origin": str(bbox.get("coord_origin") or "TOPLEFT"),
                }
                if text:
                    entry["text"] = text
                boxes.append(entry)
    return boxes


class DoclingAdapter(AdapterBase):
    """In-process Python SDK adapter for Docling DocumentConverter."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._converter: Any = None
        self._doc_stream_cls: Any = None
        self._weights_source = "baked_in"
        self._artifacts_dir: Path | None = None

    def _resolve_artifacts_dir(self) -> Path | None:
        if self.weights_dir is not None and self.weights_dir.is_dir():
            if any(self.weights_dir.iterdir()):
                self._weights_source = "weights_dir"
                return self.weights_dir
        baked = Path("/opt/docling-models")
        if baked.is_dir():
            self._weights_source = "baked_in"
            return baked
        return None

    def load(self) -> None:
        try:
            from docling.datamodel.base_models import DocumentStream, InputFormat
            from docling.datamodel.pipeline_options import (
                PdfPipelineOptions,
                RapidOcrOptions,
                TableFormerMode,
            )
            from docling.document_converter import DocumentConverter, ImageFormatOption
        except Exception as exc:
            raise PermanentFailureError(
                "model_error", "Failed to import docling SDK dependencies", str(exc)
            ) from exc

        self._artifacts_dir = self._resolve_artifacts_dir()
        if self._artifacts_dir is None:
            raise PermanentFailureError(
                "model_error", "Docling offline artifacts directory not found"
            )

        img_cfg = dict(self.config.effective_settings.get("image_settings") or {})
        do_ocr = bool(img_cfg.get("do_ocr", True))
        do_table = bool(img_cfg.get("do_table_structure", True))
        table_mode_str = str(img_cfg.get("table_mode", "accurate")).lower()

        pipeline_opts = PdfPipelineOptions(
            artifacts_path=self._artifacts_dir,
            do_ocr=do_ocr,
            do_table_structure=do_table,
            ocr_options=RapidOcrOptions(),
        )
        pipeline_opts.table_structure_options.mode = (
            TableFormerMode.FAST if table_mode_str == "fast" else TableFormerMode.ACCURATE
        )

        self._doc_stream_cls = DocumentStream
        self._converter = DocumentConverter(
            format_options={InputFormat.IMAGE: ImageFormatOption(pipeline_options=pipeline_opts)}
        )

    def infer_page(self, page: PageInput) -> PageResult:
        if self._converter is None or self._doc_stream_cls is None:
            raise PermanentFailureError("model_error", "DoclingAdapter.load() was not called")

        stream = self._doc_stream_cls(
            name=f"{page.page_id}.png",
            stream=BytesIO(page.image_bytes),
        )
        result = self._converter.convert(stream)
        doc = result.document
        markdown = doc.export_to_markdown()
        boxes: list[dict[str, Any]] | None = None
        if self.config.returns_boxes:
            boxes = extract_docling_boxes(doc.export_to_dict())
        return PageResult(markdown=markdown, boxes=boxes, status="ok")

    def engine_version(self) -> str:
        return f"docling-{self.library_versions().get('docling', 'unknown')}"

    def library_versions(self) -> dict[str, str]:
        versions: dict[str, str] = {}
        for pkg in ("docling", "docling-core", "rapidocr"):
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
