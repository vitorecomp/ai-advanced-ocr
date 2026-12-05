"""OCR adapter for google/gemma-4-12B-it via vLLM OpenAI server."""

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

from ocrbench.runner.contract import (
    AdapterBase,
    ModelRuntimeConfig,
    PageInput,
    PageResult,
    PermanentFailureError,
)

DEFAULT_OCR_PROMPT = (
    "Convert this document page image into clean Markdown. Preserve reading order, "
    "headings, lists, LaTeX equations ($...$ and $$...$$), and tables in Markdown "
    "or HTML. Return only the document content without extra commentary."
)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Gemma4Adapter(AdapterBase):
    """OpenAI-compatible vLLM server adapter for google/gemma-4-12B-it."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._server_proc: subprocess.Popen[bytes] | None = None
        self._base_url: str | None = None
        self._weights_source = "unloaded"
        self._served_name = "google/gemma-4-12B-it"

    def _resolve_model_dir(self) -> Path:
        if self.weights_dir is None:
            raise PermanentFailureError("model_error", "Gemma4Adapter requires weights_dir")
        sub = self.weights_dir / "gemma_4_12b_it"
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
        settings = self.config.effective_settings
        port = _find_free_port()
        max_model_len = int(settings.get("max_model_len", 16384))
        extra = [str(x) for x in (settings.get("extra_args") or ())]
        if not extra:
            extra = ["--tensor-parallel-size", "1"]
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
            "--dtype",
            "bfloat16",
            "--max-model-len",
            str(max_model_len),
            *extra,
        ]
        self._server_proc = subprocess.Popen(cmd)
        self._wait_for_server(port)
        self._base_url = f"http://127.0.0.1:{port}"

    def infer_page(self, page: PageInput) -> PageResult:
        if self._base_url is None:
            raise PermanentFailureError("model_error", "Gemma4Adapter.load() was not called")
        settings = self.config.effective_settings
        prompt = str(settings.get("prompt") or DEFAULT_OCR_PROMPT)
        b64 = base64.b64encode(page.image_bytes).decode("ascii")
        # Documented in card: place image before text in user content, enable_thinking=False.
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
                "max_tokens": int(settings.get("max_tokens", 8192)),
                "temperature": float(settings.get("temperature", 0.0)),
                "chat_template_kwargs": {
                    "enable_thinking": bool(settings.get("enable_thinking", False))
                },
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
        text = str((first.get("message") or {}).get("content") or "").strip()
        status = "cutoff" if first.get("finish_reason") == "length" else "ok"
        return PageResult(markdown=text, boxes=None, status=status)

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
