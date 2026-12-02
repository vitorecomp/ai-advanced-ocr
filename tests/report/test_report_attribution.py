"""Hermetic tests for dataset attribution on allow_output_redistribution datasets."""

import json
from pathlib import Path

from ocrbench.images import load_images_lock
from ocrbench.report import build_report
from tests.report.fixtures_helper import setup_multi_model_repo, write_accuracy_result


def _write_hf_open_out_dataset(repo: Path) -> None:
    hf_ds_dir = repo / "datasets" / "hf_open_out"
    hf_ds_dir.mkdir(parents=True, exist_ok=True)
    (hf_ds_dir / "dataset.yaml").write_text(
        """schema_version: 1
id: hf_open_out
name: HF Open Output Bench
wave: 1
kind: public
enabled: true
version: "2025.02"
license:
  spdx: ODC-BY-1.0
  name: Open Data Commons Attribution License v1.0
  allow_output_redistribution: true
  allow_image_redistribution: false
  url: https://huggingface.co/datasets/allenai/olmOCR-bench
source:
  type: huggingface
  url_or_repo: allenai/olmOCR-bench
  revision: rev1
  prepare_script: null
render:
  dpi: 200
  format: png
  color: rgb
page_count: 10
doc_types: [plain_text]
hashes:
  manifest_sha256: "4444444444444444444444444444444444444444444444444444444444444444"
scorer: omni_scorer
metrics:
  headline: overall
  higher_is_better: true
  fields: [overall]
feature_mapping: []
""",
        encoding="utf-8",
    )


def test_output_redistribution_attribution_in_data_json_and_report_md(tmp_path: Path) -> None:
    repo, results_dir, price_path = setup_multi_model_repo(tmp_path)
    lock = load_images_lock(repo / "images.lock.yaml")
    digest = lock.model_digest("alpha_ocr")
    _write_hf_open_out_dataset(repo)

    for ds_id, score in (("omnidocbench", 84.5), ("outputs_only", 91.0), ("hf_open_out", 88.0)):
        write_accuracy_result(
            results_dir,
            repo=repo,
            model_id="alpha_ocr",
            dataset_id=ds_id,
            overall=score,
            digest=digest,
        )

    out_dir = tmp_path / "out"
    data_path = build_report(
        repo_root=repo, results_dir=results_dir, price_file=price_path, output_dir=out_dir
    )
    data = json.loads(data_path.read_text(encoding="utf-8"))
    report_md = (out_dir / "report.md").read_text(encoding="utf-8")

    # accuracy_by_dataset carries attribution strictly for allow_output_redistribution=true.
    assert data["accuracy_by_dataset"]["omnidocbench"]["attribution"] is None
    hf_attr = data["accuracy_by_dataset"]["hf_open_out"]["attribution"]
    assert hf_attr == {
        "dataset": "hf_open_out",
        "dataset_name": "HF Open Output Bench",
        "license_spdx": "ODC-BY-1.0",
        "license_name": "Open Data Commons Attribution License v1.0",
        "license_url": "https://huggingface.co/datasets/allenai/olmOCR-bench",
        "source_url": "https://huggingface.co/datasets/allenai/olmOCR-bench",
    }
    oo_attr = data["accuracy_by_dataset"]["outputs_only"]["attribution"]
    assert oo_attr == {
        "dataset": "outputs_only",
        "dataset_name": "Outputs Only Set",
        "license_spdx": "CC-BY-4.0",
        "license_name": "CC BY",
        "license_url": "https://example.org/oo",
        "source_url": "https://example.org/oo",
    }

    # method.datasets carries attribution only for allow_output_redistribution=true.
    by_method_ds = {d["id"]: d for d in data["method"]["datasets"]}
    assert by_method_ds["omnidocbench"]["attribution"] is None
    assert by_method_ds["hf_open_out"]["attribution"] == hf_attr
    assert by_method_ds["outputs_only"]["attribution"] == oo_attr

    # models[*].raw_outputs carries attribution when publishable=true and None when false.
    alpha = next(m for m in data["models"] if m["id"] == "alpha_ocr")
    by_raw = {r["dataset"]: r for r in alpha["raw_outputs"]}
    assert by_raw["omnidocbench"]["publishable"] is False
    assert by_raw["omnidocbench"]["attribution"] is None
    assert by_raw["hf_open_out"]["publishable"] is True
    assert by_raw["hf_open_out"]["attribution"] == hf_attr
    assert by_raw["outputs_only"]["publishable"] is True
    assert by_raw["outputs_only"]["attribution"] == oo_attr

    # report.md renders attribution in Accuracy and Method sections.
    assert "Output attribution: **HF Open Output Bench**" in report_md
    assert "### Published Output Attribution" in report_md
    assert "Open Data Commons Attribution License v1.0" in report_md
    assert "https://huggingface.co/datasets/allenai/olmOCR-bench" in report_md
    assert "https://example.org/oo" in report_md
    assert "https://example.org/omni" not in report_md
