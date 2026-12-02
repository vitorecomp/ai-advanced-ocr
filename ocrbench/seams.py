"""Plugin seams for report, site, cloud, scoring, and runner modules."""

import importlib
from pathlib import Path
from typing import Any, Protocol

from ocrbench.errors import UnavailableStageError
from ocrbench.manifests import DatasetManifest, ScorerManifest


class ScoringPlugin(Protocol):
    """Interface implemented by ocrbench.scoring."""

    def score_outputs(
        self,
        *,
        predictions_dir: Path,
        ground_truth_dir: Path,
        dataset: DatasetManifest,
        scorer: ScorerManifest,
        local: bool = False,
    ) -> dict[str, Any]:
        """Score page predictions and return a validated scoring payload."""


class ReportPlugin(Protocol):
    """Interface implemented by ocrbench.report."""

    def build_report(
        self,
        *,
        repo_root: Path,
        results_dir: Path,
        price_file: Path,
        output_dir: Path,
    ) -> Path:
        """Build data.json and Markdown reports; return path to data.json."""


class SitePlugin(Protocol):
    """Interface implemented by ocrbench.site."""

    def build_site(self, *, data_json_path: Path, site_dir: Path, output_dir: Path) -> Path:
        """Build static website files from data.json; return output directory."""

    def serve_site(self, *, output_dir: Path, port: int = 8000) -> None:
        """Serve built static website locally."""


class CloudPlugin(Protocol):
    """Interface implemented by ocrbench.cloud."""

    def run_stage(self, stage: str, options: dict[str, Any]) -> int:
        """Execute a cloud-backed stage (init, infra, prepare, launch, collect, status, down)."""


def try_load_plugin(module_name: str) -> Any | None:
    """Import an optional area package if present on sys.path, else return None."""
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name == module_name or (exc.name and module_name.startswith(exc.name + ".")):
            return None
        raise


def require_plugin(module_name: str, stage: str) -> Any:
    """Import a required area package or fail loudly with UnavailableStageError."""
    mod = try_load_plugin(module_name)
    if mod is None:
        raise UnavailableStageError(
            f"Stage {stage!r} requires package {module_name!r}, which is not available yet."
        )
    return mod
