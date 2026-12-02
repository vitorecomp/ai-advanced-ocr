"""Hermetic tests for report.md cross-checking, SVGs, XSS safety, README, and local_run."""

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from ocrbench.images import load_images_lock
from ocrbench.local_run import run_local
from ocrbench.report import build_report
from tests.report.fixtures_helper import (
    CORE_FIXTURES,
    setup_multi_model_repo,
    write_accuracy_result,
    write_speed_result,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _assert_valid_deterministic_svgs(out1: Path, out2: Path) -> None:
    for chart_name in ("cost_vs_accuracy.svg", "speed_by_shape.svg"):
        svg1 = (out1 / "charts" / chart_name).read_text(encoding="utf-8")
        svg2 = (out2 / "charts" / chart_name).read_text(encoding="utf-8")
        assert svg1 == svg2
        root = ET.fromstring(svg1)
        assert root.tag.endswith("svg")


def test_report_markdown_matches_data_json_and_svgs_deterministic(tmp_path: Path) -> None:
    repo, results_dir, price_path = setup_multi_model_repo(tmp_path)
    lock = load_images_lock(repo / "images.lock.yaml")
    alpha_digest = lock.model_digest("alpha_ocr")
    beta_digest = lock.model_digest("beta_ocr")

    write_accuracy_result(
        results_dir,
        repo=repo,
        model_id="alpha_ocr",
        dataset_id="omnidocbench",
        overall=84.5,
        digest=alpha_digest,
    )
    write_speed_result(
        results_dir,
        repo=repo,
        model_id="alpha_ocr",
        shape_id="l4",
        digest=alpha_digest,
        pps=2.0,
        startup_seconds=60.0,
    )
    write_speed_result(
        results_dir,
        repo=repo,
        model_id="alpha_ocr",
        shape_id="rtxpro6000",
        digest=alpha_digest,
        pps=4.0,
        startup_seconds=90.0,
        cpu_bound=True,
    )
    write_speed_result(
        results_dir,
        repo=repo,
        model_id="beta_ocr",
        shape_id="cpu16",
        digest=beta_digest,
        pps=1.5,
        startup_seconds=10.0,
        valid=False,
    )

    examples_dir = results_dir / "examples"
    examples_dir.mkdir(parents=True, exist_ok=True)
    xss_payload = "<script>alert('xss')</script>\n````\n<img src=x onerror=alert(1)>"
    (examples_dir / "open.json").write_text(
        json.dumps(
            [
                {
                    "dataset": "open_sample",
                    "page_id": "page_01",
                    "doc_type": "plain_text",
                    "model": "alpha_ocr",
                    "ground_truth": "Hello World",
                    "prediction": xss_payload,
                }
            ]
        ),
        encoding="utf-8",
    )

    out1, out2 = tmp_path / "out1", tmp_path / "out2"
    data1 = json.loads(
        build_report(
            repo_root=repo, results_dir=results_dir, price_file=price_path, output_dir=out1
        ).read_text(encoding="utf-8")
    )
    build_report(repo_root=repo, results_dir=results_dir, price_file=price_path, output_dir=out2)

    report_md = (out1 / "report.md").read_text(encoding="utf-8")
    for heading in (
        "## 1. Headline Table",
        "## 2. Main Cost-vs-Accuracy Chart",
        "## 3. Speed and Cost by Machine Shape",
        "## 4. Accuracy by Dataset",
        "## 5. Feature Table",
        "## 6. Robustness",
        "## 7. Examples",
        "## 8. Method",
    ):
        assert heading in report_md

    hl = next(m for m in data1["models"] if m["id"] == "alpha_ocr")["headline"]
    assert f"{hl['accuracy_score']:.2f}" in report_md
    assert f"{hl['pages_per_second']:.2f}" in report_md
    assert f"${hl['cost_per_1k_pages_usd']['on_demand']:.4f}" in report_md
    assert "Partial Coverage Notice" in report_md
    assert "[measured]" in report_md and "[declared]" in report_md
    assert "joined per document" in report_md
    assert "YES" in report_md
    assert "finished (invalid: >1% failed)" in report_md
    assert "`````markdown\n" in report_md
    assert xss_payload in report_md
    _assert_valid_deterministic_svgs(out1, out2)


def test_readme_headline_updates_only_on_reports_latest(tmp_path: Path) -> None:
    repo, results_dir, price_path = setup_multi_model_repo(tmp_path)
    readme = repo / "README.md"
    readme.write_text("# Demo Repo\n\n## 🧭 Quick Navigation\n\n- Link\n", encoding="utf-8")

    # Building into a non-latest directory must NOT modify README.md.
    build_report(
        repo_root=repo,
        results_dir=results_dir,
        price_file=price_path,
        output_dir=tmp_path / "other_out",
    )
    assert "BENCHMARK_HEADLINE_START" not in readme.read_text(encoding="utf-8")

    # Building into repo/reports/latest updates README.md cleanly without local paths.
    latest_dir = repo / "reports" / "latest"
    build_report(
        repo_root=repo,
        results_dir=results_dir,
        price_file=price_path,
        output_dir=latest_dir,
    )
    updated_readme = readme.read_text(encoding="utf-8")
    assert "<!-- BENCHMARK_HEADLINE_START -->" in updated_readme
    assert "<!-- BENCHMARK_HEADLINE_END -->" in updated_readme
    assert "Alpha OCR" in updated_readme
    assert str(tmp_path) not in updated_readme


def test_local_run_calls_build_report_and_collects_examples(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    summary = run_local(repo_root=REPO_ROOT, work_dir=work_dir)
    assert summary.report_called is True

    rep_dir = work_dir / "reports"
    data_path = rep_dir / "data.json"
    md_path = rep_dir / "report.md"
    assert data_path.is_file()
    assert md_path.is_file()
    assert (rep_dir / "charts" / "cost_vs_accuracy.svg").is_file()
    assert (rep_dir / "charts" / "speed_by_shape.svg").is_file()

    data = json.loads(data_path.read_text(encoding="utf-8"))
    assert data["accuracy_by_dataset"]["sample"]["results"][0]["overall"] == 100.0
    # sample has allow_output_redistribution=true & allow_image_redistribution=true.
    assert len(data["examples"]) >= 1
    assert all(ex["dataset"] == "sample" for ex in data["examples"])
    for ex in data["examples"]:
        if ex.get("image_path") is not None:
            assert not ex["image_path"].startswith("/")

    # CLI --help for report works cleanly.
    proc = subprocess.run(
        [sys.executable, "-m", "ocrbench.cli", "report", "--help"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "--price-file" in proc.stdout

    # Price file fixture remains usable directly.
    assert (CORE_FIXTURES / "pricing" / "gcp" / "2026-12-01.yaml").is_file()

    # python -m ocrbench.report exits cleanly with Error: on missing price file.
    err_proc = subprocess.run(
        [sys.executable, "-m", "ocrbench.report", "--repo-root", str(tmp_path)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert err_proc.returncode == 1
    assert err_proc.stderr.startswith("Error:")
    assert "Traceback" not in err_proc.stderr
