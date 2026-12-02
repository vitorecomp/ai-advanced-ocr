"""Hermetic tests for Decision 3 dataset attribution in stage_publish release notes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from ocrbench.cloud import run_stage
from ocrbench.fake import run_fake_model
from ocrbench.identity import build_accuracy_identity, compute_test_key
from ocrbench.images import load_images_lock
from ocrbench.manifests import load_dataset_manifest, load_model_manifest
from ocrbench.results import load_result
from tests.cloud.fakes import (
    FakeCloudClient,
    add_private_dataset,
    setup_fake_repo,
    write_synthetic_dataset_files,
)


def _add_dataset(
    repo: Path,
    *,
    ds_id: str,
    name: str,
    version: str,
    spdx: str,
    lic_name: str,
    lic_url: str,
    src_type: str,
    url_or_repo: str,
    allow_output_redistribution: bool,
) -> Path:
    ds_dir = repo / "datasets" / ds_id
    m_sha = write_synthetic_dataset_files(ds_dir, ds_id=ds_id, count=2)
    payload: dict[str, Any] = {
        "schema_version": 1,
        "id": ds_id,
        "name": name,
        "wave": 1,
        "kind": "public",
        "enabled": True,
        "version": version,
        "license": {
            "spdx": spdx,
            "name": lic_name,
            "allow_output_redistribution": allow_output_redistribution,
            "allow_image_redistribution": False,
            "url": lic_url,
        },
        "source": {"type": src_type, "url_or_repo": url_or_repo, "revision": "1"},
        "render": {"dpi": 200, "format": "png", "color": "rgb"},
        "page_count": 2,
        "doc_types": ["plain_text"],
        "hashes": {"manifest_sha256": m_sha},
        "scorer": "local_exact",
        "metrics": {"headline": "overall", "higher_is_better": True},
    }
    (ds_dir / "dataset.yaml").write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return ds_dir


def _seed_done_dataset(
    client: FakeCloudClient,
    *,
    repo: Path,
    ds_dir: Path,
    run_id: str,
) -> tuple[str, Path]:
    model = load_model_manifest(repo / "models" / "fake_ocr" / "model.yaml")
    ds = load_dataset_manifest(ds_dir / "dataset.yaml")
    lock = load_images_lock(repo / "images.lock.yaml")
    ident = build_accuracy_identity(model, ds, image_digest=lock.model_digest(model.id))
    key = compute_test_key(ident)
    out_dir = repo / ".tmp_out" / f"{ds.id}_{key[:8]}"
    out_dir.mkdir(parents=True, exist_ok=True)
    run_fake_model(mode="accuracy", input_dir=ds_dir, output_dir=out_dir, model=model)
    client.gs_rsync_upload(out_dir, f"gs://example-work-bucket/tests/{key}/outputs")
    client.gs_write_bytes(
        f"gs://example-work-bucket/tests/{key}/DONE.json",
        json.dumps(
            {
                "test_key": key,
                "run_id": run_id,
                "attempt": 1,
                "status": "finished",
                "exit_code": 0,
                "finished_at": "2026-12-02T07:00:00Z",
                "machine_name": "ocrbench-pub-1",
                "zone": "us-central1-b",
                "shape": "cpu16",
                "machine_type": "c4-standard-16",
                "provisioning": "spot",
                "wall_seconds": 4.0,
                "failure_reason": None,
            }
        ).encode("utf-8"),
    )
    res_file = repo / "results" / "tests" / "accuracy" / f"fake_ocr__{ds.id}__{key[:12]}.json"
    return key, res_file


def test_publish_release_notes_include_redistributable_attribution_only(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    priv_dir = add_private_dataset(repo, tmp_path, "internal_docs")
    olm_dir = _add_dataset(
        repo,
        ds_id="olmocr_bench",
        name="olmOCR-bench",
        version="2025.02",
        spdx="ODC-BY-1.0",
        lic_name="Open Data Commons Attribution License v1.0",
        lic_url="https://huggingface.co/datasets/allenai/olmOCR-bench",
        src_type="huggingface",
        url_or_repo="allenai/olmOCR-bench",
        allow_output_redistribution=True,
    )
    bre_dir = _add_dataset(
        repo,
        ds_id="bressay",
        name="BRESSAY Handwritten Essays",
        version="zenodo_11637681",
        spdx="CC-BY-4.0",
        lic_name="CC BY 4.0",
        lic_url="https://zenodo.org/records/11637681",
        src_type="zenodo",
        url_or_repo="https://zenodo.org/records/11637681",
        allow_output_redistribution=True,
    )
    omni_dir = _add_dataset(
        repo,
        ds_id="omnidocbench",
        name="OmniDocBench",
        version="v1.6_full",
        spdx="CC-BY-4.0",
        lic_name="CC BY 4.0",
        lic_url="https://huggingface.co/datasets/opendatalab/OmniDocBench",
        src_type="huggingface",
        url_or_repo="opendatalab/OmniDocBench",
        allow_output_redistribution=False,
    )
    pt_dir = _add_dataset(
        repo,
        ds_id="portuguese",
        name="Portuguese Historical Corpus",
        version="v1",
        spdx="CC-BY-NC-4.0",
        lic_name="CC BY-NC 4.0",
        lic_url="https://example.org/pt-license",
        src_type="url",
        url_or_repo="https://example.org/pt-corpus",
        allow_output_redistribution=False,
    )

    client = FakeCloudClient()
    run_id = "20261202T070000Z_attr1234"
    olm_key, olm_res = _seed_done_dataset(client, repo=repo, ds_dir=olm_dir, run_id=run_id)
    bre_key, _ = _seed_done_dataset(client, repo=repo, ds_dir=bre_dir, run_id=run_id)
    smp_key, _ = _seed_done_dataset(
        client, repo=repo, ds_dir=repo / "datasets" / "sample", run_id=run_id
    )
    _seed_done_dataset(client, repo=repo, ds_dir=omni_dir, run_id=run_id)
    _seed_done_dataset(client, repo=repo, ds_dir=pt_dir, run_id=run_id)
    _seed_done_dataset(client, repo=repo, ds_dir=priv_dir, run_id=run_id)

    assert run_stage("collect", {"repo_root": repo, "client": client}) == 0
    assert (
        run_stage(
            "publish",
            {"repo_root": repo, "client": client, "release_tag": "results-2026-12-02"},
        )
        == 0
    )

    uploaded = sorted(p.name for p in client.releases["results-2026-12-02"])
    assert uploaded == sorted(
        [
            f"fake_ocr__bressay__{bre_key[:12]}.tar.gz",
            f"fake_ocr__olmocr_bench__{olm_key[:12]}.tar.gz",
            f"fake_ocr__sample__{smp_key[:12]}.tar.gz",
        ]
    )

    notes = client.release_notes["results-2026-12-02"]
    assert "olmOCR-bench" in notes
    assert "ODC-BY-1.0" in notes
    assert "https://huggingface.co/datasets/allenai/olmOCR-bench" in notes
    assert "BRESSAY Handwritten Essays" in notes
    assert "CC-BY-4.0" in notes
    assert "https://zenodo.org/records/11637681" in notes
    assert "Sample" in notes

    assert "omnidocbench" not in notes.lower()
    assert "portuguese" not in notes.lower()
    assert "internal_docs" not in notes.lower()

    raw_out = load_result(olm_res)["raw_outputs"]
    assert set(raw_out) == {"archive_name", "archive_sha256", "archive_tag", "publishable"}
    assert raw_out["archive_tag"] == "results-2026-12-02"
    assert raw_out["publishable"] is True
