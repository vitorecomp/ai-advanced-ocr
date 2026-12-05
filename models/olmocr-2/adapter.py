"""OCR adapter for allenai/olmOCR-2-7B-1025-FP8 via vLLM OpenAI server."""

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
from io import BytesIO
from pathlib import Path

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


def strip_olmocr_yaml_header(raw_text: str) -> str:
    """Strip YAML front-matter block emitted by olmOCR v4 prompt."""
    text = raw_text.lstrip()
    if text.startswith("---\n"):
        end_idx = text.find("\n---", 4)
        if end_idx != -1:
            return text[end_idx + 4 :].lstrip("\n")
    return raw_text.strip()


def _resize_png_bytes(image_bytes: bytes, max_dim: int) -> bytes:
    from PIL import Image

    with Image.open(BytesIO(image_bytes)) as img:
        rgb = img.convert("RGB")
        w, h = rgb.size
        longest = max(w, h)
        if longest > max_dim and max_dim > 0:
            scale = max_dim / longest
            rgb = rgb.resize((max(1, int(round(w * scale))), max(1, int(round(h * scale)))))
        buf = BytesIO()
        rgb.save(buf, format="PNG")
        return buf.getvalue()


class OlmOCR2Adapter(AdapterBase):
    """OpenAI-compatible vLLM server adapter for allenai/olmOCR-2-7B-1025-FP8."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._server_proc: subprocess.Popen[bytes] | None = None
        self._base_url: str | None = None
        self._prompt: str | None = None
        self._weights_source = "unloaded"
        self._served_name = "olmocr"

    def _resolve_model_dir(self) -> Path:
        if self.weights_dir is None:
            raise PermanentFailureError("model_error", "OlmOCR2Adapter requires weights_dir")
        sub = self.weights_dir / "olmocr_2"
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
        try:
            from olmocr.prompts import build_no_anchoring_v4_yaml_prompt
        except Exception as exc:
            raise PermanentFailureError(
                "model_error", "Failed to import olmocr prompt helper", str(exc)
            ) from exc

        self._prompt = str(
            self.config.effective_settings.get("prompt") or build_no_anchoring_v4_yaml_prompt()
        )
        vllm_bin = shutil.which("vllm")
        if not vllm_bin:
            raise PermanentFailureError("model_error", "vllm CLI not found on PATH")
        extra = [str(x) for x in (self.config.effective_settings.get("extra_args") or ())]
        if not extra:
            extra = ["--tensor-parallel-size", "1", "--max-model-len", "16384"]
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
        if self._base_url is None or self._prompt is None:
            raise PermanentFailureError("model_error", "OlmOCR2Adapter.load() was not called")
        settings = self.config.effective_settings
        img_cfg = dict(settings.get("image_settings") or {})
        max_dim = int(img_cfg.get("target_longest_image_dim", 1288))
        png_bytes = _resize_png_bytes(page.image_bytes, max_dim)
        b64 = base64.b64encode(png_bytes).decode("ascii")
        payload = json.dumps(
            {
                "model": self._served_name,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": self._prompt},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/png;base64,{b64}"},
                            },
                        ],
                    }
                ],
                "max_tokens": int(settings.get("max_tokens", 8000)),
                "temperature": float(settings.get("temperature", 0.1)),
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
        status = "cutoff" if first.get("finish_reason") == "length" else "ok"
        return PageResult(markdown=strip_olmocr_yaml_header(raw_text), boxes=None, status=status)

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
        return f"olmocr-{self.library_versions().get('olmocr', 'unknown')}"

    def library_versions(self) -> dict[str, str]:
        versions: dict[str, str] = {}
        for pkg in ("olmocr", "vllm"):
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
