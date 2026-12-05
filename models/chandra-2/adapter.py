"""OCR adapter for datalab-to/chandra-ocr-2 via vLLM + chandra InferenceManager."""

from __future__ import annotations

import importlib.metadata
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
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


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def extract_chandra_boxes(chunks: Sequence[Any]) -> list[dict[str, Any]]:
    """Normalize Chandra chunk objects into runner bounding-box dicts."""
    boxes: list[dict[str, Any]] = []
    for chunk in chunks:
        if isinstance(chunk, dict):
            bbox = chunk.get("bbox")
            label = chunk.get("label") or chunk.get("type") or "text"
            text = chunk.get("content") or chunk.get("text") or ""
        else:
            bbox = getattr(chunk, "bbox", None)
            label = getattr(chunk, "label", None) or getattr(chunk, "type", "text")
            text = getattr(chunk, "content", None) or getattr(chunk, "text", "")
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            boxes.append({"label": str(label), "bbox": [float(v) for v in bbox], "text": str(text)})
    return boxes


class Chandra2Adapter(AdapterBase):
    """vLLM server adapter driven via chandra.model.InferenceManager."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._server_proc: subprocess.Popen[bytes] | None = None
        self._manager: Any = None
        self._batch_item_cls: Any = None
        self._pil_image_mod: Any = None
        self._weights_source = "unloaded"

    def _resolve_model_dir(self) -> Path:
        if self.weights_dir is None:
            raise PermanentFailureError("model_error", "Chandra2Adapter requires weights_dir")
        sub = self.weights_dir / "chandra_ocr_2"
        if sub.is_dir() and any(sub.iterdir()):
            self._weights_source = "weights_dir"
            return sub
        if (self.weights_dir / "config.json").is_file():
            self._weights_source = "weights_dir"
            return self.weights_dir
        raise PermanentFailureError("model_error", f"Weights not found under {self.weights_dir}")

    def _wait_for_server(self, port: int, timeout_s: float = 900.0) -> None:
        url = f"http://127.0.0.1:{port}/v1/models"
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self._server_proc is not None and self._server_proc.poll() is not None:
                rc = self._server_proc.returncode
                raise PermanentFailureError("crashed", f"vllm serve exited early with status {rc}")
            try:
                with urllib.request.urlopen(url, timeout=2.0) as resp:
                    if resp.status == 200:
                        return
            except (urllib.error.URLError, TimeoutError):
                time.sleep(1.0)
        raise PermanentFailureError("timeout_exceeded", "Timed out waiting for vllm serve")

    def load(self) -> None:
        model_dir = self._resolve_model_dir()
        vllm_bin = shutil.which("vllm")
        if not vllm_bin:
            raise PermanentFailureError("model_error", "vllm CLI not found on PATH")
        port = _find_free_port()
        extra = [str(x) for x in (self.config.effective_settings.get("extra_args") or ())]
        if not extra:
            extra = ["--tensor-parallel-size", "1"]
        cmd = [
            vllm_bin,
            "serve",
            str(model_dir),
            "--served-model-name",
            "chandra",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            *extra,
        ]
        self._server_proc = subprocess.Popen(cmd)
        self._wait_for_server(port)
        os.environ["VLLM_API_BASE"] = f"http://127.0.0.1:{port}/v1"

        try:
            from chandra.model import InferenceManager
            from chandra.model.schema import BatchInputItem
            from PIL import Image
        except Exception as exc:
            raise PermanentFailureError(
                "model_error", "Failed to import chandra-ocr dependencies", str(exc)
            ) from exc

        self._batch_item_cls = BatchInputItem
        self._pil_image_mod = Image
        self._manager = InferenceManager(method="vllm")

    def infer_page(self, page: PageInput) -> PageResult:
        return self.infer_batch([page])[0]

    def infer_batch(self, pages: Sequence[PageInput]) -> list[PageResult]:
        if self._manager is None or self._batch_item_cls is None or self._pil_image_mod is None:
            raise PermanentFailureError("model_error", "Chandra2Adapter.load() was not called")
        prompt_type = str(self.config.effective_settings.get("prompt_type", "ocr_layout"))
        batch = []
        for page in pages:
            with self._pil_image_mod.open(BytesIO(page.image_bytes)) as img:
                batch.append(
                    self._batch_item_cls(image=img.convert("RGB"), prompt_type=prompt_type)
                )
        outputs = self._manager.generate(batch)
        results: list[PageResult] = []
        for res in outputs:
            markdown = str(getattr(res, "markdown", "") or "")
            chunks = getattr(res, "chunks", None)
            boxes = (
                extract_chandra_boxes(chunks) if (self.config.returns_boxes and chunks) else None
            )
            results.append(PageResult(markdown=markdown, boxes=boxes, status="ok"))
        return results

    def cleanup(self) -> None:
        if self._server_proc is not None and self._server_proc.poll() is None:
            self._server_proc.terminate()
            try:
                self._server_proc.wait(timeout=10.0)
            except subprocess.TimeoutExpired:
                self._server_proc.kill()
        self._server_proc = None
        self._manager = None

    def engine_version(self) -> str:
        return f"chandra-{self.library_versions().get('chandra-ocr', 'unknown')}"

    def library_versions(self) -> dict[str, str]:
        versions: dict[str, str] = {}
        for pkg in ("chandra-ocr", "vllm"):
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
