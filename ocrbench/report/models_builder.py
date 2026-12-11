"""Model summary aggregation for ocrbench.report."""

from collections.abc import Mapping
from typing import Any

from ocrbench.manifests import DatasetManifest
from ocrbench.report.loader import ReportInputs
from ocrbench.report.validity import is_accuracy_row_valid


def dataset_source_url(ds: DatasetManifest | None) -> str | None:
    """Return canonical external source URL (or repo-relative path) for a dataset."""
    if ds is None:
        return None
    raw = str(ds.source.get("url_or_repo") or "").strip()
    if not raw:
        return None
    if raw.startswith(("http://", "https://")):
        return raw
    if str(ds.source.get("type", "")) == "huggingface":
        return f"https://huggingface.co/datasets/{raw}"
    return raw


def dataset_attribution(ds: DatasetManifest | None) -> dict[str, Any] | None:
    """Return attribution metadata for datasets allowing output redistribution."""
    if ds is None or ds.is_private or not bool(ds.license.get("allow_output_redistribution")):
        return None
    return {
        "dataset": ds.id,
        "dataset_name": ds.name,
        "license_spdx": ds.license.get("spdx"),
        "license_name": ds.license.get("name"),
        "license_url": ds.license.get("url"),
        "source_url": dataset_source_url(ds),
    }


def _pick_headline_accuracy(
    model_id: str,
    accuracy_by_dataset: Mapping[str, Mapping[str, Any]],
) -> tuple[str | None, float | None]:
    candidates: list[tuple[int, str, float]] = []
    for ds_id, ds_block in accuracy_by_dataset.items():
        for row in ds_block.get("results", []):
            if (
                row["model"] == model_id
                and is_accuracy_row_valid(row)
                and row["overall"] is not None
            ):
                priority = 0 if "omnidoc" in ds_id.lower() else 1
                candidates.append((priority, ds_id, float(row["overall"])))
    if not candidates:
        return None, None
    candidates.sort(key=lambda item: (item[0], item[1]))
    _, best_ds, best_score = candidates[0]
    return best_ds, best_score


def _pick_cheapest_speed(
    model_id: str,
    speed_matrix: list[dict[str, Any]],
) -> dict[str, Any] | None:
    valid_rows = [
        row
        for row in speed_matrix
        if row["model"] == model_id
        and row["valid"]
        and row["cost_per_1k_pages_usd"].get("on_demand") is not None
    ]
    if not valid_rows:
        return None
    valid_rows.sort(key=lambda r: (float(r["cost_per_1k_pages_usd"]["on_demand"]), str(r["shape"])))
    return valid_rows[0]


def _build_model_raw_outputs(model_id: str, inputs: ReportInputs) -> list[dict[str, Any]]:
    outputs: list[dict[str, Any]] = []
    for (res_model, ds_id), res in sorted(inputs.accuracy_results.items()):
        if res_model != model_id:
            continue
        ds = inputs.datasets.get(ds_id)
        allow_out = bool(ds and not ds.is_private and ds.license.get("allow_output_redistribution"))
        raw_out = res.get("raw_outputs") or {}
        publishable = allow_out and bool(raw_out.get("publishable", False))
        outputs.append(
            {
                "dataset": ds_id,
                "dataset_version": str(res.get("dataset_version", "")),
                "archive_name": raw_out.get("archive_name") if publishable else None,
                "archive_sha256": raw_out.get("archive_sha256") if publishable else None,
                "archive_tag": raw_out.get("archive_tag") if publishable else None,
                "publishable": publishable,
                "url": raw_out.get("url") if publishable else None,
                "attribution": dataset_attribution(ds) if publishable else None,
            }
        )
    return outputs


def _collect_model_failures(model_id: str, inputs: ReportInputs) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    for (m_id, target), res in sorted(
        [*inputs.accuracy_results.items(), *inputs.speed_results.items()]
    ):
        if m_id == model_id and res.get("status") == "failed_permanent":
            reason = res.get("failure_reason") or {}
            failures.append(
                {
                    "kind": str(res.get("kind")),
                    "target": target,
                    "category": str(reason.get("category", "model_error")),
                    "message": str(reason.get("message", "")),
                    "detail": str(reason.get("detail", "")),
                }
            )
    probe_res = inputs.probe_results.get(model_id)
    if probe_res and probe_res.get("status") == "failed_permanent":
        reason = probe_res.get("failure_reason") or {}
        failures.append(
            {
                "kind": "probe",
                "target": "probes",
                "category": str(reason.get("category", "model_error")),
                "message": str(reason.get("message", "")),
                "detail": str(reason.get("detail", "")),
            }
        )
    return failures


def _build_single_model_entry(
    model_id: str,
    inputs: ReportInputs,
    speed_matrix: list[dict[str, Any]],
    accuracy_by_dataset: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    manifest = inputs.models.get(model_id)
    acc_ds, acc_score = _pick_headline_accuracy(model_id, accuracy_by_dataset)
    cheapest = _pick_cheapest_speed(model_id, speed_matrix)

    headline: dict[str, Any] | None = None
    if cheapest is not None:
        headline = {
            "shape": cheapest["shape"],
            "machine_type": cheapest["machine_type"],
            "pages_per_second": cheapest["pages_per_second_median"],
            "startup_seconds": cheapest["startup_seconds"],
            "cpu_bound": cheapest["cpu_bound"],
            "accuracy_score": acc_score,
            "accuracy_dataset": acc_ds,
            "hourly_usd": cheapest["hourly_usd"],
            "cost_per_1k_pages_usd": cheapest["cost_per_1k_pages_usd"],
        }
    elif acc_score is not None:
        headline = {
            "shape": None,
            "machine_type": None,
            "pages_per_second": None,
            "startup_seconds": None,
            "cpu_bound": False,
            "accuracy_score": acc_score,
            "accuracy_dataset": acc_ds,
            "hourly_usd": None,
            "cost_per_1k_pages_usd": None,
        }

    all_res = (*inputs.accuracy_results.values(), *inputs.speed_results.values())
    sample_res = next((r for r in all_res if r.get("model") == model_id), {})
    image_digest = next(
        (
            str(r["image_digest"])
            for r in all_res
            if r.get("model") == model_id and r.get("image_digest")
        ),
        None,
    )
    if manifest is not None:
        return {
            "id": model_id,
            "name": manifest.name,
            "kind": manifest.kind,
            "wave": manifest.wave,
            "first_four": manifest.first_four,
            "model_version": manifest.model_version,
            "license": {
                "spdx": manifest.license.get("spdx"),
                "name": manifest.license.get("name"),
                "commercial_use": manifest.license.get("commercial_use", "unknown"),
                "url": manifest.license.get("url"),
                "notes": manifest.license.get("notes"),
            },
            "weights": [dict(w) for w in manifest.weights],
            "image_digest": image_digest,
            "serving": dict(manifest.serving),
            "hardware": {
                "supported_shapes": list(manifest.supported_shapes),
                "accuracy_shape": manifest.effective_accuracy_shape,
                "gpu_mem_min_gb": manifest.gpu_mem_min_gb,
            },
            "capabilities": dict(manifest.capabilities),
            "headline": headline,
            "raw_outputs": _build_model_raw_outputs(model_id, inputs),
            "failures": _collect_model_failures(model_id, inputs),
        }

    return {
        "id": model_id,
        "name": model_id,
        "kind": "unknown",
        "wave": 1,
        "first_four": False,
        "model_version": str(sample_res.get("model_version", "unknown")),
        "license": {
            "spdx": "unknown",
            "name": "Unknown",
            "commercial_use": "restricted",
            "url": None,
            "notes": None,
        },
        "weights": list(sample_res.get("weights_revisions") or []),
        "image_digest": image_digest,
        "serving": {},
        "hardware": {"supported_shapes": [], "accuracy_shape": None, "gpu_mem_min_gb": 0.0},
        "capabilities": {},
        "headline": headline,
        "raw_outputs": _build_model_raw_outputs(model_id, inputs),
        "failures": _collect_model_failures(model_id, inputs),
    }


def build_models_section(
    inputs: ReportInputs,
    speed_matrix: list[dict[str, Any]],
    accuracy_by_dataset: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Build per-model summaries including cheapest headline shape and failures."""
    all_model_ids: set[str] = set(inputs.models.keys())
    all_model_ids.update(m for m, _ in inputs.accuracy_results)
    all_model_ids.update(m for m, _ in inputs.speed_results)
    all_model_ids.update(inputs.probe_results.keys())
    return [
        _build_single_model_entry(model_id, inputs, speed_matrix, accuracy_by_dataset)
        for model_id in sorted(all_model_ids)
    ]
