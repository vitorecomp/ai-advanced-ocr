"""Command-line interface for ./bench."""

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from ocrbench.check import run_checks
from ocrbench.config import (
    default_config_path,
    load_dotenv,
    load_local_config,
    parse_regions,
    resolve_dotenv_path,
)
from ocrbench.constants import DEFAULT_SPENDING_LIMIT_USD
from ocrbench.errors import BenchError
from ocrbench.images import load_images_lock
from ocrbench.local_run import run_local
from ocrbench.manifests import (
    load_all_datasets,
    load_all_models,
    load_speed_set_manifest,
)
from ocrbench.planner import build_plan, format_plan_summary, plan_to_json
from ocrbench.pricing import find_latest_price_file, load_price_file
from ocrbench.seams import require_plugin
from ocrbench.shapes import load_shapes_config


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _resolve_plan_source(override: str | None, local: bool, fixture: Path, real: Path) -> Path:
    if override:
        return Path(override)
    return fixture if local else real


def _cmd_plan(args: argparse.Namespace, repo_root: Path) -> int:
    fixture_root = repo_root / "tests" / "fixtures" / "core"
    models_dir = _resolve_plan_source(
        args.models_dir, args.local, fixture_root / "models", repo_root / "models"
    )
    datasets_dir = _resolve_plan_source(
        args.datasets_dir, args.local, fixture_root / "datasets", repo_root / "datasets"
    )
    results_dir = Path(args.results_dir) if args.results_dir else repo_root / "results"
    shapes_path = _resolve_plan_source(
        args.shapes_file,
        args.local,
        fixture_root / "infra" / "shapes.yaml",
        repo_root / "infra" / "shapes.yaml",
    )
    lock_path = _resolve_plan_source(
        args.images_lock,
        args.local,
        fixture_root / "images.lock.yaml",
        repo_root / "images.lock.yaml",
    )
    price_path = (
        Path(args.price_file)
        if args.price_file
        else find_latest_price_file((fixture_root if args.local else repo_root) / "pricing" / "gcp")
    )

    models = load_all_models(models_dir)
    datasets = load_all_datasets(datasets_dir)
    speed_set_path = datasets_dir / "speed_set.yaml"
    speed_set = load_speed_set_manifest(speed_set_path) if speed_set_path.is_file() else None
    shapes = load_shapes_config(shapes_path)
    price_file = load_price_file(price_path)
    images_lock = load_images_lock(lock_path)

    kinds = tuple(args.kind) if args.kind else ("accuracy", "speed", "probe")
    plan = build_plan(
        models=models,
        datasets=datasets,
        speed_set=speed_set,
        shapes=shapes,
        price_file=price_file,
        images_lock=images_lock,
        results_root=results_dir,
        wave=args.wave,
        model_filter=set(args.model) if args.model else None,
        dataset_filter=set(args.dataset) if args.dataset else None,
        kinds=kinds,
        force=args.force,
        region=args.region,
        price_tier=args.price_tier,
        spending_limit_usd=args.max_spend_usd,
        enforce_limit=True,
    )
    print(plan_to_json(plan) if args.json else format_plan_summary(plan))
    return 0


def _stage_options(args: argparse.Namespace) -> dict[str, Any]:
    opts = dict(vars(args))
    for opt_key, env_key in (
        ("project", "GCP_PROJECT"),
        ("region", "GCP_REGION"),
        ("zone", "GCP_ZONE"),
    ):
        if opt_key in opts and not opts[opt_key]:
            env_val = os.environ.get(env_key, "").strip()
            if env_val:
                opts[opt_key] = env_val
    if "regions" in opts:
        raw_regions = opts["regions"]
        if raw_regions is None:
            env_regions = os.environ.get("GCP_REGIONS", "").strip()
            if env_regions:
                opts["regions"] = parse_regions(env_regions, label="GCP_REGIONS")
        else:
            opts["regions"] = parse_regions(raw_regions, label="--regions")
    return opts


def _cmd_run(args: argparse.Namespace, repo_root: Path) -> int:
    opts = _stage_options(args)
    if args.local:
        summary = run_local(
            repo_root=repo_root,
            results_dir=Path(args.results_dir) if args.results_dir else None,
            work_dir=Path(args.work_dir) if args.work_dir else None,
            force=args.force,
        )
        print(
            f"Local run {summary.run_id}: planned={summary.planned_count}, "
            f"skipped_done={summary.skipped_done}, executed={summary.executed_count}"
        )
        for path in summary.result_files:
            print(f"  result: {path}")
        if summary.ledger_file is not None:
            print(f"  ledger: {summary.ledger_file}")
        return 0

    cloud = require_plugin("ocrbench.cloud", "run")
    return int(cloud.run_stage("run", opts))


def _cmd_report(args: argparse.Namespace, repo_root: Path) -> int:
    report_mod = require_plugin("ocrbench.report", "report")
    price_file = (
        Path(args.price_file)
        if args.price_file
        else find_latest_price_file(repo_root / "pricing" / "gcp")
    )
    results_dir = Path(args.results_dir) if args.results_dir else repo_root / "results"
    out_dir = Path(args.output_dir) if args.output_dir else repo_root / "reports" / "latest"
    data_json = report_mod.build_report(
        repo_root=repo_root,
        results_dir=results_dir,
        price_file=price_file,
        output_dir=out_dir,
    )
    site_mod = require_plugin("ocrbench.site", "report")
    site_out = site_mod.build_site(
        data_json_path=data_json,
        site_dir=repo_root / "site",
        output_dir=repo_root / "_site",
    )
    if args.serve:
        site_mod.serve_site(output_dir=site_out, port=args.port)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="./bench",
        description="Reproducible OCR benchmark CLI on Google Cloud and local environments.",
    )
    parser.add_argument("--config", help="Path to local settings YAML (default .bench.local.yaml)")
    sub = parser.add_subparsers(dest="command", required=True)

    for cloud_stage, desc in (
        ("init", "Configure project, region, tools, and secrets."),
        ("infra", "Create Terraform state bucket and apply infrastructure."),
        ("prepare", "Prepare and verify datasets in local containers or bucket storage."),
        ("launch", "Launch self-deleting cloud machines for pending tests."),
        ("collect", "Collect completed outputs into local cache and write result files."),
        ("score", "Run official scorers locally in containers on stored raw outputs."),
        ("lock-images", "Resolve container image digests into images.lock.yaml."),
        ("publish", "Pack raw outputs for GitHub Releases and commit results/report."),
        ("status", "Show active machines, pending tests, and estimated spend."),
        ("down", "Stop leftover machines and optionally destroy Terraform infra."),
    ):
        sp = sub.add_parser(cloud_stage, help=desc, description=desc)
        sp.add_argument("--project", help="GCP project ID")
        sp.add_argument("--region", help="GCP region (e.g. us-central1)")
        sp.add_argument("--zone", help="GCP zone (e.g. us-central1-a)")
        if cloud_stage in ("init", "infra", "launch", "down"):
            sp.add_argument(
                "--regions",
                action="append",
                default=None,
                help="Candidate GCP regions (comma-separated or repeatable)",
            )
        if cloud_stage in ("prepare", "launch"):
            sp.add_argument("--wave", type=int, choices=(1, 2), help="Only this benchmark wave")
            sp.add_argument("--dataset", action="append", help="Only this dataset ID (repeatable)")
        if cloud_stage == "score":
            sp.add_argument(
                "-j",
                "--jobs",
                type=int,
                default=None,
                metavar="N",
                help="Accuracy tests to score concurrently (default: auto from host CPUs)",
            )
            sp.add_argument(
                "--workers",
                type=int,
                default=None,
                metavar="N",
                help="Per-scorer internal workers where supported (default: auto)",
            )
        if cloud_stage == "launch":
            sp.add_argument("--model", action="append", help="Only this model ID (repeatable)")
            sp.add_argument(
                "--kind",
                action="append",
                choices=("accuracy", "speed", "probe"),
                help="Only this test kind (repeatable)",
            )
            sp.add_argument("--max-spend-usd", type=float, help="Spending limit in USD")
            sp.add_argument(
                "--max-vms",
                dest="max_concurrent_vms",
                type=int,
                choices=range(1, 9),
                metavar="N",
                help="Machines running at the same time, 1 to 8 (default: 4)",
            )
        sp.add_argument("--yes", action="store_true", help="Confirm prompts non-interactively")
        sp.add_argument("-v", "--verbose", action="store_true", help="Show full Terraform output")
        sp.add_argument("--local", action="store_true", help="Run locally without cloud")
        sp.add_argument("--force", action="store_true", help="Re-run even if already done")
        sp.add_argument("--push", action="store_true", help="Push commit on publish")
        sp.add_argument("--destroy-infra", action="store_true", help="Destroy Terraform infra")
        sp.add_argument("--tag", default="main", help="Container image tag to lock")

    p_plan = sub.add_parser("plan", help="List pending tests with time/cost estimate.")
    p_plan.add_argument("--wave", type=int, choices=(1, 2), help="Filter by benchmark wave")
    p_plan.add_argument("--model", action="append", help="Filter model ID (repeatable)")
    p_plan.add_argument("--dataset", action="append", help="Filter dataset ID (repeatable)")
    p_plan.add_argument(
        "--kind", action="append", choices=("accuracy", "speed", "probe"), help="Test kind"
    )
    p_plan.add_argument("--region", help="Pricing region")
    p_plan.add_argument("--price-tier", default="on_demand", help="Pricing tier")
    p_plan.add_argument(
        "--max-spend-usd",
        type=float,
        default=DEFAULT_SPENDING_LIMIT_USD,
        help="Spending limit in USD (default 1000.0)",
    )
    p_plan.add_argument("--force", action="store_true", help="Include already finished tests")
    p_plan.add_argument("--local", action="store_true", help="Use local fixture manifests")
    p_plan.add_argument("--json", action="store_true", help="Output JSON")
    p_plan.add_argument("--models-dir", help="Override models directory")
    p_plan.add_argument("--datasets-dir", help="Override datasets directory")
    p_plan.add_argument("--results-dir", help="Override results directory")
    p_plan.add_argument("--shapes-file", help="Override shapes YAML")
    p_plan.add_argument("--price-file", help="Override GCP price YAML")
    p_plan.add_argument("--images-lock", help="Override images.lock.yaml")

    p_run = sub.add_parser(
        "run", help="Run full benchmark pipeline (or local sample with --local)."
    )
    p_run.add_argument("--local", action="store_true", help="Run local fake model on sample pages")
    p_run.add_argument("--results-dir", help="Override results directory")
    p_run.add_argument("--work-dir", help="Override local working directory")
    p_run.add_argument("--force", action="store_true", help="Re-run even if already finished")
    p_run.add_argument("--project", help="GCP project ID")
    p_run.add_argument("--region", help="GCP region")
    p_run.add_argument(
        "--regions",
        action="append",
        default=None,
        help="Candidate GCP regions (comma-separated or repeatable)",
    )
    p_run.add_argument("--yes", action="store_true", help="Skip confirmation prompts")
    p_run.add_argument("-v", "--verbose", action="store_true", help="Show full Terraform output")

    p_rep = sub.add_parser("report", help="Rebuild Markdown report, README table, and website.")
    p_rep.add_argument("--price-file", help="Path to GCP price YAML")
    p_rep.add_argument("--results-dir", help="Override results directory")
    p_rep.add_argument("--output-dir", help="Override report output directory")
    p_rep.add_argument("--serve", action="store_true", help="Serve website locally")
    p_rep.add_argument("--port", type=int, default=8000, help="Local preview port")

    sub.add_parser("check", help="Run lint, type checks, hermetic tests, and Terraform checks.")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point for ./bench."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    repo_root = _repo_root()
    cfg_path = Path(args.config) if args.config else default_config_path(repo_root)

    try:
        if args.command == "check":
            return run_checks(repo_root)
        load_dotenv(resolve_dotenv_path(repo_root))
        load_local_config(cfg_path)
        if args.command == "plan":
            return _cmd_plan(args, repo_root)
        if args.command == "run":
            return _cmd_run(args, repo_root)
        if args.command == "report":
            return _cmd_report(args, repo_root)
        plugin = require_plugin(
            "ocrbench.scoring" if args.command == "score" else "ocrbench.cloud",
            args.command,
        )
        if args.command == "score":
            return int(plugin.score_stage(vars(args)))
        return int(plugin.run_stage(args.command, _stage_options(args)))
    except BenchError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
