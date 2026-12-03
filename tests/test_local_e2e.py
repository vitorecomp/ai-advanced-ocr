"""End-to-end hermetic tests for fake model, local run, CLI, and config."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from ocrbench import cli
from ocrbench.config import LocalConfig, PrivateDatasetRef, load_local_config, save_local_config
from ocrbench.errors import UnavailableStageError, ValidationError
from ocrbench.fake import prepare_local_dataset, run_fake_model, score_local_outputs
from ocrbench.identity import build_accuracy_identity
from ocrbench.images import load_images_lock
from ocrbench.local_run import run_local
from ocrbench.manifests import load_dataset_manifest, load_model_manifest, load_scorer_manifest
from ocrbench.results import load_result, verify_run_meta_matches_identity
from ocrbench.seams import require_plugin

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURE_ROOT = REPO_ROOT / "tests" / "fixtures" / "core"


def test_local_run_twice_runs_zero_tests_second_time(tmp_path: Path) -> None:
    results_dir = tmp_path / "results"
    work_dir = tmp_path / "work"

    first = run_local(repo_root=REPO_ROOT, results_dir=results_dir, work_dir=work_dir)
    assert first.planned_count == 1
    assert first.skipped_done == 0
    assert first.executed_count == 1
    assert len(first.result_files) == 1
    assert first.ledger_file is not None and first.ledger_file.is_file()

    result_data = load_result(first.result_files[0])
    assert result_data["status"] == "finished"
    assert result_data["pages"]["total"] == 5
    assert result_data["pages"]["succeeded"] == 5
    assert result_data["pages"]["failed"] == 0
    assert result_data["scoring"] is not None
    assert result_data["scoring"]["overall"] == 100.0

    # Prepared model_manifest.json must contain only page_id and rel_image_path.
    model_manifest = json.loads(
        (work_dir / "prepared" / "sample" / "1" / "model_manifest.json").read_text(encoding="utf-8")
    )
    assert set(model_manifest["pages"][0]) == {"page_id", "rel_image_path"}

    # Second run must plan and execute zero tests.
    second = run_local(repo_root=REPO_ROOT, results_dir=results_dir, work_dir=work_dir)
    assert second.planned_count == 0
    assert second.skipped_done == 1
    assert second.executed_count == 0
    assert second.result_files == ()


def test_failed_page_produces_empty_md_and_is_scored(tmp_path: Path) -> None:
    model = load_model_manifest(FIXTURE_ROOT / "models" / "fake_ocr" / "model.yaml")
    dataset = load_dataset_manifest(FIXTURE_ROOT / "datasets" / "sample" / "dataset.yaml")
    scorer = load_scorer_manifest(FIXTURE_ROOT / "scorers" / "local_exact" / "scorer.yaml")
    lock = load_images_lock(FIXTURE_ROOT / "images.lock.yaml")

    prepared = prepare_local_dataset(
        FIXTURE_ROOT / "datasets" / "sample", tmp_path / "prep", dataset
    )
    out_dir = tmp_path / "out"
    shutil.copytree(prepared, tmp_path / "in")
    in_dir = tmp_path / "in"
    # Corrupt page_03 image to simulate a per-page model failure.
    (in_dir / "pages" / "page_03.png").write_bytes(b"")

    rc = run_fake_model(mode="accuracy", input_dir=in_dir, output_dir=out_dir, model=model)
    assert rc == 0

    failed_md = out_dir / "pages" / "page_03.md"
    assert failed_md.is_file()
    assert failed_md.read_text(encoding="utf-8") == ""

    # Corrupted page image alters runner-computed manifest_sha256 vs expected identity.
    run_meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
    ident = build_accuracy_identity(model, dataset, image_digest=lock.model_digest(model.id))
    try:
        verify_run_meta_matches_identity(run_meta, ident)
    except ValidationError as exc:
        assert "manifest_sha256" in str(exc)
    else:
        raise AssertionError("Expected verify_run_meta_matches_identity to reject corrupted image")

    manifest = json.loads((in_dir / "manifest.json").read_text(encoding="utf-8"))
    scoring = score_local_outputs(
        predictions_dir=out_dir / "pages",
        ground_truth_dir=in_dir / "ground_truth",
        manifest=manifest,
        scorer=scorer,
        scorer_image_digest=lock.scorer_digest("local_exact"),
    )
    assert scoring["metrics"]["pages_scored"] == 5
    assert scoring["overall"] < 100.0


def test_cli_help_local_run_and_loud_stubs(tmp_path: Path) -> None:
    bench_bin = REPO_ROOT / "bench"
    help_proc = subprocess.run(
        [str(bench_bin), "--help"], capture_output=True, text=True, check=False
    )
    assert help_proc.returncode == 0
    assert "plan" in help_proc.stdout and "check" in help_proc.stdout

    # Plan subcommand works with --local --json.
    plan_proc = subprocess.run(
        [
            str(bench_bin),
            "plan",
            "--local",
            "--json",
            "--results-dir",
            str(tmp_path / "res"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert plan_proc.returncode == 0
    plan_json = json.loads(plan_proc.stdout)
    assert plan_json["pending_count"] >= 1

    # CLI run --local twice -> second run skips done test.
    res_dir = tmp_path / "cli_res"
    work_dir = tmp_path / "cli_work"
    run1 = subprocess.run(
        [
            sys.executable,
            "-m",
            "ocrbench.cli",
            "run",
            "--local",
            "--results-dir",
            str(res_dir),
            "--work-dir",
            str(work_dir),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert run1.returncode == 0
    assert "executed=1" in run1.stdout

    run2 = subprocess.run(
        [
            sys.executable,
            "-m",
            "ocrbench.cli",
            "run",
            "--local",
            "--results-dir",
            str(res_dir),
            "--work-dir",
            str(work_dir),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert run2.returncode == 0
    assert "planned=0, skipped_done=1, executed=0" in run2.stdout

    # Unconfigured cloud stage fails cleanly with Error:, and require_plugin fails loudly.
    launch_proc = subprocess.run(
        [sys.executable, "-m", "ocrbench.cli", "launch"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert launch_proc.returncode != 0
    assert "Error:" in launch_proc.stderr

    with pytest.raises(UnavailableStageError, match="ocrbench.nonexistent_plugin"):
        require_plugin("ocrbench.nonexistent_plugin", "launch")


def test_local_run_invokes_report_and_site_seams(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results_dir = tmp_path / "results"
    work_dir = tmp_path / "work"
    site_fixture_data = REPO_ROOT / "tests" / "fixtures" / "site" / "sample_data.json"

    fake_report = ModuleType("ocrbench.report")

    def _fake_build_report(
        *, repo_root: Path, results_dir: Path, price_file: Path, output_dir: Path
    ) -> Path:
        del repo_root, results_dir, price_file
        output_dir.mkdir(parents=True, exist_ok=True)
        out_json = output_dir / "data.json"
        out_json.write_text(site_fixture_data.read_text(encoding="utf-8"), encoding="utf-8")
        return out_json

    fake_report.build_report = _fake_build_report  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "ocrbench.report", fake_report)

    summary = run_local(repo_root=REPO_ROOT, results_dir=results_dir, work_dir=work_dir)
    assert summary.executed_count == 1
    assert summary.report_called is True
    assert summary.site_called is True
    assert (work_dir / "_site" / "index.html").is_file()
    assert (work_dir / "_site" / "data.json").is_file()


def test_cli_error_handling_without_tracebacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bench_bin = REPO_ROOT / "bench"
    bad_cfg = tmp_path / "bad.yaml"
    bad_cfg.write_text("- not-a-mapping\n", encoding="utf-8")
    bad_cfg_proc = subprocess.run(
        [str(bench_bin), "--config", str(bad_cfg), "plan", "--local"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_cfg_proc.returncode == 1
    assert bad_cfg_proc.stderr.startswith("Error:")
    assert "Traceback" not in bad_cfg_proc.stderr

    # Without --local, missing repo pricing/shapes fails cleanly rather than using fixture prices.
    monkeypatch.setattr(cli, "_repo_root", lambda: tmp_path / "empty_repo")
    rc = cli.main(["plan"])
    assert rc == 1
    assert capsys.readouterr().err.startswith("Error:")


def test_plan_local_uses_fixture_when_real_manifests_and_empty_lock_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_repo = tmp_path / "repo"
    shutil.copytree(FIXTURE_ROOT, fake_repo / "tests" / "fixtures" / "core")
    (fake_repo / "infra").mkdir(parents=True)
    (fake_repo / "pricing" / "gcp").mkdir(parents=True)
    shutil.copy2(FIXTURE_ROOT / "infra" / "shapes.yaml", fake_repo / "infra" / "shapes.yaml")
    shutil.copy2(
        FIXTURE_ROOT / "pricing" / "gcp" / "2026-12-01.yaml",
        fake_repo / "pricing" / "gcp" / "2026-12-01.yaml",
    )
    # Empty root lockfile alongside real models/ and datasets/.
    (fake_repo / "images.lock.yaml").write_text(
        (REPO_ROOT / "images.lock.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    real_model_dir = fake_repo / "models" / "other_model"
    real_model_dir.mkdir(parents=True)
    (real_model_dir / "model.yaml").write_text(
        (FIXTURE_ROOT / "models" / "fake_ocr" / "model.yaml")
        .read_text(encoding="utf-8")
        .replace("id: fake_ocr", "id: other_model"),
        encoding="utf-8",
    )
    real_ds_dir = fake_repo / "datasets" / "other_ds"
    real_ds_dir.mkdir(parents=True)
    (real_ds_dir / "dataset.yaml").write_text(
        (FIXTURE_ROOT / "datasets" / "sample" / "dataset.yaml")
        .read_text(encoding="utf-8")
        .replace("id: sample", "id: other_ds"),
        encoding="utf-8",
    )

    monkeypatch.setattr(cli, "_repo_root", lambda: fake_repo)
    rc = cli.main(["plan", "--local", "--json", "--results-dir", str(tmp_path / "res")])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["pending_count"] >= 1
    assert {item["model"] for item in payload["pending"]} == {"fake_ocr"}
    assert {item["target"] for item in payload["pending"]} == {"sample"}

    # Without --local, missing digest in root images.lock.yaml fails loudly.
    rc_non_local = cli.main(["plan", "--results-dir", str(tmp_path / "res")])
    assert rc_non_local == 1
    assert "other_model" in capsys.readouterr().err


def test_root_images_lock_loads_cleanly() -> None:
    lock = load_images_lock(REPO_ROOT / "images.lock.yaml")
    assert lock.registry == "ghcr.io/vitorecomp/ai-advanced-ocr"
    # The lock starts empty and is filled by `./bench lock-images`; every entry must be a
    # digest-pinned tag of the single image package.
    for group in (lock.models, lock.scorers, lock.prepare):
        for entry in group.values():
            assert entry.tag.startswith(f"{entry.image_name}-")
            assert entry.digest.startswith("sha256:") and len(entry.digest) == 71
            assert set(entry.digest[7:]) <= set("0123456789abcdef")
            assert entry.full_ref(lock.registry) == f"{lock.registry}@{entry.digest}"


def test_local_config_roundtrip(tmp_path: Path) -> None:
    cfg_path = tmp_path / ".bench.local.yaml"
    cfg = LocalConfig(
        project_id="demo-proj",
        region="us-central1",
        zone="us-central1-a",
        working_bucket="demo-bucket",
        state_bucket="demo-tfstate",
        private_datasets={
            "internal": PrivateDatasetRef(
                name="internal", manifest="/tmp/ds.yaml", bucket_uri="gs://b/p"
            )
        },
    )
    save_local_config(cfg_path, cfg)
    loaded = load_local_config(cfg_path)
    assert loaded.project_id == "demo-proj"
    assert loaded.private_datasets["internal"].bucket_uri == "gs://b/p"
