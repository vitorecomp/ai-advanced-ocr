"""Cloud result harvesting, run_meta verification, duplicate checks, and ledger writing."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ocrbench.cloud.clients import CloudToolError
from ocrbench.cloud.context import (
    CloudContext,
    RepoAssets,
    require_cloud_config,
    resolve_repo_assets,
)
from ocrbench.cloud.payloads import (
    CandidateTest,
    build_accuracy_payload,
    build_candidate_index,
    build_probe_payload,
    build_speed_payload,
)
from ocrbench.cloud.placement import pricing_region
from ocrbench.constants import SCHEMA_VERSION
from ocrbench.errors import ValidationError
from ocrbench.identity import result_path
from ocrbench.results import (
    check_duplicate_result,
    load_result,
    verify_run_meta_matches_identity,
    write_ledger,
    write_result,
)


@dataclass
class CollectSummary:
    """Summary of results harvested from the working bucket."""

    written_files: list[Path] = field(default_factory=list)
    skipped_existing: int = 0
    duplicate_warnings: list[str] = field(default_factory=list)
    ledger_files: list[Path] = field(default_factory=list)
    unrecorded: list[str] = field(default_factory=list)


def _discover_bucket_markers(ctx: CloudContext, bucket: str) -> dict[str, str]:
    """Return {test_key: marker_uri} for DONE.json or FAILED_PERMANENT.json across runs."""
    objects = ctx.client.gs_list(f"gs://{bucket}/tests")
    done_map: dict[str, str] = {}
    fail_map: dict[str, str] = {}
    prefix = f"gs://{bucket}/tests/"
    for uri in objects:
        if not uri.startswith(prefix):
            continue
        rel = uri[len(prefix) :]
        parts = rel.split("/", 1)
        if len(parts) != 2:
            continue
        test_key, sub = parts
        if sub == "DONE.json":
            done_map[test_key] = uri
        elif sub == "FAILED_PERMANENT.json":
            fail_map[test_key] = uri
    merged = dict(fail_map)
    merged.update(done_map)
    return dict(sorted(merged.items()))


_SAFE_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _sanitize_run_id(raw: Any) -> str:
    val = str(raw or "").strip()
    if not val or ".." in val or not _SAFE_RUN_ID_RE.match(val):
        return "unknown"
    return val


def _write_run_ledgers(
    ctx: CloudContext,
    assets: RepoAssets,
    bucket: str,
    region: str,
    markers_by_run: dict[str, list[dict[str, Any]]],
) -> list[Path]:
    written: list[Path] = []
    ledgers_dir = (assets.results_dir / "ledgers").resolve()
    for run_id, markers in sorted(markers_by_run.items()):
        safe_run_id = _sanitize_run_id(run_id)
        machine_stats: dict[tuple[str, str, str], dict[str, Any]] = {}
        seen_machines: dict[tuple[str, str, str], set[str]] = {}
        for m in markers:
            shape_id = str(m.get("shape", "unknown"))
            prov = str(m.get("provisioning", "spot"))
            mtype = str(m.get("machine_type", ""))
            group = (shape_id, prov, mtype)
            entry = machine_stats.setdefault(
                group,
                {
                    "shape": shape_id,
                    "provisioning": prov,
                    "machine_type": mtype,
                    "count": 0,
                    "runtime_seconds": 0.0,
                    "estimated_cost_usd": 0.0,
                },
            )
            seen_machines.setdefault(group, set()).add(str(m.get("machine_name", "")))
            entry["count"] = len(seen_machines[group])
            wall_s = (
                float(m.get("wall_seconds", 0.0))
                + float(m.get("image_pull_seconds", 0.0))
                + float(m.get("weight_download_seconds", 0.0))
            )
            entry["runtime_seconds"] = round(float(entry["runtime_seconds"]) + wall_s, 3)
            hourly = (
                assets.price_file.get_hourly_usd(shape_id, region=region, tier=prov)
                or assets.price_file.get_hourly_usd(shape_id, region=region, tier="on_demand")
                or 0.0
            )
            entry["estimated_cost_usd"] = round(
                float(entry["estimated_cost_usd"]) + (hourly * wall_s / 3600.0), 4
            )

        timestamps = sorted(str(m["finished_at"]) for m in markers if m.get("finished_at"))
        completed = sum(1 for m in markers if m.get("status") == "finished")
        failed = sum(1 for m in markers if m.get("status") == "failed_permanent")
        job_uris = ctx.client.gs_list(f"gs://{bucket}/runs/{safe_run_id}/jobs")
        planned = 0
        for juri in job_uris:
            if juri.endswith(".json"):
                jdata = json.loads(ctx.client.gs_read_bytes(juri).decode("utf-8"))
                planned += len(jdata.get("tests", []))
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        ledger_path = (ledgers_dir / f"{safe_run_id}.json").resolve()
        if not ledger_path.is_relative_to(ledgers_dir):
            raise ValidationError(f"Unsafe ledger path for run_id {safe_run_id!r}")
        write_ledger(
            ledger_path,
            {
                "schema_version": SCHEMA_VERSION,
                "run_id": safe_run_id,
                "started_at": timestamps[0] if timestamps else now_iso,
                "finished_at": timestamps[-1] if timestamps else now_iso,
                "mode": "cloud",
                "region": region,
                "tests_planned": planned or (completed + failed),
                "tests_completed": completed,
                "tests_failed": failed,
                "estimated_total_cost_usd": round(
                    sum(float(m["estimated_cost_usd"]) for m in machine_stats.values()), 4
                ),
                "machines": list(machine_stats.values()),
            },
        )
        written.append(ledger_path)
    return written


def _build_candidate_payload(
    cand: CandidateTest,
    assets: RepoAssets,
    marker: dict[str, Any],
    run_meta: dict[str, Any] | None,
    outputs_dir: Path,
    archives_dir: Path,
    *,
    status: str,
    pack_archives: bool,
) -> dict[str, Any]:
    if cand.kind == "accuracy":
        return build_accuracy_payload(
            cand,
            marker,
            run_meta,
            outputs_dir,
            archives_dir,
            status=status,
            pack_archives=pack_archives,
        )
    if cand.kind == "speed":
        return build_speed_payload(
            cand,
            marker,
            run_meta,
            outputs_dir,
            archives_dir,
            status=status,
            pack_archives=pack_archives,
        )
    return build_probe_payload(
        cand,
        marker,
        run_meta,
        outputs_dir,
        archives_dir,
        status=status,
        pack_archives=pack_archives,
        datasets_dir=assets.datasets_dir,
    )


_DOWNLOAD_ATTEMPTS = 2


def _first_line(exc: BaseException) -> str:
    lines = str(exc).strip().splitlines()
    return (lines[0] if lines else type(exc).__name__)[:240]


def _fetch_prefix(ctx: CloudContext, uri: str, dest: Path, *, required: bool) -> None:
    """Download one bucket prefix into dest, trying twice.

    A required prefix is downloaded without the listing pre-check, because an empty listing
    cannot be told apart from a listing that failed.
    """
    last_exc: CloudToolError | None = None
    for _ in range(_DOWNLOAD_ATTEMPTS):
        try:
            if required or ctx.client.gs_list(uri):
                ctx.client.gs_rsync_download(uri, dest)
            return
        except CloudToolError as exc:
            last_exc = exc
    if last_exc is not None:
        raise last_exc


def _harvest_one(
    ctx: CloudContext,
    assets: RepoAssets,
    cand: CandidateTest,
    *,
    bucket: str,
    test_key: str,
    marker_uri: str,
    stage_dir: Path,
    archives_dir: Path,
    force: bool,
    summary: CollectSummary,
    markers_by_run: dict[str, list[dict[str, Any]]],
) -> None:
    """Download the raw files of one finished or failed test, then write its result record."""
    status = "finished" if marker_uri.endswith("/DONE.json") else "failed_permanent"
    outputs_dir = stage_dir / "outputs"
    logs_dir = stage_dir / "logs"
    outputs_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    test_uri = f"gs://{bucket}/tests/{test_key}"
    # Raw files first: the working bucket is deleted at teardown, only the local copy stays.
    _fetch_prefix(ctx, f"{test_uri}/outputs", outputs_dir, required=status == "finished")
    _fetch_prefix(ctx, f"{test_uri}/logs", logs_dir, required=False)
    if status != "finished":
        _fetch_prefix(ctx, f"{test_uri}/attempts", stage_dir / "attempts", required=False)
    raw_marker = ctx.client.gs_read_bytes(marker_uri)
    (stage_dir / "marker.json").write_bytes(raw_marker)
    marker = json.loads(raw_marker.decode("utf-8"))
    markers_by_run.setdefault(_sanitize_run_id(marker.get("run_id")), []).append(marker)

    dest = result_path(assets.results_dir, cand.identity, test_key, is_private=cand.is_private)
    run_meta: dict[str, Any] | None = None
    meta_path = outputs_dir / "run_meta.json"
    if meta_path.is_file():
        run_meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if status == "finished":
        if run_meta is None:
            raise ValidationError(f"Finished test {test_key} missing outputs/run_meta.json")
        verify_run_meta_matches_identity(run_meta, cand.identity)

    skip_write = dest.is_file() and not force
    payload = _build_candidate_payload(
        cand,
        assets,
        marker,
        run_meta,
        outputs_dir,
        archives_dir,
        status=status,
        pack_archives=not skip_write,
    )

    if skip_write:
        existing = load_result(dest, expected_key=test_key)
        cmp_payload = dict(payload)
        scoring_path = outputs_dir / "scoring.json"
        if cand.kind == "accuracy" and scoring_path.is_file():
            cmp_payload["scoring"] = json.loads(scoring_path.read_text(encoding="utf-8"))
        dup_warn = check_duplicate_result(existing, cmp_payload)
        if dup_warn:
            summary.duplicate_warnings.append(f"{test_key[:12]}: {dup_warn}")
            ctx.prompter.warn(f"{test_key[:12]}: {dup_warn}")
        summary.skipped_existing += 1
        return

    write_result(dest, payload)
    summary.written_files.append(dest)


def harvest_bucket_results(
    ctx: CloudContext,
    assets: RepoAssets,
    *,
    bucket: str,
    region: str,
    force: bool = False,
) -> CollectSummary:
    """Harvest DONE.json and FAILED_PERMANENT.json across all runs into results/.

    A test whose files cannot be downloaded or whose result is refused is reported and
    skipped; it never stops the harvest of the other tests.
    """
    summary = CollectSummary()
    markers = _discover_bucket_markers(ctx, bucket)
    if not markers:
        return summary

    candidates = build_candidate_index(assets)
    archives_dir = assets.work_dir / "archives"
    collect_work = assets.work_dir / "collect"
    markers_by_run: dict[str, list[dict[str, Any]]] = {}

    for test_key, marker_uri in markers.items():
        cand = candidates.get(test_key)
        if cand is None:
            ctx.prompter.warn(f"Skipping unknown test_key {test_key} in bucket.")
            continue
        stage_dir = collect_work / test_key
        try:
            _harvest_one(
                ctx,
                assets,
                cand,
                bucket=bucket,
                test_key=test_key,
                marker_uri=marker_uri,
                stage_dir=stage_dir,
                archives_dir=archives_dir,
                force=force,
                summary=summary,
                markers_by_run=markers_by_run,
            )
        except Exception as exc:
            summary.unrecorded.append(test_key)
            target = cand.dataset.id if cand.dataset is not None else cand.shape.id
            ctx.prompter.warn(
                f"Could not record the {cand.kind} test of {cand.model.id} on {target} "
                f"({test_key[:12]}): {_first_line(exc)} "
                f"Its downloaded files, if any, are kept in {stage_dir}."
            )

    try:
        summary.ledger_files.extend(_write_run_ledgers(ctx, assets, bucket, region, markers_by_run))
    except Exception as exc:
        ctx.prompter.warn(f"Could not write the run ledger: {_first_line(exc)}")
    return summary


def stage_collect(ctx: CloudContext) -> int:
    """Collect completed test outputs/logs/markers from working bucket into results/."""
    cfg = require_cloud_config(ctx)
    assets = resolve_repo_assets(ctx, include_private=True)
    summary = harvest_bucket_results(
        ctx,
        assets,
        bucket=cfg.working_bucket,
        region=pricing_region(cfg.region, assets),
        force=bool(ctx.options.get("force", False)),
    )
    message = (
        f"Collected {len(summary.written_files)} results, "
        f"skipped {summary.skipped_existing} existing, "
        f"ledgers={len(summary.ledger_files)}"
    )
    if summary.unrecorded:
        message += f", not recorded={len(summary.unrecorded)} (see the warnings above)"
    ctx.prompter.info(message)
    return 0
