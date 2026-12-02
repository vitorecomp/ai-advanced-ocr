"""Canonical test identity hashing and result path resolution."""

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ocrbench.constants import HARNESS_VERSION, VALID_TEST_KINDS
from ocrbench.errors import ValidationError
from ocrbench.manifests import DatasetManifest, ModelManifest, SpeedSetManifest
from ocrbench.shapes import ShapeSpec

_ACCURACY_EXCLUDED_SERVING_KEYS = frozenset({"pages_in_flight", "max_pages_in_flight"})
_SPEED_EXCLUDED_SERVING_KEYS = frozenset({"pages_in_flight", "accuracy_pages_in_flight"})


def canonical_json(data: Mapping[str, Any]) -> str:
    """Serialize a mapping deterministically for hashing."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_test_key(identity: Mapping[str, Any]) -> str:
    """Compute the SHA-256 hex digest of a canonical test identity."""
    kind = identity.get("kind")
    if kind not in VALID_TEST_KINDS:
        raise ValidationError(f"Invalid identity kind {kind!r}")
    payload = canonical_json(identity).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def normalize_model_settings(model: ModelManifest, *, kind: str) -> dict[str, Any]:
    """Extract canonical model_settings from model.serving for identity hashing."""
    settings = dict(model.serving)
    excluded = _SPEED_EXCLUDED_SERVING_KEYS if kind == "speed" else _ACCURACY_EXCLUDED_SERVING_KEYS
    for key in excluded:
        settings.pop(key, None)
    return settings


def build_accuracy_identity(
    model: ModelManifest,
    dataset: DatasetManifest,
    *,
    image_digest: str,
    manifest_sha256: str | None = None,
    harness_version: str = HARNESS_VERSION,
) -> dict[str, Any]:
    """Build the canonical identity dictionary for an accuracy test."""
    return {
        "kind": "accuracy",
        "model": model.id,
        "weights_revisions": model.weights_revisions,
        "image_digest": image_digest,
        "model_settings": normalize_model_settings(model, kind="accuracy"),
        "dataset": dataset.id,
        "dataset_version": dataset.version,
        "manifest_sha256": manifest_sha256 or dataset.manifest_sha256,
        "harness_version": harness_version,
    }


def build_speed_identity(
    model: ModelManifest,
    shape: ShapeSpec,
    speed_set: SpeedSetManifest,
    *,
    image_digest: str,
    speed_set_sha256: str | None = None,
    harness_version: str = HARNESS_VERSION,
) -> dict[str, Any]:
    """Build the canonical identity dictionary for a speed test (hardware-specific)."""
    return {
        "kind": "speed",
        "model": model.id,
        "weights_revisions": model.weights_revisions,
        "image_digest": image_digest,
        "model_settings": normalize_model_settings(model, kind="speed"),
        "shape": shape.id,
        "machine_type": shape.machine_type,
        "gpu_type": shape.gpu_type,
        "gpu_count": shape.gpu_count,
        "speed_set_version": speed_set.version,
        "speed_set_sha256": speed_set_sha256 or speed_set.content_sha256,
        "harness_version": harness_version,
    }


def build_probe_identity(
    model: ModelManifest,
    probe_dataset: DatasetManifest,
    *,
    image_digest: str,
    manifest_sha256: str | None = None,
    harness_version: str = HARNESS_VERSION,
) -> dict[str, Any]:
    """Build the canonical identity dictionary for a probe test."""
    return {
        "kind": "probe",
        "model": model.id,
        "weights_revisions": model.weights_revisions,
        "image_digest": image_digest,
        "model_settings": normalize_model_settings(model, kind="probe"),
        "probe_set_version": probe_dataset.version,
        "manifest_sha256": manifest_sha256 or probe_dataset.manifest_sha256,
        "harness_version": harness_version,
    }


def result_filename(identity: Mapping[str, Any], test_key: str) -> str:
    """Return the deterministic result JSON filename for an identity and key."""
    kind = str(identity["kind"])
    model = str(identity["model"])
    if kind == "accuracy":
        target = str(identity["dataset"])
    elif kind == "speed":
        target = str(identity["shape"])
    elif kind == "probe":
        target = "probes"
    else:
        raise ValidationError(f"Invalid test kind {kind!r}")
    return f"{model}__{target}__{test_key[:12]}.json"


def result_path(
    results_root: Path,
    identity: Mapping[str, Any],
    test_key: str | None = None,
    *,
    is_private: bool = False,
) -> Path:
    """Return the full result file path under results_root."""
    key = test_key or compute_test_key(identity)
    fname = result_filename(identity, key)
    kind = str(identity["kind"])
    if is_private:
        if kind != "accuracy":
            raise ValidationError("Private results are only defined for accuracy datasets")
        dataset = str(identity["dataset"])
        return results_root / "private" / dataset / fname
    return results_root / "tests" / kind / fname
