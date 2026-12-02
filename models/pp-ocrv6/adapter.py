"""OCR adapter for PP-OCRv6 (medium) via PaddleOCR 3.7.0 CPU pipeline."""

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


def _to_bbox(poly_or_box: Any) -> list[float] | None:
    if hasattr(poly_or_box, "tolist"):
        poly_or_box = poly_or_box.tolist()
    if not isinstance(poly_or_box, list) or not poly_or_box:
        return None
    if len(poly_or_box) == 4 and all(isinstance(v, (int, float)) for v in poly_or_box):
        return [float(v) for v in poly_or_box]
    xs: list[float] = []
    ys: list[float] = []
    for pt in poly_or_box:
        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
            xs.append(float(pt[0]))
            ys.append(float(pt[1]))
    if not xs:
        return None
    return [min(xs), min(ys), max(xs), max(ys)]


def extract_ppocr_lines_and_boxes(
    payload: Any,
) -> tuple[str, list[dict[str, Any]]]:
    """Extract reading-order Markdown text and line bounding boxes."""
    if hasattr(payload, "json") and isinstance(payload.json, dict):
        data = payload.json.get("res") or payload.json
    elif isinstance(payload, dict):
        data = payload.get("res") if isinstance(payload.get("res"), dict) else payload
    else:
        return "", []

    texts = list(data.get("rec_texts") or [])
    polys = list(data.get("rec_boxes") or data.get("dt_polys") or [])
    lines: list[str] = []
    boxes: list[dict[str, Any]] = []
    for idx, raw_text in enumerate(texts):
        text = str(raw_text).strip()
        if not text:
            continue
        lines.append(text)
        bbox = _to_bbox(polys[idx]) if idx < len(polys) else None
        if bbox is not None:
            boxes.append({"label": "line", "bbox": bbox, "text": text})
    return "\n".join(lines), boxes


class PPOCRv6Adapter(AdapterBase):
    """CPU adapter for PaddleOCR 3.7.0 PP-OCRv6_medium detection + recognition."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._ocr: Any = None
        self._weights_source = "baked_in"

    def _resolve_model_dir(self, asset_id: str, baked_path: Path) -> Path:
        if self.weights_dir is not None:
            sub = self.weights_dir / asset_id
            if sub.is_dir() and any(sub.iterdir()):
                self._weights_source = "weights_dir"
                return sub
        if baked_path.is_dir() and any(baked_path.iterdir()):
            self._weights_source = "baked_in"
            return baked_path
        raise PermanentFailureError(
            "model_error", f"PP-OCRv6 model directory not found for {asset_id}"
        )

    def load(self) -> None:
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        det_dir = self._resolve_model_dir(
            "pp_ocrv6_medium_det", Path("/opt/models/PP-OCRv6_medium_det")
        )
        rec_dir = self._resolve_model_dir(
            "pp_ocrv6_medium_rec", Path("/opt/models/PP-OCRv6_medium_rec")
        )
        try:
            from paddleocr import PaddleOCR
        except Exception as exc:
            raise PermanentFailureError(
                "model_error", "Failed to import PaddleOCR", str(exc)
            ) from exc

        img_cfg = dict(self.config.effective_settings.get("image_settings") or {})
        self._ocr = PaddleOCR(
            text_detection_model_dir=str(det_dir),
            text_recognition_model_dir=str(rec_dir),
            use_doc_orientation_classify=bool(img_cfg.get("use_doc_orientation_classify", False)),
            use_doc_unwarping=bool(img_cfg.get("use_doc_unwarping", False)),
            use_textline_orientation=bool(img_cfg.get("use_textline_orientation", False)),
            enable_mkldnn=bool(img_cfg.get("enable_mkldnn", False)),
            device="cpu",
        )

    def infer_page(self, page: PageInput) -> PageResult:
        if self._ocr is None:
            raise PermanentFailureError("model_error", "PPOCRv6Adapter.load() was not called")
        with tempfile.TemporaryDirectory(prefix="ppocrv6_") as tmp_dir:
            img_path = Path(tmp_dir) / f"{page.page_id}.png"
            img_path.write_bytes(page.image_bytes)
            outputs = list(self._ocr.predict(str(img_path)))
        if not outputs:
            return PageResult(markdown="", boxes=[] if self.config.returns_boxes else None)
        text, boxes = extract_ppocr_lines_and_boxes(outputs[0])
        return PageResult(
            markdown=text,
            boxes=boxes if self.config.returns_boxes else None,
            status="ok",
        )

    def engine_version(self) -> str:
        return f"paddleocr-{self.library_versions().get('paddleocr', 'unknown')}"

    def library_versions(self) -> dict[str, str]:
        versions: dict[str, str] = {}
        for pkg in ("paddleocr", "paddlepaddle"):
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
