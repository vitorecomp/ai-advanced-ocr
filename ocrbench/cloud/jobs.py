"""Bucket locking, Terraform template lookup, and VM job batch builders."""

from __future__ import annotations

import itertools
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ocrbench.cloud.clients import LockError
from ocrbench.cloud.context import CloudContext, RepoAssets
from ocrbench.errors import ConfigError
from ocrbench.identity import normalize_model_settings
from ocrbench.planner import PlannedTest, RunPlan
from ocrbench.shapes import ShapeSpec

TEST_TIMEOUT_FACTOR = 2.5
MIN_TEST_TIMEOUT_SECONDS = 1800
# Boot, driver install, image pull, weights download and uploads before and after a test.
VM_LIFETIME_MARGIN_SECONDS = 900


@dataclass
class QueuedBatch:
    """Group of pending tests assigned to one machine shape."""

    shape: ShapeSpec
    tests: list[PlannedTest]
    forced_provisioning: str | None = None
    deprioritized_zones: tuple[str, ...] = ()
    deprioritized_regions: tuple[str, ...] = ()


def acquire_bucket_lock(ctx: CloudContext, bucket: str, run_id: str, ttl_seconds: int) -> str:
    """Acquire locks/active_run.json in the working bucket, honoring TTL expiration."""
    lock_uri = f"gs://{bucket}/locks/active_run.json"
    now = datetime.now(UTC)
    if ctx.client.gs_exists(lock_uri):
        raw = json.loads(ctx.client.gs_read_bytes(lock_uri).decode("utf-8"))
        holder = str(raw.get("run_id", "unknown"))
        started_str = str(raw.get("started_at", ""))
        holder_ttl = int(raw.get("ttl_seconds", ttl_seconds))
        expired = False
        if started_str:
            try:
                started_dt = datetime.fromisoformat(started_str.replace("Z", "+00:00"))
                expired = now >= (started_dt + timedelta(seconds=holder_ttl))
            except ValueError:
                expired = False
        if not expired and not ctx.options.get("force_unlock"):
            raise LockError(
                f"Active run lock held by {holder!r} (started {started_str}, ttl={holder_ttl}s)."
            )
        ctx.client.gs_delete(lock_uri)

    payload = json.dumps(
        {
            "run_id": run_id,
            "started_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "ttl_seconds": ttl_seconds,
        }
    ).encode("utf-8")
    ctx.client.gs_write_bytes(lock_uri, payload, if_generation_match=0)
    return lock_uri


def release_bucket_lock(ctx: CloudContext, lock_uri: str, run_id: str) -> None:
    """Release locks/active_run.json only if still owned by run_id."""
    try:
        if not ctx.client.gs_exists(lock_uri):
            return
        raw = json.loads(ctx.client.gs_read_bytes(lock_uri).decode("utf-8"))
        if raw.get("run_id") == run_id:
            ctx.client.gs_delete(lock_uri)
    except Exception:
        pass


def lookup_templates(ctx: CloudContext) -> dict[str, dict[str, Any]]:
    """Resolve instance template metadata from options or Terraform outputs."""
    explicit = ctx.options.get("templates")
    if isinstance(explicit, dict):
        return dict(explicit)
    if not (ctx.infra_dir.is_dir() and list(ctx.infra_dir.glob("*.tf"))):
        raise ConfigError(
            f"No Terraform files in {ctx.infra_dir} and no explicit 'templates' provided."
        )
    try:
        outputs = ctx.client.terraform_output(ctx.infra_dir)
    except Exception as first_exc:
        state_bucket = ctx.local_config.state_bucket.strip()
        if not state_bucket:
            raise ConfigError(
                f"Failed to read Terraform outputs in {ctx.infra_dir}: {first_exc}"
            ) from first_exc
        try:
            ctx.client.terraform_init(ctx.infra_dir, state_bucket, state_prefix="ocrbench/infra")
            outputs = ctx.client.terraform_output(ctx.infra_dir)
        except Exception as exc:
            raise ConfigError(
                f"Failed to read Terraform instance_templates in {ctx.infra_dir}: {exc}"
            ) from exc
    tpls = outputs.get("instance_templates")
    if not isinstance(tpls, dict) or not tpls:
        raise ConfigError(
            f"Terraform output missing non-empty 'instance_templates' in {ctx.infra_dir}; "
            "run './bench infra' first."
        )
    return dict(tpls)


def _extract_tpl_ref(entry: Any) -> str | None:
    if isinstance(entry, dict):
        ref = entry.get("self_link_unique") or entry.get("self_link") or entry.get("id")
        if isinstance(ref, str) and ref:
            return ref
    return None


def _matches_tpl_meta(
    entry: Any, *, region: str, shape_id: str, provisioning: str, short_prov: str
) -> bool:
    if not isinstance(entry, dict):
        return False
    if entry.get("region") != region or entry.get("shape") != shape_id:
        return False
    prov_val = str(entry.get("provisioning_model") or "").strip().lower()
    return prov_val in {provisioning.lower(), short_prov.lower()}


def template_ref_or_none(
    templates: dict[str, dict[str, Any]],
    shape_id: str,
    provisioning: str,
    *,
    region: str | None = None,
    allow_legacy: bool = True,
) -> str | None:
    """Resolve template URI/name for (shape_id, provisioning, region), or None if absent."""
    short_prov = "flex" if provisioning == "flex_start" else provisioning
    if region:
        for key in (f"{region}__{shape_id}_{provisioning}", f"{region}__{shape_id}_{short_prov}"):
            ref = _extract_tpl_ref(templates.get(key))
            if ref:
                return ref
        for entry in templates.values():
            if _matches_tpl_meta(
                entry,
                region=region,
                shape_id=shape_id,
                provisioning=provisioning,
                short_prov=short_prov,
            ):
                ref = _extract_tpl_ref(entry)
                if ref:
                    return ref
    if allow_legacy:
        for key in (f"{shape_id}_{provisioning}", f"{shape_id}_{short_prov}"):
            ref = _extract_tpl_ref(templates.get(key))
            if ref:
                return ref
    return None


def template_ref(
    templates: dict[str, dict[str, Any]],
    shape_id: str,
    provisioning: str,
    *,
    region: str | None = None,
) -> str:
    """Return instance template URI/name for (shape_id, provisioning, optional region)."""
    ref = template_ref_or_none(templates, shape_id, provisioning, region=region, allow_legacy=True)
    if ref:
        return ref
    region_desc = f"region={region!r}, " if region else ""
    raise ConfigError(
        f"Missing Terraform instance template for {region_desc}shape={shape_id!r}, "
        f"provisioning={provisioning!r}; run './bench infra' first."
    )


def job_timeout_seconds(
    estimated_seconds: float,
    max_run_seconds: int,
    *,
    total_pages: int | None = None,
    completed_pages: int = 0,
) -> int:
    """Return the kill deadline of one test inside the machine.

    2.5x the estimate (scaled to remaining pages when resuming) and never under 30 minutes,
    always inside the machine's hard lifetime minus VM_LIFETIME_MARGIN_SECONDS.
    """
    effective_estimated = float(estimated_seconds)
    if total_pages is not None and total_pages > 0 and completed_pages > 0:
        remaining_pages = max(0, total_pages - completed_pages)
        effective_estimated = effective_estimated * (remaining_pages / total_pages)
    wanted = max(int(effective_estimated * TEST_TIMEOUT_FACTOR), MIN_TEST_TIMEOUT_SECONDS)
    ceiling = max(int(max_run_seconds) - VM_LIFETIME_MARGIN_SECONDS, MIN_TEST_TIMEOUT_SECONDS)
    return min(wanted, ceiling)


def build_job_test_entry(
    item: PlannedTest,
    assets: RepoAssets,
    bucket: str,
    *,
    completed_pages: int = 0,
) -> dict[str, Any]:
    """Build one test entry inside runs/<run_id>/jobs/<machine_name>.json."""
    model = assets.models[item.model]
    assets.images_lock.model_digest(model.id)
    image_ref = assets.images_lock.models[model.id].full_ref(assets.images_lock.registry)
    total_pages: int | None = None
    effective_completed = 0
    if item.kind == "accuracy":
        ds = assets.datasets[str(item.identity["dataset"])]
        input_uri = f"gs://{bucket}/datasets/{ds.id}/{ds.manifest_sha256[:12]}"
        total_pages = ds.page_count
        effective_completed = max(0, completed_pages)
    elif item.kind == "probe":
        ds = next(
            d
            for d in assets.datasets.values()
            if d.kind == "probe" and d.manifest_sha256 == item.identity.get("manifest_sha256")
        )
        input_uri = f"gs://{bucket}/datasets/{ds.id}/{ds.manifest_sha256[:12]}"
        total_pages = ds.page_count
        effective_completed = max(0, completed_pages)
    else:
        assert assets.speed_set is not None
        input_uri = f"gs://{bucket}/speed-sets/{assets.speed_set.content_sha256[:12]}"

    return {
        "test_key": item.test_key,
        "kind": item.kind,
        "model": model.id,
        "image_ref": image_ref,
        "input_gcs_uri": input_uri,
        "output_gcs_uri": f"gs://{bucket}/tests/{item.test_key}",
        "model_config": {
            "model": model.id,
            "model_version": model.model_version,
            "adapter": model.adapter,
            "effective_settings": normalize_model_settings(model, kind=item.kind),
            "returns_boxes": bool(model.capabilities.get("returns_boxes", False)),
            "accuracy_pages_in_flight": int(model.serving.get("accuracy_pages_in_flight") or 1),
            "max_pages_in_flight": int(model.serving.get("max_pages_in_flight") or 64),
            "weights": [dict(w) for w in model.weights],
        },
        "weights": [dict(w) for w in model.weights],
        "timeout_seconds": job_timeout_seconds(
            item.estimated_seconds,
            assets.shapes.shapes[item.shape].max_run_seconds,
            total_pages=total_pages,
            completed_pages=effective_completed,
        ),
    }


def pack_batches(plan: RunPlan, shapes: dict[str, ShapeSpec]) -> list[QueuedBatch]:
    """Pack pending tests into per-shape VM batches bounded by shape.max_run_seconds.

    Batches of different shapes are interleaved (cpu, l4, large, cpu, ...): their quotas are
    independent, so CPU and GPU machines start side by side instead of one shape at a time.
    """
    by_shape: dict[str, list[PlannedTest]] = {}
    for item in plan.pending:
        by_shape.setdefault(item.shape, []).append(item)

    per_shape: list[list[QueuedBatch]] = []
    for shape_id, items in sorted(by_shape.items()):
        shape = shapes[shape_id]
        budget_s = max(shape.max_run_seconds * 0.85, 600.0)
        shape_batches: list[QueuedBatch] = []
        cur: list[PlannedTest] = []
        cur_s = 0.0
        for item in items:
            if cur and (cur_s + item.estimated_seconds > budget_s):
                shape_batches.append(QueuedBatch(shape=shape, tests=cur))
                cur = []
                cur_s = 0.0
            cur.append(item)
            cur_s += item.estimated_seconds
        if cur:
            shape_batches.append(QueuedBatch(shape=shape, tests=cur))
        per_shape.append(shape_batches)
    return [
        batch for group in itertools.zip_longest(*per_shape) for batch in group if batch is not None
    ]


def sanitize_label(val: str) -> str:
    """Normalize a string for GCP Compute Engine resource labels."""
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in val.lower())
    return cleaned[:63].strip("-_") or "none"


def vm_metadata_and_labels(
    ctx: CloudContext,
    *,
    run_id: str,
    shape_id: str,
    prov: str,
    machine_name: str,
    zone: str,
    bucket: str,
    job_uri: str,
    hf_secret: str,
) -> tuple[dict[str, str], dict[str, str], dict[str, Path]]:
    """Build explicit VM metadata, labels, and startup-script file mapping."""
    startup_script = ctx.infra_dir / "startup" / "runner.sh"
    if not startup_script.is_file():
        raise ConfigError(f"Missing VM startup script: {startup_script}")
    metadata = {
        "block-project-ssh-keys": "TRUE",
        "enable-oslogin": "TRUE",
        "ocrbench-job-uri": job_uri,
        "ocrbench-bucket": bucket,
        "ocrbench-machine-name": machine_name,
        "ocrbench-zone": zone,
        "ocrbench-hf-secret": hf_secret,
    }
    metadata_from_file = {"startup-script": startup_script}
    labels = {
        "managed-by": "ocrbench",
        "workload": "ocrbench",
        "ocrbench-run-id": sanitize_label(run_id),
        "ocrbench-shape": sanitize_label(shape_id),
        "ocrbench-provisioning": sanitize_label(prov),
    }
    return metadata, labels, metadata_from_file
