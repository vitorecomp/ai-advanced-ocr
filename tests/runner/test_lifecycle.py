"""Lifecycle cleanup tests for ocrbench.runner load and warmup failures."""

from __future__ import annotations

import json
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import patch

from ocrbench.runner import (
    AdapterBase,
    ModelRuntimeConfig,
    PageInput,
    PageResult,
    PermanentFailureError,
    run_benchmark,
)


def _minimal_cfg() -> ModelRuntimeConfig:
    return ModelRuntimeConfig.from_mapping(
        {"model": "fake", "adapter": "fake:Broken", "model_version": "1"},
        mode="accuracy",
    )


class LifecycleCleanupTests(unittest.TestCase):
    def test_failed_load_and_warmup_always_run_cleanup(self) -> None:
        cleaned: list[str] = []

        class FakeBrokenLoadAdapter(AdapterBase):
            def load(self) -> None:
                raise PermanentFailureError("crashed", "server died during load")

            def infer_page(self, page: PageInput) -> PageResult:
                raise AssertionError("unreachable")

            def cleanup(self) -> None:
                cleaned.append("load")

        class FakeBrokenWarmupAdapter(AdapterBase):
            def load(self) -> None:
                return None

            def warmup(self, sample_pages: Sequence[PageInput]) -> None:
                raise PermanentFailureError("timeout_exceeded", "warmup hung")

            def infer_page(self, page: PageInput) -> PageResult:
                raise AssertionError("unreachable")

            def cleanup(self) -> None:
                cleaned.append("warmup")

        for cls in (FakeBrokenLoadAdapter, FakeBrokenWarmupAdapter):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                in_dir = root / "in"
                out_dir = root / "out"
                (in_dir / "pages").mkdir(parents=True)
                (in_dir / "pages" / "p1.png").write_bytes(b"png")
                (in_dir / "manifest.json").write_text(
                    json.dumps({"pages": [{"page_id": "p1", "rel_image_path": "p1.png"}]}),
                    encoding="utf-8",
                )
                cfg_path = in_dir / "model_config.json"
                cfg_path.write_text(
                    json.dumps({"model": "fake", "adapter": f"fake:{cls.__name__}"}),
                    encoding="utf-8",
                )
                with patch(
                    "ocrbench.runner.engine.load_adapter",
                    return_value=cls(_minimal_cfg()),
                ):
                    rc = run_benchmark(
                        mode="accuracy",
                        input_dir=in_dir,
                        output_dir=out_dir,
                        model_config_path=cfg_path,
                    )
                self.assertEqual(rc, 2)
        self.assertEqual(cleaned, ["load", "warmup"])


if __name__ == "__main__":
    unittest.main()
