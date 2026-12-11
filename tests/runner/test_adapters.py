"""Hermetic unit tests for first-batch model adapters and model.yaml manifests."""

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

from ocrbench.runner.contract import ModelRuntimeConfig, PageInput

REPO_ROOT = Path(__file__).resolve().parents[2]
FIRST_BATCH = ("tesseract", "docling", "paddleocr-vl-1.6", "mineru2.5-pro", "qwen3.5-9b")


def _load_adapter_module(model_id: str) -> Any:
    path = REPO_ROOT / "models" / model_id / "adapter.py"
    spec = importlib.util.spec_from_file_location(f"test_adapter_{model_id}", path)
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


def _runtime_cfg(model_id: str, adapter_spec: str, raw_yaml: dict[str, Any]) -> ModelRuntimeConfig:
    payload = {
        "model": model_id,
        "model_version": raw_yaml["model_version"],
        "adapter": adapter_spec,
        "returns_boxes": raw_yaml["capabilities"]["returns_boxes"],
        "weights": raw_yaml["weights"],
        "serving": raw_yaml["serving"],
    }
    return ModelRuntimeConfig.from_mapping(payload, mode="accuracy")


class AdapterManifestAndContractTests(unittest.TestCase):
    def test_first_batch_manifests_valid_and_free_of_excluded_terms(self) -> None:
        required_keys = {
            "schema_version",
            "id",
            "name",
            "kind",
            "wave",
            "first_four",
            "enabled",
            "model_version",
            "adapter",
            "license",
            "weights",
            "container",
            "hardware",
            "serving",
            "capabilities",
        }
        for model_id in FIRST_BATCH:
            manifest_path = REPO_ROOT / "models" / model_id / "model.yaml"
            text = manifest_path.read_text(encoding="utf-8")
            data = yaml.safe_load(text)
            self.assertEqual(data["id"], model_id)
            self.assertTrue(required_keys.issubset(data.keys()), f"Missing keys in {model_id}")
            self.assertTrue(data["first_four"])
            self.assertTrue((REPO_ROOT / "models" / model_id / "Containerfile").is_file())
            self.assertTrue((REPO_ROOT / "models" / model_id / "adapter.py").is_file())

    def test_tesseract_adapter_with_mocked_subprocess(self) -> None:
        mod = _load_adapter_module("tesseract")
        raw = yaml.safe_load((REPO_ROOT / "models" / "tesseract" / "model.yaml").read_text())
        cfg = _runtime_cfg("tesseract", raw["adapter"], raw)
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "eng.traineddata").write_bytes(b"fake")
            adapter = mod.TesseractAdapter(cfg, weights_dir=wdir)

            def fake_run(cmd: list[str], **kwargs: Any) -> MagicMock:
                if "--version" in cmd:
                    return MagicMock(returncode=0, stdout="tesseract 5.5.5\n", stderr="")
                out_base = Path(cmd[2])
                Path(f"{out_base}.txt").write_text("Hello OCR\n", encoding="utf-8")
                Path(f"{out_base}.tsv").write_text(
                    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
                    "left\ttop\twidth\theight\tconf\ttext\n"
                    "5\t1\t1\t1\t1\t1\t10\t20\t30\t12\t95.0\tHello\n",
                    encoding="utf-8",
                )
                return MagicMock(returncode=0, stdout=b"", stderr=b"")

            with (
                patch("shutil.which", return_value="/usr/local/bin/tesseract"),
                patch("subprocess.run", side_effect=fake_run),
            ):
                adapter.load()
                res = adapter.infer_page(_sample_page())
                self.assertEqual(res.status, "ok")
                self.assertEqual(res.markdown, "Hello OCR")
                self.assertEqual(
                    res.boxes, [{"text": "Hello", "bbox": [10, 20, 40, 32], "conf": 95.0}]
                )
                self.assertEqual(adapter.engine_version(), "tesseract-5.5.5")
                self.assertEqual(adapter.resolved_weights()[0]["source_used"], "weights_dir")

            with patch(
                "subprocess.run",
                return_value=MagicMock(returncode=1, stdout=b"", stderr=b"bad png"),
            ):
                fail_res = adapter.infer_page(_sample_page("bad"))
                self.assertEqual(fail_res.status, "failed")

    def test_docling_adapter_with_fake_sdk(self) -> None:
        mod = _load_adapter_module("docling")
        raw = yaml.safe_load((REPO_ROOT / "models" / "docling" / "model.yaml").read_text())
        cfg = _runtime_cfg("docling", raw["adapter"], raw)

        class FakeStream:
            def __init__(self, name: str, stream: io.BytesIO) -> None:
                self.name = name

        class FakeDoc:
            def export_to_markdown(self) -> str:
                return "# Docling Title"

            def export_to_dict(self) -> dict[str, Any]:
                return {
                    "texts": [
                        {
                            "label": "title",
                            "text": "Docling Title",
                            "prov": [{"bbox": {"l": 1.0, "t": 2.0, "r": 50.0, "b": 20.0}}],
                        }
                    ]
                }

        class FakeConverter:
            def __init__(self, format_options: Any = None) -> None:
                pass

            def convert(self, stream: Any) -> Any:
                return types.SimpleNamespace(document=FakeDoc())

        class FakePipeOpts:
            def __init__(self, **kwargs: Any) -> None:
                self.table_structure_options = types.SimpleNamespace(mode=None)

        fake_modules = {
            "docling": types.ModuleType("docling"),
            "docling.datamodel": types.ModuleType("docling.datamodel"),
            "docling.datamodel.base_models": types.SimpleNamespace(
                DocumentStream=FakeStream, InputFormat=types.SimpleNamespace(IMAGE="image")
            ),
            "docling.datamodel.pipeline_options": types.SimpleNamespace(
                PdfPipelineOptions=FakePipeOpts,
                RapidOcrOptions=lambda: None,
                TableFormerMode=types.SimpleNamespace(ACCURATE="accurate", FAST="fast"),
            ),
            "docling.document_converter": types.SimpleNamespace(
                DocumentConverter=FakeConverter, ImageFormatOption=lambda **kw: kw
            ),
        }
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "marker").write_text("ok")
            with patch.dict(sys.modules, fake_modules):
                adapter = mod.DoclingAdapter(cfg, weights_dir=wdir)
                adapter.load()
                res = adapter.infer_page(_sample_page())
                self.assertEqual(res.markdown, "# Docling Title")
                self.assertEqual(len(res.boxes or []), 1)
                self.assertEqual(adapter.resolved_weights()[0]["source_used"], "weights_dir")

    def test_paddleocr_vl_adapter_with_mocked_server_and_pipeline(self) -> None:
        mod = _load_adapter_module("paddleocr-vl-1.6")
        raw = yaml.safe_load((REPO_ROOT / "models" / "paddleocr-vl-1.6" / "model.yaml").read_text())
        cfg = _runtime_cfg("paddleocr-vl-1.6", raw["adapter"], raw)

        class FakeRes:
            def save_to_markdown(self, save_path: str) -> None:
                Path(save_path, "out.md").write_text("Paddle Markdown", encoding="utf-8")

            def save_to_json(self, save_path: str) -> None:
                payload = {
                    "parsing_res_list": [
                        {
                            "block_label": "text",
                            "block_bbox": [0, 1, 20, 30],
                            "block_order": 0,
                            "block_content": "Paddle Markdown",
                        }
                    ]
                }
                Path(save_path, "out_res.json").write_text(json.dumps(payload), encoding="utf-8")

        class FakePipeline:
            def __init__(self, **kwargs: Any) -> None:
                self.kwargs = kwargs

            def predict(self, paths: list[str]) -> list[FakeRes]:
                return [FakeRes() for _ in paths]

        fake_proc = MagicMock(poll=MagicMock(return_value=None))
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "paddleocr_vl_1_6" / "config.json").parent.mkdir(parents=True)
            (wdir / "paddleocr_vl_1_6" / "config.json").write_text("{}")
            (wdir / "pp_doclayout_v3" / "ok").parent.mkdir(parents=True)
            (wdir / "pp_doclayout_v3" / "ok").write_text("1")
            fake_paddle = types.SimpleNamespace(PaddleOCRVL=FakePipeline)
            with (
                patch.dict(sys.modules, {"paddleocr": fake_paddle}),
                patch("subprocess.Popen", return_value=fake_proc) as popen_mock,
                patch.object(mod.PaddleOCRVLAdapter, "_wait_for_server"),
            ):
                adapter = mod.PaddleOCRVLAdapter(cfg, weights_dir=wdir)
                adapter.load()
                cmd = popen_mock.call_args.args[0]
                self.assertIn("--model_name", cmd)
                self.assertEqual(cmd[cmd.index("--model_name") + 1], "PaddleOCR-VL-1.6-0.9B")
                self.assertEqual(
                    adapter._pipeline.kwargs["vl_rec_api_model_name"], "PaddleOCR-VL-1.6-0.9B"
                )
                batch_res = adapter.infer_batch([_sample_page("a"), _sample_page("b")])
                self.assertEqual(len(batch_res), 2)
                self.assertEqual(batch_res[0].markdown, "Paddle Markdown")
                self.assertEqual(len(batch_res[0].boxes or []), 1)
                adapter.cleanup()
                fake_proc.terminate.assert_called_once()

    def test_mineru25_pro_adapter_with_fake_vllm_engine(self) -> None:
        mod = _load_adapter_module("mineru2.5-pro")
        raw = yaml.safe_load((REPO_ROOT / "models" / "mineru2.5-pro" / "model.yaml").read_text())
        cfg = _runtime_cfg("mineru2.5-pro", raw["adapter"], raw)
        self.assertEqual(raw["serving"]["env"]["VLLM_ATTENTION_BACKEND"], "FLASH_ATTN")
        self.assertEqual(raw["serving"]["env"]["VLLM_USE_FLASHINFER_SAMPLER"], "0")

        class FakeClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def two_step_extract(self, img: Any) -> list[dict[str, Any]]:
                return [
                    {"type": "header", "bbox": [10, 0, 200, 10], "content": "RUNNING HEADER"},
                    {"type": "title", "bbox": [10, 10, 200, 30], "content": "1 Introduction"},
                    {"type": "text", "bbox": [10, 35, 200, 50], "content": "MinerU line"},
                    {"type": "page_number", "bbox": [100, 900, 110, 920], "content": "2"},
                ]

            def batch_two_step_extract(self, imgs: list[Any]) -> list[list[dict[str, Any]]]:
                return [self.two_step_extract(im) for im in imgs]

        class FakeImg:
            def __enter__(self) -> FakeImg:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def convert(self, mode: str) -> FakeImg:
                return self

        observed_env: dict[str, str | None] = {}

        def _fake_llm(**kw: Any) -> object:
            observed_env["VLLM_ATTENTION_BACKEND"] = os.environ.get("VLLM_ATTENTION_BACKEND")
            observed_env["VLLM_USE_FLASHINFER_SAMPLER"] = os.environ.get(
                "VLLM_USE_FLASHINFER_SAMPLER"
            )
            return object()

        fake_mods = {
            "vllm": types.SimpleNamespace(LLM=_fake_llm),
            "mineru_vl_utils": types.SimpleNamespace(
                MinerUClient=FakeClient, MinerULogitsProcessor=object()
            ),
            "PIL": types.ModuleType("PIL"),
            "PIL.Image": types.SimpleNamespace(open=lambda buf: FakeImg()),
        }
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "config.json").write_text("{}")
            with (
                patch.dict(os.environ, {}, clear=False),
                patch.dict(sys.modules, fake_mods),
            ):
                os.environ.pop("VLLM_ATTENTION_BACKEND", None)
                os.environ.pop("VLLM_USE_FLASHINFER_SAMPLER", None)
                adapter = mod.MinerU25ProAdapter(cfg, weights_dir=wdir)
                adapter.load()
                self.assertEqual(observed_env["VLLM_ATTENTION_BACKEND"], "FLASH_ATTN")
                self.assertEqual(observed_env["VLLM_USE_FLASHINFER_SAMPLER"], "0")
                res = adapter.infer_batch([_sample_page("m1"), _sample_page("m2")])
                self.assertEqual(
                    [r.markdown for r in res],
                    ["# 1 Introduction\n\nMinerU line", "# 1 Introduction\n\nMinerU line"],
                )
                self.assertEqual(len(res[0].boxes or []), 4)
                self.assertEqual(res[0].boxes[1]["label"], "title")

    def test_mineru25_pro_format_markdown_headings_and_filtering(self) -> None:
        mod = _load_adapter_module("mineru2.5-pro")
        blocks: list[Any] = [
            {"type": "header", "content": "Journal Header"},
            {"type": "title", "content": "Paper\nTitle"},
            {"type": "title", "content": "2.1 Methods"},
            {"type": "title", "content": "2.1.3 Details"},
            {"type": "title", "content": "A. Appendix Note"},
            {"type": "title", "content": "Explicit Level", "level": 3},
            {"type": "title", "content": "## Already Prefixed"},
            types.SimpleNamespace(type="section_header", content="Subsection"),
            {"type": "code", "content": "# comment\nx = 1"},
            {"type": "image", "content": None},
            {"type": "footer", "content": "Preprint"},
            {"type": "page_number", "content": "7"},
        ]
        md = mod.format_mineru_markdown(blocks)
        self.assertEqual(
            md,
            "\n\n".join(
                [
                    "# Paper Title",
                    "## 2.1 Methods",
                    "### 2.1.3 Details",
                    "## A. Appendix Note",
                    "### Explicit Level",
                    "## Already Prefixed",
                    "## Subsection",
                    "```\n# comment\nx = 1\n```",
                ]
            ),
        )

    def test_qwen35_adapter_with_mocked_vllm_server(self) -> None:
        mod = _load_adapter_module("qwen3.5-9b")
        raw = yaml.safe_load((REPO_ROOT / "models" / "qwen3.5-9b" / "model.yaml").read_text())
        cfg = _runtime_cfg("qwen3.5-9b", raw["adapter"], raw)
        fake_proc = MagicMock(poll=MagicMock(return_value=None))

        class FakeHttpResp:
            def __init__(self, body: dict[str, Any]) -> None:
                self._data = json.dumps(body).encode("utf-8")

            def __enter__(self) -> FakeHttpResp:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def read(self) -> bytes:
                return self._data

        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "config.json").write_text("{}")
            with (
                patch("shutil.which", return_value="/usr/local/bin/vllm"),
                patch("subprocess.Popen", return_value=fake_proc),
                patch.object(mod.Qwen35Adapter, "_wait_for_server"),
                patch(
                    "urllib.request.urlopen",
                    side_effect=[
                        FakeHttpResp(
                            {
                                "choices": [
                                    {"message": {"content": "# Qwen MD"}, "finish_reason": "stop"}
                                ]
                            }
                        ),
                        FakeHttpResp(
                            {
                                "choices": [
                                    {
                                        "message": {"content": "Truncated..."},
                                        "finish_reason": "length",
                                    }
                                ]
                            }
                        ),
                    ],
                ),
            ):
                adapter = mod.Qwen35Adapter(cfg, weights_dir=wdir)
                adapter.load()
                res = adapter.infer_page(_sample_page())
                self.assertEqual(res.markdown, "# Qwen MD")
                self.assertEqual(res.status, "ok")
                self.assertIsNone(res.boxes)
                cutoff_res = adapter.infer_page(_sample_page("p2"))
                self.assertEqual(cutoff_res.status, "cutoff")
                adapter.cleanup()
                fake_proc.terminate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
