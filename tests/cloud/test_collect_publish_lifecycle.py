"""Hermetic tests for collect and publish stages."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from ocrbench.cloud import CloudToolError, run_stage
from ocrbench.errors import ValidationError
from ocrbench.fake import run_fake_model
from ocrbench.identity import (
    build_accuracy_identity,
    build_speed_identity,
    compute_test_key,
    result_path,
)
from ocrbench.images import load_images_lock
from ocrbench.manifests import (
    load_dataset_manifest,
    load_model_manifest,
    load_speed_set_manifest,
)
from ocrbench.results import load_result, validate_ledger, write_result
from ocrbench.shapes import load_shapes_config
from tests.cloud.fakes import (
    FakeCloudClient,
    FakePromptIO,
    add_private_dataset,
    setup_fake_repo,
    write_synthetic_dataset_files,
)


def _upload_test_outputs(
    client: FakeCloudClient,
    *,
    bucket: str,
    repo: Path,
    model_id: str,
    ds_dir: Path,
    ds_id: str,
    run_id: str,
    mode: str = "accuracy",
    tamper_meta: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    model = load_model_manifest(repo / "models" / model_id / "model.yaml")
    lock = load_images_lock(repo / "images.lock.yaml")
    shapes = load_shapes_config(repo / "infra" / "shapes.yaml")
    if mode == "speed":
        ss = load_speed_set_manifest(repo / "datasets" / "speed_set.yaml")
        ident = build_speed_identity(
            model, shapes.shapes["cpu16"], ss, image_digest=lock.model_digest(model.id)
        )
        in_dir = repo / "datasets" / ss.source_dataset
    else:
        ds = load_dataset_manifest(ds_dir / "dataset.yaml")
        ident = build_accuracy_identity(model, ds, image_digest=lock.model_digest(model.id))
        in_dir = ds_dir
    key = compute_test_key(ident)

    out_dir = repo / ".tmp_out" / f"{key}_{run_id}"
    out_dir.mkdir(parents=True, exist_ok=True)
    run_fake_model(mode=mode, input_dir=in_dir, output_dir=out_dir, model=model)
    if tamper_meta:
        meta_path = out_dir / "run_meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta.update(tamper_meta)
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    client.gs_rsync_upload(out_dir, f"gs://{bucket}/tests/{key}/outputs")
    client.gs_write_bytes(f"gs://{bucket}/tests/{key}/logs/container.log", b"ok\n")
    marker = {
        "test_key": key,
        "run_id": run_id,
        "attempt": 1,
        "status": "finished",
        "exit_code": 0,
        "finished_at": "2026-12-02T06:00:00Z",
        "machine_name": f"ocrbench-{run_id}-1",
        "zone": "us-central1-b",
        "shape": "cpu16",
        "machine_type": "c4-standard-16",
        "provisioning": "spot",
        "cpu_platform": "Intel",
        "gpu_model": None,
        "driver_version": None,
        "image_pull_seconds": 2.0,
        "weight_download_seconds": 1.0,
        "weights_source": "baked_in",
        "wall_seconds": 5.0,
        "failure_reason": None,
    }
    client.gs_write_bytes(
        f"gs://{bucket}/tests/{key}/DONE.json", json.dumps(marker).encode("utf-8")
    )
    return key, ident


@pytest.mark.parametrize(
    ("tamper", "err_match"),
    [
        ({"effective_settings": {"engine": "other"}}, "effective_settings"),
        ({"weights_resolved": [{"id": "fake_weights", "revision": "bad-rev"}]}, "weights_resolved"),
        ({"manifest_sha256": "f" * 64}, "manifest_sha256"),
    ],
)
def test_collect_rejects_run_meta_mismatch(
    tmp_path: Path, tamper: dict[str, Any], err_match: str
) -> None:
    repo = setup_fake_repo(tmp_path)
    client = FakeCloudClient()
    key, ident = _upload_test_outputs(
        client,
        bucket="example-work-bucket",
        repo=repo,
        model_id="fake_ocr",
        ds_dir=repo / "datasets" / "sample",
        ds_id="sample",
        run_id="20261202T060000Z_11112222",
        tamper_meta=tamper,
    )
    prompter = FakePromptIO()
    assert run_stage("collect", {"repo_root": repo, "client": client, "prompter": prompter}) == 0
    assert not result_path(repo / "results", ident, key).exists()
    assert len(prompter.warnings) == 1
    assert "Could not record the accuracy test of fake_ocr on sample" in prompter.warnings[0]
    assert err_match in prompter.warnings[0]
    assert any(m.endswith("not recorded=1 (see the warnings above)") for m in prompter.messages)
    # The raw files stay on this computer: the working bucket does not outlive the run.
    stage_dir = repo / ".bench_work" / "collect" / key
    assert (stage_dir / "outputs" / "run_meta.json").is_file()
    assert (stage_dir / "logs" / "container.log").read_bytes() == b"ok\n"
    assert json.loads((stage_dir / "marker.json").read_text())["test_key"] == key


def test_collect_records_the_other_tests_when_one_is_refused(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path, include_gpu_model=True)
    bucket = "example-work-bucket"

    class _FlakyDownloadClient(FakeCloudClient):
        """Fail the first download of each chosen prefix, as a dropped connection would."""

        def __init__(self) -> None:
            super().__init__()
            self.fail_once: set[str] = set()
            self.download_calls: list[str] = []

        def gs_rsync_download(self, gcs_uri: str, local_dir: Path) -> None:
            self.download_calls.append(gcs_uri)
            if gcs_uri in self.fail_once:
                self.fail_once.discard(gcs_uri)
                raise CloudToolError("Connection reset by peer\nsecond line of the tool output")
            super().gs_rsync_download(gcs_uri, local_dir)

    client = _FlakyDownloadClient()
    good_key, good_ident = _upload_test_outputs(
        client,
        bucket=bucket,
        repo=repo,
        model_id="fake_ocr",
        ds_dir=repo / "datasets" / "sample",
        ds_id="sample",
        run_id="20261202T060000Z_33334444",
    )
    bad_key, bad_ident = _upload_test_outputs(
        client,
        bucket=bucket,
        repo=repo,
        model_id="gpu_ocr",
        ds_dir=repo / "datasets" / "sample",
        ds_id="sample",
        run_id="20261202T060000Z_33334444",
        tamper_meta={"manifest_sha256": "f" * 64},
    )
    good_outputs = f"gs://{bucket}/tests/{good_key}/outputs"
    client.fail_once.add(good_outputs)

    prompter = FakePromptIO()
    assert run_stage("collect", {"repo_root": repo, "client": client, "prompter": prompter}) == 0

    good_record = result_path(repo / "results", good_ident, good_key)
    assert load_result(good_record, expected_key=good_key)["status"] == "finished"
    assert client.download_calls.count(good_outputs) == 2
    assert not result_path(repo / "results", bad_ident, bad_key).exists()
    assert len(prompter.warnings) == 1
    assert "Could not record the accuracy test of gpu_ocr on sample" in prompter.warnings[0]
    assert f"({bad_key[:12]})" in prompter.warnings[0]
    assert "manifest_sha256" in prompter.warnings[0]
    for key in (good_key, bad_key):
        stage_dir = repo / ".bench_work" / "collect" / key
        assert (stage_dir / "outputs" / "run_meta.json").is_file()
        assert json.loads((stage_dir / "marker.json").read_text())["test_key"] == key
    assert len(list((repo / "results" / "ledgers").glob("*.json"))) == 1
    assert prompter.messages[-1] == (
        "Collected 1 results, skipped 0 existing, ledgers=1, "
        "not recorded=1 (see the warnings above)"
    )

    # A second pass leaves the recorded test alone and reports the refused one again.
    prompter = FakePromptIO()
    assert run_stage("collect", {"repo_root": repo, "client": client, "prompter": prompter}) == 0
    assert prompter.messages[-1] == (
        "Collected 0 results, skipped 1 existing, ledgers=1, "
        "not recorded=1 (see the warnings above)"
    )


def _write_speed_set_from_sample(repo: Path) -> None:
    sample_manifest = json.loads((repo / "datasets" / "sample" / "manifest.json").read_text())
    (repo / "datasets" / "speed_set.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "version": "1",
                "source_dataset": "sample",
                "page_count": len(sample_manifest["pages"]),
                "pages": [
                    {
                        "page_id": p["page_id"],
                        "doc_type": p["doc_type"],
                        "rel_image_path": p["rel_image_path"],
                        "sha256": p["sha256"],
                    }
                    for p in sample_manifest["pages"]
                ],
            }
        )
    )


def _seed_prior_speed_result(repo: Path, spd_ident: dict[str, Any], spd_key: str) -> Path:
    spd_path = result_path(repo / "results", spd_ident, spd_key)
    write_result(
        spd_path,
        {
            "schema_version": 1,
            "test_key": spd_key,
            "identity": spd_ident,
            "kind": "speed",
            "status": "finished",
            "failure_reason": None,
            "model": "fake_ocr",
            "model_version": "0.1.0",
            "weights_revisions": spd_ident["weights_revisions"],
            "image_digest": spd_ident["image_digest"],
            "harness_version": "1",
            "created_at": "2026-12-01T00:00:00Z",
            "run_id": "20261201T000000Z_00000000",
            "execution": {
                "shape": "cpu16",
                "machine_type": "c4-standard-16",
                "provisioning": "spot",
            },
            "shape": "cpu16",
            "speed_set_version": "1",
            "best_pages_in_flight": 1,
            "startup": {"total_seconds": 1.0},
            "sweep": [],
            "passes": [],
            "summary": {
                "valid": True,
                "pages_per_second_median": 0.5,
                "pages_per_second_min": 0.5,
                "pages_per_second_max": 0.5,
                "latency_p1_median_seconds": 2.0,
                "latency_p1_p95_seconds": 2.1,
            },
        },
    )
    return spd_path


def test_collect_archives_duplicate_check_private_routing_and_ledger(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    priv_dir = add_private_dataset(repo, tmp_path, "internal_docs")
    _write_speed_set_from_sample(repo)

    client = FakeCloudClient()
    pub_key, pub_ident = _upload_test_outputs(
        client,
        bucket="example-work-bucket",
        repo=repo,
        model_id="fake_ocr",
        ds_dir=repo / "datasets" / "sample",
        ds_id="sample",
        run_id="20261202T060000Z_aaaaaaaa",
    )
    priv_key, priv_ident = _upload_test_outputs(
        client,
        bucket="example-work-bucket",
        repo=repo,
        model_id="fake_ocr",
        ds_dir=priv_dir,
        ds_id="internal_docs",
        run_id="20261202T060000Z_aaaaaaaa",
    )
    spd_key, spd_ident = _upload_test_outputs(
        client,
        bucket="example-work-bucket",
        repo=repo,
        model_id="fake_ocr",
        ds_dir=repo / "datasets" / "sample",
        ds_id="sample",
        run_id="20261202T060000Z_aaaaaaaa",
        mode="speed",
    )
    spd_path = _seed_prior_speed_result(repo, spd_ident, spd_key)

    prompter = FakePromptIO()
    rc = run_stage("collect", {"repo_root": repo, "client": client, "prompter": prompter})
    assert rc == 0

    assert result_path(repo / "results", pub_ident, pub_key).is_file()
    assert result_path(repo / "results", priv_ident, priv_key, is_private=True).is_file()
    assert not result_path(repo / "results", priv_ident, priv_key, is_private=False).exists()
    assert (
        repo / ".bench_work" / "archives" / f"fake_ocr__sample__{pub_key[:12]}.tar.gz"
    ).is_file()

    assert load_result(spd_path)["run_id"] == "20261201T000000Z_00000000"
    assert any("diverges" in w for w in prompter.warnings)

    ledger_path = repo / "results" / "ledgers" / "20261202T060000Z_aaaaaaaa.json"
    ledger = validate_ledger(json.loads(ledger_path.read_text(encoding="utf-8")))
    assert ledger["tests_completed"] == 3
    assert "example-project" not in ledger_path.read_text(encoding="utf-8")


def _write_restricted_dataset(repo: Path) -> Path:
    rest_dir = repo / "datasets" / "restricted_ds"
    rest_sha = write_synthetic_dataset_files(rest_dir, ds_id="restricted_ds", count=2)
    (rest_dir / "dataset.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "id": "restricted_ds",
                "name": "Restricted",
                "wave": 1,
                "kind": "public",
                "enabled": True,
                "version": "1",
                "license": {
                    "spdx": "CC-BY-NC-4.0",
                    "name": "Non-Redist",
                    "allow_output_redistribution": False,
                    "allow_image_redistribution": False,
                    "url": "",
                },
                "source": {"type": "local", "url_or_repo": "", "revision": "1"},
                "render": {"dpi": 150, "format": "png", "color": "rgb"},
                "page_count": 2,
                "doc_types": ["plain_text"],
                "hashes": {"manifest_sha256": rest_sha},
                "scorer": "local_exact",
                "metrics": {"headline": "normalized_similarity", "higher_is_better": True},
            },
            sort_keys=False,
        )
    )
    return rest_dir


def test_publish_excludes_private_and_non_redistributable_and_push_flag(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    priv_dir = add_private_dataset(repo, tmp_path, "internal_docs")
    rest_dir = _write_restricted_dataset(repo)

    client = FakeCloudClient(git_dirty=["M  unrelated.txt", "M  results/tests/accuracy/fake.json"])
    pub_key, _ = _upload_test_outputs(
        client,
        bucket="example-work-bucket",
        repo=repo,
        model_id="fake_ocr",
        ds_dir=repo / "datasets" / "sample",
        ds_id="sample",
        run_id="20261202T070000Z_bbbbcccc",
    )
    rest_key, _ = _upload_test_outputs(
        client,
        bucket="example-work-bucket",
        repo=repo,
        model_id="fake_ocr",
        ds_dir=rest_dir,
        ds_id="restricted_ds",
        run_id="20261202T070000Z_bbbbcccc",
    )
    _upload_test_outputs(
        client,
        bucket="example-work-bucket",
        repo=repo,
        model_id="fake_ocr",
        ds_dir=priv_dir,
        ds_id="internal_docs",
        run_id="20261202T070000Z_bbbbcccc",
    )
    assert run_stage("collect", {"repo_root": repo, "client": client}) == 0

    rc = run_stage(
        "publish",
        {
            "repo_root": repo,
            "client": client,
            "release_tag": "results-2026-12-02",
            "push": False,
        },
    )
    assert rc == 0
    uploaded = [p.name for p in client.releases["results-2026-12-02"]]
    assert uploaded == [f"fake_ocr__sample__{pub_key[:12]}.tar.gz"]
    assert client.git_pushed == 0
    assert len(client.git_commits) == 1
    assert client.git_commit_paths[0] is not None
    assert not any("private" in p.relative_to(repo).as_posix() for p in client.git_staged)
    assert not any("unrelated" in str(p) for p in client.git_commit_paths[0])

    # Path traversal in raw_outputs.archive_name is rejected on publish.
    pub_res_path = (
        repo / "results" / "tests" / "accuracy" / f"fake_ocr__sample__{pub_key[:12]}.json"
    )
    tampered_pub = load_result(pub_res_path)
    tampered_pub["raw_outputs"]["archive_name"] = "../../etc/passwd"
    write_result(pub_res_path, tampered_pub)
    with pytest.raises(ValidationError, match="Unsafe archive_name"):
        run_stage(
            "publish",
            {"repo_root": repo, "client": client, "release_tag": "results-2026-12-02"},
        )
    tampered_pub["raw_outputs"]["archive_name"] = f"fake_ocr__sample__{pub_key[:12]}.tar.gz"
    write_result(pub_res_path, tampered_pub)

    rest_res = load_result(
        repo / "results" / "tests" / "accuracy" / f"fake_ocr__restricted_ds__{rest_key[:12]}.json"
    )
    assert rest_res["raw_outputs"]["publishable"] is False
    assert rest_res["raw_outputs"]["archive_tag"] is None

    # Explicit --push triggers git push.
    assert (
        run_stage(
            "publish",
            {
                "repo_root": repo,
                "client": client,
                "release_tag": "results-2026-12-02",
                "push": True,
            },
        )
        == 0
    )
    assert client.git_pushed == 1
