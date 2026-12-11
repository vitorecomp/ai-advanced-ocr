"""Canonical report data.json builder from public results, manifests, and pricing."""

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ocrbench.constants import HARNESS_VERSION, SCHEMA_VERSION
from ocrbench.report.features import (
    HEADING_CAVEAT,
    build_features,
    build_robustness,
    model_display_name,
)
from ocrbench.report.loader import ReportInputs, load_report_inputs
from ocrbench.report.models_builder import (
    build_models_section,
    dataset_attribution,
    dataset_source_url,
)
from ocrbench.report.speed_builder import build_speed_cost_matrix
from ocrbench.report.validity import (
    accuracy_failed_rate,
    is_accuracy_row_valid,
    is_accuracy_valid,
)

_VALIDATION_REQUIRED_COUNT = 2
_VALIDATION_TOLERANCE_POINTS = 1.5


def _build_accuracy_by_dataset(inputs: ReportInputs) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for (model_id, ds_id), res in sorted(inputs.accuracy_results.items()):
        grouped.setdefault(ds_id, []).append((model_id, res))

    def _ds_sort_key(ds_id: str) -> tuple[int, str]:
        ds = inputs.datasets.get(ds_id)
        return (ds.wave if ds else 99, ds_id)

    out: dict[str, dict[str, Any]] = {}
    for ds_id in sorted(grouped.keys(), key=_ds_sort_key):
        ds = inputs.datasets.get(ds_id)
        items = grouped[ds_id]
        higher_is_better = bool(ds.metrics.get("higher_is_better", True)) if ds else True
        headline_metric = str(ds.metrics.get("headline", "overall")) if ds else "overall"

        entries: list[dict[str, Any]] = []
        discovered_doc_types: set[str] = set(ds.doc_types) if ds else set()
        for model_id, res in items:
            scoring = res.get("scoring")
            scorer_meta = None
            overall: float | None = None
            metrics: dict[str, Any] = {}
            by_doc_type: dict[str, Any] = {}
            if isinstance(scoring, Mapping):
                raw_overall = scoring.get("overall")
                if isinstance(raw_overall, (int, float)):
                    overall = float(raw_overall)
                metrics = dict(scoring.get("metrics") or {})
                by_doc_type = dict(scoring.get("by_doc_type") or {})
                discovered_doc_types.update(str(k) for k in by_doc_type)
                scorer_meta = {
                    "scorer": scoring.get("scorer"),
                    "scorer_version": scoring.get("scorer_version"),
                    "scorer_commit": scoring.get("scorer_commit"),
                    "scorer_image_digest": scoring.get("scorer_image_digest"),
                    "scored_at": scoring.get("scored_at"),
                }
            pages = dict(res.get("pages") or {})
            status = str(res.get("status", "finished"))
            failed_rate = round(accuracy_failed_rate(pages), 4)
            valid = is_accuracy_valid(status, pages)
            entries.append(
                {
                    "model": model_id,
                    "model_name": model_display_name(inputs.models, model_id),
                    "status": status,
                    "valid": valid,
                    "failed_rate": failed_rate,
                    "failure_reason": res.get("failure_reason"),
                    "overall": overall,
                    "metrics": metrics,
                    "by_doc_type": by_doc_type,
                    "pages": pages,
                    "timings_summary": dict(res.get("timings_summary") or {}),
                    "scorer": scorer_meta,
                }
            )

        def _rank_key(
            row: dict[str, Any], *, hib: bool = higher_is_better
        ) -> tuple[int, float, str]:
            val = row["overall"]
            if not is_accuracy_row_valid(row):
                tier = 1 if row.get("status") == "finished" else 2
                return (tier, 0.0, str(row["model"]))
            if val is None:
                return (2, 0.0, str(row["model"]))
            return (0, -float(val) if hib else float(val), str(row["model"]))

        entries.sort(key=_rank_key)
        allow_out = bool(ds.license.get("allow_output_redistribution", False)) if ds else False
        allow_img = bool(ds.license.get("allow_image_redistribution", False)) if ds else False
        out[ds_id] = {
            "id": ds_id,
            "name": ds.name if ds else ds_id,
            "version": ds.version if ds else str(items[0][1].get("dataset_version", "")),
            "kind": ds.kind if ds else "synthetic",
            "wave": ds.wave if ds else 1,
            "headline_metric": headline_metric,
            "higher_is_better": higher_is_better,
            "doc_types": sorted(discovered_doc_types),
            "allow_output_redistribution": allow_out,
            "allow_image_redistribution": allow_img,
            "attribution": dataset_attribution(ds),
            "results": entries,
        }
    return out


def _build_validation_gate(inputs: ReportInputs) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    for model_id, model in sorted(inputs.models.items()):
        for pub in model.published_scores:
            ds_id = str(pub.get("dataset", ""))
            pub_val = pub.get("value")
            if isinstance(pub_val, bool) or not isinstance(pub_val, (int, float)):
                continue
            res = inputs.accuracy_results.get((model_id, ds_id))
            if res is None or not is_accuracy_valid(str(res.get("status", "")), res.get("pages")):
                continue
            pub_ver = pub.get("version")
            res_ver = res.get("dataset_version")
            if pub_ver is not None and str(pub_ver) != str(res_ver or ""):
                continue
            scoring = res.get("scoring")
            if not isinstance(scoring, Mapping):
                continue
            metric_key = str(pub.get("metric") or "overall")
            metrics_map = scoring.get("metrics") or {}
            raw_measured = (
                metrics_map[metric_key]
                if metric_key != "overall"
                and isinstance(metrics_map, Mapping)
                and metric_key in metrics_map
                else scoring.get("overall")
            )
            if isinstance(raw_measured, bool) or not isinstance(raw_measured, (int, float)):
                continue
            measured = float(raw_measured)
            published = float(pub_val)
            diff = round(abs(measured - published), 4)
            checks.append(
                {
                    "model": model_id,
                    "model_name": model.name,
                    "dataset": ds_id,
                    "published_score": published,
                    "measured_score": measured,
                    "diff": diff,
                    "passed": diff <= _VALIDATION_TOLERANCE_POINTS,
                    "url": pub.get("url"),
                }
            )

    omnidoc_checks = [c for c in checks if "omnidoc" in c["dataset"].lower()]
    passing_count = sum(1 for c in omnidoc_checks if c["passed"])
    return {
        "passed": passing_count >= _VALIDATION_REQUIRED_COUNT,
        "required_count": _VALIDATION_REQUIRED_COUNT,
        "tolerance_points": _VALIDATION_TOLERANCE_POINTS,
        "checks": checks,
    }


def _build_coverage(inputs: ReportInputs) -> dict[str, Any]:
    active_models = [
        inputs.models[m] for m in sorted(inputs.configured_model_ids) if m in inputs.models
    ] or list(inputs.models.values())
    models_total = len(active_models)
    wave = max((m.wave for m in active_models), default=1)
    active_datasets = [
        inputs.datasets[d]
        for d in sorted(inputs.configured_dataset_ids)
        if d in inputs.datasets
        and not inputs.datasets[d].is_private
        and inputs.datasets[d].kind != "probe"
    ]

    models_done = 0
    has_missing_expected = False
    for model in active_models:
        expected_ds = [
            ds for ds in active_datasets if ds.wave <= model.wave or ds.kind == "synthetic"
        ]
        acc_ok = all((model.id, ds.id) in inputs.accuracy_results for ds in expected_ds)
        has_any_acc = any(m == model.id for m, _ in inputs.accuracy_results)
        spd_ok = True
        if inputs.has_speed_set or inputs.speed_results:
            spd_ok = all((model.id, s) in inputs.speed_results for s in model.supported_shapes)
        if (expected_ds and acc_ok and spd_ok) or (not expected_ds and has_any_acc and spd_ok):
            models_done += 1
        else:
            has_missing_expected = True

    return {
        "models_done": models_done,
        "models_total": models_total,
        "wave": wave,
        "is_partial": models_total == 0 or models_done < models_total or has_missing_expected,
    }


def _build_method(inputs: ReportInputs, price_region: str, results_date: str) -> dict[str, Any]:
    shapes_summary = {
        sid: {
            "description": spec.description,
            "machine_type": spec.machine_type,
            "vcpus": spec.vcpus,
            "memory_gb": spec.memory_gb,
            "gpu": spec.gpu,
            "gpu_summary": (
                f"{spec.gpu.get('count', 1)}x {spec.gpu.get('type')} "
                f"({spec.gpu.get('memory_gb')} GB)"
                if spec.gpu
                else None
            ),
            "boot_disk": spec.boot_disk,
            "provisioning_order": list(spec.provisioning_order),
        }
        for sid, spec in sorted(inputs.shapes.shapes.items())
    }
    datasets_summary = [
        {
            "id": ds.id,
            "name": ds.name,
            "version": ds.version,
            "kind": ds.kind,
            "wave": ds.wave,
            "page_count": ds.page_count,
            "headline_metric": str(ds.metrics.get("headline", "overall")),
            "render": dict(ds.render),
            "scorer": ds.scorer,
            "license_spdx": ds.license.get("spdx"),
            "license_name": ds.license.get("name"),
            "license_url": ds.license.get("url"),
            "source_url": dataset_source_url(ds),
            "allow_output_redistribution": bool(ds.license.get("allow_output_redistribution")),
            "allow_image_redistribution": bool(ds.license.get("allow_image_redistribution")),
            "attribution": dataset_attribution(ds),
        }
        for _, ds in sorted(inputs.datasets.items())
        if not ds.is_private
    ]
    return {
        "harness_version": HARNESS_VERSION,
        "results_date": results_date,
        "price_date": inputs.price_file.effective_date,
        "price_region": price_region,
        "price_source": dict(inputs.price_file.source),
        "shapes": shapes_summary,
        "datasets": datasets_summary,
        "known_limits": [
            HEADING_CAVEAT,
            (
                "Portuguese custom set measures clean 200 DPI renders of born-digital PDFs "
                "rather than real camera/scanner captures and reports text accuracy only."
            ),
            (
                "Managed cloud APIs and embedded PDF text extraction are excluded; "
                "every page is rendered to an image."
            ),
        ],
        "reproduce_commands": ["./bench run --local", "./bench plan", "./bench report"],
    }


def build_report_data(
    *,
    repo_root: Path,
    results_dir: Path,
    price_file: Path,
    region: str | None = None,
) -> dict[str, Any]:
    """Assemble the canonical report dictionary matching the data.json schema."""
    inputs = load_report_inputs(repo_root=repo_root, results_dir=results_dir, price_file=price_file)
    price_region = region or inputs.price_file.reference_region
    if price_region not in inputs.price_file.regions:
        price_region = inputs.price_file.reference_region
    available_regions = [price_region] + sorted(
        r for r in inputs.price_file.regions if r != price_region
    )

    now_utc = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    created_dates = [
        str(res["created_at"])[:10]
        for res in (
            *inputs.accuracy_results.values(),
            *inputs.speed_results.values(),
            *inputs.probe_results.values(),
        )
        if res.get("created_at")
    ]
    results_date = max(created_dates) if created_dates else now_utc[:10]

    speed_matrix = build_speed_cost_matrix(inputs, price_region, available_regions)
    accuracy_by_dataset = _build_accuracy_by_dataset(inputs)
    validation_gate = _build_validation_gate(inputs)
    models_out = build_models_section(inputs, speed_matrix, accuracy_by_dataset)
    robustness = build_robustness(inputs)
    features = build_features(inputs, models_out, accuracy_by_dataset, robustness)

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_utc,
        "results_date": results_date,
        "price_date": inputs.price_file.effective_date,
        "price_region": price_region,
        "available_regions": available_regions,
        "coverage": _build_coverage(inputs),
        "validation_gate": validation_gate,
        "models": models_out,
        "speed_cost_matrix": speed_matrix,
        "accuracy_by_dataset": accuracy_by_dataset,
        "features": features,
        "robustness": robustness,
        "examples": list(inputs.examples),
        "method": _build_method(inputs, price_region, results_date),
    }
