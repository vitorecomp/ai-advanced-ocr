"""OCR adapter for PaddleOCR-VL-1.6 (with configurable v1/v1.5/v1.6 pipeline)."""

from __future__ import annotations

import importlib.metadata
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ocrbench.runner.contract import (
    AdapterBase,
    ModelRuntimeConfig,
    PageInput,
    PageResult,
    PermanentFailureError,
)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def extract_paddleocr_boxes(raw_json: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize PaddleOCR-VL JSON parsing_res_list entries into runner boxes."""
    boxes: list[dict[str, Any]] = []
    entries = raw_json.get("parsing_res_list") or []
    for item in entries:
        if not isinstance(item, dict):
            continue
        bbox = item.get("block_bbox")
        if not isinstance(bbox, list) or len(bbox) != 4:
            continue
        boxes.append(
            {
                "label": str(item.get("block_label") or "text"),
                "bbox": [float(v) for v in bbox],
                "order": item.get("block_order"),
                "text": str(item.get("block_content") or ""),
            }
        )
    return boxes


class PaddleOCRVLAdapter(AdapterBase):
    """Two-stage PaddleOCR-VL adapter driving local vllm genai_server + PaddleOCRVL."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._pipeline: Any = None
        self._server_proc: subprocess.Popen[bytes] | None = None
        self._weights_source = "unloaded"

    def _resolve_dir(self, asset_id: str, baked_path: Path | None = None) -> Path | None:
        if self.weights_dir is not None:
            sub = self.weights_dir / asset_id
            if sub.is_dir() and any(sub.iterdir()):
                self._weights_source = "weights_dir"
                return sub
            if asset_id.startswith("paddleocr_vl") and (self.weights_dir / "config.json").is_file():
                self._weights_source = "weights_dir"
                return self.weights_dir
        if baked_path is not None and baked_path.is_dir():
            return baked_path
        return None

    def _wait_for_server(self, port: int, timeout_s: float = 180.0) -> None:
        url = f"http://127.0.0.1:{port}/v1/models"
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self._server_proc is not None and self._server_proc.poll() is not None:
                rc = self._server_proc.returncode
                raise PermanentFailureError(
                    "crashed", f"genai_server exited early with status {rc}"
                )
            try:
                with urllib.request.urlopen(url, timeout=2.0) as resp:
                    if resp.status == 200:
                        return
            except (urllib.error.URLError, TimeoutError):
                time.sleep(1.0)
        raise PermanentFailureError("timeout_exceeded", "Timed out waiting for genai_server")

    def load(self) -> None:
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        pipeline_version = str(self.config.effective_settings.get("pipeline_version", "v1.6"))
        ver = pipeline_version.lstrip("v")
        vlm_name = "PaddleOCR-VL-0.9B" if pipeline_version == "v1" else f"PaddleOCR-VL-{ver}-0.9B"
        vlm_asset_id = "paddleocr_vl" if pipeline_version == "v1" else "paddleocr_vl_1_6"
        vlm_dir = self._resolve_dir(vlm_asset_id)
        if vlm_dir is None:
            raise PermanentFailureError(
                "model_error", f"Weights directory missing for {vlm_asset_id}"
            )
        layout_dir = self._resolve_dir(
            "pp_doclayout_v3", baked_path=Path("/opt/paddlex/PP-DocLayoutV3")
        )
        if layout_dir is None:
            raise PermanentFailureError(
                "model_error", "PP-DocLayoutV3 weights not found for offline run"
            )

        genai_bin = "/opt/vllm-venv/bin/paddleocr"
        if not Path(genai_bin).is_file():
            genai_bin = shutil.which("paddleocr") or "paddleocr"

        port = _find_free_port()
        cmd = [
            genai_bin,
            "genai_server",
            "--model_name",
            vlm_name,
            "--model_dir",
            str(vlm_dir),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--backend",
            "vllm",
        ]
        self._server_proc = subprocess.Popen(cmd)
        self._wait_for_server(port)

        try:
            from paddleocr import PaddleOCRVL
        except Exception as exc:
            raise PermanentFailureError(
                "model_error", "Failed to import PaddleOCRVL", str(exc)
            ) from exc

        self._pipeline = PaddleOCRVL(
            pipeline_version=pipeline_version,
            layout_detection_model_dir=str(layout_dir),
            vl_rec_backend="vllm-server",
            vl_rec_server_url=f"http://127.0.0.1:{port}/v1",
            vl_rec_api_model_name=vlm_name,
        )

    def _result_from_item(self, res: Any, out_dir: Path, stem: str) -> PageResult:
        res_dir = out_dir / stem
        res_dir.mkdir(parents=True, exist_ok=True)
        res.save_to_markdown(save_path=str(res_dir))
        md_files = sorted(res_dir.glob("*.md"))
        markdown = md_files[0].read_text(encoding="utf-8") if md_files else ""

        boxes: list[dict[str, Any]] | None = None
        if self.config.returns_boxes:
            res.save_to_json(save_path=str(res_dir))
            json_files = sorted(res_dir.glob("*_res.json"))
            if json_files:
                payload = json.loads(json_files[0].read_text(encoding="utf-8"))
                boxes = extract_paddleocr_boxes(payload)
        return PageResult(markdown=markdown, boxes=boxes, status="ok")

    def infer_page(self, page: PageInput) -> PageResult:
        return self.infer_batch([page])[0]

    def infer_batch(self, pages: Sequence[PageInput]) -> list[PageResult]:
        if self._pipeline is None:
            raise PermanentFailureError("model_error", "PaddleOCRVLAdapter.load() was not called")
        with tempfile.TemporaryDirectory(prefix="paddle_vl_") as tmp_dir:
            root = Path(tmp_dir)
            img_paths: list[str] = []
            for idx, page in enumerate(pages):
                img_path = root / f"page_{idx}.png"
                img_path.write_bytes(page.image_bytes)
                img_paths.append(str(img_path))
            outputs = list(self._pipeline.predict(img_paths))
            results: list[PageResult] = []
            for idx in range(len(pages)):
                if idx >= len(outputs):
                    results.append(
                        PageResult(markdown="", status="failed", error="Missing pipeline output")
                    )
                else:
                    results.append(self._result_from_item(outputs[idx], root, f"out_{idx}"))
            return results

    def cleanup(self) -> None:
        if self._server_proc is not None and self._server_proc.poll() is None:
            self._server_proc.terminate()
            try:
                self._server_proc.wait(timeout=10.0)
            except subprocess.TimeoutExpired:
                self._server_proc.kill()
        self._server_proc = None
        self._pipeline = None

    def engine_version(self) -> str:
        return f"paddleocr-{self.library_versions().get('paddleocr', 'unknown')}"

    def library_versions(self) -> dict[str, str]:
        versions: dict[str, str] = {}
        for pkg in ("paddleocr", "paddlepaddle", "vllm"):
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
                "source_used": "baked_in" if w.baked_in else self._weights_source,
            }
            for w in self.config.weights
        ]
