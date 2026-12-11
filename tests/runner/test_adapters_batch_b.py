"""Hermetic tests for Batch B wave-one model adapters."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import yaml

from ocrbench.manifests import load_model_manifest
from ocrbench.runner.contract import ModelRuntimeConfig, PageInput

REPO_ROOT = Path(__file__).resolve().parents[2]
BATCH_B_IDS = ("granite-docling-v2-2b", "chandra-2", "gemma-4-12b", "ovisocr3", "glm-ocr")


def _load_adapter_module(model_id: str) -> Any:
    path = REPO_ROOT / "models" / model_id / "adapter.py"
    safe_name = model_id.replace(".", "_").replace("-", "_")
    spec = importlib.util.spec_from_file_location(f"test_adapter_{safe_name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sample_page(page_id: str = "p1") -> PageInput:
    return PageInput(
        page_id=page_id,
        rel_image_path=f"{page_id}.png",
        image_bytes=b"\x89PNG\r\n\x1a\nfakepng",
        image_sha256="deadbeef",
    )


def _runtime_cfg(model_id: str, raw_yaml: dict[str, Any]) -> ModelRuntimeConfig:
    payload = {
        "model": model_id,
        "model_version": raw_yaml["model_version"],
        "adapter": raw_yaml["adapter"],
        "returns_boxes": raw_yaml["capabilities"]["returns_boxes"],
        "weights": raw_yaml["weights"],
        "serving": raw_yaml["serving"],
    }
    return ModelRuntimeConfig.from_mapping(payload, mode="accuracy")


class _FakeHttpResp:
    def __init__(self, body: dict[str, Any]) -> None:
        self._data = json.dumps(body).encode("utf-8")

    def __enter__(self) -> _FakeHttpResp:
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def read(self) -> bytes:
        return self._data


class BatchBAdapterTests(unittest.TestCase):
    def test_batch_b_manifests_valid_and_enabled(self) -> None:
        for model_id in BATCH_B_IDS:
            manifest = load_model_manifest(REPO_ROOT / "models" / model_id / "model.yaml")
            self.assertEqual(manifest.id, model_id)
            self.assertTrue(manifest.enabled)
            self.assertFalse(manifest.first_four)
            self.assertTrue((REPO_ROOT / "models" / model_id / "Containerfile").is_file())
            self.assertTrue((REPO_ROOT / "models" / model_id / "adapter.py").is_file())

    def test_granite_docling_v2_adapter_with_mocked_vllm_and_deserializer(self) -> None:
        mod = _load_adapter_module("granite-docling-v2-2b")
        raw = yaml.safe_load(
            (REPO_ROOT / "models" / "granite-docling-v2-2b" / "model.yaml").read_text()
        )
        cfg = _runtime_cfg("granite-docling-v2-2b", raw)

        class FakeDoc:
            def export_to_markdown(self) -> str:
                return "# Granite Markdown"

            def export_to_dict(self) -> dict[str, Any]:
                return {
                    "texts": [
                        {
                            "label": "title",
                            "text": "Granite Markdown",
                            "prov": [{"bbox": {"l": 1, "t": 2, "r": 100, "b": 30}}],
                        }
                    ]
                }

        class FakeDeserializer:
            def deserialize_str(self, xml: str) -> FakeDoc:
                return FakeDoc()

        fake_mods = {
            "docling_core": types.ModuleType("docling_core"),
            "docling_core.transforms": types.ModuleType("docling_core.transforms"),
            "docling_core.transforms.deserializer": types.ModuleType(
                "docling_core.transforms.deserializer"
            ),
            "docling_core.transforms.deserializer.doclang": types.SimpleNamespace(
                DocLangDocDeserializer=FakeDeserializer
            ),
        }
        fake_proc = MagicMock(poll=MagicMock(return_value=None))
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "config.json").write_text("{}")
            with (
                patch.dict(sys.modules, fake_mods),
                patch("shutil.which", return_value="/usr/local/bin/vllm"),
                patch("subprocess.Popen", return_value=fake_proc) as popen_mock,
                patch.object(mod.GraniteDoclingV2Adapter, "_wait_for_server"),
                patch(
                    "urllib.request.urlopen",
                    return_value=_FakeHttpResp(
                        {
                            "choices": [
                                {"message": {"content": "<doclang/>"}, "finish_reason": "stop"}
                            ]
                        }
                    ),
                ),
            ):
                adapter = mod.GraniteDoclingV2Adapter(cfg, weights_dir=wdir)
                adapter.load()
                cmd = popen_mock.call_args.args[0]
                self.assertIn("--gpu-memory-utilization", cmd)
                self.assertEqual(cmd[cmd.index("--gpu-memory-utilization") + 1], "0.75")
                self.assertEqual(cmd[cmd.index("--max-num-batched-tokens") + 1], "8192")
                self.assertEqual(cmd[cmd.index("--max-num-seqs") + 1], "8")
                self.assertLessEqual(raw["serving"]["accuracy_pages_in_flight"], 2)
                self.assertEqual(
                    raw["serving"]["env"]["PYTORCH_CUDA_ALLOC_CONF"],
                    "expandable_segments:True",
                )
                res = adapter.infer_page(_sample_page())
                self.assertEqual(res.markdown, "# Granite Markdown")
                self.assertEqual(len(res.boxes or []), 1)
                adapter.cleanup()

    def test_chandra2_adapter_with_fake_inference_manager(self) -> None:
        mod = _load_adapter_module("chandra-2")
        raw = yaml.safe_load((REPO_ROOT / "models" / "chandra-2" / "model.yaml").read_text())
        cfg = _runtime_cfg("chandra-2", raw)

        class FakeImg:
            def __enter__(self) -> FakeImg:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def convert(self, mode: str) -> FakeImg:
                return self

        class FakeManager:
            def __init__(self, method: str) -> None:
                self.method = method

            def generate(self, batch: list[Any]) -> list[Any]:
                return [
                    types.SimpleNamespace(
                        markdown="Chandra MD",
                        chunks=[{"bbox": [0, 0, 50, 20], "label": "text", "content": "Chandra MD"}],
                    )
                    for _ in batch
                ]

        fake_mods = {
            "chandra": types.ModuleType("chandra"),
            "chandra.model": types.SimpleNamespace(InferenceManager=FakeManager),
            "chandra.model.schema": types.SimpleNamespace(
                BatchInputItem=lambda **kw: types.SimpleNamespace(**kw)
            ),
            "PIL": types.ModuleType("PIL"),
            "PIL.Image": types.SimpleNamespace(open=lambda buf: FakeImg()),
        }
        fake_proc = MagicMock(poll=MagicMock(return_value=None))
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "config.json").write_text("{}")
            with (
                patch.dict(sys.modules, fake_mods),
                patch("shutil.which", return_value="/usr/local/bin/vllm"),
                patch("subprocess.Popen", return_value=fake_proc),
                patch.object(mod.Chandra2Adapter, "_wait_for_server"),
            ):
                adapter = mod.Chandra2Adapter(cfg, weights_dir=wdir)
                adapter.load()
                res = adapter.infer_batch([_sample_page()])
                self.assertEqual(res[0].markdown, "Chandra MD")
                self.assertEqual(len(res[0].boxes or []), 1)
                adapter.cleanup()

    def test_gemma4_adapter_with_mocked_vllm_server(self) -> None:
        mod = _load_adapter_module("gemma-4-12b")
        raw = yaml.safe_load((REPO_ROOT / "models" / "gemma-4-12b" / "model.yaml").read_text())
        cfg = _runtime_cfg("gemma-4-12b", raw)
        fake_proc = MagicMock(poll=MagicMock(return_value=None))
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "config.json").write_text("{}")
            with (
                patch("shutil.which", return_value="/usr/local/bin/vllm"),
                patch("subprocess.Popen", return_value=fake_proc),
                patch.object(mod.Gemma4Adapter, "_wait_for_server"),
                patch(
                    "urllib.request.urlopen",
                    return_value=_FakeHttpResp(
                        {"choices": [{"message": {"content": "# Gemma4"}, "finish_reason": "stop"}]}
                    ),
                ),
            ):
                adapter = mod.Gemma4Adapter(cfg, weights_dir=wdir)
                adapter.load()
                res = adapter.infer_page(_sample_page())
                self.assertEqual(res.markdown, "# Gemma4")
                self.assertIsNone(res.boxes)
                adapter.cleanup()

    def test_ovisocr3_adapter_with_fake_vllm_llm(self) -> None:
        mod = _load_adapter_module("ovisocr3")
        raw = yaml.safe_load((REPO_ROOT / "models" / "ovisocr3" / "model.yaml").read_text())
        cfg = _runtime_cfg("ovisocr3", raw)

        class FakeImg:
            def __enter__(self) -> FakeImg:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def convert(self, mode: str) -> FakeImg:
                return self

        class FakeTok:
            def apply_chat_template(self, *args: Any, **kwargs: Any) -> str:
                return "formatted-prompt"

        class FakeLLM:
            def __init__(self, **kwargs: Any) -> None:
                self.kwargs = kwargs

            def get_tokenizer(self) -> FakeTok:
                return FakeTok()

            def generate(self, reqs: list[Any], params: Any) -> list[Any]:
                payload = json.dumps(
                    [{"bbox": [10, 20, 200, 60], "category": "text", "content": "Ovis text"}]
                )
                return [
                    types.SimpleNamespace(
                        outputs=[types.SimpleNamespace(text=payload, finish_reason="stop")]
                    )
                    for _ in reqs
                ]

        fake_mods = {
            "vllm": types.SimpleNamespace(LLM=FakeLLM, SamplingParams=lambda **kw: kw),
            "PIL": types.ModuleType("PIL"),
            "PIL.Image": types.SimpleNamespace(open=lambda buf: FakeImg()),
        }
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "config.json").write_text("{}")
            with patch.dict(sys.modules, fake_mods):
                adapter = mod.OvisOCR3Adapter(cfg, weights_dir=wdir)
                adapter.load()
                res = adapter.infer_page(_sample_page())
                self.assertEqual(res.markdown, "Ovis text")
                self.assertEqual(len(res.boxes or []), 1)

    def test_glm_ocr_adapter_with_fake_sdk(self) -> None:
        mod = _load_adapter_module("glm-ocr")
        raw = yaml.safe_load((REPO_ROOT / "models" / "glm-ocr" / "model.yaml").read_text())
        cfg = _runtime_cfg("glm-ocr", raw)

        captured_cfg: dict[str, Any] = {}

        class FakeGlmOcr:
            def __init__(self, config_path: str) -> None:
                self.config_path = config_path
                captured_cfg.update(yaml.safe_load(Path(config_path).read_text(encoding="utf-8")))

            def parse(self, raw_bytes: bytes) -> Any:
                return types.SimpleNamespace(
                    markdown_result="GLM OCR MD",
                    json_result=[
                        {"bbox_2d": [5, 10, 80, 40], "label": "text", "content": "GLM OCR MD"}
                    ],
                )

            def close(self) -> None:
                return None

        fake_proc = MagicMock(poll=MagicMock(return_value=None))
        captured_cmd: list[str] = []

        def _fake_popen(cmd: list[str], *args: Any, **kwargs: Any) -> Any:
            captured_cmd.extend(cmd)
            return fake_proc

        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "glm_ocr").mkdir()
            (wdir / "glm_ocr" / "config.json").write_text("{}")
            (wdir / "pp_doclayout_v3_safetensors").mkdir()
            (wdir / "pp_doclayout_v3_safetensors" / "model.safetensors").write_text("1")
            fake_pkg_dir = wdir / "fake_glmocr"
            fake_pkg_dir.mkdir()
            (fake_pkg_dir / "__init__.py").write_text("", encoding="utf-8")
            (fake_pkg_dir / "config.yaml").write_text(
                yaml.safe_dump(
                    {
                        "pipeline": {
                            "maas": {"enabled": True},
                            "ocr_api": {"api_host": "localhost", "api_port": 8080},
                            "layout": {"label_task_mapping": {"table": ["table"]}},
                        }
                    }
                ),
                encoding="utf-8",
            )
            fake_glmocr = types.SimpleNamespace(
                GlmOcr=FakeGlmOcr, __file__=str(fake_pkg_dir / "__init__.py")
            )
            with (
                patch.dict(sys.modules, {"glmocr": fake_glmocr}),
                patch("shutil.which", return_value="/usr/local/bin/vllm"),
                patch("subprocess.Popen", side_effect=_fake_popen),
                patch.object(mod.GLMOCRAdapter, "_wait_for_server"),
            ):
                adapter = mod.GLMOCRAdapter(cfg, weights_dir=wdir)
                adapter.load()
                self.assertIn("--gpu-memory-utilization", captured_cmd)
                self.assertEqual(
                    captured_cmd[captured_cmd.index("--gpu-memory-utilization") + 1],
                    "0.65",
                )
                self.assertEqual(captured_cfg["pipeline"]["maas"]["enabled"], False)
                self.assertEqual(captured_cfg["pipeline"]["ocr_api"]["model"], "glm-ocr")
                self.assertEqual(
                    captured_cfg["pipeline"]["layout"]["label_task_mapping"],
                    {"table": ["table"]},
                )
                self.assertEqual(
                    captured_cfg["pipeline"]["layout"]["model_dir"],
                    str(wdir / "pp_doclayout_v3_safetensors"),
                )
                res = adapter.infer_page(_sample_page())
                self.assertEqual(res.markdown, "GLM OCR MD")
                self.assertEqual(len(res.boxes or []), 1)
                adapter.cleanup()


if __name__ == "__main__":
    unittest.main()
