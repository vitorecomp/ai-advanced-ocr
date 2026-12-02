"""Manifest loaders and validators for models, datasets, speed set, and scorers."""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ocrbench.constants import (
    SCHEMA_VERSION,
    VALID_COMMERCIAL_USE,
    VALID_DATASET_KINDS,
    VALID_MODEL_KINDS,
)
from ocrbench.errors import ManifestError
from ocrbench.shapes import SHAPE_ID_RE


def canonical_pages_sha256(pages: Sequence[Mapping[str, Any]]) -> str:
    """Compute SHA-256 over ordered [{page_id, sha256}, ...] entries."""
    normalized: list[dict[str, str]] = []
    for idx, page in enumerate(pages):
        pid = page.get("page_id")
        sha = page.get("sha256")
        if not isinstance(pid, str) or not pid:
            raise ManifestError(f"Page[{idx}] missing non-empty 'page_id'")
        if not isinstance(sha, str) or not sha:
            raise ManifestError(f"Page {pid!r} missing 'sha256'")
        normalized.append({"page_id": pid, "sha256": sha})
    payload = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _load_yaml_dict(path: Path, kind_label: str) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ManifestError(f"Failed to load {kind_label} manifest {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ManifestError(f"{kind_label} manifest {path} must be a YAML mapping")
    if raw.get("schema_version") != SCHEMA_VERSION:
        raise ManifestError(
            f"{kind_label} manifest {path} requires schema_version={SCHEMA_VERSION}"
        )
    return raw


def _req_str(raw: dict[str, Any], key: str, ctx: str) -> str:
    val = raw.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ManifestError(f"{ctx} requires non-empty string field {key!r}")
    return val


def _req_dict(raw: dict[str, Any], key: str, ctx: str) -> dict[str, Any]:
    val = raw.get(key)
    if not isinstance(val, dict):
        raise ManifestError(f"{ctx} requires mapping field {key!r}")
    return val


def _req_bool(raw: dict[str, Any], key: str, ctx: str) -> bool:
    val = raw.get(key)
    if not isinstance(val, bool):
        raise ManifestError(f"{ctx} requires boolean field {key!r}")
    return val


@dataclass(frozen=True)
class ModelManifest:
    """Parsed models/<name>/model.yaml manifest."""

    id: str
    name: str
    kind: str
    wave: int
    first_four: bool
    enabled: bool
    model_version: str
    adapter: str
    license: dict[str, Any]
    weights: tuple[dict[str, Any], ...]
    container: dict[str, Any]
    supported_shapes: tuple[str, ...]
    accuracy_shape: str | None
    gpu_mem_min_gb: float
    serving: dict[str, Any]
    capabilities: dict[str, Any]
    published_scores: tuple[dict[str, Any], ...] = ()
    path: Path | None = None

    @property
    def effective_accuracy_shape(self) -> str:
        """Shape used for accuracy and probe tests (accuracy_shape or first supported shape)."""
        return self.accuracy_shape or self.supported_shapes[0]

    @property
    def weights_revisions(self) -> list[dict[str, str]]:
        """Canonical sorted list of weight asset revisions."""
        items = [
            {
                "id": str(w["id"]),
                "source": str(w["source"]),
                "repo": str(w.get("repo", "")),
                "revision": str(w["revision"]),
            }
            for w in self.weights
        ]
        return sorted(items, key=lambda x: x["id"])


@dataclass(frozen=True)
class DatasetManifest:
    """Parsed datasets/<name>/dataset.yaml manifest."""

    id: str
    name: str
    wave: int
    kind: str
    enabled: bool
    version: str
    license: dict[str, Any]
    source: dict[str, Any]
    render: dict[str, Any]
    page_count: int
    doc_types: tuple[str, ...]
    hashes: dict[str, Any]
    scorer: str | None
    metrics: dict[str, Any]
    feature_mapping: tuple[str, ...] = ()
    path: Path | None = None

    @property
    def is_private(self) -> bool:
        """True if this dataset is private and must keep results/outputs out of repo."""
        return self.kind == "private"

    @property
    def allow_output_redistribution(self) -> bool:
        """True if model outputs may be published in releases and examples."""
        return bool(self.license["allow_output_redistribution"])

    @property
    def manifest_sha256(self) -> str:
        """SHA-256 of the canonical dataset page list."""
        val = self.hashes.get("manifest_sha256")
        if not isinstance(val, str) or not val:
            raise ManifestError(f"Dataset {self.id!r} missing hashes.manifest_sha256")
        return val


@dataclass(frozen=True)
class SpeedSetManifest:
    """Parsed datasets/speed_set.yaml manifest."""

    version: str
    source_dataset: str
    page_count: int
    pages: tuple[dict[str, Any], ...]
    path: Path | None = None

    @property
    def content_sha256(self) -> str:
        """SHA-256 of the canonical speed-set page list."""
        return canonical_pages_sha256(self.pages)


@dataclass(frozen=True)
class ScorerManifest:
    """Parsed scorers/<name>/scorer.yaml manifest."""

    id: str
    name: str
    version: str
    upstream: dict[str, Any]
    container: dict[str, Any]
    command: tuple[str, ...]
    metrics_schema: dict[str, Any]
    path: Path | None = None


def load_model_manifest(path: Path) -> ModelManifest:
    """Load and validate a model.yaml manifest."""
    ctx = str(path)
    raw = _load_yaml_dict(path, "model")
    model_id = _req_str(raw, "id", ctx)
    if path.parent.name != model_id:
        raise ManifestError(f"{ctx}: id {model_id!r} must match directory {path.parent.name!r}")
    kind = _req_str(raw, "kind", ctx)
    if kind not in VALID_MODEL_KINDS:
        raise ManifestError(f"{ctx}: invalid kind {kind!r}")
    wave = raw.get("wave")
    if wave not in (1, 2):
        raise ManifestError(f"{ctx}: wave must be 1 or 2, got {wave!r}")

    lic = _req_dict(raw, "license", ctx)
    comm_use = _req_str(lic, "commercial_use", f"{ctx}.license")
    if comm_use not in VALID_COMMERCIAL_USE:
        raise ManifestError(f"{ctx}.license: invalid commercial_use {comm_use!r}")

    weights_raw = raw.get("weights")
    if not isinstance(weights_raw, list):
        raise ManifestError(f"{ctx}: weights must be a list of asset definitions")
    weights: list[dict[str, Any]] = []
    for idx, asset in enumerate(weights_raw):
        if not isinstance(asset, dict):
            raise ManifestError(f"{ctx}.weights[{idx}] must be a mapping")
        _req_str(asset, "id", f"{ctx}.weights[{idx}]")
        _req_str(asset, "source", f"{ctx}.weights[{idx}]")
        _req_str(asset, "revision", f"{ctx}.weights[{idx}]")
        weights.append(dict(asset))

    container = _req_dict(raw, "container", ctx)
    _req_str(container, "image_name", f"{ctx}.container")
    _req_str(container, "context_dir", f"{ctx}.container")

    hardware = _req_dict(raw, "hardware", ctx)
    shapes_raw = hardware.get("supported_shapes")
    if not isinstance(shapes_raw, list) or not shapes_raw:
        raise ManifestError(f"{ctx}.hardware: supported_shapes must be a non-empty list")
    shapes = tuple(str(s) for s in shapes_raw)
    for shape in shapes:
        if not SHAPE_ID_RE.match(shape):
            raise ManifestError(f"{ctx}.hardware: invalid shape id {shape!r}")
    acc_shape = hardware.get("accuracy_shape")
    if acc_shape is not None and str(acc_shape) not in shapes:
        raise ManifestError(f"{ctx}.hardware: accuracy_shape {acc_shape!r} not in supported_shapes")

    gpu_mem = hardware.get("gpu_mem_min_gb", 0.0)
    if isinstance(gpu_mem, bool) or not isinstance(gpu_mem, (int, float)) or gpu_mem < 0:
        raise ManifestError(f"{ctx}.hardware: gpu_mem_min_gb must be >= 0")

    pub_scores_raw = raw.get("published_scores") or []
    if not isinstance(pub_scores_raw, list):
        raise ManifestError(f"{ctx}: published_scores must be a list")

    return ModelManifest(
        id=model_id,
        name=_req_str(raw, "name", ctx),
        kind=kind,
        wave=wave,
        first_four=bool(raw.get("first_four", False)),
        enabled=bool(raw.get("enabled", True)),
        model_version=_req_str(raw, "model_version", ctx),
        adapter=_req_str(raw, "adapter", ctx),
        license=dict(lic),
        weights=tuple(weights),
        container=dict(container),
        supported_shapes=shapes,
        accuracy_shape=str(acc_shape) if acc_shape is not None else None,
        gpu_mem_min_gb=float(gpu_mem),
        serving=_req_dict(raw, "serving", ctx),
        capabilities=_req_dict(raw, "capabilities", ctx),
        published_scores=tuple(dict(item) for item in pub_scores_raw),
        path=path,
    )


def load_dataset_manifest(path: Path) -> DatasetManifest:
    """Load and validate a dataset.yaml manifest."""
    ctx = str(path)
    raw = _load_yaml_dict(path, "dataset")
    ds_id = _req_str(raw, "id", ctx)
    if path.parent.name != ds_id:
        raise ManifestError(f"{ctx}: id {ds_id!r} must match directory {path.parent.name!r}")
    kind = _req_str(raw, "kind", ctx)
    if kind not in VALID_DATASET_KINDS:
        raise ManifestError(f"{ctx}: invalid kind {kind!r}")
    wave = raw.get("wave")
    if wave not in (1, 2):
        raise ManifestError(f"{ctx}: wave must be 1 or 2, got {wave!r}")

    lic = _req_dict(raw, "license", ctx)
    _req_bool(lic, "allow_output_redistribution", f"{ctx}.license")
    _req_bool(lic, "allow_image_redistribution", f"{ctx}.license")

    page_count = raw.get("page_count")
    if isinstance(page_count, bool) or not isinstance(page_count, int) or page_count <= 0:
        raise ManifestError(f"{ctx}: page_count must be an integer > 0")

    scorer_val = raw.get("scorer")
    if kind != "probe" and (not isinstance(scorer_val, str) or not scorer_val.strip()):
        raise ManifestError(f"{ctx}: non-probe dataset requires string 'scorer'")

    hashes = _req_dict(raw, "hashes", ctx)
    _req_str(hashes, "manifest_sha256", f"{ctx}.hashes")

    return DatasetManifest(
        id=ds_id,
        name=_req_str(raw, "name", ctx),
        wave=wave,
        kind=kind,
        enabled=bool(raw.get("enabled", True)),
        version=_req_str(raw, "version", ctx),
        license=dict(lic),
        source=_req_dict(raw, "source", ctx),
        render=_req_dict(raw, "render", ctx),
        page_count=page_count,
        doc_types=tuple(str(x) for x in (raw.get("doc_types") or [])),
        hashes=hashes,
        scorer=str(scorer_val) if scorer_val is not None else None,
        metrics=_req_dict(raw, "metrics", ctx),
        feature_mapping=tuple(str(x) for x in (raw.get("feature_mapping") or [])),
        path=path,
    )


def load_speed_set_manifest(path: Path) -> SpeedSetManifest:
    """Load and validate datasets/speed_set.yaml."""
    ctx = str(path)
    raw = _load_yaml_dict(path, "speed_set")
    page_count = raw.get("page_count")
    pages = raw.get("pages")
    if isinstance(page_count, bool) or not isinstance(page_count, int) or page_count <= 0:
        raise ManifestError(f"{ctx}: page_count must be > 0")
    if not isinstance(pages, list) or len(pages) != page_count:
        raise ManifestError(f"{ctx}: pages length must match page_count={page_count}")
    return SpeedSetManifest(
        version=_req_str(raw, "version", ctx),
        source_dataset=_req_str(raw, "source_dataset", ctx),
        page_count=page_count,
        pages=tuple(dict(p) for p in pages),
        path=path,
    )


def load_scorer_manifest(path: Path) -> ScorerManifest:
    """Load and validate a scorer.yaml manifest."""
    ctx = str(path)
    raw = _load_yaml_dict(path, "scorer")
    scorer_id = _req_str(raw, "id", ctx)
    if path.parent.name != scorer_id:
        raise ManifestError(f"{ctx}: id {scorer_id!r} must match directory {path.parent.name!r}")
    upstream = _req_dict(raw, "upstream", ctx)
    _req_str(upstream, "repo_url", f"{ctx}.upstream")
    _req_str(upstream, "commit", f"{ctx}.upstream")
    container = _req_dict(raw, "container", ctx)
    _req_str(container, "image_name", f"{ctx}.container")
    _req_str(container, "context_dir", f"{ctx}.container")
    cmd = raw.get("command")
    if not isinstance(cmd, list) or not cmd:
        raise ManifestError(f"{ctx}: command must be a non-empty list")
    return ScorerManifest(
        id=scorer_id,
        name=_req_str(raw, "name", ctx),
        version=_req_str(raw, "version", ctx),
        upstream=dict(upstream),
        container=dict(container),
        command=tuple(str(c) for c in cmd),
        metrics_schema=_req_dict(raw, "metrics_schema", ctx),
        path=path,
    )


def load_all_models(
    models_dir: Path, *, include_disabled: bool = False
) -> dict[str, ModelManifest]:
    """Load every model.yaml under models_dir keyed by model id."""
    if not models_dir.is_dir():
        return {}
    result: dict[str, ModelManifest] = {}
    for entry in sorted(models_dir.iterdir()):
        manifest_path = entry / "model.yaml"
        if entry.is_dir() and manifest_path.is_file():
            model = load_model_manifest(manifest_path)
            if include_disabled or model.enabled:
                result[model.id] = model
    return result


def load_all_datasets(
    datasets_dir: Path, *, include_disabled: bool = False
) -> dict[str, DatasetManifest]:
    """Load every dataset.yaml under datasets_dir keyed by dataset id."""
    if not datasets_dir.is_dir():
        return {}
    result: dict[str, DatasetManifest] = {}
    for entry in sorted(datasets_dir.iterdir()):
        manifest_path = entry / "dataset.yaml"
        if entry.is_dir() and manifest_path.is_file():
            ds = load_dataset_manifest(manifest_path)
            if include_disabled or ds.enabled:
                result[ds.id] = ds
    return result


def load_all_scorers(scorers_dir: Path) -> dict[str, ScorerManifest]:
    """Load every scorer.yaml under scorers_dir keyed by scorer id."""
    if not scorers_dir.is_dir():
        return {}
    result: dict[str, ScorerManifest] = {}
    for entry in sorted(scorers_dir.iterdir()):
        manifest_path = entry / "scorer.yaml"
        if entry.is_dir() and manifest_path.is_file():
            scorer = load_scorer_manifest(manifest_path)
            result[scorer.id] = scorer
    return result
