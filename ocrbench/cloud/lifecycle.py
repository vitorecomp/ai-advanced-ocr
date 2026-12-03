"""Cloud lifecycle stages: publish, status, down, run, and stage dispatcher."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ocrbench.cloud.collector import harvest_bucket_results, stage_collect
from ocrbench.cloud.context import (
    CloudContext,
    RepoAssets,
    build_context,
    require_cloud_config,
    resolve_repo_assets,
)
from ocrbench.cloud.launcher import stage_launch
from ocrbench.cloud.payloads import pack_archive, sha256_file
from ocrbench.cloud.placement import pricing_region
from ocrbench.cloud.prepare import stage_prepare
from ocrbench.cloud.setup import (
    build_tf_vars,
    emit_terraform_output,
    stage_infra,
    stage_init,
    stage_lock_images,
)
from ocrbench.constants import DEFAULT_SPENDING_LIMIT_USD
from ocrbench.errors import ConfigError, ValidationError
from ocrbench.manifests import DatasetManifest
from ocrbench.planner import build_plan, format_plan_summary
from ocrbench.pricing import find_latest_price_file
from ocrbench.results import load_result, write_result
from ocrbench.seams import require_plugin, try_load_plugin


def _ensure_archive(
    *,
    test_key: str,
    model_id: str,
    dataset_id: str,
    raw_outputs: dict[str, Any],
    work_dir: Path,
) -> tuple[Path, str, str] | None:
    archives_dir = (work_dir / "archives").resolve()
    name = str(
        raw_outputs.get("archive_name") or f"{model_id}__{dataset_id}__{test_key[:12]}.tar.gz"
    )
    if not name.strip() or "/" in name or "\\" in name or ".." in Path(name).parts:
        raise ValidationError(f"Unsafe archive_name {name!r}")
    archive_path = (archives_dir / name).resolve()
    if not archive_path.is_relative_to(archives_dir):
        raise ValidationError(f"archive_name escapes archives directory: {name!r}")
    if archive_path.is_file():
        return archive_path, name, sha256_file(archive_path)
    outputs_dir = work_dir / "collect" / test_key / "outputs"
    if not outputs_dir.is_dir():
        return None
    archive_sha = pack_archive(outputs_dir, archive_path)
    return archive_path, str(name), archive_sha


def _resolve_dataset_source_url(ds: DatasetManifest) -> str:
    src = ds.source or {}
    raw = str(src.get("url_or_repo") or "").strip()
    src_type = str(src.get("type") or "").strip().lower()
    if raw.startswith(("http://", "https://")):
        return raw
    if src_type == "huggingface" and raw:
        return f"https://huggingface.co/datasets/{raw.lstrip('/')}"
    if raw:
        return raw
    return str((ds.license or {}).get("url") or "").strip()


def _format_publish_release_notes(published_datasets: Mapping[str, DatasetManifest]) -> str:
    lines = [
        "Raw page outputs for datasets permitting redistribution.",
        "",
        "## Dataset Attribution",
    ]
    for ds_id, ds in sorted(published_datasets.items()):
        lic = ds.license or {}
        spdx = str(lic.get("spdx") or "").strip()
        lic_name = str(lic.get("name") or spdx or "Unknown").strip()
        lic_url = str(lic.get("url") or "").strip()
        src_url = _resolve_dataset_source_url(ds)
        lic_part = f"{spdx} ({lic_name})" if spdx and lic_name != spdx else lic_name
        if lic_url:
            lic_part = f"{lic_part} ({lic_url})"
        line = f"- {ds.name} ({ds_id} v{ds.version}) — License: {lic_part}"
        if src_url:
            line += f" | Source: {src_url}"
        lines.append(line)
    return "\n".join(lines) + "\n"


def _commit_public_results(ctx: CloudContext, assets: RepoAssets, release_tag: str) -> None:
    candidate_paths = [
        p
        for p in (
            assets.results_dir / "tests",
            assets.results_dir / "ledgers",
            ctx.repo_root / "reports",
            ctx.repo_root / "README.md",
        )
        if p.exists()
    ]
    if not candidate_paths:
        return
    ctx.client.git_add(ctx.repo_root, candidate_paths)
    rel_candidates = [
        p.resolve().relative_to(ctx.repo_root.resolve()).as_posix() for p in candidate_paths
    ]
    status_lines = ctx.client.git_status_porcelain(ctx.repo_root)
    staged_public = [
        line
        for line in status_lines
        if len(line) >= 3
        and line[0] not in (" ", "?")
        and any(
            line.split()[-1].strip('"') == cp or line.split()[-1].strip('"').startswith(cp + "/")
            for cp in rel_candidates
        )
    ]
    if staged_public:
        commit_msg = str(
            ctx.options.get("commit_message")
            or f"results: publish benchmark results ({release_tag})"
        )
        sha = ctx.client.git_commit(ctx.repo_root, commit_msg, paths=candidate_paths)
        ctx.prompter.info(f"Committed public results/reports at {sha[:8]}.")
        if ctx.options.get("push"):
            ctx.client.git_push(ctx.repo_root)
            ctx.prompter.info("Pushed commit to origin.")


def stage_publish(ctx: CloudContext) -> int:
    """Upload redistributable public raw-output archives to GitHub Release and commit results."""
    assets = resolve_repo_assets(ctx, include_private=False)
    release_tag = str(
        ctx.options.get("release_tag") or f"results-{datetime.now(UTC).strftime('%Y-%m-%d')}"
    )
    acc_dir = assets.results_dir / "tests" / "accuracy"
    archives_to_upload: list[Path] = []
    published_datasets: dict[str, DatasetManifest] = {}

    if acc_dir.is_dir():
        for rpath in sorted(acc_dir.glob("*.json")):
            data = load_result(rpath)
            if data.get("status") != "finished":
                continue
            ds = assets.datasets.get(str(data["dataset"]))
            raw_out = dict(data["raw_outputs"])
            allow_pub = ds is not None and not ds.is_private and ds.allow_output_redistribution
            if not allow_pub:
                if raw_out.get("publishable"):
                    raw_out["publishable"] = False
                    raw_out["archive_tag"] = None
                    data["raw_outputs"] = raw_out
                    write_result(rpath, data)
                continue

            ensured = _ensure_archive(
                test_key=str(data["test_key"]),
                model_id=str(data["model"]),
                dataset_id=str(data["dataset"]),
                raw_outputs=raw_out,
                work_dir=assets.work_dir,
            )
            if ensured is None:
                continue
            assert ds is not None
            archive_path, archive_name, archive_sha = ensured
            archives_to_upload.append(archive_path)
            published_datasets[ds.id] = ds
            raw_out["publishable"] = True
            raw_out["archive_name"] = archive_name
            raw_out["archive_sha256"] = archive_sha
            raw_out["archive_tag"] = release_tag
            data["raw_outputs"] = raw_out
            write_result(rpath, data)

    if archives_to_upload:
        if not ctx.client.gh_release_exists(release_tag, repo_root=ctx.repo_root):
            ctx.client.gh_release_create(
                release_tag,
                f"Benchmark Outputs {release_tag}",
                _format_publish_release_notes(published_datasets),
                repo_root=ctx.repo_root,
            )
        ctx.client.gh_release_upload(release_tag, archives_to_upload, repo_root=ctx.repo_root)
        ctx.prompter.info(
            f"Uploaded {len(archives_to_upload)} archive(s) to GitHub release {release_tag!r}."
        )

    _commit_public_results(ctx, assets, release_tag)
    return 0


def stage_status(ctx: CloudContext) -> int:
    """Display active benchmark VMs, bucket lock state, pending tests, and estimated spend."""
    cfg = require_cloud_config(ctx)
    vms = ctx.client.list_vms(cfg.project_id, name_prefix="ocrbench-")
    lock_uri = f"gs://{cfg.working_bucket}/locks/active_run.json"
    lock_info = "none"
    if ctx.client.gs_exists(lock_uri):
        raw_lock = json.loads(ctx.client.gs_read_bytes(lock_uri).decode("utf-8"))
        lock_info = f"run_id={raw_lock.get('run_id')} started_at={raw_lock.get('started_at')}"

    ctx.prompter.info(f"Project: {cfg.project_id} | Region: {cfg.region} | Lock: {lock_info}")
    ctx.prompter.info(f"Active ocrbench VMs: {len(vms)}")
    for vm in vms:
        ctx.prompter.info(
            f"  - {vm.name} ({vm.zone}, {vm.machine_type}, {vm.provisioning}, {vm.status})"
        )

    assets = resolve_repo_assets(ctx, include_private=True)
    plan = build_plan(
        models=assets.models,
        datasets=assets.datasets,
        speed_set=assets.speed_set,
        shapes=assets.shapes,
        price_file=assets.price_file,
        images_lock=assets.images_lock,
        results_root=assets.results_dir,
        region=pricing_region(cfg.region, assets),
        enforce_limit=False,
    )
    ctx.prompter.info(format_plan_summary(plan))
    return 0


def stage_down(ctx: CloudContext) -> int:
    """Delete leftover ocrbench-* VMs, clear lock, and optionally destroy Terraform infra."""
    cfg = require_cloud_config(ctx)
    vms = [
        vm
        for vm in ctx.client.list_vms(cfg.project_id, name_prefix="ocrbench-")
        if vm.name.startswith("ocrbench-") and vm.labels.get("workload") == "ocrbench"
    ]
    lock_uri = f"gs://{cfg.working_bucket}/locks/active_run.json"
    has_lock = ctx.client.gs_exists(lock_uri)
    if (vms or has_lock) and not ctx.assume_yes:
        if not ctx.prompter.confirm(
            f"Delete {len(vms)} ocrbench VM(s) and clear active lock in {cfg.project_id}?",
            default=False,
        ):
            ctx.prompter.info("Down cancelled.")
            return 1

    deleted = 0
    for vm in vms:
        ctx.client.delete_vm(cfg.project_id, vm.zone, vm.name)
        deleted += 1
    ctx.prompter.info(f"Deleted {deleted} leftover ocrbench VM(s).")

    if has_lock:
        ctx.client.gs_delete(lock_uri)

    if ctx.options.get("destroy_infra"):
        if not ctx.assume_yes and not ctx.prompter.confirm(
            "Destroy Terraform infrastructure?", default=False
        ):
            ctx.prompter.info("Terraform destroy cancelled.")
            return 1
        removed_nats = ctx.client.cleanup_region_nats(cfg.project_id)
        if removed_nats:
            ctx.prompter.info(f"Deleted {removed_nats} on-demand Cloud Router/NAT gateway(s).")
        tf_vars = build_tf_vars(cfg, ctx.options)
        ctx.client.terraform_init(ctx.infra_dir, cfg.state_bucket, state_prefix="ocrbench/infra")
        destroy_text = ctx.client.terraform_destroy(ctx.infra_dir, tf_vars)
        emit_terraform_output(
            ctx,
            action="destroy",
            output_text=destroy_text,
            fallback_summary="Destroy complete.",
        )
        ctx.prompter.info("Destroyed Terraform infrastructure.")
    return 0


def stage_run(ctx: CloudContext) -> int:
    """Chain init -> infra -> prepare -> plan -> launch -> collect -> score -> report."""
    for step_fn in (stage_init, stage_infra, stage_prepare):
        rc = step_fn(ctx)
        if rc != 0:
            return rc

    cfg = require_cloud_config(ctx)
    assets = resolve_repo_assets(ctx, include_private=True)
    opts = ctx.options
    force = bool(opts.get("force", False))
    plan_region = pricing_region(cfg.region, assets)
    if not force:
        harvest_bucket_results(
            ctx,
            assets,
            bucket=cfg.working_bucket,
            region=plan_region,
            force=False,
        )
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
        region=plan_region,
        price_tier=str(opts.get("price_tier") or "on_demand"),
        spending_limit_usd=float(opts.get("max_spend_usd") or DEFAULT_SPENDING_LIMIT_USD),
        enforce_limit=True,
        force=force,
    )
    ctx.prompter.info(format_plan_summary(plan))
    if plan.pending:
        if not ctx.assume_yes and not ctx.prompter.confirm(
            f"Launch {len(plan.pending)} pending test(s)?", default=False
        ):
            ctx.prompter.info("Run cancelled.")
            return 1
        rc = stage_launch(ctx)
        if rc != 0:
            return rc

    rc = stage_collect(ctx)
    if rc != 0:
        return rc

    score_fn = opts.get("score_fn")
    if callable(score_fn):
        rc = int(score_fn(dict(opts)))
    else:
        scoring_mod = require_plugin("ocrbench.scoring", "score")
        rc = int(scoring_mod.score_stage(dict(opts)))
    if rc != 0:
        return rc

    report_fn = opts.get("report_fn")
    price_path = (
        Path(opts["price_file"])
        if opts.get("price_file")
        else find_latest_price_file(ctx.repo_root / "pricing" / "gcp")
    )
    out_dir = ctx.repo_root / "reports" / "latest"
    if callable(report_fn):
        report_fn(
            repo_root=ctx.repo_root,
            results_dir=assets.results_dir,
            price_file=price_path,
            output_dir=out_dir,
        )
    else:
        report_mod = require_plugin("ocrbench.report", "report")
        data_json = report_mod.build_report(
            repo_root=ctx.repo_root,
            results_dir=assets.results_dir,
            price_file=price_path,
            output_dir=out_dir,
        )
        site_mod = try_load_plugin("ocrbench.site")
        if site_mod is not None and hasattr(site_mod, "build_site"):
            site_mod.build_site(
                data_json_path=data_json,
                site_dir=ctx.repo_root / "site",
                output_dir=ctx.repo_root / "_site",
            )
    return 0


_STAGE_HANDLERS = {
    "init": stage_init,
    "infra": stage_infra,
    "prepare": stage_prepare,
    "launch": stage_launch,
    "collect": stage_collect,
    "lock-images": stage_lock_images,
    "publish": stage_publish,
    "status": stage_status,
    "down": stage_down,
    "run": stage_run,
}


def run_stage(stage: str, options: dict[str, Any]) -> int:
    """Execute one named cloud orchestration stage (CloudPlugin entry point)."""
    handler = _STAGE_HANDLERS.get(stage)
    if handler is None:
        raise ConfigError(f"Unknown cloud stage {stage!r}")
    ctx = build_context(options)
    return handler(ctx)
