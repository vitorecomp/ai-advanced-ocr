"""Local end-to-end execution of prepare -> plan -> run -> score -> result files."""

import json
import platform
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ocrbench.constants import SCHEMA_VERSION
from ocrbench.errors import BenchError
from ocrbench.fake import prepare_local_dataset, run_fake_model, score_local_outputs
from ocrbench.identity import normalize_model_settings, result_path
from ocrbench.images import ImagesLock, load_images_lock
from ocrbench.manifests import (
    DatasetManifest,
    ModelManifest,
    ScorerManifest,
    load_dataset_manifest,
    load_model_manifest,
    load_scorer_manifest,
)
from ocrbench.planner import PlannedTest, RunPlan, build_plan
from ocrbench.pricing import PriceFile, find_latest_price_file, load_price_file
from ocrbench.results import verify_run_meta_matches_identity, write_ledger, write_result
from ocrbench.seams import try_load_plugin
from ocrbench.shapes import ShapesConfig, load_shapes_config


@dataclass(frozen=True)
class LocalRunSummary:
    """Summary returned by a local end-to-end benchmark run."""

    run_id: str
    planned_count: int
    skipped_done: int
    executed_count: int
    result_files: tuple[Path, ...]
    ledger_file: Path | None
    report_called: bool
    site_called: bool = False


@dataclass(frozen=True)
class _LocalAssets:
    model: ModelManifest
    dataset: DatasetManifest
    sample_dir: Path
    scorer: ScorerManifest
    shapes: ShapesConfig
    price_file: PriceFile
    lock_file: ImagesLock


def _pick_path(preferred: Path, fallback: Path) -> Path:
    return preferred if preferred.exists() else fallback


def _resolve_local_assets(repo_root: Path) -> _LocalAssets:
    fixture_root = repo_root / "tests" / "fixtures" / "core"

    real_sample = repo_root / "datasets" / "sample"
    sample_dir = _pick_path(real_sample, fixture_root / "datasets" / "sample")
    if not (sample_dir / "dataset.yaml").is_file():
        sample_dir = fixture_root / "datasets" / "sample"
    dataset = load_dataset_manifest(sample_dir / "dataset.yaml")
    model = load_model_manifest(fixture_root / "models" / "fake_ocr" / "model.yaml")

    scorer_id = dataset.scorer or "local_exact"
    scorer = load_scorer_manifest(
        _pick_path(
            repo_root / "scorers" / scorer_id / "scorer.yaml",
            fixture_root / "scorers" / "local_exact" / "scorer.yaml",
        )
    )
    shapes = load_shapes_config(
        _pick_path(repo_root / "infra" / "shapes.yaml", fixture_root / "infra" / "shapes.yaml")
    )
    real_pricing_dir = repo_root / "pricing" / "gcp"
    has_real_pricing = real_pricing_dir.is_dir() and bool(list(real_pricing_dir.glob("*.yaml")))
    pricing_dir = real_pricing_dir if has_real_pricing else (fixture_root / "pricing" / "gcp")
    price_file = load_price_file(find_latest_price_file(pricing_dir))

    real_lock = repo_root / "images.lock.yaml"
    lock_file = load_images_lock(fixture_root / "images.lock.yaml")
    if real_lock.is_file():
        repo_lock = load_images_lock(real_lock)
        if scorer.id in repo_lock.scorers and model.id in repo_lock.models:
            lock_file = repo_lock

    return _LocalAssets(model, dataset, sample_dir, scorer, shapes, price_file, lock_file)


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = int(round((pct / 100.0) * (len(sorted_vals) - 1)))
    return sorted_vals[max(0, min(idx, len(sorted_vals) - 1))]


def _build_accuracy_result(
    *,
    run_id: str,
    model: ModelManifest,
    image_digest: str,
    dataset: DatasetManifest,
    shape_id: str,
    machine_type: str,
    identity: dict[str, Any],
    test_key: str,
    output_dir: Path,
    scoring: dict[str, Any],
) -> dict[str, Any]:
    run_meta = json.loads((output_dir / "run_meta.json").read_text(encoding="utf-8"))
    verify_run_meta_matches_identity(run_meta, identity)
    timings = [
        json.loads(line)
        for line in (output_dir / "timings.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    latencies = sorted(float(t["inference_seconds"]) for t in timings)
    total_pages = len(timings)
    failed_pages = sum(1 for t in timings if t["status"] == "failed")
    return {
        "schema_version": SCHEMA_VERSION,
        "test_key": test_key,
        "identity": identity,
        "kind": "accuracy",
        "status": "finished",
        "failure_reason": None,
        "model": model.id,
        "model_version": model.model_version,
        "weights_revisions": model.weights_revisions,
        "image_digest": image_digest,
        "harness_version": identity["harness_version"],
        "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run_id": run_id,
        "execution": {
            "shape": shape_id,
            "machine_type": machine_type,
            "provisioning": "local",
            "cpu_platform": platform.machine(),
            "gpu_model": None,
            "driver_version": None,
            "startup_seconds": float(run_meta.get("model_load_seconds", 0.0)),
            "wall_seconds": float(run_meta.get("wall_seconds", 0.0)),
            "peak_gpu_mem_mb": float(run_meta.get("peak_gpu_mem_mb", 0.0)),
            "cpu_util_pct": float(run_meta.get("cpu_util_pct", 0.0)),
            "gpu_util_pct": float(run_meta.get("gpu_util_pct", 0.0)),
        },
        "dataset": dataset.id,
        "dataset_version": dataset.version,
        "pages": {
            "total": total_pages,
            "succeeded": total_pages - failed_pages,
            "failed": failed_pages,
            "cutoff": sum(1 for t in timings if t["status"] == "cutoff"),
            "looped": sum(1 for t in timings if t["status"] == "looped"),
        },
        "timings_summary": {
            "total_inference_seconds": round(sum(latencies), 6),
            "median_page_seconds": round(_percentile(latencies, 50.0), 6),
            "p95_page_seconds": round(_percentile(latencies, 95.0), 6),
        },
        "raw_outputs": {
            "archive_name": None,
            "archive_sha256": None,
            "archive_tag": None,
            "publishable": dataset.allow_output_redistribution,
        },
        "scoring": scoring,
    }


def _score_with_seam_or_local(
    *,
    predictions_dir: Path,
    ground_truth_dir: Path,
    manifest: dict[str, Any],
    dataset: DatasetManifest,
    scorer: ScorerManifest,
    scorer_image_digest: str,
) -> dict[str, Any]:
    scoring_mod = try_load_plugin("ocrbench.scoring")
    if scoring_mod is not None and hasattr(scoring_mod, "score_outputs"):
        scored: dict[str, Any] = scoring_mod.score_outputs(
            predictions_dir=predictions_dir,
            ground_truth_dir=ground_truth_dir,
            dataset=dataset,
            scorer=scorer,
            local=True,
        )
        return scored
    return score_local_outputs(
        predictions_dir=predictions_dir,
        ground_truth_dir=ground_truth_dir,
        manifest=manifest,
        scorer=scorer,
        scorer_image_digest=scorer_image_digest,
    )


def _execute_local_item(
    *,
    run_id: str,
    item: PlannedTest,
    assets: _LocalAssets,
    model_digest: str,
    scorer_digest: str,
    prepared_ds: Path,
    manifest: dict[str, Any],
    active_work: Path,
    active_results: Path,
) -> Path:
    model = assets.model
    dataset = assets.dataset
    out_dir = active_work / "runs" / run_id / item.test_key
    out_dir.mkdir(parents=True, exist_ok=True)
    model_cfg = {
        "model": model.id,
        "adapter": model.adapter,
        "effective_settings": normalize_model_settings(model, kind="accuracy"),
        "weights": model.weights_revisions,
    }
    (prepared_ds / "model_config.json").write_text(
        json.dumps(model_cfg, indent=2), encoding="utf-8"
    )
    rc = run_fake_model(mode="accuracy", input_dir=prepared_ds, output_dir=out_dir, model=model)
    if rc != 0:
        raise BenchError(f"Fake model failed unexpectedly with exit code {rc}")

    scoring = _score_with_seam_or_local(
        predictions_dir=out_dir / "pages",
        ground_truth_dir=prepared_ds / "ground_truth",
        manifest=manifest,
        dataset=dataset,
        scorer=assets.scorer,
        scorer_image_digest=scorer_digest,
    )
    shape_spec = assets.shapes.shapes[item.shape]
    result_payload = _build_accuracy_result(
        run_id=run_id,
        model=model,
        image_digest=model_digest,
        dataset=dataset,
        shape_id=item.shape,
        machine_type=shape_spec.machine_type,
        identity=item.identity,
        test_key=item.test_key,
        output_dir=out_dir,
        scoring=scoring,
    )
    dest_result = result_path(
        active_results, item.identity, item.test_key, is_private=item.is_private
    )
    write_result(dest_result, result_payload)
    return dest_result


def _write_local_ledger(
    *,
    active_results: Path,
    run_id: str,
    started_at: str,
    shape: str,
    planned: int,
    completed: int,
) -> Path:
    finished_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    ledger_path = active_results / "ledgers" / f"{run_id}.json"
    write_ledger(
        ledger_path,
        {
            "schema_version": SCHEMA_VERSION,
            "run_id": run_id,
            "started_at": started_at,
            "finished_at": finished_at,
            "mode": "local",
            "region": "local",
            "tests_planned": planned,
            "tests_completed": completed,
            "tests_failed": 0,
            "estimated_total_cost_usd": 0.0,
            "machines": [
                {
                    "shape": shape,
                    "provisioning": "local",
                    "machine_type": "local",
                    "count": 1,
                    "runtime_seconds": 0.0,
                    "estimated_cost_usd": 0.0,
                }
            ],
        },
    )
    return ledger_path


def run_local(
    *,
    repo_root: Path,
    results_dir: Path | None = None,
    work_dir: Path | None = None,
    force: bool = False,
) -> LocalRunSummary:
    """Execute a complete local run (prepare -> plan -> fake model -> score -> results)."""
    assets = _resolve_local_assets(repo_root)
    active_work = work_dir or (repo_root / ".bench_work" / "local")
    active_results = results_dir or (active_work / "results")
    run_id = f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
    started_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    prepared_ds = prepare_local_dataset(assets.sample_dir, active_work / "prepared", assets.dataset)
    manifest = json.loads((prepared_ds / "manifest.json").read_text(encoding="utf-8"))
    plan: RunPlan = build_plan(
        models={assets.model.id: assets.model},
        datasets={assets.dataset.id: assets.dataset},
        speed_set=None,
        shapes=assets.shapes,
        price_file=assets.price_file,
        images_lock=assets.lock_file,
        results_root=active_results,
        kinds=("accuracy",),
        force=force,
    )
    if not plan.pending:
        return LocalRunSummary(
            run_id=run_id,
            planned_count=0,
            skipped_done=plan.skipped_done,
            executed_count=0,
            result_files=(),
            ledger_file=None,
            report_called=False,
        )

    model_digest = assets.lock_file.model_digest(assets.model.id)
    scorer_digest = (
        assets.lock_file.scorers[assets.scorer.id].digest
        if assets.scorer.id in assets.lock_file.scorers
        else "sha256:" + ("0" * 64)
    )
    written = [
        _execute_local_item(
            run_id=run_id,
            item=item,
            assets=assets,
            model_digest=model_digest,
            scorer_digest=scorer_digest,
            prepared_ds=prepared_ds,
            manifest=manifest,
            active_work=active_work,
            active_results=active_results,
        )
        for item in plan.pending
    ]
    ledger_path = _write_local_ledger(
        active_results=active_results,
        run_id=run_id,
        started_at=started_at,
        shape=assets.model.effective_accuracy_shape,
        planned=len(plan.pending),
        completed=len(written),
    )

    report_called, site_called = False, False
    report_mod = try_load_plugin("ocrbench.report")
    if report_mod is not None and hasattr(report_mod, "build_report"):
        data_json = report_mod.build_report(
            repo_root=repo_root,
            results_dir=active_results,
            price_file=assets.price_file.path,
            output_dir=active_work / "reports",
        )
        report_called = True
        site_mod = try_load_plugin("ocrbench.site") if data_json is not None else None
        if site_mod is not None and hasattr(site_mod, "build_site"):
            site_mod.build_site(
                data_json_path=Path(data_json),
                site_dir=repo_root / "site",
                output_dir=active_work / "_site",
            )
            site_called = True

    return LocalRunSummary(
        run_id=run_id,
        planned_count=len(plan.pending),
        skipped_done=plan.skipped_done,
        executed_count=len(written),
        result_files=tuple(written),
        ledger_file=ledger_path,
        report_called=report_called,
        site_called=site_called,
    )
