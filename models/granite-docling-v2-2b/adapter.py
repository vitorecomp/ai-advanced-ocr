"""OCR adapter for ibm-granite/granite-docling-v2-2b via vLLM + DocLang deserializer."""

from __future__ import annotations

import base64
import importlib.metadata
import json
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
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


def extract_doclang_boxes(doc_dict: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract bounding boxes from deserialized DoclingDocument JSON."""
    boxes: list[dict[str, Any]] = []
    for section in ("texts", "tables", "pictures"):
        for item in doc_dict.get(section) or []:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or section[:-1])
            text = str(item.get("text") or "").strip()
            for prov in item.get("prov") or []:
                bbox = prov.get("bbox") if isinstance(prov, dict) else None
                if not isinstance(bbox, dict):
                    continue
                boxes.append(
                    {
                        "label": label,
                        "bbox": [
                            float(bbox.get("l", 0.0)),
                            float(bbox.get("t", 0.0)),
                            float(bbox.get("r", 0.0)),
                            float(bbox.get("b", 0.0)),
                        ],
                        "text": text,
                    }
                )
    return boxes


class GraniteDoclingV2Adapter(AdapterBase):
    """vLLM OpenAI server adapter converting DocLang XML via docling-core."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._server_proc: subprocess.Popen[bytes] | None = None
        self._base_url: str | None = None
        self._deserializer: Any = None
        self._weights_source = "unloaded"
        self._served_name = "ibm-granite/granite-docling-v2-2b"

    def _resolve_model_dir(self) -> Path:
        if self.weights_dir is None:
            raise PermanentFailureError(
                "model_error", "GraniteDoclingV2Adapter requires weights_dir"
            )
        sub = self.weights_dir / "granite_docling_v2_2b"
        if sub.is_dir() and any(sub.iterdir()):
            self._weights_source = "weights_dir"
            return sub
        if (self.weights_dir / "config.json").is_file():
            self._weights_source = "weights_dir"
            return self.weights_dir
        raise PermanentFailureError("model_error", f"Weights not found under {self.weights_dir}")

    def _wait_for_server(self, port: int, timeout_s: float = 300.0) -> None:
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
        try:
            from docling_core.transforms.deserializer.doclang import DocLangDocDeserializer
        except Exception as exc:
            raise PermanentFailureError(
                "model_error", "Failed to import DocLangDocDeserializer", str(exc)
            ) from exc
        self._deserializer = DocLangDocDeserializer()

        vllm_bin = shutil.which("vllm")
        if not vllm_bin:
            raise PermanentFailureError("model_error", "vllm CLI not found on PATH")
        extra = [str(x) for x in (self.config.effective_settings.get("extra_args") or ())]
        if not extra:
            extra = ["--model-impl", "transformers", "--max-model-len", "32768"]
        port = _find_free_port()
        cmd = [
            vllm_bin,
            "serve",
            str(model_dir),
            "--served-model-name",
            self._served_name,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            *extra,
        ]
        self._server_proc = subprocess.Popen(cmd)
        self._wait_for_server(port)
        self._base_url = f"http://127.0.0.1:{port}"

    def infer_page(self, page: PageInput) -> PageResult:
        if self._base_url is None or self._deserializer is None:
            raise PermanentFailureError(
                "model_error", "GraniteDoclingV2Adapter.load() was not called"
            )
        settings = self.config.effective_settings
        prompt = str(settings.get("prompt") or "<doclang>")
        b64 = base64.b64encode(page.image_bytes).decode("ascii")
        payload = json.dumps(
            {
                "model": self._served_name,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/png;base64,{b64}"},
                            },
                            {"type": "text", "text": prompt},
                        ],
                    }
                ],
                "max_tokens": int(settings.get("max_tokens", 16384)),
                "temperature": float(settings.get("temperature", 0.0)),
                "skip_special_tokens": False,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{self._base_url}/v1/chat/completions",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=300.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            if exc.code >= 500 and "memory" in body.lower():
                raise PermanentFailureError("oom", "vLLM OOM error", body) from exc
            return PageResult(markdown="", status="failed", error=f"HTTP {exc.code}: {body}")

        choices = data.get("choices") or []
        if not choices:
            return PageResult(markdown="", status="failed", error="Empty choices from vLLM")
        first = choices[0]
        doclang_xml = str((first.get("message") or {}).get("content") or "")
        status = "cutoff" if first.get("finish_reason") == "length" else "ok"
        document = self._deserializer.deserialize_str(doclang_xml)
        markdown = str(document.export_to_markdown())
        boxes = (
            extract_doclang_boxes(document.export_to_dict()) if self.config.returns_boxes else None
        )
        return PageResult(markdown=markdown, boxes=boxes, status=status)

    def cleanup(self) -> None:
        if self._server_proc is not None and self._server_proc.poll() is None:
            self._server_proc.terminate()
            try:
                self._server_proc.wait(timeout=10.0)
            except subprocess.TimeoutExpired:
                self._server_proc.kill()
        self._server_proc = None
        self._base_url = None

    def engine_version(self) -> str:
        return f"vllm-{self.library_versions().get('vllm', 'unknown')}"

    def library_versions(self) -> dict[str, str]:
        versions: dict[str, str] = {}
        for pkg in ("vllm", "transformers", "docling-core"):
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
