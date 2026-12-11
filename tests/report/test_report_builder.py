"""Hermetic tests for canonical data.json generation, exclusions, costs, and validation gate."""

import json
from pathlib import Path

import pytest

from ocrbench.cost import cost_per_1k_pages, job_cost_usd
from ocrbench.identity import build_probe_identity, compute_test_key, result_path
from ocrbench.images import load_images_lock
from ocrbench.manifests import load_dataset_manifest, load_model_manifest
from ocrbench.pricing import load_price_file
from ocrbench.report import build_report
from ocrbench.report.validity import ACCURACY_MAX_FAILED_PAGE_RATIO, is_accuracy_valid
from ocrbench.results import write_result
from ocrbench.site import build_site
from tests.report.fixtures_helper import (
    CORE_FIXTURES,
    setup_multi_model_repo,
    write_accuracy_result,
    write_speed_result,
)


def test_private_and_non_redistributable_exclusions(tmp_path: Path) -> None:
    repo, results_dir, price_path = setup_multi_model_repo(tmp_path)
    lock = load_images_lock(repo / "images.lock.yaml")
    digest = lock.model_digest("alpha_ocr")

    for ds_id, score in (("omnidocbench", 84.5), ("open_sample", 95.0), ("outputs_only", 91.0)):
        write_accuracy_result(
            results_dir,
            repo=repo,
            model_id="alpha_ocr",
            dataset_id=ds_id,
            overall=score,
            digest=digest,
        )

    priv_dir = results_dir / "private" / "secret_ds"
    priv_dir.mkdir(parents=True, exist_ok=True)
    (priv_dir / "alpha_ocr__secret_ds__000000000000.json").write_text(
        json.dumps({"dataset": "secret_ds", "model": "alpha_ocr", "secret_marker": "DO_NOT_LEAK"}),
        encoding="utf-8",
    )

    examples_dir = results_dir / "examples"
    examples_dir.mkdir(parents=True, exist_ok=True)
    (examples_dir / "all_examples.json").write_text(
        json.dumps(
            [
                {
                    "dataset": "secret_ds",
                    "page_id": "p1",
                    "model": "alpha_ocr",
                    "ground_truth": "PRIVATE_TEXT",
                    "prediction": "PRIVATE_PRED",
                },
                {
                    "dataset": "omnidocbench",
                    "page_id": "p1",
                    "model": "alpha_ocr",
                    "ground_truth": "OMNI_GT",
                    "prediction": "OMNI_PRED",
                },
                {
                    "dataset": "outputs_only",
                    "page_id": "p1",
                    "model": "alpha_ocr",
                    "ground_truth": "OO_GT",
                    "prediction": "OO_PRED",
                },
                {
                    "dataset": "open_sample",
                    "page_id": "p1",
                    "doc_type": "plain_text",
                    "model": "alpha_ocr",
                    "ground_truth": "OPEN_GT",
                    "prediction": "<script>alert('xss')</script>\n```\nfence",
                },
            ]
        ),
        encoding="utf-8",
    )

    data_path = build_report(
        repo_root=repo, results_dir=results_dir, price_file=price_path, output_dir=tmp_path / "out"
    )
    raw_text = data_path.read_text(encoding="utf-8")
    data = json.loads(raw_text)

    for forbidden in ("secret_ds", "DO_NOT_LEAK", "PRIVATE_TEXT", "OMNI_GT", "OO_GT"):
        assert forbidden not in raw_text

    assert len(data["examples"]) == 1
    assert data["examples"][0]["dataset"] == "open_sample"
    assert "<script>alert('xss')</script>" in data["examples"][0]["prediction"]

    alpha = next(m for m in data["models"] if m["id"] == "alpha_ocr")
    by_ds = {r["dataset"]: r for r in alpha["raw_outputs"]}
    assert by_ds["omnidocbench"]["publishable"] is False
    assert by_ds["omnidocbench"]["archive_name"] is None
    assert by_ds["outputs_only"]["publishable"] is True
    assert by_ds["open_sample"]["publishable"] is True


def test_cost_math_all_tiers_regions_and_cheapest_shape(tmp_path: Path) -> None:
    repo, results_dir, price_path = setup_multi_model_repo(tmp_path)
    lock = load_images_lock(repo / "images.lock.yaml")
    pf = load_price_file(price_path)

    write_speed_result(
        results_dir,
        repo=repo,
        model_id="alpha_ocr",
        shape_id="l4",
        digest=lock.model_digest("alpha_ocr"),
        pps=2.0,
        startup_seconds=60.0,
    )
    write_speed_result(
        results_dir,
        repo=repo,
        model_id="alpha_ocr",
        shape_id="rtxpro6000",
        digest=lock.model_digest("alpha_ocr"),
        pps=4.0,
        startup_seconds=90.0,
        cpu_bound=True,
    )
    write_speed_result(
        results_dir,
        repo=repo,
        model_id="beta_ocr",
        shape_id="cpu16",
        digest=lock.model_digest("beta_ocr"),
        pps=1.0,
        startup_seconds=10.0,
        valid=False,
    )

    data_path = build_report(
        repo_root=repo, results_dir=results_dir, price_file=price_path, output_dir=tmp_path / "out"
    )
    data = json.loads(data_path.read_text(encoding="utf-8"))

    assert data["price_region"] == "us-central1"
    assert set(data["available_regions"]) == {"us-central1", "southamerica-east1"}

    matrix = {(r["model"], r["shape"]): r for r in data["speed_cost_matrix"]}
    l4_row = matrix[("alpha_ocr", "l4")]
    for tier in ("on_demand", "flex_start", "spot", "cud_1y", "cud_3y"):
        hourly = pf.get_hourly_usd("l4", region="us-central1", tier=tier)
        assert hourly is not None
        assert l4_row["cost_per_1k_pages_usd"][tier] == pytest.approx(
            round(cost_per_1k_pages(hourly, 2.0), 4)
        )
        assert l4_row["job_costs_usd"]["10000"][tier] == pytest.approx(
            round(job_cost_usd(hourly, 2.0, 10000, 60.0), 4)
        )

    assert l4_row["by_region"]["southamerica-east1"]["available"] is False
    assert l4_row["by_region"]["southamerica-east1"]["cost_per_1k_pages_usd"]["on_demand"] is None
    rtx_row = matrix[("alpha_ocr", "rtxpro6000")]
    assert rtx_row["cpu_bound"] is True
    sa_spot = pf.get_hourly_usd("rtxpro6000", region="southamerica-east1", tier="spot")
    assert sa_spot is not None
    assert rtx_row["by_region"]["southamerica-east1"]["cost_per_1k_pages_usd"]["spot"] == (
        pytest.approx(round(cost_per_1k_pages(sa_spot, 4.0), 4))
    )

    assert matrix[("beta_ocr", "cpu16")]["cost_per_1k_pages_usd"]["on_demand"] is None
    alpha = next(m for m in data["models"] if m["id"] == "alpha_ocr")
    assert alpha["headline"]["shape"] == "l4"


def test_validation_gate_partial_coverage_features_and_robustness(tmp_path: Path) -> None:
    repo, results_dir, price_path = setup_multi_model_repo(tmp_path)
    lock = load_images_lock(repo / "images.lock.yaml")

    write_accuracy_result(
        results_dir,
        repo=repo,
        model_id="alpha_ocr",
        dataset_id="omnidocbench",
        overall=84.2,
        digest=lock.model_digest("alpha_ocr"),
        failed_pages=1,
        cutoff_pages=1,
        total_pages=200,
    )
    alpha_model = load_model_manifest(repo / "models" / "alpha_ocr" / "model.yaml")
    probe_ds = load_dataset_manifest(repo / "datasets" / "open_sample" / "dataset.yaml")
    probe_ident = build_probe_identity(
        alpha_model, probe_ds, image_digest=lock.model_digest("alpha_ocr")
    )
    probe_key = compute_test_key(probe_ident)
    write_result(
        result_path(results_dir, probe_ident, probe_key),
        {
            "schema_version": 1,
            "test_key": probe_key,
            "identity": probe_ident,
            "kind": "probe",
            "status": "finished",
            "failure_reason": None,
            "model": "alpha_ocr",
            "model_version": "1.0.0",
            "weights_revisions": alpha_model.weights_revisions,
            "image_digest": lock.model_digest("alpha_ocr"),
            "harness_version": "1",
            "created_at": "2026-12-02T05:15:00Z",
            "run_id": "20261202T051500Z_abc12345",
            "execution": {"shape": "l4", "machine_type": "g2-standard-8", "provisioning": "spot"},
            "probe_set_version": "1",
            "pages": {"total": 2, "succeeded": 2, "failed": 0},
            "timings_summary": {"total_inference_seconds": 1.2},
            "checks": {
                "bounding_boxes": {
                    "declared": "yes",
                    "probe_status": "confirmed",
                    "scripted_passed": True,
                    "evidence": ["https://example.org/probe"],
                    "notes": "Confirmed",
                }
            },
        },
    )

    data_1 = json.loads(
        build_report(
            repo_root=repo,
            results_dir=results_dir,
            price_file=price_path,
            output_dir=tmp_path / "out_partial",
        ).read_text(encoding="utf-8")
    )
    assert data_1["coverage"]["is_partial"] is True
    assert data_1["coverage"]["models_total"] == 2
    assert data_1["validation_gate"]["passed"] is False

    write_accuracy_result(
        results_dir,
        repo=repo,
        model_id="beta_ocr",
        dataset_id="omnidocbench",
        overall=78.0,
        digest=lock.model_digest("beta_ocr"),
    )
    data_2 = json.loads(
        build_report(
            repo_root=repo,
            results_dir=results_dir,
            price_file=price_path,
            output_dir=tmp_path / "out_gate_pass",
        ).read_text(encoding="utf-8")
    )
    assert data_2["validation_gate"]["passed"] is True
    assert len(data_2["validation_gate"]["checks"]) == 2

    for row in data_2["features"]["rows"]:
        for cell in row["cells"].values():
            assert cell["provenance"] in ("measured", "declared")
    assert "joined per document" in data_2["features"]["caveat"]

    rob = {(r["model"], r["test_kind"], r["target"]): r for r in data_2["robustness"]}
    alpha_rob = rob[("alpha_ocr", "accuracy", "omnidocbench")]
    assert alpha_rob["pages_failed"] == 1
    assert alpha_rob["pages_cutoff"] == 1
    assert alpha_rob["failed_rate"] == pytest.approx(0.005)


def test_fallback_to_core_fixtures_when_repo_manifests_absent(tmp_path: Path) -> None:
    """When models/, datasets/, and infra/shapes.yaml are missing, fall back cleanly."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    results_dir = tmp_path / "empty_results"
    results_dir.mkdir()
    price_file = CORE_FIXTURES / "pricing" / "gcp" / "2026-12-01.yaml"

    data_path = build_report(
        repo_root=repo_root,
        results_dir=results_dir,
        price_file=price_file,
        output_dir=tmp_path / "out",
    )
    data = json.loads(data_path.read_text(encoding="utf-8"))
    expected_keys = {
        "schema_version",
        "generated_at",
        "results_date",
        "price_date",
        "price_region",
        "available_regions",
        "coverage",
        "validation_gate",
        "models",
        "speed_cost_matrix",
        "accuracy_by_dataset",
        "features",
        "robustness",
        "examples",
        "method",
    }
    assert expected_keys.issubset(set(data.keys()))
    assert data["price_date"] == "2026-12-01"


def test_validation_gate_version_mismatch_non_omnidoc_and_method_fields(tmp_path: Path) -> None:
    repo, results_dir, price_path = setup_multi_model_repo(tmp_path)
    lock = load_images_lock(repo / "images.lock.yaml")

    # Replace published_scores with mismatched omnidocbench version ("1.5" vs "1.6")
    # and matching non-OmniDocBench datasets ("open_sample", "outputs_only").
    for model_id, score in (("alpha_ocr", 84.5), ("beta_ocr", 78.5)):
        mpath = repo / "models" / model_id / "model.yaml"
        text = mpath.read_text(encoding="utf-8")
        text = text.replace('version: "1.6"', 'version: "1.5"')
        text += (
            f'  - dataset: open_sample\n    version: "1"\n    metric: overall\n    value: {score}\n'
        )
        mpath.write_text(text, encoding="utf-8")

        write_accuracy_result(
            results_dir,
            repo=repo,
            model_id=model_id,
            dataset_id="omnidocbench",
            overall=score,
            digest=lock.model_digest(model_id),
        )
        write_accuracy_result(
            results_dir,
            repo=repo,
            model_id=model_id,
            dataset_id="open_sample",
            overall=score,
            digest=lock.model_digest(model_id),
        )

    examples_dir = results_dir / "examples"
    examples_dir.mkdir(parents=True, exist_ok=True)
    (examples_dir / "paths.json").write_text(
        json.dumps(
            [
                {
                    "dataset": "open_sample",
                    "page_id": "p1",
                    "model": "alpha_ocr",
                    "ground_truth": "gt",
                    "prediction": "pred",
                    "image_path": "../../etc/passwd",
                },
                {
                    "dataset": "open_sample",
                    "page_id": "p2",
                    "model": "alpha_ocr",
                    "ground_truth": "gt",
                    "prediction": "pred",
                    "image_path": "datasets/open_sample/pages/p2.png",
                },
            ]
        ),
        encoding="utf-8",
    )

    data = json.loads(
        build_report(
            repo_root=repo,
            results_dir=results_dir,
            price_file=price_path,
            output_dir=tmp_path / "out",
        ).read_text(encoding="utf-8")
    )

    # Mismatched 1.5 vs 1.6 must be skipped, and open_sample alone cannot pass the gate.
    assert data["validation_gate"]["passed"] is False
    assert all(c["dataset"] != "omnidocbench" for c in data["validation_gate"]["checks"])
    assert len(data["validation_gate"]["checks"]) == 2

    # Method includes gpu_summary and dataset headline_metric for site compatibility.
    assert data["method"]["shapes"]["l4"]["gpu_summary"] == "1x nvidia-l4 (24 GB)"
    assert data["method"]["shapes"]["cpu16"]["gpu_summary"] is None
    assert all("headline_metric" in d for d in data["method"]["datasets"])

    # Traversal image_path rejected while clean relative path preserved.
    by_page = {ex["page_id"]: ex["image_path"] for ex in data["examples"]}
    assert by_page["p1"] is None
    assert by_page["p2"] == "datasets/open_sample/pages/p2.png"


def test_invalid_accuracy_results_marked_and_excluded(tmp_path: Path) -> None:
    """Accuracy results with >1% failed pages are marked invalid and excluded from summaries."""
    assert ACCURACY_MAX_FAILED_PAGE_RATIO == 0.01
    assert is_accuracy_valid("finished", {"total": 100, "failed": 1}) is True
    assert is_accuracy_valid("finished", {"total": 100, "failed": 2}) is False
    assert is_accuracy_valid("failed_permanent", {"total": 100, "failed": 0}) is False

    repo, results_dir, price_path = setup_multi_model_repo(tmp_path)
    lock = load_images_lock(repo / "images.lock.yaml")
    alpha_digest = lock.model_digest("alpha_ocr")
    beta_digest = lock.model_digest("beta_ocr")

    # alpha_ocr has a higher raw score (99.0) but 50% failed pages -> invalid.
    write_accuracy_result(
        results_dir,
        repo=repo,
        model_id="alpha_ocr",
        dataset_id="omnidocbench",
        overall=99.0,
        digest=alpha_digest,
        failed_pages=50,
        total_pages=100,
    )
    # beta_ocr has exactly 1% failed pages -> valid.
    write_accuracy_result(
        results_dir,
        repo=repo,
        model_id="beta_ocr",
        dataset_id="omnidocbench",
        overall=78.0,
        digest=beta_digest,
        failed_pages=1,
        total_pages=100,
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
        model_id="beta_ocr",
        shape_id="cpu16",
        digest=beta_digest,
        pps=2.0,
        startup_seconds=10.0,
    )

    out_dir = tmp_path / "report_out"
    data_path = build_report(
        repo_root=repo,
        results_dir=results_dir,
        price_file=price_path,
        output_dir=out_dir,
    )
    data = json.loads(data_path.read_text(encoding="utf-8"))

    # Row is kept, marked invalid, and ranked AFTER valid beta_ocr despite higher raw score.
    omni_rows = data["accuracy_by_dataset"]["omnidocbench"]["results"]
    assert [r["model"] for r in omni_rows] == ["beta_ocr", "alpha_ocr"]
    assert omni_rows[0]["valid"] is True
    assert omni_rows[1]["valid"] is False
    assert omni_rows[1]["failed_rate"] == pytest.approx(0.5)

    # Excluded from headline accuracy, validation gate, chart, and feature table.
    by_model = {m["id"]: m for m in data["models"]}
    assert by_model["alpha_ocr"]["headline"]["accuracy_score"] is None
    assert by_model["alpha_ocr"]["headline"]["accuracy_dataset"] is None
    assert by_model["beta_ocr"]["headline"]["accuracy_score"] == 78.0
    assert [c["model"] for c in data["validation_gate"]["checks"]] == ["beta_ocr"]

    feat_by_model = {r["model"]: r["cells"] for r in data["features"]["rows"]}
    assert feat_by_model["alpha_ocr"]["tables"]["value"] is None
    assert feat_by_model["alpha_ocr"]["formulas"]["value"] is None
    assert feat_by_model["beta_ocr"]["tables"]["value"] == 76.0

    chart_svg = (out_dir / "charts" / "cost_vs_accuracy.svg").read_text(encoding="utf-8")
    assert "Beta OCR" in chart_svg
    assert "Alpha OCR" not in chart_svg

    report_md = (out_dir / "report.md").read_text(encoding="utf-8")
    assert "finished (invalid: 50.0% failed)" in report_md

    # Website renders invalid badge, omits invalid score from overview/features/doc-type, flags CSV.
    site_dir = Path(__file__).resolve().parent.parent.parent / "site"
    site_out = build_site(data_json_path=data_path, site_dir=site_dir, output_dir=tmp_path / "site")
    accuracy_html = (site_out / "accuracy.html").read_text(encoding="utf-8")
    assert "invalid: 50.0% failed" in accuracy_html
    model_html = (site_out / "models" / "alpha_ocr.html").read_text(encoding="utf-8")
    assert "invalid: 50.0% failed" in model_html
    csv_text = (site_out / "results.csv").read_text(encoding="utf-8")
    assert "finished (invalid: 50.0% failed)" in csv_text
