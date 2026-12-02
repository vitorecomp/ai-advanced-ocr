"""Hermetic tests for ocrbench.site static website builder, security, links, and data parity."""

import csv
import io
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from ocrbench.cost import cost_per_1k_pages, estimate_job_seconds, job_cost_usd
from ocrbench.seams import require_plugin
from ocrbench.site import build_site
from ocrbench.site.security import safe_href

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SITE_DIR = REPO_ROOT / "site"
FIXTURE_DATA = REPO_ROOT / "tests" / "fixtures" / "site" / "sample_data.json"


class _PageInspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.meta_csp: list[str] = []
        self.links: list[str] = []
        self.script_srcs: list[str] = []
        self.inline_exec_scripts: list[str] = []
        self.inline_event_attrs: list[str] = []
        self.ids: set[str] = set()
        self._in_exec_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): v for k, v in attrs}
        for k in attr_map:
            if k.startswith("on"):
                self.inline_event_attrs.append(f"<{tag} {k}=...>")
        if attr_map.get("id"):
            self.ids.add(str(attr_map["id"]))
        if (
            tag == "meta"
            and (attr_map.get("http-equiv") or "").lower() == "content-security-policy"
        ):
            self.meta_csp.append(str(attr_map.get("content") or ""))
        if tag == "a" and attr_map.get("href"):
            self.links.append(str(attr_map["href"]))
        if tag == "link" and attr_map.get("href"):
            self.links.append(str(attr_map["href"]))
        if tag == "script":
            src = attr_map.get("src")
            stype = (attr_map.get("type") or "").lower()
            if src:
                self.script_srcs.append(src)
            elif stype != "application/json":
                self._in_exec_script = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in_exec_script = False

    def handle_data(self, data: str) -> None:
        if self._in_exec_script and data.strip():
            self.inline_exec_scripts.append(data)


def _load_fixture() -> dict[str, Any]:
    return dict(json.loads(FIXTURE_DATA.read_text(encoding="utf-8")))


def test_build_site_generates_all_views_and_downloads(tmp_path: Path) -> None:
    site_plugin = require_plugin("ocrbench.site", "report")
    out = site_plugin.build_site(
        data_json_path=FIXTURE_DATA,
        site_dir=SITE_DIR,
        output_dir=tmp_path / "_site",
    )
    assert out == tmp_path / "_site"

    expected_files = (
        "index.html",
        "calculator.html",
        "speed.html",
        "accuracy.html",
        "features.html",
        "method.html",
        "data.html",
        "data.json",
        "results.csv",
        ".nojekyll",
        "assets/style.css",
        "assets/common.js",
        "assets/chart.js",
        "assets/overview.js",
        "assets/calculator.js",
        "models/docling.html",
        "models/paddleocr_vl.html",
        "models/tesseract5.html",
    )
    for rel in expected_files:
        assert (out / rel).is_file(), f"Missing generated file: {rel}"

    assert json.loads((out / "data.json").read_text(encoding="utf-8")) == _load_fixture()


def test_csp_dates_and_xss_escaping_on_every_page(tmp_path: Path) -> None:
    out = build_site(
        data_json_path=FIXTURE_DATA,
        site_dir=SITE_DIR,
        output_dir=tmp_path / "_site",
    )
    fixture = _load_fixture()
    html_files = sorted(out.rglob("*.html"))
    assert len(html_files) == 10

    for html_path in html_files:
        text = html_path.read_text(encoding="utf-8")
        parser = _PageInspector()
        parser.feed(text)

        assert len(parser.meta_csp) == 1, f"Missing CSP meta in {html_path}"
        csp = parser.meta_csp[0]
        assert "script-src 'self'" in csp
        assert "default-src 'self'" in csp
        assert not parser.inline_exec_scripts, f"Inline exec script in {html_path}"
        assert not parser.inline_event_attrs, f"Inline event handler in {html_path}"
        for src in parser.script_srcs:
            assert not src.startswith(("http://", "https://", "//")), f"External script: {src}"

        # Results date and price date appear on every page.
        assert fixture["results_date"] in text, f"results_date missing in {html_path}"
        assert fixture["price_date"] in text, f"price_date missing in {html_path}"

        # Raw XSS tags must NEVER appear unescaped in any HTML file.
        assert "<script>alert" not in text
        assert "<img src=x onerror=alert" not in text

    accuracy_html = (out / "accuracy.html").read_text(encoding="utf-8")
    assert "&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;" in accuracy_html
    assert "&lt;img src=x onerror=alert(1)&gt;" in accuracy_html

    tess_html = (out / "models" / "tesseract5.html").read_text(encoding="utf-8")
    assert "&lt;script&gt;alert(&#x27;note&#x27;)&lt;/script&gt;" in tess_html
    assert "&lt;img src=x onerror=alert(9)&gt;" in tess_html


def test_internal_link_integrity_and_publishable_policy(tmp_path: Path) -> None:
    out = build_site(
        data_json_path=FIXTURE_DATA,
        site_dir=SITE_DIR,
        output_dir=tmp_path / "_site",
    )
    for html_path in sorted(out.rglob("*.html")):
        parser = _PageInspector()
        parser.feed(html_path.read_text(encoding="utf-8"))
        for target in [*parser.links, *parser.script_srcs]:
            if target.startswith(("http://", "https://")):
                continue
            assert not target.startswith(("javascript:", "data:", "vbscript:")), target
            path_part, _, _frag = target.partition("#")
            if not path_part:
                continue
            resolved = (html_path.parent / path_part).resolve()
            assert resolved.is_file(), f"Broken internal link {target!r} in {html_path}"

    # Publishable raw output link appears on docling page; non-publishable URL never renders.
    docling_html = (out / "models" / "docling.html").read_text(encoding="utf-8")
    assert "docling-sample-v1.tar.gz" in docling_html
    assert "Restricted by dataset license" in docling_html

    tess_html = (out / "models" / "tesseract5.html").read_text(encoding="utf-8")
    assert "https://example.org/should-never-render" not in tess_html
    assert "Restricted by dataset license" in tess_html


def test_numbers_match_data_json_and_cost_formulas(tmp_path: Path) -> None:
    out = build_site(
        data_json_path=FIXTURE_DATA,
        site_dir=SITE_DIR,
        output_dir=tmp_path / "_site",
    )
    fixture = _load_fixture()

    csv_text = (out / "results.csv").read_text(encoding="utf-8")
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    headline_rows = {r["model"]: r for r in rows if r["record_type"] == "headline"}
    assert set(headline_rows) == {"docling", "paddleocr_vl", "tesseract5"}
    for model in fixture["models"]:
        mid = model["id"]
        head = model["headline"]
        assert float(headline_rows[mid]["pages_per_second"]) == head["pages_per_second"]
        assert float(headline_rows[mid]["overall_score"]) == head["accuracy_score"]
        assert (
            float(headline_rows[mid]["cost_per_1k_on_demand_usd"])
            == (head["cost_per_1k_pages_usd"]["on_demand"])
        )

    calc_html = (out / "calculator.html").read_text(encoding="utf-8")
    for entry in fixture["speed_cost_matrix"]:
        pps = entry["pages_per_second_median"]
        startup = entry["startup_seconds"]
        hourly = entry["hourly_usd"]["on_demand"]
        expected_c1k = f"${cost_per_1k_pages(hourly, pps):.4f}"
        expected_hours = f"{estimate_job_seconds(pps, 10_000, startup) / 3600.0:.3f} h"
        expected_job = f"${job_cost_usd(hourly, pps, 10_000, startup):.4f}"
        assert expected_c1k in calc_html
        assert expected_hours in calc_html
        assert expected_job in calc_html

    speed_html = (out / "speed.html").read_text(encoding="utf-8")
    assert "CPU-bound" in speed_html
    assert "89.80" in (out / "accuracy.html").read_text(encoding="utf-8")


def test_partial_coverage_banner_toggle_and_safe_href(tmp_path: Path) -> None:
    out_partial = build_site(
        data_json_path=FIXTURE_DATA,
        site_dir=SITE_DIR,
        output_dir=tmp_path / "partial",
    )
    assert "Partial coverage (Wave 1):" in (out_partial / "index.html").read_text(encoding="utf-8")

    full_data = _load_fixture()
    full_data["coverage"]["is_partial"] = False
    full_json = tmp_path / "full.json"
    full_json.write_text(json.dumps(full_data), encoding="utf-8")
    out_full = build_site(
        data_json_path=full_json,
        site_dir=SITE_DIR,
        output_dir=tmp_path / "full",
    )
    assert "Partial coverage" not in (out_full / "index.html").read_text(encoding="utf-8")

    assert safe_href("javascript:alert(1)") is None
    assert safe_href("data:text/html,<script>") is None
    assert safe_href("../secret") is None
    assert safe_href("\\\\evil.example/pwn") is None
    assert safe_href("\\evil.example/foo") is None
    assert safe_href("..\\secret") is None
    assert safe_href("https://example.org/a?b=1&c=2") == "https://example.org/a?b=1&amp;c=2"
    assert re.match(r"^\./", "./data.json")


def test_accuracy_only_and_empty_sections_build_cleanly(tmp_path: Path) -> None:
    data = _load_fixture()
    data["models"][0]["headline"] = {
        "shape": None,
        "machine_type": None,
        "pages_per_second": None,
        "startup_seconds": None,
        "cpu_bound": False,
        "accuracy_score": 100.0,
        "accuracy_dataset": "sample",
        "hourly_usd": {},
        "cost_per_1k_pages_usd": {},
    }
    data["models"][1]["headline"] = None
    data["speed_cost_matrix"] = []
    data["accuracy_by_dataset"] = {}
    data["examples"] = []

    p = tmp_path / "minimal.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    out = build_site(data_json_path=p, site_dir=SITE_DIR, output_dir=tmp_path / "_min")
    assert "100.00" in (out / "index.html").read_text(encoding="utf-8")
    assert "No measured speed entries available yet." in (out / "calculator.html").read_text(
        encoding="utf-8"
    )
    assert "No accuracy results yet." in (out / "accuracy.html").read_text(encoding="utf-8")


def test_invalid_speed_result_excluded_from_calculator_and_marked_in_speed(tmp_path: Path) -> None:
    data = _load_fixture()
    data["speed_cost_matrix"].append(
        {
            "model": "docling",
            "model_name": "Docling",
            "kind": "pipeline",
            "commercial_use": "yes",
            "shape": "rtxpro6000",
            "machine_type": "g4-standard-48",
            "status": "finished",
            "failure_reason": None,
            "valid": False,
            "best_pages_in_flight": 8,
            "pages_per_second_median": 999.99,
            "pages_per_second_min": 990.0,
            "pages_per_second_max": 1005.0,
            "latency_p1_median_seconds": 0.1,
            "latency_p1_p95_seconds": 0.2,
            "startup_seconds": 25.0,
            "startup_breakdown": None,
            "peak_gpu_mem_mb": 4096.0,
            "cpu_util_pct": 20.0,
            "gpu_util_pct": 50.0,
            "cpu_bound": False,
            "hourly_usd": {"on_demand": 3.6},
            "cost_per_1k_pages_usd": {"on_demand": 0.001},
            "job_costs_usd": {},
            "by_region": {},
        }
    )
    p = tmp_path / "invalid_speed.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    out = build_site(data_json_path=p, site_dir=SITE_DIR, output_dir=tmp_path / "_invalid")

    calc_html = (out / "calculator.html").read_text(encoding="utf-8")
    assert "999.99" not in calc_html
    assert (
        "rtxpro6000" not in calc_html.split('<tbody id="calc-tbody">', 1)[1].split("</tbody>", 1)[0]
    )

    index_html = (out / "index.html").read_text(encoding="utf-8")
    assert "999.99" not in index_html

    speed_html = (out / "speed.html").read_text(encoding="utf-8")
    assert "999.99" in speed_html
    assert "invalid &gt;1% fail" in speed_html
