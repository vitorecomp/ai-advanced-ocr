"""Unit tests for manifest loading and schema checks."""

import tomllib
from pathlib import Path

import pytest

from ocrbench.errors import ManifestError
from ocrbench.images import load_images_lock
from ocrbench.manifests import (
    load_all_datasets,
    load_all_models,
    load_all_scorers,
    load_dataset_manifest,
    load_model_manifest,
    load_speed_set_manifest,
)
from ocrbench.shapes import load_shapes_config

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "core"


def test_load_fixture_manifests() -> None:
    models = load_all_models(FIXTURE_ROOT / "models")
    assert list(models) == ["fake_ocr"]
    assert models["fake_ocr"].supported_shapes == ("cpu16",)
    assert models["fake_ocr"].effective_accuracy_shape == "cpu16"

    datasets = load_all_datasets(FIXTURE_ROOT / "datasets")
    assert list(datasets) == ["sample"]
    assert datasets["sample"].page_count == 5
    assert datasets["sample"].allow_output_redistribution is True

    scorers = load_all_scorers(FIXTURE_ROOT / "scorers")
    assert list(scorers) == ["local_exact"]

    shapes = load_shapes_config(FIXTURE_ROOT / "infra" / "shapes.yaml")
    assert set(shapes.shapes) == {"cpu16", "l4", "rtxpro6000", "a100_40gb"}
    assert shapes.shapes["rtxpro6000"].gpu_type == "nvidia-rtx-pro-6000"
    assert shapes.shapes["rtxpro6000"].gpu_count == 1
    assert shapes.shapes["cpu16"].gpu_count == 0

    lock = load_images_lock(FIXTURE_ROOT / "images.lock.yaml")
    assert lock.model_digest("fake_ocr").startswith("sha256:")
    assert lock.scorer_digest("local_exact").startswith("sha256:")
    assert lock.models["fake_ocr"].full_ref(lock.registry) == (
        f"ghcr.io/example/ai-advanced-ocr@{lock.model_digest('fake_ocr')}"
    )
    assert lock.scorers["local_exact"].full_ref("ghcr.io/example/ai-advanced-ocr/") == (
        f"ghcr.io/example/ai-advanced-ocr@{lock.scorer_digest('local_exact')}"
    )


def test_model_manifest_rejects_id_dir_mismatch(tmp_path: Path) -> None:
    mdir = tmp_path / "wrong_dir"
    mdir.mkdir()
    mpath = mdir / "model.yaml"
    mpath.write_text(
        (FIXTURE_ROOT / "models" / "fake_ocr" / "model.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    with pytest.raises(ManifestError, match="must match directory"):
        load_model_manifest(mpath)


def test_dataset_manifest_rejects_bad_page_count(tmp_path: Path) -> None:
    ddir = tmp_path / "sample"
    ddir.mkdir()
    text = (FIXTURE_ROOT / "datasets" / "sample" / "dataset.yaml").read_text(encoding="utf-8")
    (ddir / "dataset.yaml").write_text(text.replace("page_count: 5", "page_count: 0"))
    with pytest.raises(ManifestError, match="page_count"):
        load_dataset_manifest(ddir / "dataset.yaml")


def test_speed_set_length_must_match_page_count(tmp_path: Path) -> None:
    bad = tmp_path / "speed_set.yaml"
    bad.write_text(
        "schema_version: 1\nversion: '1'\nsource_dataset: omnidocbench\npage_count: 2\npages: []\n",
        encoding="utf-8",
    )
    with pytest.raises(ManifestError, match="pages length"):
        load_speed_set_manifest(bad)


def test_pyproject_license_and_readme_links() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["build-system"]["requires"] == ["setuptools>=77"]
    project = pyproject["project"]
    assert project["license"] == "Apache-2.0"
    assert project["license-files"] == ["LICENSE"]
    assert (repo_root / "LICENSE").is_file()

    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    assert "<!-- BENCHMARK_HEADLINE_START -->" in readme
    assert "<!-- BENCHMARK_HEADLINE_END -->" in readme
    assert "(LICENSE)" in readme
    assert "(docs/kickoff/models.md)" in readme


def test_shapes_zones_by_region_optional_and_validated(tmp_path: Path) -> None:
    fixture_shapes = load_shapes_config(FIXTURE_ROOT / "infra" / "shapes.yaml")
    assert fixture_shapes.shapes["cpu16"].zones_by_region == {}

    valid = tmp_path / "shapes.yaml"
    valid.write_text(
        """schema_version: 1
shapes:
  l4:
    machine_type: g2-standard-8
    vcpus: 8
    memory_gb: 32.0
    gpu:
      type: nvidia-l4
      count: 1
    boot_disk:
      type: pd-balanced
      size_gb: 200
    provisioning_order: [flex_start, spot]
    max_run_seconds: 14400
    zones_by_region:
      us-central1: [us-central1-a, us-central1-b, us-central1-a]
      europe-west4: [europe-west4-a]
""",
        encoding="utf-8",
    )
    loaded = load_shapes_config(valid)
    assert loaded.shapes["l4"].zones_by_region == {
        "us-central1": ("us-central1-a", "us-central1-b"),
        "europe-west4": ("europe-west4-a",),
    }

    bad_mismatch = tmp_path / "bad_mismatch.yaml"
    bad_mismatch.write_text(
        valid.read_text(encoding="utf-8").replace("europe-west4-a", "us-east1-b"),
        encoding="utf-8",
    )
    with pytest.raises(ManifestError, match="invalid zone"):
        load_shapes_config(bad_mismatch)

    bad_empty = tmp_path / "bad_empty.yaml"
    bad_empty.write_text(
        valid.read_text(encoding="utf-8").replace("[europe-west4-a]", "[]"),
        encoding="utf-8",
    )
    with pytest.raises(ManifestError, match="non-empty list"):
        load_shapes_config(bad_empty)


def test_gpu_model_containerfiles_have_triton_c_compiler() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    models = load_all_models(repo_root / "models", include_disabled=False)
    for model_id, model in sorted(models.items()):
        if model.gpu_mem_min_gb <= 0:
            continue
        cf = repo_root / "models" / model_id / "Containerfile"
        assert cf.is_file(), f"Missing Containerfile for GPU model {model_id}"
        text = cf.read_text(encoding="utf-8")
        if "FROM vllm/vllm-openai:" in text:
            continue
        assert "build-essential" in text and "python3-dev" in text, (
            f"GPU Containerfile {cf} must install build-essential and python3-dev "
            "for Triton/Inductor runtime JIT compilation"
        )


def test_scorer_containerfiles_keep_nltk_data_non_world_writable() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    for cf in sorted((repo_root / "scorers").glob("*/Containerfile")):
        text = cf.read_text(encoding="utf-8")
        if "NLTK_DATA" not in text:
            continue
        assert 'chmod -R a+rwX "${NLTK_DATA}"' not in text
        assert 'chmod -R a+rwX "${HF_HOME}" "${NLTK_DATA}"' not in text
        assert 'chmod -R a+rX,go-w "${NLTK_DATA}"' in text


def test_offline_and_cuda_model_containerfile_guards() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    mineru_cf = (repo_root / "models" / "mineru2.5-pro" / "Containerfile").read_text(
        encoding="utf-8"
    )
    assert "-devel-" in mineru_cf, "mineru2.5-pro needs nvcc from a CUDA devel base image"

    deepseek_cf = (repo_root / "models" / "deepseek-ocr-2" / "Containerfile").read_text(
        encoding="utf-8"
    )
    assert "torchvision" in deepseek_cf and "matplotlib" in deepseek_cf

    marker_cf = (repo_root / "models" / "marker" / "Containerfile").read_text(encoding="utf-8")
    assert "GoNotoCurrent-Regular.ttf" in marker_cf and "FONT_PATH=" in marker_cf
