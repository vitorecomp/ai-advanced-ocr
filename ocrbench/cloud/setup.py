"""Cloud setup stages: init, infra, and lock-images."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ocrbench.cloud.clients import CloudToolError
from ocrbench.cloud.context import (
    DEFAULT_HF_SECRET_ID,
    CloudContext,
    detect_container_runtime,
    require_cloud_config,
)
from ocrbench.cloud.placement import (
    configured_regions,
    merge_regions,
    parse_list_arg,
    parse_regions_option,
)
from ocrbench.config import LocalConfig, save_local_config
from ocrbench.constants import DEFAULT_REGIONS
from ocrbench.errors import ConfigError, ManifestError
from ocrbench.images import ImagesLock, LockedImage, load_images_lock, save_images_lock
from ocrbench.manifests import load_all_models, load_all_scorers
from ocrbench.shapes import ShapesConfig, ShapeSpec, load_shapes_config

_GPU_QUOTA_METRICS: dict[str, tuple[str, ...]] = {
    "nvidia-l4": ("PREEMPTIBLE_NVIDIA_L4_GPUS", "NVIDIA_L4_GPUS"),
    "nvidia-rtx-pro-6000": (
        "PREEMPTIBLE_NVIDIA_RTX_PRO_6000_GPUS",
        "NVIDIA_RTX_PRO_6000_GPUS",
    ),
    "nvidia-a100-40gb": ("PREEMPTIBLE_NVIDIA_A100_GPUS", "NVIDIA_A100_GPUS"),
    "nvidia-tesla-a100": ("PREEMPTIBLE_NVIDIA_A100_GPUS", "NVIDIA_A100_GPUS"),
}


def _check_required_tools(ctx: CloudContext) -> None:
    missing = [tool for tool in ("gcloud", "terraform", "gh", "git") if not ctx.client.which(tool)]
    if missing:
        raise CloudToolError(f"Missing required CLI tools on PATH: {', '.join(missing)}")
    detect_container_runtime(ctx.client)


def _query_quotas_by_region(
    ctx: CloudContext, project_id: str, regions: Sequence[str]
) -> dict[str, dict[str, float]]:
    bulk: dict[str, dict[str, float]] = {}
    try:
        bulk = ctx.client.list_all_gpu_quotas(project_id)
    except Exception as exc:
        ctx.prompter.warn(f"Bulk GPU quota lookup failed; falling back per region: {exc}")
    if bulk:
        return {region: bulk.get(region, {}) for region in regions}

    quotas_by_region: dict[str, dict[str, float]] = {}
    for region in regions:
        try:
            quotas = ctx.client.check_gpu_quota(project_id, region)
        except Exception as exc:
            ctx.prompter.warn(f"Failed to check GPU quota in {region}: {exc}")
            quotas_by_region[region] = {}
            continue
        if not quotas:
            ctx.prompter.warn(f"No GPU quota metrics returned for {region}.")
            quotas_by_region[region] = {}
            continue
        quotas_by_region[region] = quotas
    return quotas_by_region


def _discover_zones_by_shape(
    ctx: CloudContext,
    project_id: str,
    shapes: ShapesConfig | None,
    enabled_shapes: set[str] | frozenset[str],
) -> dict[str, dict[str, list[str]]]:
    if shapes is None:
        return {}
    discovered: dict[str, dict[str, list[str]]] = {}
    for spec in shapes.shapes.values():
        if spec.id not in enabled_shapes:
            continue
        try:
            zones = ctx.client.list_machine_type_zones(project_id, spec.machine_type)
        except Exception as exc:
            ctx.prompter.warn(
                f"Failed to discover zones for {spec.id} ({spec.machine_type}): {exc}"
            )
            continue
        by_region: dict[str, list[str]] = {}
        for z in zones:
            reg = z.rsplit("-", 1)[0] if "-" in z else ""
            if reg:
                by_region.setdefault(reg, []).append(z)
        if by_region:
            discovered[spec.id] = {reg: sorted(zs) for reg, zs in sorted(by_region.items())}
    return discovered


def _check_shape_quota_across_regions(
    ctx: CloudContext,
    *,
    spec: ShapeSpec,
    regions: Sequence[str],
    quotas_by_region: Mapping[str, Mapping[str, float]],
    zones_override: Mapping[str, Sequence[str]] | None = None,
) -> None:
    if not spec.gpu_type:
        return
    zones_map = zones_override if zones_override else spec.zones_by_region
    eligible_regions = [r for r in regions if not zones_map or zones_map.get(r)]
    if not eligible_regions:
        return
    metrics = _GPU_QUOTA_METRICS.get(spec.gpu_type, ())
    sufficient_regions: list[str] = []
    insufficient_regions: list[tuple[str, dict[str, float]]] = []
    for region in eligible_regions:
        quotas = quotas_by_region.get(region, {})
        present = [quotas[m] for m in metrics if m in quotas]
        if not present:
            continue
        if max(present) >= float(spec.gpu_count):
            sufficient_regions.append(region)
        else:
            details = {m: quotas[m] for m in metrics if m in quotas}
            insufficient_regions.append((region, details))
            ctx.prompter.warn(
                f"Insufficient GPU quota in {region} for shape {spec.id!r} "
                f"({spec.gpu_type}): {details}"
            )
    if insufficient_regions and not sufficient_regions:
        first_region, first_details = insufficient_regions[0]
        failed = ", ".join(r for r, _ in insufficient_regions)
        raise ConfigError(
            f"Insufficient GPU quota in all checked regions ({failed}) for shape {spec.id!r} "
            f"({spec.gpu_type}, sample {first_region}: {first_details})"
        )


_DEFAULT_ENABLED_SHAPES: frozenset[str] = frozenset({"cpu16", "l4", "rtxpro6000"})


def _check_gpu_quotas(ctx: CloudContext, cfg: LocalConfig) -> None:
    if ctx.options.get("skip_quota_check"):
        return
    shapes_path = ctx.repo_root / "infra" / "shapes.yaml"
    if not shapes_path.is_file():
        return
    shapes: ShapesConfig = load_shapes_config(shapes_path)
    regions = configured_regions(cfg)
    raw_enabled = parse_list_arg(ctx.options.get("enabled_shapes"))
    enabled_shapes = set(raw_enabled) if raw_enabled else _DEFAULT_ENABLED_SHAPES
    quotas_by_region = _query_quotas_by_region(ctx, cfg.project_id, regions)
    for spec in shapes.shapes.values():
        if spec.id not in enabled_shapes:
            continue
        _check_shape_quota_across_regions(
            ctx,
            spec=spec,
            regions=regions,
            quotas_by_region=quotas_by_region,
            zones_override=cfg.zones_by_shape.get(spec.id),
        )


def _check_hf_secret(ctx: CloudContext, cfg: LocalConfig) -> None:
    secret_id = str(ctx.options.get("hf_secret_id") or DEFAULT_HF_SECRET_ID)
    token = str(ctx.options.get("hf_token") or os.environ.get("HF_TOKEN") or "").strip()
    if ctx.client.secret_exists(cfg.project_id, secret_id):
        if ctx.client.secret_has_version(cfg.project_id, secret_id):
            ctx.prompter.info(f"Secret {secret_id!r} has an enabled version.")
            return
        if not token and not ctx.assume_yes:
            token = ctx.prompter.ask_secret("Hugging Face read-only token (HF_TOKEN)")
        if token:
            ctx.client.set_secret_version(cfg.project_id, secret_id, token)
            ctx.prompter.info(f"Stored new version in Secret Manager {secret_id!r}.")
            return
        raise ConfigError(
            f"Secret {secret_id!r} exists without an enabled version; "
            "set HF_TOKEN or pass hf_token."
        )
    if not token and not ctx.assume_yes:
        token = ctx.prompter.ask_secret(
            "Hugging Face token (optional before infra; leave empty to skip)"
        )
    if token:
        ctx.prompter.info("HF token captured in memory for Secret Manager upload during `infra`.")
    else:
        ctx.prompter.warn(
            f"Secret {secret_id!r} not created yet; set HF_TOKEN before running gated models."
        )


def stage_init(ctx: CloudContext) -> int:
    """Configure project, region, zone, buckets, and validate tools/auth/quota/secrets."""
    _check_required_tools(ctx)
    account = ctx.client.get_active_gcloud_account()
    if not account:
        raise ConfigError("No active gcloud account found; run `gcloud auth login` first.")

    cfg = ctx.local_config
    active_proj = ctx.client.get_active_gcloud_project() or ""
    default_proj = cfg.project_id or active_proj
    project_id = ctx.prompter.ask_text("GCP project ID", default=default_proj).strip()
    if not project_id:
        raise ConfigError("A GCP project_id is required (--project or interactive prompt).")

    region = ctx.prompter.ask_text("GCP region", default=cfg.region or "us-central1").strip()
    default_zone = cfg.zone if cfg.zone.startswith(region) else f"{region}-b"
    zone = ctx.prompter.ask_text("GCP zone", default=default_zone).strip()
    default_work = cfg.working_bucket or f"{project_id}-ocrbench-work-{region}"
    working_bucket = _validate_bucket_name(
        ctx.prompter.ask_text("Working GCS bucket", default=default_work), "working_bucket"
    )
    default_state = cfg.state_bucket or f"{project_id}-ocrbench-tfstate"
    state_bucket = _validate_bucket_name(
        ctx.prompter.ask_text("Terraform state bucket", default=default_state), "state_bucket"
    )
    shapes_path = ctx.repo_root / "infra" / "shapes.yaml"
    shapes_cfg = load_shapes_config(shapes_path) if shapes_path.is_file() else None
    raw_enabled = parse_list_arg(ctx.options.get("enabled_shapes"))
    enabled_shapes = set(raw_enabled) if raw_enabled else _DEFAULT_ENABLED_SHAPES
    discovered_zones = _discover_zones_by_shape(ctx, project_id, shapes_cfg, enabled_shapes)
    discovered_region_set = {reg for region_map in discovered_zones.values() for reg in region_map}
    discovered_regions = [
        *[r for r in DEFAULT_REGIONS if r in discovered_region_set],
        *sorted(r for r in discovered_region_set if r not in DEFAULT_REGIONS),
    ]
    if discovered_regions:
        summary = ", ".join(
            f"{sid}={sum(len(zs) for zs in rmap.values())} zones/{len(rmap)} regions"
            for sid, rmap in sorted(discovered_zones.items())
        )
        ctx.prompter.info(
            f"Discovered live availability across {len(discovered_regions)} region(s): {summary}"
        )

    opt_regions = parse_regions_option(ctx.options.get("regions"))
    seed_regions = opt_regions or discovered_regions or list(cfg.regions or DEFAULT_REGIONS)
    default_region_list = merge_regions(region, seed_regions)
    raw_regions = ctx.prompter.ask_text(
        "Candidate GCP regions (comma-separated)",
        default=",".join(default_region_list),
    )
    entered_regions = parse_regions_option(raw_regions) or default_region_list
    regions = list(merge_regions(region, entered_regions))
    region_set = set(regions)
    filtered_zones = {
        sid: {r: zs for r, zs in rmap.items() if r in region_set}
        for sid, rmap in (discovered_zones or cfg.zones_by_shape).items()
    }
    zones_by_shape = {sid: rmap for sid, rmap in filtered_zones.items() if rmap}

    updated = LocalConfig(
        project_id=project_id,
        region=region,
        zone=zone,
        regions=regions,
        working_bucket=working_bucket,
        state_bucket=state_bucket,
        private_datasets=cfg.private_datasets,
        zones_by_shape=zones_by_shape,
    )
    save_local_config(ctx.config_path, updated)
    ctx.local_config = updated
    ctx.prompter.info(f"Saved local settings to {ctx.config_path} (account={account}).")

    _check_gpu_quotas(ctx, updated)
    _check_hf_secret(ctx, updated)
    return 0


_BUCKET_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]$")
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_TF_SUMMARY_PREFIXES = ("Plan:", "No changes.", "Apply complete!", "Destroy complete!")


def summarize_terraform_output(output_text: str, fallback: str) -> str:
    """Return Terraform's final summary line with ANSI escape sequences stripped."""
    cleaned = _ANSI_ESCAPE_RE.sub("", output_text)
    for line in reversed(cleaned.splitlines()):
        stripped = line.strip()
        if stripped.startswith(_TF_SUMMARY_PREFIXES):
            return stripped
    return fallback


def emit_terraform_output(
    ctx: CloudContext,
    *,
    action: str,
    output_text: str,
    fallback_summary: str,
) -> None:
    """Print full Terraform output with --verbose; otherwise print summary and save full log."""
    if ctx.options.get("verbose"):
        if output_text.strip():
            ctx.prompter.info(output_text)
        else:
            ctx.prompter.info(fallback_summary)
        return
    summary = summarize_terraform_output(output_text, fallback_summary)
    log_note = ""
    if output_text.strip():
        log_path = ctx.work_dir / "logs" / f"terraform-{action}.log"
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(_ANSI_ESCAPE_RE.sub("", output_text), encoding="utf-8")
            log_note = f" (full output saved to {log_path}; pass --verbose to print)"
        except OSError:
            log_note = " (pass --verbose to print full output)"
    ctx.prompter.info(f"Terraform {action}: {summary}{log_note}")


def _validate_bucket_name(bucket_name: str, label: str) -> str:
    cleaned = bucket_name.strip()
    if (
        not cleaned
        or cleaned.startswith("gs://")
        or "/" in cleaned
        or any(ch.isspace() for ch in cleaned)
        or not _BUCKET_NAME_RE.match(cleaned)
    ):
        raise ConfigError(
            f"Invalid {label} {bucket_name!r}: must be a bare GCS bucket name "
            "(3-63 lowercase letters, digits, '.', '_', '-', no 'gs://' or slashes)."
        )
    return cleaned


def build_tf_vars(cfg: LocalConfig, options: Mapping[str, Any]) -> dict[str, Any]:
    """Build Terraform variables from local config and stage options."""
    opt_regions = parse_regions_option(options.get("regions"))
    regions = (
        list(merge_regions(cfg.region, opt_regions))
        if opt_regions
        else list(configured_regions(cfg))
    )
    tf_vars: dict[str, Any] = {
        "project_id": cfg.project_id,
        "region": cfg.region,
        "regions": regions,
        "working_bucket_name": cfg.working_bucket,
    }
    shapes = parse_list_arg(options.get("enabled_shapes"))
    if shapes:
        tf_vars["enabled_shapes"] = shapes
    if cfg.zones_by_shape:
        region_set = set(regions)
        shape_regions = {
            sid: [r for r in regions if r in rmap and r in region_set]
            for sid, rmap in sorted(cfg.zones_by_shape.items())
        }
        shape_regions = {sid: regs for sid, regs in shape_regions.items() if regs}
        if shape_regions:
            tf_vars["shape_regions"] = shape_regions
    return tf_vars


def stage_infra(ctx: CloudContext) -> int:
    """Create Terraform state bucket if missing, plan, confirm, and apply infra/."""
    cfg = require_cloud_config(ctx)
    _validate_bucket_name(cfg.state_bucket, "state_bucket")
    _validate_bucket_name(cfg.working_bucket, "working_bucket")
    infra_dir = ctx.infra_dir
    if not infra_dir.is_dir() or not list(infra_dir.glob("*.tf")):
        raise ConfigError(f"No Terraform files found in {infra_dir}")

    if not ctx.client.bucket_exists(cfg.state_bucket, cfg.project_id):
        if not ctx.assume_yes and not ctx.prompter.confirm(
            f"Create Terraform state bucket gs://{cfg.state_bucket} in {cfg.region}?",
            default=False,
        ):
            ctx.prompter.info("State bucket creation cancelled.")
            return 1
        ctx.prompter.info(f"Creating Terraform state bucket gs://{cfg.state_bucket}...")
        ctx.client.create_bucket(cfg.state_bucket, cfg.project_id, cfg.region)

    tf_vars = build_tf_vars(cfg, ctx.options)
    ctx.client.terraform_init(infra_dir, cfg.state_bucket, state_prefix="ocrbench/infra")
    plan_text = ctx.client.terraform_plan(infra_dir, tf_vars)
    emit_terraform_output(
        ctx,
        action="plan",
        output_text=plan_text,
        fallback_summary="plan ready.",
    )

    if not ctx.assume_yes and not ctx.prompter.confirm("Apply Terraform plan?", default=False):
        ctx.prompter.info("Terraform apply cancelled.")
        return 1

    apply_text = ctx.client.terraform_apply(infra_dir, tf_vars)
    emit_terraform_output(
        ctx,
        action="apply",
        output_text=apply_text,
        fallback_summary="Apply complete.",
    )
    outputs = ctx.client.terraform_output(infra_dir)
    if isinstance(outputs.get("working_bucket_name"), str) and outputs["working_bucket_name"]:
        cfg.working_bucket = outputs["working_bucket_name"]
        save_local_config(ctx.config_path, cfg)

    secret_id = str(outputs.get("hf_secret_id") or DEFAULT_HF_SECRET_ID)
    token = str(ctx.options.get("hf_token") or os.environ.get("HF_TOKEN") or "").strip()
    if token and ctx.client.secret_exists(cfg.project_id, secret_id):
        if not ctx.client.secret_has_version(cfg.project_id, secret_id):
            ctx.client.set_secret_version(cfg.project_id, secret_id, token)
            ctx.prompter.info(f"Uploaded HF token version to Secret Manager {secret_id!r}.")
    return 0


def _has_containerfile(manifest_path: Path | None) -> bool:
    return manifest_path is None or (manifest_path.parent / "Containerfile").is_file()


def _resolve_pkg_image(
    ctx: CloudContext,
    *,
    runtime: str,
    registry: str,
    image_name: str,
    tag: str,
) -> LockedImage:
    pkg_tag = f"{image_name}-{tag}"
    full_ref = f"{registry.rstrip('/')}:{pkg_tag}"
    digest = ctx.client.resolve_image_digest(runtime, full_ref)
    return LockedImage(image_name=image_name, tag=pkg_tag, digest=digest)


def stage_lock_images(ctx: CloudContext) -> int:
    """Resolve container image digests into images.lock.yaml."""
    opts = ctx.options
    lock_path = (
        Path(opts["images_lock"]) if opts.get("images_lock") else ctx.repo_root / "images.lock.yaml"
    )
    existing = load_images_lock(lock_path) if lock_path.is_file() else None
    registry = str(opts.get("registry") or (existing.registry if existing else "")).strip()
    if not registry:
        raise ManifestError("Missing container registry prefix in images.lock.yaml or options.")

    tag = str(opts.get("tag") or "main")
    runtime = detect_container_runtime(ctx.client)
    models_dir = Path(opts["models_dir"]) if opts.get("models_dir") else ctx.repo_root / "models"
    scorers_dir = (
        Path(opts["scorers_dir"]) if opts.get("scorers_dir") else ctx.repo_root / "scorers"
    )

    locked_models: dict[str, LockedImage] = {}
    for model_id, model in sorted(load_all_models(models_dir, include_disabled=False).items()):
        if not _has_containerfile(model.path):
            continue
        locked_models[model_id] = _resolve_pkg_image(
            ctx,
            runtime=runtime,
            registry=registry,
            image_name=str(model.container["image_name"]),
            tag=tag,
        )

    locked_scorers: dict[str, LockedImage] = {}
    for scorer_id, scorer in sorted(load_all_scorers(scorers_dir).items()):
        if not _has_containerfile(scorer.path):
            continue
        locked_scorers[scorer_id] = _resolve_pkg_image(
            ctx,
            runtime=runtime,
            registry=registry,
            image_name=str(scorer.container["image_name"]),
            tag=tag,
        )

    locked_prepare: dict[str, LockedImage] = {}
    if existing:
        for prep_id, prep_entry in sorted(existing.prepare.items()):
            locked_prepare[prep_id] = _resolve_pkg_image(
                ctx,
                runtime=runtime,
                registry=registry,
                image_name=prep_entry.image_name,
                tag=tag,
            )

    updated = ImagesLock(
        registry=registry,
        models=locked_models,
        scorers=locked_scorers,
        prepare=locked_prepare,
        path=lock_path,
    )
    save_images_lock(lock_path, updated)
    ctx.prompter.info(
        f"Updated {lock_path} (models={len(locked_models)}, scorers={len(locked_scorers)})"
    )
    return 0
