"""Execution planner: builds full test matrix, skips finished tests, and estimates cost."""

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ocrbench.constants import DEFAULT_SPENDING_LIMIT_USD, HARNESS_VERSION
from ocrbench.cost import estimate_job_seconds, job_cost_usd
from ocrbench.errors import ManifestError, SpendingLimitError, ValidationError
from ocrbench.identity import (
    build_accuracy_identity,
    build_probe_identity,
    build_speed_identity,
    compute_test_key,
    result_path,
)
from ocrbench.images import ImagesLock
from ocrbench.manifests import DatasetManifest, ModelManifest, SpeedSetManifest
from ocrbench.pricing import PriceFile
from ocrbench.results import load_result
from ocrbench.shapes import ShapesConfig, ShapeSpec

_DEFAULT_STARTUP_SECONDS = 120.0
# Mirrors ocrbench.cloud.jobs.VM_LIFETIME_MARGIN_SECONDS (jobs.py imports planner.py).
_VM_LIFETIME_MARGIN_SECONDS = 900
_RETRYABLE_CRASH_KEYWORDS: tuple[str, ...] = (
    "vllm",
    "engine",
    "serve exited",
    "server exited",
    "server died",
    "worker died",
)


@dataclass(frozen=True)
class PlannedTest:
    """One test scheduled to run along with its time and cost estimate."""

    test_key: str
    kind: str
    model: str
    target: str
    shape: str
    is_private: bool
    identity: dict[str, Any]
    result_file: str
    estimated_seconds: float
    estimated_cost_usd: float


@dataclass(frozen=True)
class RunPlan:
    """Result of the plan stage."""

    total_candidates: int
    skipped_done: int
    pending: tuple[PlannedTest, ...]
    estimated_total_seconds: float
    estimated_total_cost_usd: float
    spending_limit_usd: float
    region: str
    price_tier: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize plan summary into a JSON-friendly dictionary."""
        return {
            "total_candidates": self.total_candidates,
            "skipped_done": self.skipped_done,
            "pending_count": len(self.pending),
            "pending": [asdict(item) for item in self.pending],
            "estimated_total_seconds": round(self.estimated_total_seconds, 2),
            "estimated_total_cost_usd": round(self.estimated_total_cost_usd, 4),
            "spending_limit_usd": self.spending_limit_usd,
            "region": self.region,
            "price_tier": self.price_tier,
        }


@dataclass(frozen=True)
class _PlanCtx:
    results_root: Path
    measured: dict[tuple[str, str], tuple[float, float]]
    price_file: PriceFile
    target_region: str
    price_tier: str
    force: bool
    harness_version: str


# Assumed pages/second for a (model, machine shape) pair with no measured speed result yet.
# Deliberately pessimistic (4 s/page): batch packing, per-test timeouts and the spending
# guard derive from it, and an optimistic guess makes slow models die on the timeout.
_UNMEASURED_PAGES_PER_SECOND = 0.25


def _fallback_pps_for_shape(shape: ShapeSpec) -> float:
    del shape  # one conservative value for every shape until a speed test has measured it
    return _UNMEASURED_PAGES_PER_SECOND


def _load_measured_speeds(results_root: Path) -> dict[tuple[str, str], tuple[float, float]]:
    speeds: dict[tuple[str, str], tuple[float, float]] = {}
    speed_dir = results_root / "tests" / "speed"
    if not speed_dir.is_dir():
        return speeds
    for path in sorted(speed_dir.glob("*.json")):
        try:
            data = load_result(path)
        except ValidationError:
            continue
        if data.get("status") != "finished" or data["summary"].get("valid") is not True:
            continue
        pps = float(data["summary"]["pages_per_second_median"])
        startup = float(data["startup"]["total_seconds"])
        if pps > 0:
            speeds[(str(data["model"]), str(data["shape"]))] = (pps, startup)
    return speeds


def _hourly_price_for_plan(price_file: PriceFile, shape: str, region: str, tier: str) -> float:
    price = price_file.get_hourly_usd(shape, region=region, tier=tier)
    if price is None:
        price = price_file.get_hourly_usd(shape, region=region, tier="on_demand")
    if price is None:
        raise ManifestError(f"Shape {shape!r} has no available hourly price in region {region!r}")
    return price


def _estimate_speed_test_seconds(page_count: int, pps: float, startup: float) -> float:
    one_pass = max(300.0, min(1200.0, page_count / pps))
    return startup + 30.0 + (7.0 * 120.0) + (3.0 * one_pass)


def _per_test_cap_seconds(shape_spec: ShapeSpec) -> float:
    return float(max(shape_spec.max_run_seconds - _VM_LIFETIME_MARGIN_SECONDS, 0))


def _choose_accuracy_shape(
    ctx: _PlanCtx,
    model: ModelManifest,
    ds: DatasetManifest,
    default_shape: ShapeSpec,
    shapes: ShapesConfig,
) -> ShapeSpec:
    measured_default = ctx.measured.get((model.id, default_shape.id))
    if measured_default is None:
        return default_shape
    def_pps, def_startup = measured_default
    if estimate_job_seconds(def_pps, ds.page_count, def_startup) <= _per_test_cap_seconds(
        default_shape
    ):
        return default_shape

    fitting: list[tuple[float, float, str, ShapeSpec]] = []
    for cand_id in model.supported_shapes:
        if cand_id == default_shape.id:
            continue
        measured_cand = ctx.measured.get((model.id, cand_id))
        if measured_cand is None:
            continue
        cand_spec = shapes.shapes[cand_id]
        cand_pps, cand_startup = measured_cand
        cand_est_s = estimate_job_seconds(cand_pps, ds.page_count, cand_startup)
        if cand_est_s > _per_test_cap_seconds(cand_spec):
            continue
        try:
            cand_hourly = _hourly_price_for_plan(
                ctx.price_file, cand_id, ctx.target_region, ctx.price_tier
            )
        except ManifestError:
            continue
        cand_cost = job_cost_usd(cand_hourly, cand_pps, ds.page_count, cand_startup)
        fitting.append((cand_cost, cand_est_s, cand_id, cand_spec))

    if not fitting:
        return default_shape
    fitting.sort(key=lambda item: (item[0], item[1], item[2]))
    return fitting[0][3]


def _is_retryable_failed_result(data: Mapping[str, Any]) -> bool:
    """Return True if a failed_* result is a retryable infrastructure failure."""
    status = str(data.get("status", ""))
    if not status.startswith("failed_"):
        return False
    reason = data.get("failure_reason")
    if not isinstance(reason, Mapping):
        return False
    category = str(reason.get("category", ""))
    if category == "timeout_exceeded":
        return True
    if category == "crashed":
        text = f"{reason.get('message', '')} {reason.get('detail', '')}".lower()
        return any(kw in text for kw in _RETRYABLE_CRASH_KEYWORDS)
    return False


def _is_planned_test_done(
    ctx: _PlanCtx,
    ident: Mapping[str, Any],
    *,
    is_private: bool = False,
) -> bool:
    if ctx.force:
        return False
    key = compute_test_key(ident)
    path = result_path(ctx.results_root, ident, key, is_private=is_private)
    if not path.is_file():
        return False
    data = load_result(path, expected_key=key)
    return not _is_retryable_failed_result(data)


def _plan_dataset_test(
    ctx: _PlanCtx,
    kind: str,
    model: ModelManifest,
    image_digest: str,
    ds: DatasetManifest,
    shape_spec: ShapeSpec,
) -> PlannedTest | None:
    ident = (
        build_accuracy_identity(
            model, ds, image_digest=image_digest, harness_version=ctx.harness_version
        )
        if kind == "accuracy"
        else build_probe_identity(
            model, ds, image_digest=image_digest, harness_version=ctx.harness_version
        )
    )
    is_priv = ds.is_private and kind == "accuracy"
    if _is_planned_test_done(ctx, ident, is_private=is_priv):
        return None
    pps, startup = ctx.measured.get(
        (model.id, shape_spec.id),
        (_fallback_pps_for_shape(shape_spec), _DEFAULT_STARTUP_SECONDS),
    )
    est_s = estimate_job_seconds(pps, ds.page_count, startup)
    hourly = _hourly_price_for_plan(
        ctx.price_file, shape_spec.id, ctx.target_region, ctx.price_tier
    )
    est_cost = job_cost_usd(hourly, pps, ds.page_count, startup)
    key = compute_test_key(ident)
    rpath = result_path(ctx.results_root, ident, key, is_private=is_priv)
    return PlannedTest(
        test_key=key,
        kind=kind,
        model=model.id,
        target=ds.id if kind == "accuracy" else "probes",
        shape=shape_spec.id,
        is_private=is_priv,
        identity=ident,
        result_file=str(rpath),
        estimated_seconds=est_s,
        estimated_cost_usd=est_cost,
    )


def _plan_speed_test(
    ctx: _PlanCtx,
    model: ModelManifest,
    image_digest: str,
    shape_spec: ShapeSpec,
    speed_set: SpeedSetManifest,
) -> PlannedTest | None:
    ident = build_speed_identity(
        model, shape_spec, speed_set, image_digest=image_digest, harness_version=ctx.harness_version
    )
    if _is_planned_test_done(ctx, ident):
        return None
    pps, startup = ctx.measured.get(
        (model.id, shape_spec.id),
        (_fallback_pps_for_shape(shape_spec), _DEFAULT_STARTUP_SECONDS),
    )
    est_s = _estimate_speed_test_seconds(speed_set.page_count, pps, startup)
    hourly = _hourly_price_for_plan(
        ctx.price_file, shape_spec.id, ctx.target_region, ctx.price_tier
    )
    key = compute_test_key(ident)
    return PlannedTest(
        test_key=key,
        kind="speed",
        model=model.id,
        target=shape_spec.id,
        shape=shape_spec.id,
        is_private=False,
        identity=ident,
        result_file=str(result_path(ctx.results_root, ident, key)),
        estimated_seconds=est_s,
        estimated_cost_usd=hourly * est_s / 3600.0,
    )


def _iter_filtered_datasets(
    datasets: dict[str, DatasetManifest],
    *,
    is_probe: bool,
    wave: int | None,
    dataset_filter: set[str] | None,
) -> list[DatasetManifest]:
    out: list[DatasetManifest] = []
    for _, ds in sorted(datasets.items()):
        if (ds.kind == "probe") != is_probe:
            continue
        if not is_probe and wave is not None and ds.wave != wave and ds.kind != "synthetic":
            continue
        if dataset_filter and ds.id not in dataset_filter:
            continue
        out.append(ds)
    return out


def _collect_model_tests(
    ctx: _PlanCtx,
    model: ModelManifest,
    image_digest: str,
    acc_datasets: list[DatasetManifest],
    probe_datasets: list[DatasetManifest],
    speed_set: SpeedSetManifest | None,
    shapes: ShapesConfig,
    kinds: tuple[str, ...],
) -> tuple[int, int, list[PlannedTest]]:
    for s_id in model.supported_shapes:
        if s_id not in shapes.shapes:
            raise ManifestError(f"Model {model.id!r} references unknown shape {s_id!r}")
    acc_shape = shapes.shapes[model.effective_accuracy_shape]
    total, skipped, items = 0, 0, []

    if "accuracy" in kinds:
        for ds in acc_datasets:
            total += 1
            chosen_shape = _choose_accuracy_shape(ctx, model, ds, acc_shape, shapes)
            item = _plan_dataset_test(ctx, "accuracy", model, image_digest, ds, chosen_shape)
            if item is None:
                skipped += 1
            else:
                items.append(item)

    if "speed" in kinds and speed_set is not None:
        for shape_id in model.supported_shapes:
            total += 1
            item = _plan_speed_test(ctx, model, image_digest, shapes.shapes[shape_id], speed_set)
            if item is None:
                skipped += 1
            else:
                items.append(item)

    if "probe" in kinds:
        for ds in probe_datasets:
            total += 1
            item = _plan_dataset_test(ctx, "probe", model, image_digest, ds, acc_shape)
            if item is None:
                skipped += 1
            else:
                items.append(item)

    return total, skipped, items


def build_plan(
    *,
    models: dict[str, ModelManifest],
    datasets: dict[str, DatasetManifest],
    speed_set: SpeedSetManifest | None,
    shapes: ShapesConfig,
    price_file: PriceFile,
    images_lock: ImagesLock,
    results_root: Path,
    wave: int | None = None,
    model_filter: set[str] | None = None,
    dataset_filter: set[str] | None = None,
    kinds: tuple[str, ...] = ("accuracy", "speed", "probe"),
    force: bool = False,
    region: str | None = None,
    price_tier: str = "on_demand",
    spending_limit_usd: float = DEFAULT_SPENDING_LIMIT_USD,
    enforce_limit: bool = True,
    harness_version: str = HARNESS_VERSION,
) -> RunPlan:
    """Build pending test plan, skip finished tests, estimate cost, and check limit."""
    target_region = region or price_file.reference_region
    ctx = _PlanCtx(
        results_root=results_root,
        measured=_load_measured_speeds(results_root),
        price_file=price_file,
        target_region=target_region,
        price_tier=price_tier,
        force=force,
        harness_version=harness_version,
    )
    selected_models = [
        m
        for _, m in sorted(models.items())
        if (wave is None or m.wave <= wave) and (not model_filter or m.id in model_filter)
    ]
    acc_datasets = _iter_filtered_datasets(
        datasets, is_probe=False, wave=wave, dataset_filter=dataset_filter
    )
    probe_datasets = _iter_filtered_datasets(
        datasets, is_probe=True, wave=wave, dataset_filter=dataset_filter
    )

    total_candidates = 0
    skipped_done = 0
    pending: list[PlannedTest] = []
    for model in selected_models:
        t, s, items = _collect_model_tests(
            ctx,
            model,
            images_lock.model_digest(model.id),
            acc_datasets,
            probe_datasets,
            speed_set,
            shapes,
            kinds,
        )
        total_candidates += t
        skipped_done += s
        pending.extend(items)

    total_seconds = sum(item.estimated_seconds for item in pending)
    total_cost = sum(item.estimated_cost_usd for item in pending)
    plan = RunPlan(
        total_candidates=total_candidates,
        skipped_done=skipped_done,
        pending=tuple(pending),
        estimated_total_seconds=total_seconds,
        estimated_total_cost_usd=total_cost,
        spending_limit_usd=spending_limit_usd,
        region=target_region,
        price_tier=price_tier,
    )
    if enforce_limit and total_cost > spending_limit_usd:
        raise SpendingLimitError(
            f"Estimated cost ${total_cost:.2f} exceeds spending limit ${spending_limit_usd:.2f}"
        )
    return plan


def format_plan_summary(plan: RunPlan) -> str:
    """Format a human-readable summary of a RunPlan."""
    lines = [
        (
            f"Plan ({plan.region}, {plan.price_tier}): "
            f"{len(plan.pending)} pending / {plan.total_candidates} total "
            f"({plan.skipped_done} skipped as done)"
        ),
        (
            f"Estimated compute time: {plan.estimated_total_seconds / 60.0:.1f} min | "
            f"Estimated cost: ${plan.estimated_total_cost_usd:.4f} "
            f"(limit ${plan.spending_limit_usd:.2f})"
        ),
    ]
    for item in plan.pending:
        lines.append(
            f"  - [{item.kind}] {item.model} on {item.target} ({item.shape}) "
            f"key={item.test_key[:12]} est=${item.estimated_cost_usd:.4f}"
        )
    return "\n".join(lines)


def plan_to_json(plan: RunPlan) -> str:
    """Return formatted JSON string of a RunPlan."""
    return json.dumps(plan.to_dict(), indent=2)
