"""OCR adapter for zai-org/GLM-OCR using official glmocr[selfhosted] SDK + vLLM."""

from __future__ import annotations

import importlib.metadata
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import yaml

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


def extract_glmocr_boxes(json_result: Any) -> list[dict[str, Any]]:
    """Extract normalized bounding boxes from glmocr json_result payload."""
    boxes: list[dict[str, Any]] = []
    if isinstance(json_result, dict):
        items = json_result.get("layout_details") or json_result.get("blocks") or []
    elif isinstance(json_result, list):
        items = json_result
    else:
        return boxes

    def _collect(seq: Any) -> None:
        if isinstance(seq, list):
            for el in seq:
                _collect(el)
            return
        if not isinstance(seq, dict):
            return
        bbox = seq.get("bbox_2d") or seq.get("bbox") or seq.get("coordinate")
        if isinstance(bbox, list) and len(bbox) == 4:
            boxes.append(
                {
                    "label": str(seq.get("label") or seq.get("native_label") or "text"),
                    "bbox": [float(v) for v in bbox],
                    "text": str(seq.get("content") or ""),
                }
            )

    _collect(items)
    return boxes


class GLMOCRAdapter(AdapterBase):
    """Self-hosted GLM-OCR SDK adapter backed by local vllm serve."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._server_proc: subprocess.Popen[bytes] | None = None
        self._parser: Any = None
        self._tmp_cfg_dir: tempfile.TemporaryDirectory[str] | None = None
        self._weights_source = "unloaded"

    def _resolve_dir(self, asset_id: str, baked_path: Path | None = None) -> Path | None:
        if self.weights_dir is not None:
            sub = self.weights_dir / asset_id
            if sub.is_dir() and any(sub.iterdir()):
                self._weights_source = "weights_dir"
                return sub
            if asset_id == "glm_ocr" and (self.weights_dir / "config.json").is_file():
                self._weights_source = "weights_dir"
                return self.weights_dir
        if baked_path is not None and baked_path.is_dir():
            return baked_path
        return None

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
        model_dir = self._resolve_dir("glm_ocr")
        if model_dir is None:
            raise PermanentFailureError("model_error", "Weights directory missing for glm_ocr")
        layout_dir = self._resolve_dir(
            "pp_doclayout_v3_safetensors",
            baked_path=Path("/opt/paddlex/PP-DocLayoutV3_safetensors"),
        )
        if layout_dir is None:
            raise PermanentFailureError(
                "model_error", "PP-DocLayoutV3_safetensors directory missing"
            )

        vllm_bin = shutil.which("vllm")
        if not vllm_bin:
            raise PermanentFailureError("model_error", "vllm CLI not found on PATH")
        port = _find_free_port()
        extra = [str(x) for x in (self.config.effective_settings.get("extra_args") or ())]
        if not extra:
            extra = ["--speculative-config", '{"method": "mtp", "num_speculative_tokens": 3}']
        # Reserve VRAM for the co-located PP-DocLayoutV3 layout model (needs ~2.5 GiB on L4).
        if not any(
            arg == "--gpu-memory-utilization" or arg.startswith("--gpu-memory-utilization=")
            for arg in extra
        ):
            extra = [*extra, "--gpu-memory-utilization", "0.65"]
        cmd = [
            vllm_bin,
            "serve",
            str(model_dir),
            "--served-model-name",
            "glm-ocr",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            *extra,
        ]
        self._server_proc = subprocess.Popen(cmd)
        self._wait_for_server(port)

        try:
            import glmocr
        except Exception as exc:
            raise PermanentFailureError(
                "model_error", "Failed to import glmocr SDK", str(exc)
            ) from exc

        cfg_data: dict[str, Any] = {}
        glmocr_file = getattr(glmocr, "__file__", None)
        if glmocr_file:
            default_cfg = Path(str(glmocr_file)).resolve().parent / "config.yaml"
            if default_cfg.is_file():
                loaded = yaml.safe_load(default_cfg.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cfg_data = loaded

        pipeline_cfg = cfg_data.setdefault("pipeline", {})
        if not isinstance(pipeline_cfg, dict):
            pipeline_cfg = {}
            cfg_data["pipeline"] = pipeline_cfg

        maas_cfg = pipeline_cfg.setdefault("maas", {})
        if not isinstance(maas_cfg, dict):
            maas_cfg = {}
            pipeline_cfg["maas"] = maas_cfg
        maas_cfg["enabled"] = False

        ocr_api_cfg = pipeline_cfg.setdefault("ocr_api", {})
        if not isinstance(ocr_api_cfg, dict):
            ocr_api_cfg = {}
            pipeline_cfg["ocr_api"] = ocr_api_cfg
        ocr_api_cfg["api_host"] = "127.0.0.1"
        ocr_api_cfg["api_port"] = port
        ocr_api_cfg["model"] = "glm-ocr"

        layout_cfg = pipeline_cfg.setdefault("layout", {})
        if not isinstance(layout_cfg, dict):
            layout_cfg = {}
            pipeline_cfg["layout"] = layout_cfg
        layout_cfg["model_dir"] = str(layout_dir)

        self._tmp_cfg_dir = tempfile.TemporaryDirectory(prefix="glmocr_cfg_")
        cfg_path = Path(self._tmp_cfg_dir.name) / "config.yaml"
        cfg_path.write_text(yaml.safe_dump(cfg_data, sort_keys=False), encoding="utf-8")
        self._parser = glmocr.GlmOcr(config_path=str(cfg_path))

    def infer_page(self, page: PageInput) -> PageResult:
        if self._parser is None:
            raise PermanentFailureError("model_error", "GLMOCRAdapter.load() was not called")
        res = self._parser.parse(page.image_bytes)
        if isinstance(res, list):
            res = res[0]
        markdown = str(getattr(res, "markdown_result", "") or "")
        boxes = (
            extract_glmocr_boxes(getattr(res, "json_result", None))
            if self.config.returns_boxes
            else None
        )
        return PageResult(markdown=markdown, boxes=boxes, status="ok")

    def cleanup(self) -> None:
        if self._parser is not None and hasattr(self._parser, "close"):
            try:
                self._parser.close()
            except Exception:
                pass
        if self._server_proc is not None and self._server_proc.poll() is None:
            self._server_proc.terminate()
            try:
                self._server_proc.wait(timeout=10.0)
            except subprocess.TimeoutExpired:
                self._server_proc.kill()
        if self._tmp_cfg_dir is not None:
            self._tmp_cfg_dir.cleanup()
        self._server_proc = None
        self._parser = None
        self._tmp_cfg_dir = None

    def engine_version(self) -> str:
        return f"glmocr-{self.library_versions().get('glmocr', 'unknown')}"

    def library_versions(self) -> dict[str, str]:
        versions: dict[str, str] = {}
        for pkg in ("glmocr", "vllm", "transformers"):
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
