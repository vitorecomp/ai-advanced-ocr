"""Hermetic tests for Batch A wave-one model adapters (all disabled by default)."""

from __future__ import annotations

import importlib.util
import io
import json
import os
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
BATCH_A_IDS = (
    "pp-ocrv6",
    "pp-structurev3",
    "marker",
    "dots.mocr",
    "deepseek-ocr-2",
    "olmocr-2",
)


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


class BatchAAdapterTests(unittest.TestCase):
    def test_batch_a_manifests_valid_and_disabled(self) -> None:
        for model_id in BATCH_A_IDS:
            manifest = load_model_manifest(REPO_ROOT / "models" / model_id / "model.yaml")
            self.assertEqual(manifest.id, model_id)
            self.assertFalse(manifest.enabled)
            self.assertFalse(manifest.first_four)
            self.assertTrue((REPO_ROOT / "models" / model_id / "Containerfile").is_file())
            self.assertTrue((REPO_ROOT / "models" / model_id / "adapter.py").is_file())

    def test_images_workflow_skips_disabled_and_uses_single_package(self) -> None:
        wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "images.yml").read_text())
        on_cfg = wf.get("on") or wf.get(True)
        self.assertIn("models/*/model.yaml", on_cfg["push"]["paths"])
        meta_step = [s for s in wf["jobs"]["build"]["steps"] if s.get("id") == "meta"][0]
        self.assertEqual(meta_step["with"]["images"], "ghcr.io/${{ github.repository }}")
        self.assertIn("${{ matrix.image_name }}-main", meta_step["with"]["tags"])

    def test_pp_ocrv6_adapter_with_fake_paddleocr(self) -> None:
        mod = _load_adapter_module("pp-ocrv6")
        raw = yaml.safe_load((REPO_ROOT / "models" / "pp-ocrv6" / "model.yaml").read_text())
        cfg = _runtime_cfg("pp-ocrv6", raw)

        class FakeOCR:
            def __init__(self, **kwargs: Any) -> None:
                self.kwargs = kwargs

            def predict(self, path: str) -> list[dict[str, Any]]:
                return [
                    {
                        "rec_texts": ["Line One", "Line Two"],
                        "dt_polys": [
                            [[1, 2], [20, 2], [20, 12], [1, 12]],
                            [[1, 15], [25, 15], [25, 25], [1, 25]],
                        ],
                    }
                ]

        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            for asset in ("pp_ocrv6_medium_det", "pp_ocrv6_medium_rec"):
                (wdir / asset).mkdir()
                (wdir / asset / "inference.json").write_text("{}")
            fake_mod = types.SimpleNamespace(PaddleOCR=FakeOCR)
            with patch.dict(sys.modules, {"paddleocr": fake_mod}):
                adapter = mod.PPOCRv6Adapter(cfg, weights_dir=wdir)
                adapter.load()
                res = adapter.infer_page(_sample_page())
                self.assertEqual(res.markdown, "Line One\nLine Two")
                self.assertEqual(len(res.boxes or []), 2)
                self.assertEqual((res.boxes or [])[0]["bbox"], [1.0, 2.0, 20.0, 12.0])

    def test_pp_structurev3_adapter_with_fake_pipeline(self) -> None:
        mod = _load_adapter_module("pp-structurev3")
        raw = yaml.safe_load((REPO_ROOT / "models" / "pp-structurev3" / "model.yaml").read_text())
        cfg = _runtime_cfg("pp-structurev3", raw)
        captured: dict[str, Any] = {}

        class FakeRes:
            def save_to_markdown(self, save_path: str) -> None:
                Path(save_path, "out.md").write_text("# Heading\n\nBody", encoding="utf-8")

            def save_to_json(self, save_path: str) -> None:
                payload = {
                    "layout_det_res": {"boxes": [{"label": "title", "coordinate": [0, 0, 100, 30]}]}
                }
                Path(save_path, "out_res.json").write_text(json.dumps(payload), encoding="utf-8")

        class FakeStruct:
            def __init__(self, **kwargs: Any) -> None:
                captured.update(kwargs)

            def predict(self, path: str) -> list[FakeRes]:
                return [FakeRes()]

        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            for asset_id, _ in mod._SUBMODEL_PARAM_MAP:
                (wdir / asset_id).mkdir()
                (wdir / asset_id / "model.txt").write_text("ok")
            with patch.dict(
                sys.modules, {"paddleocr": types.SimpleNamespace(PPStructureV3=FakeStruct)}
            ):
                adapter = mod.PPStructureV3Adapter(cfg, weights_dir=wdir)
                adapter.load()
                res = adapter.infer_page(_sample_page())
                self.assertEqual(res.markdown, "# Heading\n\nBody")
                self.assertEqual(len(res.boxes or []), 1)
                self.assertEqual(captured["text_detection_model_name"], "PP-OCRv6_medium_det")
                self.assertEqual(captured["text_recognition_model_name"], "PP-OCRv6_medium_rec")
                self.assertTrue(captured["use_region_detection"])
                self.assertFalse(captured["use_seal_recognition"])
                self.assertFalse(captured["use_chart_recognition"])
                self.assertFalse(captured["enable_mkldnn"])
                self.assertEqual(captured["device"], "cpu")
                for asset_id, param_name in mod._SUBMODEL_PARAM_MAP:
                    self.assertEqual(captured[param_name], str(wdir / asset_id))

    def test_marker_adapter_with_fake_in_process_sdk(self) -> None:
        mod = _load_adapter_module("marker")
        raw = yaml.safe_load((REPO_ROOT / "models" / "marker" / "model.yaml").read_text())
        cfg = _runtime_cfg("marker", raw)
        calls: dict[str, Any] = {"build": 0, "shutdown": False}

        def fake_create_model_dict(**kwargs: Any) -> dict[str, Any]:
            calls["create_kwargs"] = kwargs
            return {"inference_manager": MagicMock(), "recognition_model": object()}

        def fake_shutdown(model_dict: dict[str, Any]) -> None:
            calls["shutdown"] = True

        class FakeIndra:
            def __init__(self, model_path: str) -> None:
                calls["indra_path"] = model_path

        class FakePdfConverter:
            def __init__(self, artifact_dict: dict[str, Any], config: dict[str, Any]) -> None:
                calls["artifact_keys"] = set(artifact_dict.keys())
                calls["converter_config"] = config

            def build_document(self, path: str) -> dict[str, str]:
                calls["build"] += 1
                return {"doc": path}

        class FakeMarkdownRenderer:
            def __call__(self, doc: Any) -> Any:
                return types.SimpleNamespace(markdown="Marker Output")

        class FakeJSONRenderer:
            def __call__(self, doc: Any) -> Any:
                payload = {
                    "block_type": "Page",
                    "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]],
                    "children": [
                        {"block_type": "Text", "polygon": [[1, 2], [9, 2], [9, 8], [1, 8]]}
                    ],
                }
                return types.SimpleNamespace(model_dump=lambda: payload)

        fake_mods = {
            "marker": types.ModuleType("marker"),
            "marker.models": types.SimpleNamespace(
                create_model_dict=fake_create_model_dict, shutdown_models=fake_shutdown
            ),
            "marker.ocr": types.SimpleNamespace(IndraRecognitionPredictor=FakeIndra),
            "marker.converters": types.ModuleType("marker.converters"),
            "marker.converters.pdf": types.SimpleNamespace(PdfConverter=FakePdfConverter),
            "marker.renderers": types.ModuleType("marker.renderers"),
            "marker.renderers.markdown": types.SimpleNamespace(
                MarkdownRenderer=FakeMarkdownRenderer
            ),
            "marker.renderers.json": types.SimpleNamespace(JSONRenderer=FakeJSONRenderer),
        }
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "surya_ocr_2_5").mkdir()
            (wdir / "surya_ocr_2_5" / "config.json").write_text("{}")
            (wdir / "indra_ocr").mkdir()
            (wdir / "indra_ocr" / "model.onnx").write_text("x")
            with patch.dict(os.environ, {}, clear=False), patch.dict(sys.modules, fake_mods):
                adapter = mod.MarkerAdapter(cfg, weights_dir=wdir)
                adapter.load()
                self.assertEqual(
                    os.environ.get("SURYA_MODEL_CHECKPOINT"), str(wdir / "surya_ocr_2_5")
                )
                self.assertEqual(calls["indra_path"], str(wdir / "indra_ocr"))
                self.assertEqual(
                    calls["create_kwargs"], {"inference_backend": None, "load_indra": False}
                )
                res = adapter.infer_page(_sample_page())
                self.assertEqual(calls["build"], 1)
                self.assertEqual(res.markdown, "Marker Output")
                self.assertEqual(res.boxes, [{"label": "Text", "bbox": [1.0, 2.0, 9.0, 8.0]}])
                adapter.cleanup()
                self.assertTrue(calls["shutdown"])

    def test_dots_mocr_adapter_parses_json_and_drops_hf(self) -> None:
        mod = _load_adapter_module("dots.mocr")
        raw = yaml.safe_load((REPO_ROOT / "models" / "dots.mocr" / "model.yaml").read_text())
        cfg = _runtime_cfg("dots.mocr", raw)
        cells = [
            {"bbox": [0, 0, 100, 20], "category": "Page-header", "text": "Header"},
            {"bbox": [0, 30, 100, 80], "category": "Text", "text": "Body text"},
            {"bbox": [0, 90, 100, 100], "category": "Page-footer", "text": "1"},
        ]
        fake_proc = MagicMock(poll=MagicMock(return_value=None))
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "config.json").write_text("{}")
            with (
                patch("shutil.which", return_value="/usr/local/bin/vllm"),
                patch("subprocess.Popen", return_value=fake_proc),
                patch.object(mod.DotsMOCRAdapter, "_wait_for_server"),
                patch(
                    "urllib.request.urlopen",
                    return_value=_FakeHttpResp(
                        {
                            "choices": [
                                {"message": {"content": json.dumps(cells)}, "finish_reason": "stop"}
                            ]
                        }
                    ),
                ),
            ):
                adapter = mod.DotsMOCRAdapter(cfg, weights_dir=wdir)
                adapter.load()
                res = adapter.infer_page(_sample_page())
                self.assertEqual(res.markdown, "Body text")
                self.assertEqual(len(res.boxes or []), 3)
                adapter.cleanup()

    def test_deepseek_ocr2_adapter_with_fake_transformers(self) -> None:
        mod = _load_adapter_module("deepseek-ocr-2")
        raw = yaml.safe_load((REPO_ROOT / "models" / "deepseek-ocr-2" / "model.yaml").read_text())
        cfg = _runtime_cfg("deepseek-ocr-2", raw)

        class FakeModel:
            def eval(self) -> FakeModel:
                return self

            def infer(self, tok: Any, *, output_path: str, **kwargs: Any) -> str:
                raw_out = "<|ref|>title<|/ref|><|det|>[[10, 20, 100, 40]]<|/det|>Title\nParagraph"
                Path(output_path, "result.mmd").write_text(raw_out, encoding="utf-8")
                return raw_out

        fake_tf = types.SimpleNamespace(
            AutoTokenizer=types.SimpleNamespace(from_pretrained=lambda *a, **kw: object()),
            AutoModel=types.SimpleNamespace(from_pretrained=lambda *a, **kw: FakeModel()),
        )
        fake_torch = types.SimpleNamespace(
            cuda=types.SimpleNamespace(is_available=lambda: False, empty_cache=lambda: None),
            bfloat16="bf16",
        )
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "config.json").write_text("{}")
            with patch.dict(sys.modules, {"transformers": fake_tf, "torch": fake_torch}):
                adapter = mod.DeepSeekOCR2Adapter(cfg, weights_dir=wdir)
                adapter.load()
                res = adapter.infer_page(_sample_page())
                self.assertEqual(res.markdown, "Title\nParagraph")
                self.assertEqual(res.boxes, [{"label": "title", "bbox": [10.0, 20.0, 100.0, 40.0]}])

    def test_olmocr2_adapter_with_fake_vllm_server(self) -> None:
        mod = _load_adapter_module("olmocr-2")
        raw = yaml.safe_load((REPO_ROOT / "models" / "olmocr-2" / "model.yaml").read_text())
        cfg = _runtime_cfg("olmocr-2", raw)

        class FakePILImg:
            size = (2000, 1000)

            def __enter__(self) -> FakePILImg:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def convert(self, mode: str) -> FakePILImg:
                return self

            def resize(self, sz: tuple[int, int]) -> FakePILImg:
                self.size = sz
                return self

            def save(self, buf: io.BytesIO, format: str = "PNG") -> None:
                buf.write(b"resized-png")

        fake_mods = {
            "olmocr": types.ModuleType("olmocr"),
            "olmocr.prompts": types.SimpleNamespace(
                build_no_anchoring_v4_yaml_prompt=lambda: "olmocr prompt"
            ),
            "PIL": types.ModuleType("PIL"),
            "PIL.Image": types.SimpleNamespace(open=lambda buf: FakePILImg()),
        }
        fake_proc = MagicMock(poll=MagicMock(return_value=None))
        content = "---\nprimary_language: en\n---\nActual OCR markdown."
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "config.json").write_text("{}")
            with (
                patch.dict(sys.modules, fake_mods),
                patch("shutil.which", return_value="/usr/local/bin/vllm"),
                patch("subprocess.Popen", return_value=fake_proc),
                patch.object(mod.OlmOCR2Adapter, "_wait_for_server"),
                patch(
                    "urllib.request.urlopen",
                    return_value=_FakeHttpResp(
                        {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
                    ),
                ),
            ):
                adapter = mod.OlmOCR2Adapter(cfg, weights_dir=wdir)
                adapter.load()
                res = adapter.infer_page(_sample_page())
                self.assertEqual(res.markdown, "Actual OCR markdown.")
                self.assertIsNone(res.boxes)
                adapter.cleanup()


if __name__ == "__main__":
    unittest.main()
