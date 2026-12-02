"""Hermetic tests for dataset attribution rendering and XSS/URL safety on site pages."""

import json
from pathlib import Path
from typing import Any

from ocrbench.site import build_site

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SITE_DIR = REPO_ROOT / "site"
FIXTURE_DATA = REPO_ROOT / "tests" / "fixtures" / "site" / "sample_data.json"


def _load_fixture() -> dict[str, Any]:
    return dict(json.loads(FIXTURE_DATA.read_text(encoding="utf-8")))


def test_dataset_attribution_rendering_and_xss_safety(tmp_path: Path) -> None:
    data = _load_fixture()
    data["models"][0]["raw_outputs"][0]["attribution"] = {
        "dataset": "sample",
        "dataset_name": "olmOCR-bench",
        "license_spdx": "ODC-BY-1.0",
        "license_name": "Open Data Commons Attribution",
        "license_url": "https://opendatacommons.org/licenses/by/1-0/",
        "source_url": "https://huggingface.co/datasets/allenai/olmOCR-bench",
    }
    data["models"][0]["raw_outputs"][1]["attribution"] = {
        "dataset": "omnidocbench",
        "dataset_name": "Should Not Appear",
        "license_spdx": "CC-BY-4.0",
        "license_url": "https://example.org/should-not-appear",
        "source_url": "https://example.org/should-not-appear-src",
    }
    data["models"][1]["raw_outputs"] = [
        {
            "dataset": "poison",
            "dataset_version": "1",
            "archive_name": "poison.tar.gz",
            "archive_sha256": "0" * 64,
            "archive_tag": "v1",
            "publishable": True,
            "url": "https://example.org/poison.tar.gz",
            "attribution": {
                "dataset": "poison",
                "dataset_name": "Evil <script>alert(1)</script>",
                "license_spdx": "CC-BY-4.0",
                "license_url": "\\\\evil.example/pwn",
                "source_url": "javascript:alert(1)",
            },
        }
    ]
    data["method"]["datasets"] = [
        {
            "id": "olmocr_bench",
            "name": "olmOCR-bench",
            "version": "1.0",
            "wave": 1,
            "page_count": 1403,
            "headline_metric": "pass_rate",
            "license_spdx": "ODC-BY-1.0",
            "license_name": "Open Data Commons Attribution",
            "license_url": "https://opendatacommons.org/licenses/by/1-0/",
            "source_url": "https://huggingface.co/datasets/allenai/olmOCR-bench",
            "attribution": {
                "dataset": "olmocr_bench",
                "dataset_name": "olmOCR-bench",
                "license_spdx": "ODC-BY-1.0",
                "license_url": "https://opendatacommons.org/licenses/by/1-0/",
                "source_url": "https://huggingface.co/datasets/allenai/olmOCR-bench",
            },
        },
        {
            "id": "omnidocbench",
            "name": "OmniDocBench <img src=x onerror=alert(2)>",
            "version": "1.6",
            "wave": 1,
            "page_count": 1651,
            "headline_metric": "overall",
            "license_spdx": "Apache-2.0",
            "license_url": "javascript:alert(2)",
            "source_url": "\\\\evil.example/src",
            "attribution": None,
        },
    ]

    p = tmp_path / "attr.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    out = build_site(data_json_path=p, site_dir=SITE_DIR, output_dir=tmp_path / "_attr")

    docling_html = (out / "models" / "docling.html").read_text(encoding="utf-8")
    assert "https://huggingface.co/datasets/allenai/olmOCR-bench" in docling_html
    assert "https://opendatacommons.org/licenses/by/1-0/" in docling_html
    assert "ODC-BY-1.0" in docling_html
    assert "Should Not Appear" not in docling_html
    assert "https://example.org/should-not-appear" not in docling_html

    paddle_html = (out / "models" / "paddleocr_vl.html").read_text(encoding="utf-8")
    assert "Evil &lt;script&gt;alert(1)&lt;/script&gt;" in paddle_html
    assert "<script>alert" not in paddle_html
    assert "javascript:alert" not in paddle_html
    assert "evil.example" not in paddle_html

    method_html = (out / "method.html").read_text(encoding="utf-8")
    assert "https://huggingface.co/datasets/allenai/olmOCR-bench" in method_html
    assert "https://opendatacommons.org/licenses/by/1-0/" in method_html
    assert "OmniDocBench &lt;img src=x onerror=alert(2)&gt;" in method_html
    assert "<img src=x" not in method_html
    assert "javascript:alert" not in method_html
    assert "evil.example" not in method_html
