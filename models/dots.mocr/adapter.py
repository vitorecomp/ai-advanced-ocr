"""OCR adapter for rednote-hilab/dots.mocr via vLLM OpenAI server."""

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

DEFAULT_LAYOUT_PROMPT = (
    "Please output the layout information from the PDF image, including each layout "
    "element's bbox, its category, and the corresponding text content within the bbox.\n"
    "1. Bbox format: [x1, y1, x2, y2]\n"
    "2. Layout Categories: ['Caption', 'Footnote', 'Formula', 'List-item', "
    "'Page-footer', 'Page-header', 'Picture', 'Section-header', 'Table', 'Text', 'Title'].\n"
    "3. Text Extraction & Formatting Rules:\n"
    "   - Picture: For the 'Picture' category, the text field should be omitted.\n"
    "   - Formula: Format its text as LaTeX.\n"
    "   - Table: Format its text as HTML.\n"
    "   - All Others: Format their text as Markdown.\n"
    "4. Constraints: No translation; sorted according to human reading order.\n"
    "5. Final Output: The entire output must be a single JSON object."
)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def parse_dots_mocr_output(
    raw_text: str, *, drop_headers_footers: bool = True
) -> tuple[str, list[dict[str, Any]]]:
    """Convert dots.mocr JSON layout array into Markdown text and bounding boxes."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        return raw_text.strip(), []

    cells = parsed if isinstance(parsed, list) else parsed.get("cells") or []
    if not isinstance(cells, list):
        return raw_text.strip(), []

    md_parts: list[str] = []
    boxes: list[dict[str, Any]] = []
    for cell in cells:
        if not isinstance(cell, dict):
            continue
        category = str(cell.get("category") or "Text")
        bbox = cell.get("bbox")
        text = str(cell.get("text") or "").strip()
        if isinstance(bbox, list) and len(bbox) == 4:
            boxes.append({"label": category, "bbox": [float(v) for v in bbox], "text": text})
        if drop_headers_footers and category in ("Page-header", "Page-footer"):
            continue
        if category != "Picture" and text:
            md_parts.append(text)
    return "\n\n".join(md_parts), boxes


class DotsMOCRAdapter(AdapterBase):
    """OpenAI-compatible vLLM server adapter for dots.mocr."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._server_proc: subprocess.Popen[bytes] | None = None
        self._base_url: str | None = None
        self._weights_source = "unloaded"
        self._served_name = "model"

    def _resolve_model_dir(self) -> Path:
        if self.weights_dir is None:
            raise PermanentFailureError("model_error", "DotsMOCRAdapter requires weights_dir")
        sub = self.weights_dir / "dots_mocr"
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
        vllm_bin = shutil.which("vllm")
        if not vllm_bin:
            raise PermanentFailureError("model_error", "vllm CLI not found on PATH")
        settings = self.config.effective_settings
        extra = [str(x) for x in (settings.get("extra_args") or ())]
        if not extra:
            extra = [
                "--tensor-parallel-size",
                "1",
                "--gpu-memory-utilization",
                "0.9",
                "--chat-template-content-format",
                "string",
                "--trust-remote-code",
            ]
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
        if self._base_url is None:
            raise PermanentFailureError("model_error", "DotsMOCRAdapter.load() was not called")
        settings = self.config.effective_settings
        prompt = str(settings.get("prompt") or DEFAULT_LAYOUT_PROMPT)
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
                "max_tokens": int(settings.get("max_tokens", 24000)),
                "temperature": float(settings.get("temperature", 0.0)),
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
        raw_text = str((first.get("message") or {}).get("content") or "")
        img_cfg = dict(settings.get("image_settings") or {})
        drop_hf = bool(img_cfg.get("drop_headers_footers", True))
        markdown, boxes = parse_dots_mocr_output(raw_text, drop_headers_footers=drop_hf)
        status = "cutoff" if first.get("finish_reason") == "length" else "ok"
        return PageResult(
            markdown=markdown,
            boxes=boxes if self.config.returns_boxes else None,
            status=status,
        )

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
