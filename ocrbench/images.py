"""Container image lockfile (images.lock.yaml) management."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ocrbench.constants import SCHEMA_VERSION
from ocrbench.errors import ManifestError

_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


@dataclass(frozen=True)
class LockedImage:
    """One pinned container image entry inside images.lock.yaml."""

    image_name: str
    tag: str
    digest: str

    def full_ref(self, registry: str) -> str:
        """Return immutable registry/image_name@digest reference."""
        return f"{registry.rstrip('/')}/{self.image_name}@{self.digest}"


@dataclass(frozen=True)
class ImagesLock:
    """Single tracked file holding the registry prefix and resolved image digests."""

    registry: str
    models: dict[str, LockedImage]
    scorers: dict[str, LockedImage]
    prepare: dict[str, LockedImage] = field(default_factory=dict)
    path: Path | None = None

    def model_digest(self, model_id: str) -> str:
        """Return pinned sha256 digest for model_id or raise ManifestError."""
        entry = self.models.get(model_id)
        if entry is None:
            raise ManifestError(
                f"Model {model_id!r} missing from {self.path or 'images.lock.yaml'}"
            )
        return entry.digest

    def scorer_digest(self, scorer_id: str) -> str:
        """Return pinned sha256 digest for scorer_id or raise ManifestError."""
        entry = self.scorers.get(scorer_id)
        if entry is None:
            raise ManifestError(
                f"Scorer {scorer_id!r} missing from {self.path or 'images.lock.yaml'}"
            )
        return entry.digest

    def to_dict(self) -> dict[str, Any]:
        """Serialize lockfile into a plain dictionary for YAML output."""

        def _dump(group: dict[str, LockedImage]) -> dict[str, dict[str, str]]:
            return {
                k: {"image_name": v.image_name, "tag": v.tag, "digest": v.digest}
                for k, v in sorted(group.items())
            }

        return {
            "schema_version": SCHEMA_VERSION,
            "registry": self.registry,
            "images": {
                "models": _dump(self.models),
                "scorers": _dump(self.scorers),
                "prepare": _dump(self.prepare),
            },
        }


def _req_str(raw: dict[str, Any], key: str, ctx: str) -> str:
    val = raw.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ManifestError(f"{ctx} requires non-empty string field {key!r}")
    return val


def _parse_locked_group(raw_group: Any, ctx: str) -> dict[str, LockedImage]:
    if raw_group is None:
        return {}
    if not isinstance(raw_group, dict):
        raise ManifestError(f"{ctx} must be a mapping")
    out: dict[str, LockedImage] = {}
    for item_id, entry in raw_group.items():
        if not isinstance(entry, dict):
            raise ManifestError(f"{ctx}.{item_id} must be a mapping")
        digest = _req_str(entry, "digest", f"{ctx}.{item_id}")
        if not _DIGEST_RE.match(digest):
            raise ManifestError(f"{ctx}.{item_id}: invalid digest {digest!r}")
        out[str(item_id)] = LockedImage(
            image_name=_req_str(entry, "image_name", f"{ctx}.{item_id}"),
            tag=_req_str(entry, "tag", f"{ctx}.{item_id}"),
            digest=digest,
        )
    return out


def load_images_lock(path: Path) -> ImagesLock:
    """Load and validate images.lock.yaml."""
    ctx = str(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ManifestError(f"Failed to load images lockfile {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ManifestError(f"Images lockfile {ctx} must be a YAML mapping")
    if raw.get("schema_version") != SCHEMA_VERSION:
        raise ManifestError(f"Images lockfile {ctx} requires schema_version={SCHEMA_VERSION}")
    registry = _req_str(raw, "registry", ctx)
    images = raw.get("images")
    if not isinstance(images, dict):
        raise ManifestError(f"{ctx} requires mapping field 'images'")
    return ImagesLock(
        registry=registry,
        models=_parse_locked_group(images.get("models"), f"{ctx}.images.models"),
        scorers=_parse_locked_group(images.get("scorers"), f"{ctx}.images.scorers"),
        prepare=_parse_locked_group(images.get("prepare"), f"{ctx}.images.prepare"),
        path=path,
    )


def save_images_lock(path: Path, lock: ImagesLock) -> None:
    """Write images.lock.yaml deterministically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(lock.to_dict(), sort_keys=False), encoding="utf-8")
