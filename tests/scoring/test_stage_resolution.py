"""Hermetic tests for score_stage archive, Release fallback, and private datasets."""

from __future__ import annotations

import hashlib
import json
import shutil
import tarfile
from pathlib import Path
from typing import Any

import pytest
import yaml

from ocrbench.errors import BenchError
from ocrbench.identity import compute_test_key
from ocrbench.scoring import score_stage

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_accuracy_result(
    *,
    dataset: str,
    dataset_version: str,
    test_key: str,
    identity: dict[str, Any],
    archive_name: str | None = None,
    archive_sha256: str | None = None,
    archive_tag: str | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "test_key": test_key,
        "identity": identity,
        "kind": "accuracy",
        "status": "finished",
        "failure_reason": None,
        "model": "fake_ocr",
        "model_version": "1",
        "weights_revisions": [],
        "image_digest": "sha256:" + ("b" * 64),
        "harness_version": "1",
        "created_at": "2026-12-02T00:00:00Z",
        "run_id": "20261202T000000Z_12345678",
        "execution": {
            "shape": "cpu16",
            "machine_type": "c4-standard-16",
            "provisioning": "local",
            "startup_seconds": 0.1,
            "wall_seconds": 0.2,
            "peak_gpu_mem_mb": 0.0,
            "cpu_util_pct": 1.0,
            "gpu_util_pct": 0.0,
        },
        "dataset": dataset,
        "dataset_version": dataset_version,
        "pages": {"total": 5, "succeeded": 5, "failed": 0, "cutoff": 0, "looped": 0},
        "timings_summary": {
            "total_inference_seconds": 0.1,
            "median_page_seconds": 0.02,
            "p95_page_seconds": 0.02,
        },
        "raw_outputs": {
            "archive_name": archive_name,
            "archive_sha256": archive_sha256,
            "archive_tag": archive_tag,
            "publishable": True,
        },
        "scoring": None,
    }


def _pack_sample_tar(src_pages_dir: Path, tar_path: Path) -> str:
    tar_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "w:gz") as tf:
        for md in sorted(src_pages_dir.glob("*.md")):
            tf.add(md, arcname=f"pages/{md.name}")
    return hashlib.sha256(tar_path.read_bytes()).hexdigest()


def test_score_stage_finds_collect_outputs_and_named_tar_archive(tmp_path: Path) -> None:
    sample_dir = REPO_ROOT / "datasets" / "sample"
    res_dir = tmp_path / "results"
    (res_dir / "tests" / "accuracy").mkdir(parents=True)
    work_dir = tmp_path / "work"

    # Case A: collected outputs under .bench_work/collect/<test_key>/outputs/pages/
    id_collect = {"kind": "accuracy", "tag": "collect"}
    key_collect = compute_test_key(id_collect)
    collect_pages = work_dir / "collect" / key_collect / "outputs" / "pages"
    collect_pages.mkdir(parents=True)
    for md in (sample_dir / "ground_truth").glob("*.md"):
        shutil.copy2(md, collect_pages / md.name)
    res_collect = res_dir / "tests" / "accuracy" / f"fake__sample__{key_collect[:12]}.json"
    res_collect.write_text(
        json.dumps(
            _make_accuracy_result(
                dataset="sample", dataset_version="1", test_key=key_collect, identity=id_collect
            )
        ),
        encoding="utf-8",
    )

    # Case B: archive_name tar under .bench_work/archives/<archive_name>
    id_tar = {"kind": "accuracy", "tag": "tar"}
    key_tar = compute_test_key(id_tar)
    arch_name = f"fake_ocr__sample__{key_tar[:12]}.tar.gz"
    arch_sha = _pack_sample_tar(sample_dir / "ground_truth", work_dir / "archives" / arch_name)
    res_tar = res_dir / "tests" / "accuracy" / f"fake__sample__{key_tar[:12]}.json"
    res_tar.write_text(
        json.dumps(
            _make_accuracy_result(
                dataset="sample",
                dataset_version="1",
                test_key=key_tar,
                identity=id_tar,
                archive_name=arch_name,
                archive_sha256=arch_sha,
            )
        ),
        encoding="utf-8",
    )

    rc = score_stage(
        {
            "repo_root": str(REPO_ROOT),
            "results_dir": str(res_dir),
            "datasets_dir": str(REPO_ROOT / "datasets"),
            "scorers_dir": str(REPO_ROOT / "scorers"),
            "work_dir": str(work_dir),
            "local": True,
        }
    )
    assert rc == 0
    assert json.loads(res_collect.read_text(encoding="utf-8"))["scoring"]["overall"] == 100.0
    assert json.loads(res_tar.read_text(encoding="utf-8"))["scoring"]["overall"] == 100.0


def test_score_stage_release_fallback_and_sha_check(tmp_path: Path) -> None:
    sample_dir = REPO_ROOT / "datasets" / "sample"
    res_dir = tmp_path / "results"
    (res_dir / "tests" / "accuracy").mkdir(parents=True)
    work_dir = tmp_path / "work"
    prebuilt_tar = tmp_path / "remote_cache" / "arch.tar.gz"
    good_sha = _pack_sample_tar(sample_dir / "ground_truth", prebuilt_tar)

    identity = {"kind": "accuracy", "tag": "release"}
    test_key = compute_test_key(identity)
    arch_name = f"fake_ocr__sample__{test_key[:12]}.tar.gz"
    res_file = res_dir / "tests" / "accuracy" / f"fake__sample__{test_key[:12]}.json"
    res_file.write_text(
        json.dumps(
            _make_accuracy_result(
                dataset="sample",
                dataset_version="1",
                test_key=test_key,
                identity=identity,
                archive_name=arch_name,
                archive_sha256=good_sha,
                archive_tag="raw-2026-12",
            )
        ),
        encoding="utf-8",
    )

    dl_cmds: list[list[str]] = []

    def fake_dl(cmd: Any, cwd: Path | None) -> None:
        cmd_list = list(cmd)
        dl_cmds.append(cmd_list)
        dst_dir = Path(cmd_list[cmd_list.index("--dir") + 1])
        pattern = cmd_list[cmd_list.index("--pattern") + 1]
        shutil.copy2(prebuilt_tar, dst_dir / pattern)

    rc = score_stage(
        {
            "repo_root": str(REPO_ROOT),
            "results_dir": str(res_dir),
            "datasets_dir": str(REPO_ROOT / "datasets"),
            "scorers_dir": str(REPO_ROOT / "scorers"),
            "work_dir": str(work_dir),
            "local": True,
        },
        release_downloader=fake_dl,
    )
    assert rc == 0
    assert dl_cmds and dl_cmds[0][:4] == ["gh", "release", "download", "raw-2026-12"]
    assert json.loads(res_file.read_text(encoding="utf-8"))["scoring"]["overall"] == 100.0

    # Verify archive SHA-256 mismatch rejects tampered archive
    bad_payload = json.loads(res_file.read_text(encoding="utf-8"))
    bad_payload["raw_outputs"]["archive_sha256"] = "0" * 64
    bad_payload["scoring"] = None
    res_file.write_text(json.dumps(bad_payload), encoding="utf-8")
    with pytest.raises(BenchError, match="SHA-256 mismatch"):
        score_stage(
            {
                "repo_root": str(REPO_ROOT),
                "results_dir": str(res_dir),
                "datasets_dir": str(REPO_ROOT / "datasets"),
                "scorers_dir": str(REPO_ROOT / "scorers"),
                "work_dir": str(work_dir),
                "local": True,
            }
        )


def test_score_stage_loads_private_dataset_from_local_config(tmp_path: Path) -> None:
    sample_dir = REPO_ROOT / "datasets" / "sample"
    priv_ds_dir = tmp_path / "bressay_priv"
    shutil.copytree(sample_dir, priv_ds_dir)
    ds_cfg = yaml.safe_load((priv_ds_dir / "dataset.yaml").read_text(encoding="utf-8"))
    ds_cfg["id"] = "bressay_priv"
    ds_cfg["kind"] = "private"
    ds_cfg["license"]["allow_output_redistribution"] = False
    ds_cfg["license"]["allow_image_redistribution"] = False
    (priv_ds_dir / "dataset.yaml").write_text(
        yaml.safe_dump(ds_cfg, sort_keys=False), encoding="utf-8"
    )

    cfg_path = tmp_path / ".bench.local.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {"private_datasets": {"bressay_priv": {"manifest": str(priv_ds_dir / "dataset.yaml")}}}
        ),
        encoding="utf-8",
    )

    res_dir = tmp_path / "results"
    (res_dir / "private" / "bressay_priv").mkdir(parents=True)
    work_dir = tmp_path / "work"
    identity = {"kind": "accuracy", "dataset": "bressay_priv"}
    test_key = compute_test_key(identity)
    pages_dir = work_dir / "collect" / test_key / "outputs" / "pages"
    pages_dir.mkdir(parents=True)
    for md in (priv_ds_dir / "ground_truth").glob("*.md"):
        shutil.copy2(md, pages_dir / md.name)

    res_file = res_dir / "private" / "bressay_priv" / f"fake__bressay_priv__{test_key[:12]}.json"
    res_file.write_text(
        json.dumps(
            _make_accuracy_result(
                dataset="bressay_priv", dataset_version="1", test_key=test_key, identity=identity
            )
        ),
        encoding="utf-8",
    )

    rc = score_stage(
        {
            "repo_root": str(REPO_ROOT),
            "results_dir": str(res_dir),
            "datasets_dir": str(REPO_ROOT / "datasets"),
            "scorers_dir": str(REPO_ROOT / "scorers"),
            "work_dir": str(work_dir),
            "config": str(cfg_path),
            "local": True,
        }
    )
    assert rc == 0
    assert json.loads(res_file.read_text(encoding="utf-8"))["scoring"]["overall"] == 100.0
