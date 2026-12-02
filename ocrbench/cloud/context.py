"""Shared cloud execution context and repository asset resolution."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ocrbench.cloud.clients import CloudClient, CloudToolError, PromptIO, StdPromptIO
from ocrbench.cloud.subprocess_client import SubprocessCloudClient
from ocrbench.config import LocalConfig, default_config_path, load_local_config
from ocrbench.errors import ConfigError, ManifestError
from ocrbench.images import ImagesLock, load_images_lock
from ocrbench.manifests import (
    DatasetManifest,
    ModelManifest,
    ScorerManifest,
    SpeedSetManifest,
    load_all_datasets,
    load_all_models,
    load_all_scorers,
    load_dataset_manifest,
    load_speed_set_manifest,
)
from ocrbench.pricing import PriceFile, find_latest_price_file, load_price_file
from ocrbench.shapes import ShapesConfig, load_shapes_config

DEFAULT_HF_SECRET_ID = "ocrbench-hf-token"
DEFAULT_NAME_PREFIX = "ocrbench"


@dataclass(frozen=True)
class RepoAssets:
    """Resolved repository directories and parsed manifest objects."""

    models_dir: Path
    datasets_dir: Path
    results_dir: Path
    work_dir: Path
    infra_dir: Path
    shapes_path: Path
    lock_path: Path
    price_path: Path
    models: dict[str, ModelManifest]
    datasets: dict[str, DatasetManifest]
    scorers: dict[str, ScorerManifest]
    speed_set: SpeedSetManifest | None
    shapes: ShapesConfig
    price_file: PriceFile
    images_lock: ImagesLock


@dataclass
class CloudContext:
    """Runtime context shared across cloud orchestration stages."""

    repo_root: Path
    config_path: Path
    local_config: LocalConfig
    client: CloudClient
    prompter: PromptIO
    options: dict[str, Any]

    @property
    def assume_yes(self) -> bool:
        return bool(self.options.get("yes", False))

    @property
    def results_dir(self) -> Path:
        raw = self.options.get("results_dir")
        return Path(raw) if raw else (self.repo_root / "results")

    @property
    def work_dir(self) -> Path:
        raw = self.options.get("work_dir")
        return Path(raw) if raw else (self.repo_root / ".bench_work")

    @property
    def infra_dir(self) -> Path:
        raw = self.options.get("infra_dir")
        return Path(raw) if raw else (self.repo_root / "infra")


def build_context(options: dict[str, Any]) -> CloudContext:
    """Construct CloudContext from stage options dict."""
    raw_root = options.get("repo_root")
    repo_root = Path(raw_root) if raw_root else Path(__file__).resolve().parent.parent.parent
    raw_cfg = options.get("config")
    cfg_path = Path(raw_cfg) if raw_cfg else default_config_path(repo_root)
    local_cfg = load_local_config(cfg_path)

    if options.get("project"):
        local_cfg.project_id = str(options["project"])
    if options.get("region"):
        local_cfg.region = str(options["region"])
    if options.get("zone"):
        local_cfg.zone = str(options["zone"])
    if options.get("working_bucket"):
        local_cfg.working_bucket = str(options["working_bucket"])
    if options.get("state_bucket"):
        local_cfg.state_bucket = str(options["state_bucket"])

    client: CloudClient = options.get("client") or SubprocessCloudClient()
    prompter: PromptIO = options.get("prompter") or StdPromptIO(
        assume_yes=bool(options.get("yes", False))
    )
    return CloudContext(
        repo_root=repo_root,
        config_path=cfg_path,
        local_config=local_cfg,
        client=client,
        prompter=prompter,
        options=options,
    )


def require_cloud_config(ctx: CloudContext) -> LocalConfig:
    """Ensure local cloud configuration contains required GCP project and bucket fields."""
    cfg = ctx.local_config
    missing = [
        name
        for name, val in (
            ("project_id", cfg.project_id),
            ("region", cfg.region),
            ("zone", cfg.zone),
            ("working_bucket", cfg.working_bucket),
            ("state_bucket", cfg.state_bucket),
        )
        if not val.strip()
    ]
    if missing:
        raise ConfigError(
            f"Missing local cloud settings ({', '.join(missing)}); run `./bench init` first."
        )
    return cfg


def detect_container_runtime(client: CloudClient) -> str:
    """Return 'podman' or 'docker' if available, else raise CloudToolError."""
    for candidate in ("podman", "docker"):
        if client.which(candidate):
            return candidate
    raise CloudToolError("Neither 'podman' nor 'docker' is installed on PATH.")


def load_datasets_with_private(
    ctx: CloudContext, datasets_dir: Path, *, include_private: bool = True
) -> dict[str, DatasetManifest]:
    """Load repository datasets plus optional private datasets from .bench.local.yaml."""
    datasets = load_all_datasets(datasets_dir)
    if not include_private:
        return datasets
    for name, ref in sorted(ctx.local_config.private_datasets.items()):
        manifest_path = Path(ref.manifest)
        if not manifest_path.is_absolute():
            manifest_path = ctx.repo_root / manifest_path
        if not manifest_path.is_file():
            raise ManifestError(f"Private dataset {name!r} manifest not found: {manifest_path}")
        ds = load_dataset_manifest(manifest_path)
        if ds.enabled:
            datasets[ds.id] = ds
    return datasets


def resolve_repo_assets(ctx: CloudContext, *, include_private: bool = True) -> RepoAssets:
    """Resolve and load manifests, shapes, pricing, and image lockfile."""
    opts = ctx.options
    models_dir = Path(opts["models_dir"]) if opts.get("models_dir") else ctx.repo_root / "models"
    datasets_dir = (
        Path(opts["datasets_dir"]) if opts.get("datasets_dir") else ctx.repo_root / "datasets"
    )
    scorers_dir = (
        Path(opts["scorers_dir"]) if opts.get("scorers_dir") else ctx.repo_root / "scorers"
    )
    shapes_path = (
        Path(opts["shapes_file"])
        if opts.get("shapes_file")
        else ctx.repo_root / "infra" / "shapes.yaml"
    )
    lock_path = (
        Path(opts["images_lock"]) if opts.get("images_lock") else ctx.repo_root / "images.lock.yaml"
    )
    if opts.get("price_file"):
        price_path = Path(opts["price_file"])
    else:
        price_path = find_latest_price_file(ctx.repo_root / "pricing" / "gcp")

    speed_set_path = datasets_dir / "speed_set.yaml"
    speed_set = load_speed_set_manifest(speed_set_path) if speed_set_path.is_file() else None
    return RepoAssets(
        models_dir=models_dir,
        datasets_dir=datasets_dir,
        results_dir=ctx.results_dir,
        work_dir=ctx.work_dir,
        infra_dir=ctx.infra_dir,
        shapes_path=shapes_path,
        lock_path=lock_path,
        price_path=price_path,
        models=load_all_models(models_dir),
        datasets=load_datasets_with_private(ctx, datasets_dir, include_private=include_private),
        scorers=load_all_scorers(scorers_dir),
        speed_set=speed_set,
        shapes=load_shapes_config(shapes_path),
        price_file=load_price_file(price_path),
        images_lock=load_images_lock(lock_path),
    )
