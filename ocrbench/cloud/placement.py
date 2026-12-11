"""Multi-region/zone candidate placement and provisioning failover helpers."""

from __future__ import annotations

import json
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ocrbench.cloud.clients import ProvisioningError, VMInstance, quota_error_scope
from ocrbench.cloud.context import CloudContext, RepoAssets
from ocrbench.cloud.jobs import (
    QueuedBatch,
    build_job_test_entry,
    template_ref,
    template_ref_or_none,
    vm_metadata_and_labels,
)
from ocrbench.config import LocalConfig, parse_regions
from ocrbench.constants import DEFAULT_REGIONS, SCHEMA_VERSION
from ocrbench.shapes import ShapeSpec

DEFAULT_MAX_PROVISION_ROUNDS = 0  # 0 = loop until a machine is found across all available regions
DEFAULT_PROVISION_RETRY_BACKOFF_SECONDS = 30.0
DEFAULT_PLACEMENT_MEMORY_TTL_SECONDS = 1800.0
# GCP zonal FLEX_START rejects 0s; 90s is the minimum valid request-valid-for-duration.
DEFAULT_FLEX_START_PROBE_SECONDS = 90
# Cap initial 90s Flex-start probes before fast Spot failover; remaining zones run if Spot fails.
DEFAULT_FLEX_START_PROBE_ZONES = 3


class PlacementMemory:
    """Short-lived memory of recently unavailable zones/regions shared across VMs in one run."""

    def __init__(self, ttl_seconds: float = DEFAULT_PLACEMENT_MEMORY_TTL_SECONDS) -> None:
        self._ttl = max(0.0, float(ttl_seconds))
        self._zones: dict[tuple[str, str], float] = {}
        self._regions: dict[tuple[str, str], float] = {}

    def _prune(self, now: float) -> None:
        if self._ttl <= 0.0:
            self._zones.clear()
            self._regions.clear()
            return
        self._zones = {k: exp for k, exp in self._zones.items() if exp > now}
        self._regions = {k: exp for k, exp in self._regions.items() if exp > now}

    def mark_zone_unavailable(self, shape_id: str, zone: str) -> None:
        if self._ttl > 0.0 and zone:
            self._zones[(shape_id, zone)] = time.monotonic() + self._ttl

    def mark_region_unavailable(self, shape_id: str, region: str) -> None:
        if self._ttl > 0.0 and region:
            self._regions[(shape_id, region)] = time.monotonic() + self._ttl

    def mark_zone_available(self, shape_id: str, zone: str, region: str = "") -> None:
        self._zones.pop((shape_id, zone), None)
        if region:
            self._regions.pop((shape_id, region), None)

    def deprioritized(self, shape_id: str) -> tuple[list[str], list[str]]:
        now = time.monotonic()
        self._prune(now)
        zones = [z for (sid, z) in self._zones if sid == shape_id]
        regions = [r for (sid, r) in self._regions if sid == shape_id]
        return zones, regions


@dataclass(frozen=True)
class ProvisionOutcome:
    """Result of a successful VM creation across multi-region placement failover."""

    vm: VMInstance
    region: str
    zone: str
    provisioning: str
    allow_spot_fallback: bool
    used_spot_fallback: bool
    deprioritized_zones: tuple[str, ...] = ()
    deprioritized_regions: tuple[str, ...] = ()


def parse_list_arg(raw: Any) -> list[str]:
    """Parse a comma-separated string or iterable of strings into stripped items."""
    if isinstance(raw, str):
        return [item.strip() for item in raw.split(",") if item.strip()]
    if isinstance(raw, (list, tuple, set)):
        return [str(item).strip() for item in raw if str(item).strip()]
    return []


def parse_regions_option(raw: Any) -> list[str]:
    """Parse optional CLI/options regions via canonical config.parse_regions."""
    if raw is None or raw == "" or raw == []:
        return []
    if isinstance(raw, str):
        return parse_regions(raw)
    if isinstance(raw, Sequence):
        return parse_regions(list(raw))
    return parse_regions(str(raw))


def merge_regions(primary_region: str, candidate_regions: Iterable[str]) -> tuple[str, ...]:
    """Build an ordered unique region tuple with primary_region first when set."""
    ordered: list[str] = []
    seen: set[str] = set()
    primary = primary_region.strip()
    if primary:
        ordered.append(primary)
        seen.add(primary)
    for item in candidate_regions:
        cleaned = str(item).strip()
        if cleaned and cleaned not in seen:
            ordered.append(cleaned)
            seen.add(cleaned)
    return tuple(ordered)


def configured_regions(cfg: LocalConfig) -> tuple[str, ...]:
    """Resolve ordered candidate regions from LocalConfig."""
    seeds = cfg.regions if cfg.regions else DEFAULT_REGIONS
    return merge_regions(cfg.region, seeds)


def pricing_region(region: str, assets: RepoAssets) -> str:
    """Return canonical pricing region for build_plan and ledger cost estimation."""
    if region in assets.price_file.regions:
        return region
    return assets.price_file.reference_region


def zone_to_region(zone: str) -> str:
    """Extract GCP region name from a zone like 'us-central1-b'."""
    cleaned = zone.strip()
    return cleaned.rsplit("-", 1)[0] if "-" in cleaned else ""


def has_regional_templates(templates: Mapping[str, Any]) -> bool:
    """Return True if Terraform instance_templates use regional keys or metadata."""
    for key, entry in templates.items():
        if "__" in str(key):
            return True
        if isinstance(entry, dict) and str(entry.get("region") or "").strip():
            return True
    return False


def ordered_zone_candidates(
    shape: ShapeSpec,
    *,
    regions: Sequence[str],
    preferred_zone: str,
    templates: dict[str, dict[str, Any]],
    provisioning: str,
    deprioritized_zones: Sequence[str] = (),
    deprioritized_regions: Sequence[str] = (),
    zones_by_region_override: Mapping[str, Sequence[str]] | None = None,
) -> list[tuple[str, str, str]]:
    """Return ordered (region, zone, template_ref) tuples for (shape, provisioning)."""
    regional_tpls = has_regional_templates(templates)
    zones_map = zones_by_region_override if zones_by_region_override else shape.zones_by_region
    base: list[tuple[str, str, str]] = []
    seen_zones: set[str] = set()

    for r_idx, region in enumerate(regions):
        tpl = template_ref_or_none(
            templates,
            shape.id,
            provisioning,
            region=region,
            allow_legacy=(not regional_tpls and r_idx == 0),
        )
        if not tpl:
            continue
        if zones_map:
            region_zones = [str(z).strip() for z in zones_map.get(region, ()) if str(z).strip()]
        elif r_idx == 0 and preferred_zone:
            region_zones = [preferred_zone]
        else:
            region_zones = []
        if not region_zones:
            continue
        if preferred_zone and preferred_zone in region_zones:
            region_zones = [preferred_zone, *[z for z in region_zones if z != preferred_zone]]
        for zone in region_zones:
            if zone not in seen_zones:
                base.append((region, zone, tpl))
                seen_zones.add(zone)

    return [
        pair
        for _, pair in sorted(
            enumerate(base),
            key=lambda item: (
                deprioritized_regions.count(item[1][0]),
                deprioritized_zones.count(item[1][1]),
                item[0],
            ),
        )
    ]


def build_provision_phases(
    shape: ShapeSpec,
    forced_provisioning: str | None,
    *,
    is_final_round: bool,
) -> list[tuple[str, int | None]]:
    """Return ordered (provisioning, request_valid_for_duration) steps for one round."""
    prov_order = (forced_provisioning,) if forced_provisioning else tuple(shape.provisioning_order)
    phases: list[tuple[str, int | None]] = []
    probe_s = DEFAULT_FLEX_START_PROBE_SECONDS
    if "flex_start" in prov_order:
        phases.append(("flex_start", probe_s))
    if "spot" in prov_order:
        phases.append(("spot", None))
    if "flex_start" in prov_order:
        if is_final_round and shape.flex_start_wait_seconds > probe_s:
            phases.append(("flex_start", shape.flex_start_wait_seconds))
        elif "spot" in prov_order:
            phases.append(("flex_start", probe_s))
    return phases


def _short_provisioning_reason(exc: Exception) -> str:
    """Return a compact single-line reason from a ProvisioningError for logs."""
    lines = [line.strip().lstrip("- ") for line in str(exc).splitlines() if line.strip()]
    skip_prefixes = (
        "Failed to create VM",
        "ERROR: (gcloud",
        "WARNING:",
        "Disk size:",
        "You might need to resize",
    )
    for line in lines:
        if not line.startswith(skip_prefixes):
            return line[:160]
    return lines[0][:160] if lines else ""


def _write_job_manifest(
    ctx: CloudContext,
    *,
    job_uri: str,
    run_id: str,
    machine_name: str,
    shape: ShapeSpec,
    prov: str,
    region: str,
    zone: str,
    hf_secret: str,
    test_entries: list[dict[str, Any]],
) -> None:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "machine_name": machine_name,
        "shape": shape.id,
        "machine_type": shape.machine_type,
        "provisioning": prov,
        "region": region,
        "zone": zone,
        "gpu": shape.gpu is not None,
        "hf_secret_name": hf_secret,
        "tests": test_entries,
    }
    ctx.client.gs_write_bytes(job_uri, json.dumps(payload, indent=2).encode("utf-8"))


def _try_phase_candidates(
    ctx: CloudContext,
    *,
    run_id: str,
    machine_name: str,
    job_uri: str,
    batch: QueuedBatch,
    test_entries: list[dict[str, Any]],
    templates: dict[str, dict[str, Any]],
    project_id: str,
    regions: Sequence[str],
    preferred_zone: str,
    bucket: str,
    hf_secret: str,
    prov: str,
    wait_s: int | None,
    failed_zones: list[str],
    failed_regions: list[str],
    max_candidates: int | None = None,
    skip_zones: set[str] | None = None,
    tried_zones_out: set[str] | None = None,
    placement_memory: PlacementMemory | None = None,
) -> tuple[ProvisionOutcome | None, Exception | None, bool]:
    shape = batch.shape
    candidates = ordered_zone_candidates(
        shape,
        regions=regions,
        preferred_zone=preferred_zone,
        templates=templates,
        provisioning=prov,
        deprioritized_zones=failed_zones,
        deprioritized_regions=failed_regions,
        zones_by_region_override=ctx.local_config.zones_by_shape.get(shape.id),
    )
    if skip_zones:
        candidates = [c for c in candidates if c[1] not in skip_zones]
    last_err: Exception | None = None
    skip_regions: set[str] = set()
    attempted = False
    attempts_in_phase = 0
    for region, zone, tpl in candidates:
        if region in skip_regions:
            continue
        if max_candidates is not None and attempts_in_phase >= max_candidates:
            break
        attempted = True
        attempts_in_phase += 1
        if tried_zones_out is not None:
            tried_zones_out.add(zone)
        _write_job_manifest(
            ctx,
            job_uri=job_uri,
            run_id=run_id,
            machine_name=machine_name,
            shape=shape,
            prov=prov,
            region=region,
            zone=zone,
            hf_secret=hf_secret,
            test_entries=test_entries,
        )
        metadata, labels, metadata_from_file = vm_metadata_and_labels(
            ctx,
            run_id=run_id,
            shape_id=shape.id,
            prov=prov,
            machine_name=machine_name,
            zone=zone,
            bucket=bucket,
            job_uri=job_uri,
            hf_secret=hf_secret,
        )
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
                metadata_from_file=metadata_from_file,
            )
            ctx.client.ensure_region_nat(project_id, region)
            if placement_memory is not None:
                placement_memory.mark_zone_available(shape.id, zone, region)
            outcome = ProvisionOutcome(
                vm=vm,
                region=region,
                zone=zone,
                provisioning=prov,
                allow_spot_fallback=("spot" in shape.provisioning_order and prov == "flex_start"),
                used_spot_fallback=(
                    prov == "spot"
                    and "flex_start" in shape.provisioning_order
                    and batch.forced_provisioning != "spot"
                ),
                deprioritized_zones=tuple(failed_zones),
                deprioritized_regions=tuple(failed_regions),
            )
            return outcome, None, attempted
        except ProvisioningError as exc:
            last_err = exc
            if not exc.retryable_fallback:
                raise
            failed_zones.append(zone)
            quota_scope = quota_error_scope(str(exc))
            if placement_memory is not None and quota_scope != "global":
                placement_memory.mark_zone_unavailable(shape.id, zone)
            if quota_scope is not None:
                # A quota is per region (or global): no other zone of this region can help.
                failed_regions.append(region)
                skip_regions.add(region)
                if placement_memory is not None and quota_scope == "regional":
                    placement_memory.mark_region_unavailable(shape.id, region)
            reason = _short_provisioning_reason(exc)
            wait_note = f" (wait={wait_s}s)" if wait_s is not None else ""
            detail_note = f" [{reason}]" if reason else ""
            ctx.prompter.warn(
                f"Provisioning {prov}{wait_note} unavailable in {zone} for {machine_name}; "
                f"failing over.{detail_note}"
            )
            if quota_scope == "global":
                # A global quota frees only when another machine ends: stop scanning regions.
                break
    return None, last_err, attempted


def provision_batch_vm(
    ctx: CloudContext,
    *,
    run_id: str,
    machine_name: str,
    job_uri: str,
    batch: QueuedBatch,
    assets: RepoAssets,
    templates: dict[str, dict[str, Any]],
    project_id: str,
    regions: Sequence[str],
    preferred_zone: str,
    bucket: str,
    hf_secret: str,
    max_rounds: int = DEFAULT_MAX_PROVISION_ROUNDS,
    backoff_seconds: float = DEFAULT_PROVISION_RETRY_BACKOFF_SECONDS,
    placement_memory: PlacementMemory | None = None,
    completed_pages_by_key: Mapping[str, int] | None = None,
) -> ProvisionOutcome:
    """Provision a batch VM across all available regions/zones (looping until found if 0)."""
    shape = batch.shape
    test_entries = [
        build_job_test_entry(
            item,
            assets,
            bucket,
            completed_pages=(completed_pages_by_key or {}).get(item.test_key, 0),
        )
        for item in batch.tests
    ]
    failed_zones = list(batch.deprioritized_zones)
    failed_regions = list(batch.deprioritized_regions)
    if placement_memory is not None:
        mem_zones, mem_regions = placement_memory.deprioritized(shape.id)
        for z in mem_zones:
            if z not in failed_zones:
                failed_zones.append(z)
        for r in mem_regions:
            if r not in failed_regions:
                failed_regions.append(r)
    last_err: Exception | None = None
    rounds = max(0, max_rounds)

    round_idx = 0
    while rounds == 0 or round_idx < rounds:
        if round_idx > 0 and backoff_seconds > 0:
            time.sleep(backoff_seconds)
        attempted_any = False
        is_queued_round = (rounds > 0 and round_idx == rounds - 1) or (
            rounds == 0 and round_idx > 0
        )
        phases = build_provision_phases(
            shape, batch.forced_provisioning, is_final_round=is_queued_round
        )
        has_spot_phase = any(p == "spot" for p, _ in phases)
        probed_flex_zones: set[str] = set()
        flex_phase_seen = 0
        for prov, wait_s in phases:
            max_candidates: int | None = None
            skip_zones: set[str] | None = None
            tried_out: set[str] | None = None
            if prov == "flex_start":
                flex_phase_seen += 1
                if flex_phase_seen == 1 and has_spot_phase:
                    max_candidates = DEFAULT_FLEX_START_PROBE_ZONES
                    tried_out = probed_flex_zones
                elif flex_phase_seen > 1 and wait_s == DEFAULT_FLEX_START_PROBE_SECONDS:
                    skip_zones = probed_flex_zones
            outcome, phase_err, tried = _try_phase_candidates(
                ctx,
                run_id=run_id,
                machine_name=machine_name,
                job_uri=job_uri,
                batch=batch,
                test_entries=test_entries,
                templates=templates,
                project_id=project_id,
                regions=regions,
                preferred_zone=preferred_zone,
                bucket=bucket,
                hf_secret=hf_secret,
                prov=prov,
                wait_s=wait_s,
                failed_zones=failed_zones,
                failed_regions=failed_regions,
                max_candidates=max_candidates,
                skip_zones=skip_zones,
                tried_zones_out=tried_out,
                placement_memory=placement_memory,
            )
            if tried:
                attempted_any = True
            if outcome is not None:
                return outcome
            if phase_err is not None:
                last_err = phase_err
        if not attempted_any:
            break
        round_idx += 1
        if rounds == 0 or round_idx < rounds:
            ctx.prompter.warn(
                f"Round {round_idx} found no capacity for {machine_name} ({shape.id}); "
                f"continuing loop across {len(regions)} region(s)..."
            )

    if last_err is not None:
        raise last_err
    prov_needed = batch.forced_provisioning or (
        shape.provisioning_order[0] if shape.provisioning_order else "spot"
    )
    template_ref(templates, shape.id, prov_needed, region=regions[0] if regions else None)
    raise ProvisioningError(
        f"No eligible zone/template candidates for shape={shape.id!r} in regions={list(regions)}"
    )


def split_launchable_batches(
    queue: Sequence[QueuedBatch],
    *,
    regions: Sequence[str],
    preferred_zone: str,
    templates: dict[str, dict[str, Any]],
    zones_by_shape: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
) -> tuple[list[QueuedBatch], dict[str, int]]:
    """Split batches into launchable ones and, per shape, the tests that have no template."""
    kept: list[QueuedBatch] = []
    skipped: dict[str, int] = {}
    for batch in queue:
        provs = (
            (batch.forced_provisioning,)
            if batch.forced_provisioning
            else tuple(batch.shape.provisioning_order)
        )
        override = zones_by_shape.get(batch.shape.id) if zones_by_shape else None
        launchable = any(
            ordered_zone_candidates(
                batch.shape,
                regions=regions,
                preferred_zone=preferred_zone,
                templates=templates,
                provisioning=prov,
                zones_by_region_override=override,
            )
            for prov in provs
        )
        if launchable:
            kept.append(batch)
        else:
            skipped[batch.shape.id] = skipped.get(batch.shape.id, 0) + len(batch.tests)
    return kept, skipped
