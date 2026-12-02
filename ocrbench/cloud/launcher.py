"""Cloud test launcher: cross-run harvest, VM creation, flex->spot fallback, and retries."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ocrbench.cloud.clients import ProvisioningError, VMInstance
from ocrbench.cloud.collector import harvest_bucket_results
from ocrbench.cloud.context import (
    DEFAULT_HF_SECRET_ID,
    CloudContext,
    RepoAssets,
    require_cloud_config,
    resolve_repo_assets,
)
from ocrbench.cloud.jobs import (
    QueuedBatch,
    acquire_bucket_lock,
    build_job_test_entry,
    lookup_templates,
    pack_batches,
    release_bucket_lock,
    template_ref,
)
from ocrbench.constants import DEFAULT_SPENDING_LIMIT_USD, MAX_CRASH_ATTEMPTS, SCHEMA_VERSION
from ocrbench.planner import PlannedTest, RunPlan, build_plan
from ocrbench.shapes import ShapeSpec

DEFAULT_LOCK_TTL_SECONDS = 14400
DEFAULT_MAX_CONCURRENT_VMS = 4
DEFAULT_MAX_PREEMPTION_RETRIES = 3
DEFAULT_POLL_INTERVAL_SECONDS = 10.0


@dataclass
class _ActiveVM:
    vm: VMInstance
    shape: ShapeSpec
    provisioning: str
    tests: list[PlannedTest]
    prior_attempt_counts: dict[str, int]
    allow_spot_fallback: bool


@dataclass
class LaunchSummary:
    """Summary of cloud launch execution."""

    run_id: str
    vms_launched: int = 0
    preemption_retries: int = 0
    spot_fallbacks: int = 0
    exhausted_tests: list[str] = field(default_factory=list)


def _new_run_id() -> str:
    return f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"


def _sanitize_label(val: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in val.lower())
    return cleaned[:63].strip("-_") or "none"


def _count_attempts(ctx: CloudContext, bucket: str, test_key: str) -> int:
    uris = ctx.client.gs_list(f"gs://{bucket}/tests/{test_key}/attempts")
    return sum(1 for u in uris if u.endswith(".json"))


def _launch_batch_vm(
    ctx: CloudContext,
    *,
    run_id: str,
    vm_index: int,
    batch: QueuedBatch,
    assets: RepoAssets,
    templates: dict[str, dict[str, Any]],
    project_id: str,
    zone: str,
    bucket: str,
    summary: LaunchSummary,
) -> _ActiveVM:
    shape = batch.shape
    prov_order = (
        (batch.forced_provisioning,)
        if batch.forced_provisioning
        else tuple(shape.provisioning_order)
    )
    short_run = run_id.split("_")[-1]
    machine_name = f"ocrbench-{short_run}-{shape.id.replace('_', '-')}-{vm_index}"
    job_uri = f"gs://{bucket}/runs/{run_id}/jobs/{machine_name}.json"
    hf_secret = str(ctx.options.get("hf_secret_id") or DEFAULT_HF_SECRET_ID)

    prior_attempts = {
        item.test_key: _count_attempts(ctx, bucket, item.test_key) for item in batch.tests
    }
    test_entries = [build_job_test_entry(item, assets, bucket) for item in batch.tests]

    last_err: Exception | None = None
    for idx, prov in enumerate(prov_order):
        job_payload = {
            "schema_version": SCHEMA_VERSION,
            "run_id": run_id,
            "machine_name": machine_name,
            "shape": shape.id,
            "machine_type": shape.machine_type,
            "provisioning": prov,
            "gpu": shape.gpu is not None,
            "hf_secret_name": hf_secret,
            "tests": test_entries,
        }
        ctx.client.gs_write_bytes(job_uri, json.dumps(job_payload, indent=2).encode("utf-8"))

        tpl = template_ref(templates, shape.id, prov)
        wait_s = shape.flex_start_wait_seconds if prov == "flex_start" else None
        metadata = {
            "ocrbench-job-uri": job_uri,
            "ocrbench-bucket": bucket,
            "ocrbench-machine-name": machine_name,
            "ocrbench-zone": zone,
            "ocrbench-hf-secret": hf_secret,
        }
        labels = {
            "ocrbench-run-id": _sanitize_label(run_id),
            "ocrbench-shape": _sanitize_label(shape.id),
            "ocrbench-provisioning": _sanitize_label(prov),
        }
        try:
            vm = ctx.client.create_vm_from_template(
                project_id=project_id,
                zone=zone,
                name=machine_name,
                source_template=tpl,
                request_valid_for_duration=wait_s,
                metadata=metadata,
                labels=labels,
                provisioning=prov,
            )
            summary.vms_launched += 1
            if idx > 0 and prov == "spot":
                summary.spot_fallbacks += 1
            return _ActiveVM(
                vm=vm,
                shape=shape,
                provisioning=prov,
                tests=list(batch.tests),
                prior_attempt_counts=prior_attempts,
                allow_spot_fallback=("spot" in shape.provisioning_order and prov == "flex_start"),
            )
        except ProvisioningError as exc:
            last_err = exc
            has_next = idx + 1 < len(prov_order)
            if has_next and (exc.retryable_fallback or prov == "flex_start"):
                nxt = prov_order[idx + 1]
                ctx.prompter.warn(
                    f"Provisioning {prov} unavailable for {machine_name}; falling back to {nxt}."
                )
                continue
            raise
    assert last_err is not None
    raise last_err


def _handle_finished_vm(
    ctx: CloudContext,
    active: _ActiveVM,
    *,
    bucket: str,
    max_preemption_retries: int,
    preempt_counts: dict[str, int],
    queue: list[QueuedBatch],
    summary: LaunchSummary,
) -> None:
    uncompleted_crash: list[PlannedTest] = []
    uncompleted_preempt: list[PlannedTest] = []

    for item in active.tests:
        done_uri = f"gs://{bucket}/tests/{item.test_key}/DONE.json"
        fail_uri = f"gs://{bucket}/tests/{item.test_key}/FAILED_PERMANENT.json"
        if ctx.client.gs_exists(done_uri) or ctx.client.gs_exists(fail_uri):
            continue
        now_attempts = _count_attempts(ctx, bucket, item.test_key)
        if now_attempts > active.prior_attempt_counts.get(item.test_key, 0):
            if now_attempts < MAX_CRASH_ATTEMPTS:
                uncompleted_crash.append(item)
            continue
        uncompleted_preempt.append(item)

    if uncompleted_crash:
        queue.append(QueuedBatch(shape=active.shape, tests=uncompleted_crash))

    if uncompleted_preempt:
        if active.allow_spot_fallback:
            summary.spot_fallbacks += 1
            queue.append(
                QueuedBatch(
                    shape=active.shape, tests=uncompleted_preempt, forced_provisioning="spot"
                )
            )
            return
        retryable: list[PlannedTest] = []
        for item in uncompleted_preempt:
            preempt_counts[item.test_key] = preempt_counts.get(item.test_key, 0) + 1
            if preempt_counts[item.test_key] <= max_preemption_retries:
                summary.preemption_retries += 1
                retryable.append(item)
            else:
                summary.exhausted_tests.append(item.test_key)
                ctx.prompter.warn(
                    f"Preemption limit ({max_preemption_retries}) exceeded for {item.test_key[:12]}"
                )
        if retryable:
            queue.append(QueuedBatch(shape=active.shape, tests=retryable))


def _clear_forced_markers(ctx: CloudContext, bucket: str, plan: RunPlan) -> None:
    for item in plan.pending:
        for suffix in ("DONE.json", "FAILED_PERMANENT.json"):
            uri = f"gs://{bucket}/tests/{item.test_key}/{suffix}"
            if ctx.client.gs_exists(uri):
                ctx.client.gs_delete(uri)
        for attempt_uri in ctx.client.gs_list(f"gs://{bucket}/tests/{item.test_key}/attempts"):
            if attempt_uri.endswith(".json"):
                ctx.client.gs_delete(attempt_uri)


def _run_vm_loop(
    ctx: CloudContext,
    *,
    run_id: str,
    plan: RunPlan,
    assets: RepoAssets,
    project_id: str,
    zone: str,
    bucket: str,
    max_vms: int,
    max_retries: int,
    poll_s: float,
    wait_for_vms: bool,
) -> LaunchSummary:
    summary = LaunchSummary(run_id=run_id)
    templates = lookup_templates(ctx)
    queue = pack_batches(plan, assets.shapes.shapes)
    active: dict[str, _ActiveVM] = {}
    preempt_counts: dict[str, int] = {}
    vm_counter = 0

    while queue or active:
        while queue and len(active) < max_vms:
            vm_counter += 1
            avm = _launch_batch_vm(
                ctx,
                run_id=run_id,
                vm_index=vm_counter,
                batch=queue.pop(0),
                assets=assets,
                templates=templates,
                project_id=project_id,
                zone=zone,
                bucket=bucket,
                summary=summary,
            )
            active[avm.vm.name] = avm

        if not wait_for_vms or not active:
            break

        live = {
            vm.name: vm
            for vm in ctx.client.list_vms(project_id, name_prefix="ocrbench-")
            if vm.status not in {"TERMINATED", "STOPPED"}
        }
        finished_names = [name for name in active if name not in live]
        if not finished_names:
            if poll_s > 0:
                time.sleep(poll_s)
            continue
        for name in finished_names:
            avm = active.pop(name)
            _handle_finished_vm(
                ctx,
                avm,
                bucket=bucket,
                max_preemption_retries=max_retries,
                preempt_counts=preempt_counts,
                queue=queue,
                summary=summary,
            )
    return summary


def launch_pending_tests(ctx: CloudContext) -> LaunchSummary:
    """Acquire lock, harvest prior runs, build plan, launch VMs, and handle retries."""
    cfg = require_cloud_config(ctx)
    opts = ctx.options
    run_id = str(opts.get("run_id") or _new_run_id())
    ttl = int(opts.get("lock_ttl_seconds") or DEFAULT_LOCK_TTL_SECONDS)
    max_vms = max(1, int(opts.get("max_concurrent_vms") or DEFAULT_MAX_CONCURRENT_VMS))
    max_retries = int(opts.get("max_preemption_retries") or DEFAULT_MAX_PREEMPTION_RETRIES)
    poll_s = float(opts.get("poll_interval_seconds", DEFAULT_POLL_INTERVAL_SECONDS))
    wait_for_vms = bool(opts.get("wait", True))

    lock_uri = acquire_bucket_lock(ctx, cfg.working_bucket, run_id, ttl)
    try:
        assets = resolve_repo_assets(ctx, include_private=True)
        force = bool(opts.get("force", False))
        if not force:
            harvest_bucket_results(
                ctx, assets, bucket=cfg.working_bucket, region=cfg.region, force=False
            )

        kinds = tuple(opts["kind"]) if opts.get("kind") else ("accuracy", "speed", "probe")
        plan = build_plan(
            models=assets.models,
            datasets=assets.datasets,
            speed_set=assets.speed_set,
            shapes=assets.shapes,
            price_file=assets.price_file,
            images_lock=assets.images_lock,
            results_root=assets.results_dir,
            wave=opts.get("wave"),
            model_filter=set(opts["model"]) if opts.get("model") else None,
            dataset_filter=set(opts["dataset"]) if opts.get("dataset") else None,
            kinds=kinds,
            force=force,
            region=cfg.region,
            price_tier=str(opts.get("price_tier") or "on_demand"),
            spending_limit_usd=float(opts.get("max_spend_usd") or DEFAULT_SPENDING_LIMIT_USD),
            enforce_limit=True,
        )
        if not plan.pending:
            ctx.prompter.info("No pending tests to launch.")
            return LaunchSummary(run_id=run_id)

        if force:
            _clear_forced_markers(ctx, cfg.working_bucket, plan)

        return _run_vm_loop(
            ctx,
            run_id=run_id,
            plan=plan,
            assets=assets,
            project_id=cfg.project_id,
            zone=cfg.zone,
            bucket=cfg.working_bucket,
            max_vms=max_vms,
            max_retries=max_retries,
            poll_s=poll_s,
            wait_for_vms=wait_for_vms,
        )
    finally:
        release_bucket_lock(ctx, lock_uri, run_id)


def stage_launch(ctx: CloudContext) -> int:
    """CLI handler for `./bench launch`."""
    summary = launch_pending_tests(ctx)
    ctx.prompter.info(
        f"Launch {summary.run_id}: vms_launched={summary.vms_launched}, "
        f"spot_fallbacks={summary.spot_fallbacks}, "
        f"preemption_retries={summary.preemption_retries}"
    )
    return 0
