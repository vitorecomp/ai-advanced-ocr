"""Cloud test launcher: cross-run harvest, VM creation, flex->spot fallback, and retries."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ocrbench.cloud.clients import CloudToolError, VMInstance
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
    lookup_templates,
    pack_batches,
    release_bucket_lock,
)
from ocrbench.cloud.placement import (
    DEFAULT_MAX_PROVISION_ROUNDS,
    DEFAULT_PROVISION_RETRY_BACKOFF_SECONDS,
    PlacementMemory,
    configured_regions,
    parse_regions_option,
    pricing_region,
    provision_batch_vm,
    split_launchable_batches,
    zone_to_region,
)
from ocrbench.constants import DEFAULT_SPENDING_LIMIT_USD, MAX_RESUME_ATTEMPTS
from ocrbench.errors import ConfigError
from ocrbench.planner import PlannedTest, RunPlan, build_plan
from ocrbench.results import should_retry_failed_attempt
from ocrbench.shapes import ShapeSpec

DEFAULT_LOCK_TTL_SECONDS = 14400
DEFAULT_MAX_CONCURRENT_VMS = 4
DEFAULT_MAX_PREEMPTION_RETRIES = 3
DEFAULT_POLL_INTERVAL_SECONDS = 10.0
# Failed machine listings tolerated in a row before a run with working machines is given up.
MAX_CONSECUTIVE_POLL_FAILURES = 30


@dataclass
class _ActiveVM:
    vm: VMInstance
    shape: ShapeSpec
    provisioning: str
    tests: list[PlannedTest]
    prior_attempt_counts: dict[str, int]
    allow_spot_fallback: bool
    prior_completed_pages: dict[str, int] = field(default_factory=dict)
    deprioritized_zones: tuple[str, ...] = ()
    deprioritized_regions: tuple[str, ...] = ()
    launched_at: float = 0.0


@dataclass
class LaunchSummary:
    """Summary of cloud launch execution."""

    run_id: str
    vms_launched: int = 0
    preemption_retries: int = 0
    spot_fallbacks: int = 0
    skipped_no_template: int = 0
    exhausted_tests: list[str] = field(default_factory=list)


def _new_run_id() -> str:
    return f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"


def _count_attempts(ctx: CloudContext, bucket: str, test_key: str) -> int:
    uris = ctx.client.gs_list(f"gs://{bucket}/tests/{test_key}/attempts")
    return sum(1 for u in uris if u.endswith(".json"))


def count_completed_pages_in_bucket(ctx: CloudContext, bucket: str, test_key: str) -> int:
    """Return the count of completed (non-failed) pages uploaded for test_key."""
    timings_uri = f"gs://{bucket}/tests/{test_key}/outputs/timings.jsonl"
    if ctx.client.gs_exists(timings_uri):
        try:
            raw = ctx.client.gs_read_bytes(timings_uri).decode("utf-8", errors="replace")
        except Exception:
            raw = ""
        completed_ids: set[str] = set()
        for line in raw.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                rec = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict) and rec.get("page_id") and rec.get("status") != "failed":
                completed_ids.add(str(rec["page_id"]))
        return len(completed_ids)
    uris = ctx.client.gs_list(f"gs://{bucket}/tests/{test_key}/outputs/pages")
    return sum(1 for u in uris if u.endswith(".md"))


def _read_latest_attempt(ctx: CloudContext, bucket: str, test_key: str) -> dict[str, Any] | None:
    uris = [
        u
        for u in ctx.client.gs_list(f"gs://{bucket}/tests/{test_key}/attempts")
        if u.endswith(".json")
    ]
    if not uris:
        return None

    def _attempt_num(uri: str) -> int:
        stem = uri.rsplit("/", 1)[-1].removesuffix(".json")
        return int(stem) if stem.isdigit() else -1

    latest_uri = max(uris, key=_attempt_num)
    try:
        data = json.loads(ctx.client.gs_read_bytes(latest_uri).decode("utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _launch_batch_vm(
    ctx: CloudContext,
    *,
    run_id: str,
    vm_index: int,
    batch: QueuedBatch,
    assets: RepoAssets,
    templates: dict[str, dict[str, Any]],
    project_id: str,
    regions: tuple[str, ...],
    zone: str,
    bucket: str,
    max_provision_rounds: int,
    backoff_seconds: float,
    summary: LaunchSummary,
    placement_memory: PlacementMemory | None = None,
) -> _ActiveVM:
    shape = batch.shape
    short_run = run_id.split("_")[-1]
    machine_name = f"ocrbench-{short_run}-{shape.id.replace('_', '-')}-{vm_index}"
    job_uri = f"gs://{bucket}/runs/{run_id}/jobs/{machine_name}.json"
    hf_secret = str(ctx.options.get("hf_secret_id") or DEFAULT_HF_SECRET_ID)

    prior_attempts = {
        item.test_key: _count_attempts(ctx, bucket, item.test_key) for item in batch.tests
    }
    prior_completed = {
        item.test_key: (
            count_completed_pages_in_bucket(ctx, bucket, item.test_key)
            if item.kind in ("accuracy", "probe")
            else 0
        )
        for item in batch.tests
    }
    outcome = provision_batch_vm(
        ctx,
        run_id=run_id,
        machine_name=machine_name,
        job_uri=job_uri,
        batch=batch,
        assets=assets,
        templates=templates,
        project_id=project_id,
        regions=regions,
        preferred_zone=zone,
        bucket=bucket,
        hf_secret=hf_secret,
        max_rounds=max_provision_rounds,
        backoff_seconds=backoff_seconds,
        placement_memory=placement_memory,
        completed_pages_by_key=prior_completed,
    )
    summary.vms_launched += 1
    if outcome.used_spot_fallback:
        summary.spot_fallbacks += 1
    ctx.prompter.info(
        f"Started machine {outcome.vm.name} ({shape.id}, {outcome.provisioning}, "
        f"{outcome.zone}) with {len(batch.tests)} test(s)."
    )
    return _ActiveVM(
        vm=outcome.vm,
        shape=shape,
        provisioning=outcome.provisioning,
        tests=list(batch.tests),
        prior_attempt_counts=prior_attempts,
        prior_completed_pages=prior_completed,
        allow_spot_fallback=outcome.allow_spot_fallback,
        deprioritized_zones=outcome.deprioritized_zones,
        deprioritized_regions=outcome.deprioritized_regions,
        launched_at=time.monotonic(),
    )


def _handle_finished_vm(
    ctx: CloudContext,
    active: _ActiveVM,
    *,
    bucket: str,
    max_preemption_retries: int,
    preempt_counts: dict[str, int],
    progress_counts: dict[str, int],
    queue: list[QueuedBatch],
    summary: LaunchSummary,
) -> None:
    uncompleted_crash: list[PlannedTest] = []
    uncompleted_preempt: list[PlannedTest] = []
    done = 0
    failed = 0

    for item in active.tests:
        done_uri = f"gs://{bucket}/tests/{item.test_key}/DONE.json"
        fail_uri = f"gs://{bucket}/tests/{item.test_key}/FAILED_PERMANENT.json"
        if ctx.client.gs_exists(done_uri):
            done += 1
            continue
        if ctx.client.gs_exists(fail_uri):
            failed += 1
            continue
        now_attempts = _count_attempts(ctx, bucket, item.test_key)
        prior_completed = active.prior_completed_pages.get(item.test_key, 0)
        now_completed = (
            count_completed_pages_in_bucket(ctx, bucket, item.test_key)
            if item.kind in ("accuracy", "probe")
            else 0
        )
        if now_attempts > active.prior_attempt_counts.get(item.test_key, 0):
            latest = _read_latest_attempt(ctx, bucket, item.test_key)
            attempt_progress = bool(
                latest
                and (latest.get("made_progress") is True or int(latest.get("new_pages") or 0) > 0)
            )
            made_progress = attempt_progress or (now_completed > prior_completed)
            if should_retry_failed_attempt(now_attempts, made_progress=made_progress):
                uncompleted_crash.append(item)
            else:
                failed += 1
            continue
        if now_completed > prior_completed:
            progress_counts[item.test_key] = progress_counts.get(item.test_key, 0) + 1
            if progress_counts[item.test_key] < MAX_RESUME_ATTEMPTS:
                uncompleted_crash.append(item)
            else:
                summary.exhausted_tests.append(item.test_key)
                ctx.prompter.warn(
                    f"Resume attempt limit ({MAX_RESUME_ATTEMPTS}) exceeded for "
                    f"{item.test_key[:12]}"
                )
            continue
        uncompleted_preempt.append(item)

    minutes = (time.monotonic() - active.launched_at) / 60.0 if active.launched_at else 0.0
    ctx.prompter.info(
        f"Machine {active.vm.name} ended after {minutes:.0f} min: {done} finished, "
        f"{failed} failed, {len(uncompleted_crash)} to retry after an error, "
        f"{len(uncompleted_preempt)} not run (of {len(active.tests)} test(s))."
    )

    if uncompleted_crash:
        queue.append(
            QueuedBatch(
                shape=active.shape,
                tests=uncompleted_crash,
                deprioritized_zones=active.deprioritized_zones,
                deprioritized_regions=active.deprioritized_regions,
            )
        )

    if uncompleted_preempt:
        preempt_zone = active.vm.zone
        preempt_region = zone_to_region(preempt_zone)
        next_zones = active.deprioritized_zones + ((preempt_zone,) if preempt_zone else ())
        next_regions = active.deprioritized_regions + ((preempt_region,) if preempt_region else ())
        if active.allow_spot_fallback:
            summary.spot_fallbacks += 1
            queue.append(
                QueuedBatch(
                    shape=active.shape,
                    tests=uncompleted_preempt,
                    forced_provisioning="spot",
                    deprioritized_zones=next_zones,
                    deprioritized_regions=next_regions,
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
            queue.append(
                QueuedBatch(
                    shape=active.shape,
                    tests=retryable,
                    deprioritized_zones=next_zones,
                    deprioritized_regions=next_regions,
                )
            )


def _clear_forced_markers(ctx: CloudContext, bucket: str, plan: RunPlan) -> None:
    for item in plan.pending:
        for suffix in ("DONE.json", "FAILED_PERMANENT.json"):
            uri = f"gs://{bucket}/tests/{item.test_key}/{suffix}"
            if ctx.client.gs_exists(uri):
                ctx.client.gs_delete(uri)
        for attempt_uri in ctx.client.gs_list(f"gs://{bucket}/tests/{item.test_key}/attempts"):
            if attempt_uri.endswith(".json"):
                ctx.client.gs_delete(attempt_uri)
        for out_uri in ctx.client.gs_list(f"gs://{bucket}/tests/{item.test_key}/outputs"):
            ctx.client.gs_delete(out_uri)


def _run_vm_loop(
    ctx: CloudContext,
    *,
    run_id: str,
    plan: RunPlan,
    assets: RepoAssets,
    project_id: str,
    regions: tuple[str, ...],
    zone: str,
    bucket: str,
    max_vms: int,
    max_retries: int,
    max_provision_rounds: int,
    backoff_seconds: float,
    poll_s: float,
    wait_for_vms: bool,
) -> LaunchSummary:
    summary = LaunchSummary(run_id=run_id)
    templates = lookup_templates(ctx)
    # A shape that the infrastructure was not created with (not in enabled_shapes) has no
    # template: its tests are skipped with a warning instead of stopping the whole launch.
    queue, skipped = split_launchable_batches(
        pack_batches(plan, assets.shapes.shapes),
        regions=regions,
        preferred_zone=zone,
        templates=templates,
        zones_by_shape=ctx.local_config.zones_by_shape,
    )
    if skipped and not queue:
        raise ConfigError(
            "Missing Terraform instance template in the configured regions for machine "
            f"shape(s) {', '.join(sorted(skipped))}; run './bench infra' first."
        )
    for shape_id, count in sorted(skipped.items()):
        summary.skipped_no_template += count
        ctx.prompter.warn(
            f"Skipping {count} test(s) on machine shape {shape_id!r}: the infrastructure has "
            "no instance template for it in the configured regions."
        )
    active: dict[str, _ActiveVM] = {}
    preempt_counts: dict[str, int] = {}
    progress_counts: dict[str, int] = {}
    placement_memory = PlacementMemory()
    vm_counter = 0
    poll_failures = 0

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
                regions=regions,
                zone=zone,
                bucket=bucket,
                max_provision_rounds=max_provision_rounds,
                backoff_seconds=backoff_seconds,
                summary=summary,
                placement_memory=placement_memory,
            )
            active[avm.vm.name] = avm

        if not wait_for_vms or not active:
            break

        try:
            listed = ctx.client.list_vms(project_id, name_prefix="ocrbench-")
        except CloudToolError as exc:
            # One failed listing must not end a run whose machines work for hours.
            poll_failures += 1
            if poll_failures > MAX_CONSECUTIVE_POLL_FAILURES:
                raise
            first_line = (str(exc).strip().splitlines() or [""])[0][:160]
            ctx.prompter.warn(
                f"Listing machines failed ({poll_failures}/{MAX_CONSECUTIVE_POLL_FAILURES}); "
                f"retrying. [{first_line}]"
            )
            if poll_s > 0:
                time.sleep(poll_s)
            continue
        poll_failures = 0
        live = {vm.name: vm for vm in listed if vm.status not in {"TERMINATED", "STOPPED"}}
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
                progress_counts=progress_counts,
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
    max_provision_rounds = max(
        0, int(opts.get("max_provision_rounds", DEFAULT_MAX_PROVISION_ROUNDS))
    )
    backoff_s = max(
        0.0,
        float(opts.get("provision_retry_backoff_seconds", DEFAULT_PROVISION_RETRY_BACKOFF_SECONDS)),
    )
    opt_regions = tuple(parse_regions_option(opts.get("regions")))
    regions = opt_regions or configured_regions(cfg)

    lock_uri = acquire_bucket_lock(ctx, cfg.working_bucket, run_id, ttl)
    try:
        assets = resolve_repo_assets(ctx, include_private=True)
        plan_region = pricing_region(cfg.region, assets)
        force = bool(opts.get("force", False))
        if not force:
            harvest_bucket_results(
                ctx,
                assets,
                bucket=cfg.working_bucket,
                region=plan_region,
                force=False,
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
            region=plan_region,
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
            regions=regions,
            zone=cfg.zone,
            bucket=cfg.working_bucket,
            max_vms=max_vms,
            max_retries=max_retries,
            max_provision_rounds=max_provision_rounds,
            backoff_seconds=backoff_s,
            poll_s=poll_s,
            wait_for_vms=wait_for_vms,
        )
    finally:
        release_bucket_lock(ctx, lock_uri, run_id)


def stage_launch(ctx: CloudContext) -> int:
    """CLI handler for `./bench launch`."""
    summary = launch_pending_tests(ctx)
    skipped_note = (
        f", skipped_no_template={summary.skipped_no_template}"
        if summary.skipped_no_template
        else ""
    )
    ctx.prompter.info(
        f"Launch {summary.run_id}: vms_launched={summary.vms_launched}, "
        f"spot_fallbacks={summary.spot_fallbacks}, "
        f"preemption_retries={summary.preemption_retries}{skipped_note}"
    )
    return 0
