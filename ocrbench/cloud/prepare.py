"""Dataset and speed-set preparation and GCS upload stage (never uploads ground_truth)."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from ocrbench.cloud.clients import CloudToolError
from ocrbench.cloud.context import (
    CloudContext,
    detect_container_runtime,
    load_datasets_with_private,
    require_cloud_config,
)
from ocrbench.errors import ValidationError
from ocrbench.fake import prepare_local_dataset, sha256_file
from ocrbench.images import ImagesLock, load_images_lock
from ocrbench.manifests import (
    DatasetManifest,
    SpeedSetManifest,
    canonical_pages_sha256,
    load_speed_set_manifest,
)


def _resolve_dataset_dir(datasets_dir: Path, ds: DatasetManifest) -> Path:
    return ds.path.parent if ds.path is not None else (datasets_dir / ds.id)


def _verify_and_stage_prepared(prepared_dir: Path, ds: DatasetManifest) -> dict[str, Any]:
    manifest_path = prepared_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ValidationError(f"Prepared dataset {ds.id!r} missing manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pages = manifest.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValidationError(f"Prepared dataset {ds.id!r} manifest missing pages list")
    if len(pages) != ds.page_count:
        raise ValidationError(
            f"Prepared dataset {ds.id!r} page count {len(pages)} != expected {ds.page_count}"
        )

    for page in pages:
        rel_path = str(page["rel_image_path"])
        img_path = prepared_dir / "pages" / rel_path
        if not img_path.is_file():
            raise ValidationError(f"Prepared dataset {ds.id!r} missing image {img_path}")
        actual_sha = sha256_file(img_path)
        if actual_sha != str(page["sha256"]):
            raise ValidationError(
                f"Prepared image hash mismatch for {ds.id!r}/{rel_path}: "
                f"expected {page['sha256']}, got {actual_sha}"
            )

    actual_manifest_sha = canonical_pages_sha256(pages)
    if actual_manifest_sha != ds.manifest_sha256:
        raise ValidationError(
            f"Dataset {ds.id!r} manifest_sha256 mismatch: "
            f"expected {ds.manifest_sha256}, got {actual_manifest_sha}"
        )

    model_manifest = {
        "dataset": ds.id,
        "version": ds.version,
        "pages": [
            {"page_id": str(p["page_id"]), "rel_image_path": str(p["rel_image_path"])}
            for p in pages
        ],
    }
    (prepared_dir / "model_manifest.json").write_text(
        json.dumps(model_manifest, indent=2) + "\n", encoding="utf-8"
    )
    return model_manifest


def _upload_public_dataset_slice(
    ctx: CloudContext,
    *,
    prepared_dir: Path,
    model_manifest: dict[str, Any],
    gcs_uri: str,
) -> None:
    """Stage ONLY manifest.json (model_manifest) + pages/ and rsync (NEVER ground_truth/)."""
    with tempfile.TemporaryDirectory(prefix="ocrbench_stage_") as tmp:
        stage_dir = Path(tmp)
        (stage_dir / "manifest.json").write_text(
            json.dumps(model_manifest, indent=2) + "\n", encoding="utf-8"
        )
        src_pages = prepared_dir / "pages"
        if src_pages.is_dir():
            shutil.copytree(src_pages, stage_dir / "pages")
        ctx.client.gs_rsync_upload(stage_dir, gcs_uri)


def _prepare_one_dataset(
    ctx: CloudContext,
    ds: DatasetManifest,
    datasets_dir: Path,
    prepared_root: Path,
    images_lock: ImagesLock | None,
) -> Path:
    dataset_dir = _resolve_dataset_dir(datasets_dir, ds)
    dest = prepared_root / ds.id / ds.version
    prepare_script = ds.source.get("prepare_script")
    if images_lock is not None and ds.id in images_lock.prepare and not ctx.options.get("local"):
        runtime = detect_container_runtime(ctx.client)
        img_ref = images_lock.prepare[ds.id].full_ref(images_lock.registry)
        dest.mkdir(parents=True, exist_ok=True)
        res = ctx.client.run_container(
            runtime=runtime,
            image_ref=img_ref,
            command=["--output-dir", "/work/prepared"],
            volumes=[(dest, "/work/prepared", "rw")],
        )
        if res.returncode != 0:
            raise CloudToolError(f"Prepare container for {ds.id!r} failed: {res.stderr.strip()}")
    elif isinstance(prepare_script, str) and prepare_script:
        script_path = Path(prepare_script)
        if not script_path.is_absolute():
            candidate = dataset_dir / script_path
            script_path = candidate if candidate.is_file() else (ctx.repo_root / script_path)
        dest.mkdir(parents=True, exist_ok=True)
        res = ctx.client.run_prepare_script(script_path, dataset_dir, dest)
        if res.returncode != 0:
            raise CloudToolError(f"Prepare script for {ds.id!r} failed: {res.stderr.strip()}")
    else:
        dest = prepare_local_dataset(dataset_dir, prepared_root, ds)
    return dest


def _prepare_speed_set(
    ctx: CloudContext,
    speed_set: SpeedSetManifest,
    datasets_dir: Path,
    prepared_root: Path,
    bucket: str | None,
) -> None:
    speed_sha = speed_set.content_sha256
    src_pages_root = prepared_root / speed_set.source_dataset
    source_candidates = list(src_pages_root.glob("*/pages")) if src_pages_root.is_dir() else []
    fallback_pages = datasets_dir / speed_set.source_dataset / "pages"
    pages_src = source_candidates[0] if source_candidates else fallback_pages

    speed_stage = prepared_root / "_speed_set" / speed_sha[:12]
    if speed_stage.exists():
        shutil.rmtree(speed_stage)
    (speed_stage / "pages").mkdir(parents=True, exist_ok=True)

    minimal_pages: list[dict[str, str]] = []
    for entry in speed_set.pages:
        rel_path = str(entry.get("rel_image_path", ""))
        src_img = pages_src / rel_path
        if not src_img.is_file():
            raise ValidationError(f"Speed set page missing image {src_img}")
        if sha256_file(src_img) != str(entry["sha256"]):
            raise ValidationError(f"Speed set image hash mismatch for {rel_path}")
        dest_img = speed_stage / "pages" / rel_path
        dest_img.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_img, dest_img)
        minimal_pages.append({"page_id": str(entry["page_id"]), "rel_image_path": rel_path})

    manifest_payload = {
        "dataset": "speed_set",
        "version": speed_set.version,
        "pages": minimal_pages,
    }
    (speed_stage / "manifest.json").write_text(
        json.dumps(manifest_payload, indent=2) + "\n", encoding="utf-8"
    )
    if bucket and not ctx.options.get("local"):
        ctx.client.gs_rsync_upload(speed_stage, f"gs://{bucket}/speed-sets/{speed_sha[:12]}")


def stage_prepare(ctx: CloudContext) -> int:
    """Prepare datasets, verify hashes, and upload model_manifest + pages (no ground_truth)."""
    opts = ctx.options
    is_local = bool(opts.get("local", False))
    bucket = None if is_local else require_cloud_config(ctx).working_bucket

    datasets_dir = (
        Path(opts["datasets_dir"]) if opts.get("datasets_dir") else ctx.repo_root / "datasets"
    )
    lock_path = (
        Path(opts["images_lock"]) if opts.get("images_lock") else ctx.repo_root / "images.lock.yaml"
    )
    images_lock = load_images_lock(lock_path) if lock_path.is_file() else None

    datasets = load_datasets_with_private(ctx, datasets_dir, include_private=True)
    ds_filter = set(opts["dataset"]) if opts.get("dataset") else None
    wave_filter = opts.get("wave")
    prepared_root = ctx.work_dir / "prepared"

    for ds_id, ds in sorted(datasets.items()):
        if ds_filter and ds_id not in ds_filter:
            continue
        if wave_filter is not None and ds.wave != wave_filter and ds.kind != "synthetic":
            continue
        dest = _prepare_one_dataset(ctx, ds, datasets_dir, prepared_root, images_lock)
        model_manifest = _verify_and_stage_prepared(dest, ds)
        if bucket and not is_local:
            gcs_uri = f"gs://{bucket}/datasets/{ds.id}/{ds.manifest_sha256[:12]}"
            _upload_public_dataset_slice(
                ctx, prepared_dir=dest, model_manifest=model_manifest, gcs_uri=gcs_uri
            )
            ctx.prompter.info(f"Prepared and uploaded {ds.id} -> {gcs_uri}")
        else:
            ctx.prompter.info(f"Prepared and verified {ds.id} locally at {dest}")

    speed_set_path = datasets_dir / "speed_set.yaml"
    if speed_set_path.is_file() and (not ds_filter or "speed_set" in ds_filter):
        speed_set = load_speed_set_manifest(speed_set_path)
        _prepare_speed_set(ctx, speed_set, datasets_dir, prepared_root, bucket)
        ctx.prompter.info(f"Prepared speed_set ({speed_set.content_sha256[:12]})")
    return 0
