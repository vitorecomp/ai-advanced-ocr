"""Hermetic repository and dataset fixture helpers for cloud tests."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import yaml

from ocrbench.config import LocalConfig, PrivateDatasetRef, load_local_config, save_local_config
from ocrbench.fake import make_synthetic_png, sha256_file
from ocrbench.manifests import canonical_pages_sha256

CORE_FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "core"


def write_synthetic_dataset_files(ds_dir: Path, *, ds_id: str, count: int = 2) -> str:
    """Create pages/, ground_truth/, and manifest.json; return manifest_sha256."""
    (ds_dir / "pages").mkdir(parents=True, exist_ok=True)
    (ds_dir / "ground_truth").mkdir(parents=True, exist_ok=True)
    pages_meta: list[dict[str, str]] = []
    for i in range(1, count + 1):
        pid = f"page_{i:02d}"
        text = f"# {ds_id} {pid}\n\nHello world {i}.\n"
        img_path = ds_dir / "pages" / f"{pid}.png"
        img_path.write_bytes(make_synthetic_png(text))
        (ds_dir / "ground_truth" / f"{pid}.md").write_text(text, encoding="utf-8")
        pages_meta.append(
            {
                "page_id": pid,
                "rel_image_path": f"{pid}.png",
                "doc_type": "plain_text",
                "sha256": sha256_file(img_path),
            }
        )
    manifest_sha = canonical_pages_sha256(pages_meta)
    (ds_dir / "manifest.json").write_text(
        json.dumps({"dataset": ds_id, "version": "1", "pages": pages_meta}, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest_sha


def setup_fake_repo(tmp_path: Path, *, include_gpu_model: bool = False) -> Path:
    """Build a complete hermetic repo tree under tmp_path using tests/fixtures/core."""
    repo = tmp_path / "repo"
    shutil.copytree(CORE_FIXTURE / "models", repo / "models")
    shutil.copytree(CORE_FIXTURE / "datasets", repo / "datasets")
    shutil.copytree(CORE_FIXTURE / "scorers", repo / "scorers")
    shutil.copytree(CORE_FIXTURE / "pricing", repo / "pricing")
    shutil.copytree(CORE_FIXTURE / "infra", repo / "infra")
    shutil.copy2(CORE_FIXTURE / "images.lock.yaml", repo / "images.lock.yaml")
    (repo / "infra" / "main.tf").write_text("# fake tf\n", encoding="utf-8")
    (repo / "infra" / "startup").mkdir(parents=True, exist_ok=True)
    (repo / "infra" / "startup" / "runner.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    (repo / "models" / "fake_ocr" / "Containerfile").write_text("FROM scratch\n", encoding="utf-8")
    (repo / "scorers" / "local_exact" / "Containerfile").write_text(
        "FROM scratch\n", encoding="utf-8"
    )

    if include_gpu_model:
        gpu_dir = repo / "models" / "gpu_ocr"
        gpu_dir.mkdir(parents=True, exist_ok=True)
        model_yaml = yaml.safe_load((repo / "models" / "fake_ocr" / "model.yaml").read_text())
        model_yaml["id"] = "gpu_ocr"
        model_yaml["name"] = "GPU OCR"
        model_yaml["container"]["image_name"] = "model-gpu-ocr"
        model_yaml["hardware"]["supported_shapes"] = ["l4"]
        model_yaml["hardware"]["accuracy_shape"] = "l4"
        (gpu_dir / "model.yaml").write_text(yaml.safe_dump(model_yaml, sort_keys=False))
        (gpu_dir / "Containerfile").write_text("FROM scratch\n", encoding="utf-8")
        lock = yaml.safe_load((repo / "images.lock.yaml").read_text())
        lock["images"]["models"]["gpu_ocr"] = {
            "image_name": "model-gpu-ocr",
            "tag": "local",
            "digest": "sha256:" + ("2" * 64),
        }
        (repo / "images.lock.yaml").write_text(yaml.safe_dump(lock, sort_keys=False))

    save_local_config(
        repo / ".bench.local.yaml",
        LocalConfig(
            project_id="example-project",
            region="us-central1",
            zone="us-central1-b",
            working_bucket="example-work-bucket",
            state_bucket="example-tfstate",
            private_datasets={},
        ),
    )
    return repo


def add_private_dataset(repo: Path, tmp_path: Path, name: str = "internal_docs") -> Path:
    """Register a private dataset in .bench.local.yaml pointing outside datasets/."""
    priv_dir = tmp_path / "private_ds" / name
    m_sha = write_synthetic_dataset_files(priv_dir, ds_id=name, count=2)
    ds_yaml = {
        "schema_version": 1,
        "id": name,
        "name": f"Private {name}",
        "wave": 1,
        "kind": "private",
        "enabled": True,
        "version": "1",
        "license": {
            "spdx": "Proprietary",
            "name": "Internal",
            "allow_output_redistribution": True,
            "allow_image_redistribution": False,
            "url": "",
        },
        "source": {"type": "local", "url_or_repo": str(priv_dir), "revision": "1"},
        "render": {"dpi": 150, "format": "png", "color": "rgb"},
        "page_count": 2,
        "doc_types": ["plain_text"],
        "hashes": {"manifest_sha256": m_sha},
        "scorer": "local_exact",
        "metrics": {"headline": "normalized_similarity", "higher_is_better": True},
    }
    manifest_yaml = priv_dir / "dataset.yaml"
    manifest_yaml.write_text(yaml.safe_dump(ds_yaml, sort_keys=False))
    cfg = load_local_config(repo / ".bench.local.yaml")
    cfg.private_datasets[name] = PrivateDatasetRef(name=name, manifest=str(manifest_yaml))
    save_local_config(repo / ".bench.local.yaml", cfg)
    return priv_dir
