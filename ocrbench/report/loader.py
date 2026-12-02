"""Input loading and manifest fallback resolution for ocrbench.report."""

import json
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from ocrbench.errors import ManifestError
from ocrbench.manifests import (
    DatasetManifest,
    ModelManifest,
    load_all_datasets,
    load_all_models,
    load_dataset_manifest,
    load_model_manifest,
)
from ocrbench.pricing import PriceFile, load_price_file
from ocrbench.results import load_result
from ocrbench.shapes import ShapesConfig, load_shapes_config

_MAX_EXAMPLES_PER_PAIR = 3


@dataclass(frozen=True)
class ReportInputs:
    """Validated inputs assembled from results/tests/, manifests, shapes, and pricing."""

    repo_root: Path
    results_dir: Path
    price_file: PriceFile
    shapes: ShapesConfig
    models: dict[str, ModelManifest]
    configured_model_ids: frozenset[str]
    datasets: dict[str, DatasetManifest]
    configured_dataset_ids: frozenset[str]
    has_speed_set: bool
    accuracy_results: dict[tuple[str, str], dict[str, Any]]
    speed_results: dict[tuple[str, str], dict[str, Any]]
    probe_results: dict[str, dict[str, Any]]
    examples: tuple[dict[str, Any], ...]


def _load_shapes_with_fallback(repo_root: Path) -> ShapesConfig:
    primary = repo_root / "infra" / "shapes.yaml"
    if primary.is_file():
        return load_shapes_config(primary)
    fallback = repo_root / "tests" / "fixtures" / "core" / "infra" / "shapes.yaml"
    if fallback.is_file():
        return load_shapes_config(fallback)
    raise ManifestError(f"Shapes config not found at {primary} or {fallback}")


def _load_models_with_fallback(repo_root: Path) -> tuple[dict[str, ModelManifest], frozenset[str]]:
    models = load_all_models(repo_root / "models")
    if models:
        return models, frozenset(models.keys())
    fixture_models = load_all_models(repo_root / "tests" / "fixtures" / "core" / "models")
    return fixture_models, frozenset(fixture_models.keys())


def _load_datasets_with_fallback(
    repo_root: Path,
) -> tuple[dict[str, DatasetManifest], frozenset[str]]:
    datasets = load_all_datasets(repo_root / "datasets")
    if datasets:
        return datasets, frozenset(datasets.keys())
    fixture_ds = load_all_datasets(repo_root / "tests" / "fixtures" / "core" / "datasets")
    return fixture_ds, frozenset(fixture_ds.keys())


def _resolve_missing_model(repo_root: Path, model_id: str) -> ModelManifest | None:
    for base in (
        repo_root / "models",
        repo_root / "tests" / "fixtures" / "core" / "models",
    ):
        candidate = base / model_id / "model.yaml"
        if candidate.is_file():
            return load_model_manifest(candidate)
    return None


def _resolve_missing_dataset(repo_root: Path, dataset_id: str) -> DatasetManifest | None:
    for base in (
        repo_root / "datasets",
        repo_root / "tests" / "fixtures" / "core" / "datasets",
    ):
        candidate = base / dataset_id / "dataset.yaml"
        if candidate.is_file():
            return load_dataset_manifest(candidate)
    return None


def _is_newer_result(candidate: dict[str, Any], existing: dict[str, Any] | None) -> bool:
    if existing is None:
        return True
    cand_key = (str(candidate.get("created_at", "")), str(candidate.get("test_key", "")))
    prev_key = (str(existing.get("created_at", "")), str(existing.get("test_key", "")))
    return cand_key >= prev_key


def _load_public_results(
    results_dir: Path,
) -> tuple[
    dict[tuple[str, str], dict[str, Any]],
    dict[tuple[str, str], dict[str, Any]],
    dict[str, dict[str, Any]],
]:
    """Load validated results strictly from results_dir/tests/ (never results/private/)."""
    tests_dir = results_dir / "tests"
    accuracy: dict[tuple[str, str], dict[str, Any]] = {}
    speed: dict[tuple[str, str], dict[str, Any]] = {}
    probe: dict[str, dict[str, Any]] = {}

    acc_dir = tests_dir / "accuracy"
    if acc_dir.is_dir():
        for path in sorted(acc_dir.glob("*.json")):
            data = load_result(path)
            key = (str(data["model"]), str(data["dataset"]))
            if _is_newer_result(data, accuracy.get(key)):
                accuracy[key] = data

    spd_dir = tests_dir / "speed"
    if spd_dir.is_dir():
        for path in sorted(spd_dir.glob("*.json")):
            data = load_result(path)
            key = (str(data["model"]), str(data["shape"]))
            if _is_newer_result(data, speed.get(key)):
                speed[key] = data

    probe_dir = tests_dir / "probe"
    if probe_dir.is_dir():
        for path in sorted(probe_dir.glob("*.json")):
            data = load_result(path)
            model_id = str(data["model"])
            if _is_newer_result(data, probe.get(model_id)):
                probe[model_id] = data

    return accuracy, speed, probe


def _is_redistributable(ds: DatasetManifest | None) -> bool:
    if ds is None or ds.is_private:
        return False
    return bool(ds.license.get("allow_output_redistribution")) and bool(
        ds.license.get("allow_image_redistribution")
    )


def _safe_rel_image_path(repo_root: Path, candidate: Path | None) -> str | None:
    if candidate is None or not candidate.is_file():
        return None
    try:
        rel = candidate.resolve().relative_to(repo_root.resolve())
        return rel.as_posix()
    except ValueError:
        return None


def _find_dataset_ground_truth_and_manifest(
    repo_root: Path, results_dir: Path, ds: DatasetManifest
) -> tuple[Path | None, dict[str, Any] | None]:
    candidates = [
        repo_root / "datasets" / ds.id,
        results_dir.parent / "prepared" / ds.id / ds.version,
        repo_root / "tests" / "fixtures" / "core" / "datasets" / ds.id,
    ]
    for base in candidates:
        gt_dir = base / "ground_truth"
        man_path = base / "manifest.json"
        if gt_dir.is_dir():
            manifest_data = (
                json.loads(man_path.read_text(encoding="utf-8")) if man_path.is_file() else None
            )
            return gt_dir, manifest_data
    return None, None


def _sanitize_rel_path(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip() or "\\" in raw or "\x00" in raw:
        return None
    if raw.startswith("/"):
        return None
    p = Path(raw)
    if p.is_absolute() or ".." in p.parts:
        return None
    return p.as_posix()


def _collect_examples_from_dir(
    examples_dir: Path,
    datasets: dict[str, DatasetManifest],
    models: dict[str, ModelManifest],
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not examples_dir.is_dir():
        return items
    for path in sorted(examples_dir.rglob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw if isinstance(raw, list) else [raw]
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            ds_id = str(entry.get("dataset", ""))
            ds = datasets.get(ds_id)
            if not _is_redistributable(ds):
                continue
            model_id = str(entry.get("model", ""))
            model_obj = models.get(model_id)
            items.append(
                {
                    "dataset": ds_id,
                    "page_id": str(entry.get("page_id", "")),
                    "doc_type": str(entry.get("doc_type", "unknown")),
                    "model": model_id,
                    "model_name": model_obj.name if model_obj else model_id,
                    "ground_truth": str(entry.get("ground_truth", "")),
                    "prediction": str(entry.get("prediction", "")),
                    "image_path": _sanitize_rel_path(entry.get("image_path")),
                    "notes": str(entry["notes"]) if entry.get("notes") is not None else None,
                }
            )
    return items


def _collect_local_run_examples(
    repo_root: Path,
    results_dir: Path,
    accuracy_results: dict[tuple[str, str], dict[str, Any]],
    datasets: dict[str, DatasetManifest],
    models: dict[str, ModelManifest],
) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    runs_root = results_dir.parent / "runs"
    if not runs_root.is_dir():
        return collected

    for (model_id, ds_id), res in sorted(accuracy_results.items()):
        ds = datasets.get(ds_id)
        if not _is_redistributable(ds) or ds is None:
            continue
        pages_dir = runs_root / str(res["run_id"]) / str(res["test_key"]) / "pages"
        if not pages_dir.is_dir():
            continue
        gt_dir, manifest_data = _find_dataset_ground_truth_and_manifest(repo_root, results_dir, ds)
        if gt_dir is None:
            continue
        page_meta: dict[str, dict[str, Any]] = {}
        if manifest_data and isinstance(manifest_data.get("pages"), list):
            for p in manifest_data["pages"]:
                page_meta[str(p["page_id"])] = dict(p)

        candidates: list[tuple[float, str, dict[str, Any]]] = []
        for pred_file in sorted(pages_dir.glob("*.md")):
            pid = pred_file.stem
            gt_file = gt_dir / f"{pid}.md"
            if not gt_file.is_file():
                continue
            pred_text = pred_file.read_text(encoding="utf-8")
            gt_text = gt_file.read_text(encoding="utf-8")
            sim = SequenceMatcher(None, pred_text, gt_text).ratio()
            meta = page_meta.get(pid, {})
            rel_img = meta.get("rel_image_path")
            img_candidate = (gt_dir.parent / "pages" / str(rel_img)) if rel_img else None
            model_obj = models.get(model_id)
            candidates.append(
                (
                    sim,
                    pid,
                    {
                        "dataset": ds_id,
                        "page_id": pid,
                        "doc_type": str(meta.get("doc_type", "unknown")),
                        "model": model_id,
                        "model_name": model_obj.name if model_obj else model_id,
                        "ground_truth": gt_text,
                        "prediction": pred_text,
                        "image_path": _safe_rel_image_path(repo_root, img_candidate),
                        "notes": "Failed or mismatched page" if sim < 0.99 else None,
                    },
                )
            )
        candidates.sort(key=lambda item: (item[0], item[1]))
        collected.extend(item[2] for item in candidates[:_MAX_EXAMPLES_PER_PAIR])
    return collected


def load_report_inputs(
    *,
    repo_root: Path,
    results_dir: Path,
    price_file: Path,
) -> ReportInputs:
    """Load all manifests, pricing, shapes, public results, and redistributable examples."""
    parsed_price = load_price_file(price_file)
    shapes = _load_shapes_with_fallback(repo_root)
    models, configured_model_ids = _load_models_with_fallback(repo_root)
    datasets, configured_dataset_ids = _load_datasets_with_fallback(repo_root)
    accuracy, speed, probe = _load_public_results(results_dir)

    for res in (*accuracy.values(), *speed.values(), *probe.values()):
        model_id = str(res["model"])
        if model_id not in models:
            resolved_model = _resolve_missing_model(repo_root, model_id)
            if resolved_model is not None:
                models[model_id] = resolved_model

    for _, ds_id in accuracy:
        if ds_id not in datasets:
            resolved_ds = _resolve_missing_dataset(repo_root, ds_id)
            if resolved_ds is not None:
                datasets[ds_id] = resolved_ds

    examples = _collect_examples_from_dir(results_dir / "examples", datasets, models)
    if not examples:
        examples = _collect_local_run_examples(repo_root, results_dir, accuracy, datasets, models)

    has_speed_set = (repo_root / "datasets" / "speed_set.yaml").is_file()
    return ReportInputs(
        repo_root=repo_root,
        results_dir=results_dir,
        price_file=parsed_price,
        shapes=shapes,
        models=models,
        configured_model_ids=configured_model_ids,
        datasets=datasets,
        configured_dataset_ids=configured_dataset_ids,
        has_speed_set=has_speed_set,
        accuracy_results=accuracy,
        speed_results=speed,
        probe_results=probe,
        examples=tuple(examples),
    )
