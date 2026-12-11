"""Feature table and robustness aggregation for ocrbench.report."""

from collections.abc import Mapping
from typing import Any

from ocrbench.manifests import DatasetManifest, ModelManifest
from ocrbench.report.loader import ReportInputs
from ocrbench.report.validity import is_accuracy_row_valid

FEATURE_COLUMNS: tuple[dict[str, str], ...] = (
    {"id": "heading_hierarchy", "label": "Heading Hierarchy", "default_provenance": "measured"},
    {"id": "tables", "label": "Tables", "default_provenance": "measured"},
    {"id": "formulas", "label": "Formulas", "default_provenance": "measured"},
    {"id": "reading_order", "label": "Reading Order", "default_provenance": "measured"},
    {
        "id": "header_footer_removal",
        "label": "Header & Footer Removal",
        "default_provenance": "measured",
    },
    {"id": "handwriting", "label": "Handwriting", "default_provenance": "measured"},
    {"id": "languages", "label": "Languages", "default_provenance": "measured"},
    {"id": "robustness", "label": "Robustness", "default_provenance": "measured"},
    {"id": "layout_detection", "label": "Layout Detection", "default_provenance": "measured"},
    {"id": "bounding_boxes", "label": "Bounding Boxes", "default_provenance": "declared"},
    {"id": "figures_charts", "label": "Figures & Charts", "default_provenance": "declared"},
    {"id": "forms", "label": "Forms", "default_provenance": "declared"},
    {"id": "license", "label": "License", "default_provenance": "declared"},
    {"id": "commercial_use", "label": "Commercial Use", "default_provenance": "declared"},
    {"id": "gpu_mem_min_gb", "label": "Min GPU Memory (GB)", "default_provenance": "declared"},
    {"id": "output_formats", "label": "Output Formats", "default_provenance": "declared"},
    {"id": "serving_engine", "label": "Serving Engine", "default_provenance": "declared"},
)

HEADING_CAVEAT = (
    "Models process one page at a time. For multi-page hierarchy evaluation (READoc), "
    "per-page Markdown outputs are joined per document before scoring, so heading levels "
    "that depend on earlier pages may be judged harshly."
)


def model_display_name(models: Mapping[str, ModelManifest], model_id: str) -> str:
    """Return human-readable model name or fall back to model_id."""
    manifest = models.get(model_id)
    return manifest.name if manifest is not None else model_id


def model_kind(models: Mapping[str, ModelManifest], model_id: str) -> str:
    """Return model kind or 'unknown' when manifest is absent."""
    manifest = models.get(model_id)
    return manifest.kind if manifest is not None else "unknown"


def build_robustness(inputs: ReportInputs) -> list[dict[str, Any]]:
    """Collect failed/cutoff/looped page counts and CPU-bound flags across all tests."""
    rows: list[dict[str, Any]] = []
    for (model_id, ds_id), res in sorted(inputs.accuracy_results.items()):
        pages = res.get("pages") or {}
        total = int(pages.get("total", 0))
        failed = int(pages.get("failed", 0))
        rows.append(
            {
                "model": model_id,
                "model_name": model_display_name(inputs.models, model_id),
                "kind": model_kind(inputs.models, model_id),
                "test_kind": "accuracy",
                "target": ds_id,
                "status": str(res.get("status", "finished")),
                "pages_total": total,
                "pages_succeeded": int(pages.get("succeeded", 0)),
                "pages_failed": failed,
                "pages_cutoff": int(pages.get("cutoff", 0)),
                "pages_looped": int(pages.get("looped", 0)),
                "failed_rate": round(failed / total, 4) if total > 0 else 0.0,
                "cpu_bound": False,
                "failure_reason": res.get("failure_reason"),
            }
        )

    for (model_id, shape_id), res in sorted(inputs.speed_results.items()):
        summary = res.get("summary") or {}
        passes = res.get("passes") or []
        total = sum(int(p.get("pages_processed", 0)) for p in passes if isinstance(p, Mapping))
        failed = int(
            summary.get(
                "failed_pages_total",
                sum(int(p.get("failed_pages", 0)) for p in passes if isinstance(p, Mapping)),
            )
        )
        rows.append(
            {
                "model": model_id,
                "model_name": model_display_name(inputs.models, model_id),
                "kind": model_kind(inputs.models, model_id),
                "test_kind": "speed",
                "target": shape_id,
                "status": str(res.get("status", "finished")),
                "pages_total": total,
                "pages_succeeded": max(0, total - failed),
                "pages_failed": failed,
                "pages_cutoff": int(summary.get("cutoff_pages_total", 0)),
                "pages_looped": int(summary.get("looped_pages_total", 0)),
                "failed_rate": round(failed / total, 4) if total > 0 else 0.0,
                "cpu_bound": bool(summary.get("cpu_bound", False)),
                "failure_reason": res.get("failure_reason"),
            }
        )

    for model_id, res in sorted(inputs.probe_results.items()):
        pages = res.get("pages") or {}
        total = int(pages.get("total", 0))
        failed = int(pages.get("failed", 0))
        rows.append(
            {
                "model": model_id,
                "model_name": model_display_name(inputs.models, model_id),
                "kind": model_kind(inputs.models, model_id),
                "test_kind": "probe",
                "target": "probes",
                "status": str(res.get("status", "finished")),
                "pages_total": total,
                "pages_succeeded": int(pages.get("succeeded", 0)),
                "pages_failed": failed,
                "pages_cutoff": int(pages.get("cutoff", 0)),
                "pages_looped": int(pages.get("looped", 0)),
                "failed_rate": round(failed / total, 4) if total > 0 else 0.0,
                "cpu_bound": False,
                "failure_reason": res.get("failure_reason"),
            }
        )
    return rows


def _find_dataset_metric(
    model_id: str,
    datasets: Mapping[str, DatasetManifest],
    accuracy_by_dataset: Mapping[str, Mapping[str, Any]],
    *,
    preferred_datasets: tuple[str, ...],
    metric_keys: tuple[str, ...],
    feature_tag: str,
) -> tuple[float | None, str | None]:
    ordered_ds: list[str] = list(preferred_datasets)
    for ds_id, ds in sorted(datasets.items()):
        if feature_tag in ds.feature_mapping and ds_id not in ordered_ds:
            ordered_ds.append(ds_id)

    for ds_id in ordered_ds:
        block = accuracy_by_dataset.get(ds_id)
        if not block:
            continue
        for row in block.get("results", []):
            if row["model"] != model_id or not is_accuracy_row_valid(row):
                continue
            metrics = row.get("metrics") or {}
            by_doc = row.get("by_doc_type") or {}
            for key in metric_keys:
                if isinstance(metrics.get(key), (int, float)):
                    return round(float(metrics[key]), 2), ds_id
                doc_entry = by_doc.get(key)
                if isinstance(doc_entry, Mapping):
                    for sub_k in ("score", "pass_rate", "similarity", "overall"):
                        if isinstance(doc_entry.get(sub_k), (int, float)):
                            return round(float(doc_entry[sub_k]), 2), ds_id
            if row.get("overall") is not None and ds_id in preferred_datasets:
                return round(float(row["overall"]), 2), ds_id
    return None, None


def _cell(
    value: Any,
    provenance: str,
    notes: str | None = None,
    evidence_urls: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "value": value,
        "provenance": provenance,
        "notes": notes,
        "evidence_urls": evidence_urls or [],
    }


def _build_model_feature_cells(
    model_id: str,
    inputs: ReportInputs,
    accuracy_by_dataset: Mapping[str, Mapping[str, Any]],
    robustness_rows: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    manifest = inputs.models.get(model_id)
    caps = manifest.capabilities if manifest else {}
    lic = manifest.license if manifest else {}
    evidence = [str(u) for u in caps.get("evidence_urls", [])] if caps else []
    probe_checks = (inputs.probe_results.get(model_id) or {}).get("checks") or {}

    metric_specs = (
        (
            "heading_hierarchy",
            ("readoc",),
            ("logical_teds", "head_teds", "heading_hierarchy", "heading"),
        ),
        ("tables", ("omnidocbench", "olmocr_bench"), ("table_teds", "table", "table_tests")),
        ("formulas", ("omnidocbench", "olmocr_bench"), ("formula_cdm", "formula", "arxiv_math")),
        ("reading_order", ("omnidocbench", "olmocr_bench"), ("reading_order", "order")),
        ("header_footer_removal", ("olmocr_bench",), ("headers_footers", "header_footer_removal")),
        ("handwriting", ("bressay",), ("handwriting", "cer", "overall")),
        ("languages", ("portuguese", "mdpbench"), ("languages", "pt", "overall")),
        ("layout_detection", ("omnidocbench",), ("layout_detection", "layout_map")),
    )
    cells: dict[str, dict[str, Any]] = {}
    for col_id, pref_ds, keys in metric_specs:
        val, src = _find_dataset_metric(
            model_id,
            inputs.datasets,
            accuracy_by_dataset,
            preferred_datasets=pref_ds,
            metric_keys=keys,
            feature_tag=col_id,
        )
        cells[col_id] = _cell(val, "measured", src)

    model_rob = [r for r in robustness_rows if r["model"] == model_id and r["pages_total"] > 0]
    if model_rob:
        tot_p = sum(r["pages_total"] for r in model_rob)
        fail_p = sum(r["pages_failed"] + r["pages_cutoff"] + r["pages_looped"] for r in model_rob)
        cells["robustness"] = _cell(
            f"{((tot_p - fail_p) / tot_p) * 100.0:.1f}% clean",
            "measured",
            f"{fail_p}/{tot_p} failed/cutoff/looped",
        )
    else:
        cells["robustness"] = _cell(None, "measured", "Not measured")

    for cap_key in ("bounding_boxes", "figures_charts", "forms"):
        p_info = probe_checks.get(cap_key)
        note = (
            f"probe={p_info.get('probe_status', 'checked')}"
            if isinstance(p_info, Mapping)
            else None
        )
        cells[cap_key] = _cell(caps.get(cap_key, "unknown"), "declared", note, evidence)

    cells["license"] = _cell(lic.get("spdx", "unknown"), "declared")
    cells["commercial_use"] = _cell(lic.get("commercial_use", "unknown"), "declared")
    cells["gpu_mem_min_gb"] = _cell(manifest.gpu_mem_min_gb if manifest else None, "declared")
    cells["output_formats"] = _cell(
        ", ".join(caps.get("output_formats", [])) if caps else "", "declared"
    )
    cells["serving_engine"] = _cell(
        manifest.serving.get("engine", "") if manifest else "", "declared"
    )
    return cells


def build_features(
    inputs: ReportInputs,
    models_out: list[dict[str, Any]],
    accuracy_by_dataset: Mapping[str, Mapping[str, Any]],
    robustness_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build feature comparison rows with explicit 'measured' vs 'declared' provenance."""
    rows = [
        {
            "model": str(m["id"]),
            "model_name": str(m["name"]),
            "cells": _build_model_feature_cells(
                str(m["id"]), inputs, accuracy_by_dataset, robustness_rows
            ),
        }
        for m in models_out
    ]
    return {"caveat": HEADING_CAVEAT, "columns": list(FEATURE_COLUMNS), "rows": rows}
