"""Hermetic regression tests for external-mutation, archive, probe, and TF guards."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
import yaml

from ocrbench.cloud import CloudToolError, run_stage
from ocrbench.cloud.context import build_context
from ocrbench.cloud.jobs import lookup_templates, template_ref
from ocrbench.cloud.payloads import pack_archive
from ocrbench.errors import ConfigError
from ocrbench.fake import make_synthetic_png, sha256_file
from ocrbench.identity import (
    build_accuracy_identity,
    build_probe_identity,
    compute_test_key,
    result_path,
)
from ocrbench.images import load_images_lock
from ocrbench.manifests import canonical_pages_sha256, load_dataset_manifest, load_model_manifest
from ocrbench.results import load_result, write_result
from tests.cloud.fakes import FakeCloudClient, FakePromptIO, setup_fake_repo


class _StrictRsyncFakeClient(FakeCloudClient):
    """Fail if gs_rsync_download is invoked on a prefix with zero objects."""

    def gs_rsync_download(self, gcs_uri: str, local_dir: Path) -> None:
        if not self.gs_list(gcs_uri):
            raise CloudToolError(f"Empty GCS prefix for rsync: {gcs_uri}")
        super().gs_rsync_download(gcs_uri, local_dir)


def _seed_marker(
    client: FakeCloudClient,
    *,
    bucket: str,
    test_key: str,
    run_id: str,
    status: str,
) -> None:
    marker_name = "DONE.json" if status == "finished" else "FAILED_PERMANENT.json"
    marker = {
        "test_key": test_key,
        "run_id": run_id,
        "attempt": 1,
        "status": status,
        "exit_code": 0 if status == "finished" else 2,
        "finished_at": "2026-12-02T06:00:00Z",
        "machine_name": "ocrbench-test-1",
        "zone": "us-central1-b",
        "shape": "cpu16",
        "machine_type": "c4-standard-16",
        "provisioning": "spot",
        "wall_seconds": 5.0,
        "failure_reason": (
            {"category": "oom", "message": "Killed", "detail": ""}
            if status == "failed_permanent"
            else None
        ),
    }
    client.gs_write_bytes(
        f"gs://{bucket}/tests/{test_key}/{marker_name}",
        json.dumps(marker).encode("utf-8"),
    )


def test_collect_failed_permanent_skips_empty_rsync_while_finished_requires_meta(
    tmp_path: Path,
) -> None:
    repo = setup_fake_repo(tmp_path)
    model = load_model_manifest(repo / "models" / "fake_ocr" / "model.yaml")
    ds = load_dataset_manifest(repo / "datasets" / "sample" / "dataset.yaml")
    lock = load_images_lock(repo / "images.lock.yaml")
    ident = build_accuracy_identity(model, ds, image_digest=lock.model_digest(model.id))
    key = compute_test_key(ident)
    record = result_path(repo / "results", ident, key)
    stage_dir = repo / ".bench_work" / "collect" / key
    test_uri = f"gs://example-work-bucket/tests/{key}"

    # A failed test has no outputs and no logs: nothing is downloaded for the empty prefixes,
    # the record of each attempt is kept, and the failure is recorded.
    client = _StrictRsyncFakeClient()
    _seed_marker(
        client,
        bucket="example-work-bucket",
        test_key=key,
        run_id="run_oom",
        status="failed_permanent",
    )
    client.gs_write_bytes(f"{test_uri}/attempts/1.json", b'{"attempt": 1}')
    prompter = FakePromptIO()
    assert run_stage("collect", {"repo_root": repo, "client": client, "prompter": prompter}) == 0
    assert prompter.warnings == []
    assert load_result(record, expected_key=key)["status"] == "failed_permanent"
    assert (stage_dir / "attempts" / "1.json").read_bytes() == b'{"attempt": 1}'
    assert json.loads((stage_dir / "marker.json").read_text())["run_id"] == "run_oom"
    record.unlink()

    # A finished test without outputs, then one whose outputs lack run_meta.json: neither is
    # recorded, and neither stops the stage.
    finished_client = _StrictRsyncFakeClient()
    _seed_marker(
        finished_client,
        bucket="example-work-bucket",
        test_key=key,
        run_id="run_missing_meta",
        status="finished",
    )
    for reason in ("Empty GCS prefix for rsync", "missing outputs/run_meta.json"):
        if reason.startswith("missing"):
            finished_client.gs_write_bytes(f"{test_uri}/outputs/pages/page_1.md", b"text\n")
        prompter = FakePromptIO()
        options = {"repo_root": repo, "client": finished_client, "prompter": prompter}
        assert run_stage("collect", options) == 0
        assert len(prompter.warnings) == 1
        assert "Could not record the accuracy test of fake_ocr on sample" in prompter.warnings[0]
        assert reason in prompter.warnings[0]
        assert str(stage_dir) in prompter.warnings[0]
        assert any(
            m.startswith("Collected 0 results")
            and m.endswith("not recorded=1 (see the warnings above)")
            for m in prompter.messages
        )
        assert not record.exists()
    assert (stage_dir / "outputs" / "pages" / "page_1.md").read_bytes() == b"text\n"


def test_collect_evaluates_probe_checks_against_probe_gt(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    probe_dir = repo / "datasets" / "probes"
    (probe_dir / "pages").mkdir(parents=True)
    (probe_dir / "ground_truth").mkdir(parents=True)
    gt_pages: dict[str, Any] = {}
    pages_meta: list[dict[str, Any]] = []
    specs = [
        ("probe_bbox", "bounding_boxes", ["BBOX-NORTH-01"]),
        ("probe_chart", "figures_charts", ["Alpha = 42"]),
        ("probe_form", "forms", ["Maria Silva", "FRM-2026-0418"]),
    ]
    for pid, doc_type, reqs in specs:
        img = probe_dir / "pages" / f"{pid}.png"
        img.write_bytes(make_synthetic_png(pid))
        pages_meta.append(
            {
                "page_id": pid,
                "rel_image_path": f"{pid}.png",
                "doc_type": doc_type,
                "sha256": sha256_file(img),
            }
        )
        gt_pages[pid] = {"page_id": pid, "doc_type": doc_type, "required_substrings": reqs}
    (probe_dir / "ground_truth" / "probe_gt.json").write_text(
        json.dumps({"dataset": "probes", "version": "1", "pages": gt_pages}), encoding="utf-8"
    )
    m_sha = canonical_pages_sha256(pages_meta)
    probe_yaml = yaml.safe_load((repo / "datasets" / "sample" / "dataset.yaml").read_text())
    probe_yaml.update({"id": "probes", "kind": "probe", "scorer": None, "page_count": 3})
    probe_yaml["hashes"] = {"manifest_sha256": m_sha}
    (probe_dir / "dataset.yaml").write_text(yaml.safe_dump(probe_yaml, sort_keys=False))

    model_path = repo / "models" / "fake_ocr" / "model.yaml"
    m_raw = yaml.safe_load(model_path.read_text())
    m_raw["capabilities"].update(
        {"returns_boxes": True, "bounding_boxes": "yes", "figures_charts": "no", "forms": "partial"}
    )
    model_path.write_text(yaml.safe_dump(m_raw, sort_keys=False))

    model = load_model_manifest(model_path)
    ds = load_dataset_manifest(probe_dir / "dataset.yaml")
    lock = load_images_lock(repo / "images.lock.yaml")
    ident = build_probe_identity(model, ds, image_digest=lock.model_digest(model.id))
    key = compute_test_key(ident)

    client = FakeCloudClient()
    out = tmp_path / "probe_out"
    (out / "pages").mkdir(parents=True)
    (out / "boxes").mkdir(parents=True)
    (out / "pages" / "probe_bbox.md").write_text("BBOX-NORTH-01\n", encoding="utf-8")
    (out / "boxes" / "probe_bbox.json").write_text('[{"bbox": [1, 2, 3, 4]}]', encoding="utf-8")
    (out / "pages" / "probe_chart.md").write_text("other text\n", encoding="utf-8")
    (out / "pages" / "probe_form.md").write_text("Maria Silva only\n", encoding="utf-8")
    (out / "timings.jsonl").write_text(
        json.dumps({"page_id": "probe_bbox", "status": "ok", "inference_seconds": 0.1}) + "\n",
        encoding="utf-8",
    )
    (out / "run_meta.json").write_text(
        json.dumps(
            {
                "effective_settings": ident["model_settings"],
                "weights_resolved": model.weights_revisions,
                "manifest_sha256": m_sha,
            }
        ),
        encoding="utf-8",
    )
    client.gs_rsync_upload(out, f"gs://example-work-bucket/tests/{key}/outputs")
    _seed_marker(
        client, bucket="example-work-bucket", test_key=key, run_id="run_probe", status="finished"
    )

    assert run_stage("collect", {"repo_root": repo, "client": client}) == 0
    res = load_result(repo / "results" / "tests" / "probe" / f"fake_ocr__probes__{key[:12]}.json")
    assert res["checks"]["bounding_boxes"]["probe_status"] == "confirmed"
    assert res["checks"]["bounding_boxes"]["scripted_passed"] is True
    assert res["checks"]["figures_charts"]["probe_status"] == "not_applicable"
    assert res["checks"]["forms"]["probe_status"] == "contradicted"
    assert res["checks"]["forms"]["scripted_passed"] is False


def test_deterministic_archive_and_publish_updates_archive_sha256(tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "pages").mkdir(parents=True)
    p = src / "pages" / "p1.md"
    p.write_text("hello\n", encoding="utf-8")
    a1 = tmp_path / "a1" / "one.tar.gz"
    sha1 = pack_archive(src, a1)
    os.utime(p, (1000000000, 1000000000))
    a2 = tmp_path / "a2" / "two.tar.gz"
    sha2 = pack_archive(src, a2)
    assert sha1 == sha2
    assert a1.read_bytes() == a2.read_bytes()

    repo = setup_fake_repo(tmp_path / "ws")
    model = load_model_manifest(repo / "models" / "fake_ocr" / "model.yaml")
    ds = load_dataset_manifest(repo / "datasets" / "sample" / "dataset.yaml")
    lock = load_images_lock(repo / "images.lock.yaml")
    ident = build_accuracy_identity(model, ds, image_digest=lock.model_digest(model.id))
    key = compute_test_key(ident)
    collect_out = repo / ".bench_work" / "collect" / key / "outputs"
    (collect_out / "pages").mkdir(parents=True)
    (collect_out / "pages" / "page_01.md").write_text("repacked\n", encoding="utf-8")
    rpath = repo / "results" / "tests" / "accuracy" / f"fake_ocr__sample__{key[:12]}.json"
    write_result(
        rpath,
        {
            "schema_version": 1,
            "test_key": key,
            "identity": ident,
            "kind": "accuracy",
            "status": "finished",
            "failure_reason": None,
            "model": "fake_ocr",
            "model_version": model.model_version,
            "weights_revisions": model.weights_revisions,
            "image_digest": lock.model_digest(model.id),
            "harness_version": ident["harness_version"],
            "created_at": "2026-12-02T06:00:00Z",
            "run_id": "run_pub",
            "execution": {
                "shape": "cpu16",
                "machine_type": "c4-standard-16",
                "provisioning": "spot",
            },
            "dataset": "sample",
            "dataset_version": ds.version,
            "pages": {"total": 1, "succeeded": 1, "failed": 0, "cutoff": 0, "looped": 0},
            "timings_summary": {
                "total_inference_seconds": 0.1,
                "median_page_seconds": 0.1,
                "p95_page_seconds": 0.1,
            },
            "raw_outputs": {
                "archive_name": "stale.tar.gz",
                "archive_sha256": None,
                "archive_tag": None,
                "publishable": True,
            },
            "scoring": None,
        },
    )
    client = FakeCloudClient()
    assert run_stage("publish", {"repo_root": repo, "client": client, "release_tag": "r1"}) == 0
    updated = load_result(rpath)
    expected_sha = hashlib.sha256(
        (repo / ".bench_work" / "archives" / "stale.tar.gz").read_bytes()
    ).hexdigest()
    assert updated["raw_outputs"]["archive_sha256"] == expected_sha


def test_collect_skips_archive_overwrite_and_sanitizes_run_id(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path)
    model = load_model_manifest(repo / "models" / "fake_ocr" / "model.yaml")
    ds = load_dataset_manifest(repo / "datasets" / "sample" / "dataset.yaml")
    lock = load_images_lock(repo / "images.lock.yaml")
    ident = build_accuracy_identity(model, ds, image_digest=lock.model_digest(model.id))
    key = compute_test_key(ident)

    client = FakeCloudClient()
    out = tmp_path / "acc_out"
    (out / "pages").mkdir(parents=True)
    (out / "pages" / "page_01.md").write_text("hi\n", encoding="utf-8")
    (out / "timings.jsonl").write_text(
        json.dumps({"page_id": "page_01", "status": "ok", "inference_seconds": 0.1}) + "\n",
        encoding="utf-8",
    )
    (out / "run_meta.json").write_text(
        json.dumps(
            {
                "effective_settings": ident["model_settings"],
                "weights_resolved": model.weights_revisions,
                "manifest_sha256": ds.manifest_sha256,
            }
        ),
        encoding="utf-8",
    )
    client.gs_rsync_upload(out, f"gs://example-work-bucket/tests/{key}/outputs")
    _seed_marker(
        client, bucket="example-work-bucket", test_key=key, run_id="../escape", status="finished"
    )

    assert run_stage("collect", {"repo_root": repo, "client": client}) == 0
    assert (repo / "results" / "ledgers" / "unknown.json").is_file()
    assert not (repo / "results" / "escape.json").exists()

    archive_path = repo / ".bench_work" / "archives" / f"fake_ocr__sample__{key[:12]}.tar.gz"
    archive_path.write_bytes(b"sentinel-archive")
    assert run_stage("collect", {"repo_root": repo, "client": client, "force": False}) == 0
    assert archive_path.read_bytes() == b"sentinel-archive"
    assert run_stage("collect", {"repo_root": repo, "client": client, "force": True}) == 0
    assert archive_path.read_bytes() != b"sentinel-archive"


def test_lookup_templates_init_retry_and_enabled_shapes_tf_vars(tmp_path: Path) -> None:
    class _InitRetryClient(FakeCloudClient):
        def __init__(self) -> None:
            super().__init__()
            self.tf_vars_log: list[dict[str, Any]] = []
            self.fail_output_until_init = True

        def terraform_output(self, infra_dir: Path) -> dict[str, Any]:
            if self.fail_output_until_init and not self.tf_init_called:
                raise CloudToolError("Backend initialization required")
            return super().terraform_output(infra_dir)

        def terraform_plan(self, infra_dir: Path, tf_vars: dict[str, Any]) -> str:
            self.tf_vars_log.append(dict(tf_vars))
            return super().terraform_plan(infra_dir, tf_vars)

        def terraform_destroy(self, infra_dir: Path, tf_vars: dict[str, Any]) -> str:
            self.tf_vars_log.append(dict(tf_vars))
            return super().terraform_destroy(infra_dir, tf_vars)

    repo = setup_fake_repo(tmp_path)
    retry_client = _InitRetryClient()
    ctx = build_context({"repo_root": repo, "client": retry_client})
    tpls = lookup_templates(ctx)
    assert retry_client.tf_init_called is True
    assert template_ref(tpls, "cpu16", "spot") == "tpl-cpu16-spot"

    with pytest.raises(ConfigError, match="Missing Terraform instance template"):
        template_ref(tpls, "unknown_shape", "spot")

    empty_client = FakeCloudClient(templates={})
    empty_ctx = build_context({"repo_root": repo, "client": empty_client})
    with pytest.raises(ConfigError, match="instance_templates"):
        lookup_templates(empty_ctx)

    assert (
        run_stage(
            "infra",
            {
                "repo_root": repo,
                "client": retry_client,
                "yes": True,
                "enabled_shapes": "cpu16,rtxpro6000",
            },
        )
        == 0
    )
    assert retry_client.tf_vars_log[-1]["enabled_shapes"] == ["cpu16", "rtxpro6000"]
    assert (
        run_stage(
            "down",
            {
                "repo_root": repo,
                "client": retry_client,
                "yes": True,
                "destroy_infra": True,
                "enabled_shapes": ["cpu16", "l4"],
            },
        )
        == 0
    )
    assert retry_client.tf_vars_log[-1]["enabled_shapes"] == ["cpu16", "l4"]
