"""OCR adapter for PP-StructureV3 via PaddleOCR 3.7.0 pipeline."""

from __future__ import annotations

import importlib.metadata
import json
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

_SUBMODEL_PARAM_MAP: tuple[tuple[str, str], ...] = (
    ("pp_doclayout_plus_l", "layout_detection_model_dir"),
    ("pp_doc_block_layout", "region_detection_model_dir"),
    ("pp_ocrv6_medium_det", "text_detection_model_dir"),
    ("pp_ocrv6_medium_rec", "text_recognition_model_dir"),
    ("pp_table_cls", "table_classification_model_dir"),
    ("slanext_wired", "wired_table_structure_recognition_model_dir"),
    ("slanet_plus", "wireless_table_structure_recognition_model_dir"),
    ("wired_table_cell_det", "wired_table_cells_detection_model_dir"),
    ("wireless_table_cell_det", "wireless_table_cells_detection_model_dir"),
    ("table_doc_ori", "table_orientation_classify_model_dir"),
    ("pp_textline_ori", "textline_orientation_model_dir"),
    ("pp_formulanet_plus_l", "formula_recognition_model_dir"),
)


def extract_pp_structure_boxes(raw_json: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract normalized bounding boxes from PP-StructureV3 JSON output."""
    boxes: list[dict[str, Any]] = []
    res = raw_json.get("res") if isinstance(raw_json.get("res"), dict) else raw_json
    layout_det = res.get("layout_det_res")
    if isinstance(layout_det, dict):
        for item in layout_det.get("boxes") or []:
            if not isinstance(item, dict):
                continue
            coords = item.get("coordinate")
            if isinstance(coords, list) and len(coords) == 4:
                boxes.append(
                    {
                        "label": str(item.get("label") or "text"),
                        "bbox": [float(v) for v in coords],
                    }
                )
    if boxes:
        return boxes
    for item in res.get("parsing_res_list") or []:
        if not isinstance(item, dict):
            continue
        bbox = item.get("block_bbox")
        if isinstance(bbox, list) and len(bbox) == 4:
            boxes.append(
                {
                    "label": str(item.get("block_label") or "text"),
                    "bbox": [float(v) for v in bbox],
                    "text": str(item.get("block_content") or ""),
                }
            )
    return boxes


class PPStructureV3Adapter(AdapterBase):
    """In-process adapter for PaddleOCR 3.7.0 PPStructureV3 document parser."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._pipeline: Any = None
        self._weights_source = "unloaded"

    def _require_subdir(self, asset_id: str) -> str:
        if self.weights_dir is None:
            raise PermanentFailureError("model_error", "PPStructureV3Adapter requires weights_dir")
        sub = self.weights_dir / asset_id
        if sub.is_dir() and any(sub.iterdir()):
            self._weights_source = "weights_dir"
            return str(sub)
        raise PermanentFailureError(
            "model_error", f"PP-StructureV3 weight dir missing for {asset_id} in {self.weights_dir}"
        )

    def load(self) -> None:
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        try:
            from paddleocr import PPStructureV3
        except Exception as exc:
            raise PermanentFailureError(
                "model_error", "Failed to import PPStructureV3", str(exc)
            ) from exc

        img_cfg = dict(self.config.effective_settings.get("image_settings") or {})
        kwargs: dict[str, Any] = {
            "use_doc_orientation_classify": bool(
                img_cfg.get("use_doc_orientation_classify", False)
            ),
            "use_doc_unwarping": bool(img_cfg.get("use_doc_unwarping", False)),
            "use_textline_orientation": bool(img_cfg.get("use_textline_orientation", False)),
            "use_seal_recognition": bool(img_cfg.get("use_seal_recognition", False)),
            "use_chart_recognition": bool(img_cfg.get("use_chart_recognition", False)),
            "use_region_detection": bool(img_cfg.get("use_region_detection", True)),
            "use_table_recognition": bool(img_cfg.get("use_table_recognition", True)),
            "use_formula_recognition": bool(img_cfg.get("use_formula_recognition", True)),
            "text_detection_model_name": "PP-OCRv6_medium_det",
            "text_recognition_model_name": "PP-OCRv6_medium_rec",
            "enable_mkldnn": bool(img_cfg.get("enable_mkldnn", False)),
            "device": "cpu",
        }
        for asset_id, param_name in _SUBMODEL_PARAM_MAP:
            kwargs[param_name] = self._require_subdir(asset_id)
        self._pipeline = PPStructureV3(**kwargs)

    def infer_page(self, page: PageInput) -> PageResult:
        if self._pipeline is None:
            raise PermanentFailureError("model_error", "PPStructureV3Adapter.load() was not called")
        with tempfile.TemporaryDirectory(prefix="ppstruct_") as tmp_dir:
            root = Path(tmp_dir)
            img_path = root / f"{page.page_id}.png"
            img_path.write_bytes(page.image_bytes)
            outputs = list(self._pipeline.predict(str(img_path)))
            if not outputs:
                return PageResult(markdown="", boxes=[] if self.config.returns_boxes else None)
            out_dir = root / "out"
            out_dir.mkdir()
            res = outputs[0]
            res.save_to_markdown(save_path=str(out_dir))
            md_files = sorted(out_dir.glob("*.md"))
            markdown = md_files[0].read_text(encoding="utf-8") if md_files else ""
            boxes: list[dict[str, Any]] | None = None
            if self.config.returns_boxes:
                res.save_to_json(save_path=str(out_dir))
                json_files = sorted(out_dir.glob("*_res.json"))
                if json_files:
                    payload = json.loads(json_files[0].read_text(encoding="utf-8"))
                    boxes = extract_pp_structure_boxes(payload)
            return PageResult(markdown=markdown, boxes=boxes, status="ok")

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
            {"id": w.id, "revision": w.revision, "source_used": self._weights_source}
            for w in self.config.weights
        ]
