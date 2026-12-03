"""Unit tests for multi-region LocalConfig and ./bench --regions CLI handling."""

import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from ocrbench import cli
from ocrbench.config import LocalConfig, load_local_config, parse_regions, save_local_config
from ocrbench.constants import DEFAULT_REGIONS
from ocrbench.errors import ConfigError


def test_local_config_regions_defaults_and_roundtrip(tmp_path: Path) -> None:
    cfg = LocalConfig()
    assert cfg.zone == "us-central1-b"
    assert cfg.regions == list(DEFAULT_REGIONS)

    legacy_path = tmp_path / "legacy.yaml"
    legacy_path.write_text(
        "project_id: demo-proj\nregion: us-east1\n",
        encoding="utf-8",
    )
    legacy = load_local_config(legacy_path)
    assert legacy.region == "us-east1"
    assert legacy.zone == "us-central1-b"
    assert legacy.regions == list(DEFAULT_REGIONS)

    custom_path = tmp_path / "custom.yaml"
    custom = LocalConfig(
        project_id="demo-proj",
        region="us-west1",
        zone="us-west1-b",
        regions=["us-west1", "europe-west4"],
        working_bucket="demo-work",
        state_bucket="demo-state",
    )
    save_local_config(custom_path, custom)
    reloaded = load_local_config(custom_path)
    assert reloaded.zone == "us-west1-b"
    assert reloaded.regions == ["us-west1", "europe-west4"]


def test_parse_regions_and_invalid_yaml(tmp_path: Path) -> None:
    assert parse_regions("us-central1, us-east1") == ["us-central1", "us-east1"]
    assert parse_regions(["us-central1", "us-east1,us-west1", "us-east1"]) == [
        "us-central1",
        "us-east1",
        "us-west1",
    ]

    for bad in ("", "us-central1,", "bad_region", ["us-central1", ""], []):
        with pytest.raises(ConfigError):
            parse_regions(bad)

    bad_type = tmp_path / "bad_type.yaml"
    bad_type.write_text("regions: us-central1\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="list of GCP region"):
        load_local_config(bad_type)

    bad_empty = tmp_path / "bad_empty.yaml"
    bad_empty.write_text("regions: []\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="non-empty"):
        load_local_config(bad_empty)


@pytest.mark.parametrize("stage", ["init", "infra", "launch", "run", "down"])
def test_cli_regions_flag_comma_and_repeatable(
    stage: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded: list[tuple[str, dict[str, Any]]] = []
    fake_cloud = ModuleType("ocrbench.cloud")

    def _fake_run_stage(name: str, options: dict[str, Any]) -> int:
        recorded.append((name, options))
        return 0

    fake_cloud.run_stage = _fake_run_stage  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "ocrbench.cloud", fake_cloud)
    monkeypatch.setattr(cli, "_repo_root", lambda: tmp_path)

    assert cli.main([stage, "--regions", "us-central1,us-east1"]) == 0
    assert recorded[-1][0] == stage
    assert recorded[-1][1]["regions"] == ["us-central1", "us-east1"]

    assert cli.main([stage, "--regions", "us-west1", "--regions", "europe-west4,us-west1"]) == 0
    assert recorded[-1][1]["regions"] == ["us-west1", "europe-west4"]

    assert cli.main([stage]) == 0
    assert recorded[-1][1]["regions"] is None


def test_cli_regions_validation_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "_repo_root", lambda: tmp_path)
    assert cli.main(["launch", "--regions", "invalid_region!"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("Error:")
    assert "Traceback" not in err

    with pytest.raises(SystemExit) as exc_info:
        cli.main(["score", "--regions", "us-central1"])
    assert exc_info.value.code != 0


def test_cli_scope_flags_reach_launch_and_prepare(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded: list[tuple[str, dict[str, Any]]] = []
    fake_cloud = ModuleType("ocrbench.cloud")

    def _fake_run_stage(name: str, options: dict[str, Any]) -> int:
        recorded.append((name, options))
        return 0

    fake_cloud.run_stage = _fake_run_stage  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "ocrbench.cloud", fake_cloud)
    monkeypatch.setattr(cli, "_repo_root", lambda: tmp_path)

    launch_args = ["launch", "--model", "tesseract", "--model", "docling", "--dataset", "sample"]
    launch_args += ["--kind", "accuracy", "--wave", "1", "--max-spend-usd", "5"]
    assert cli.main(launch_args) == 0
    opts = recorded[-1][1]
    assert opts["model"] == ["tesseract", "docling"]
    assert opts["dataset"] == ["sample"]
    assert opts["kind"] == ["accuracy"]
    assert opts["wave"] == 1
    assert opts["max_spend_usd"] == 5.0

    assert cli.main(["launch"]) == 0
    opts = recorded[-1][1]
    assert opts["model"] is None and opts["dataset"] is None and opts["kind"] is None
    assert opts["wave"] is None and opts["max_spend_usd"] is None

    assert cli.main(["prepare", "--dataset", "sample", "--wave", "1"]) == 0
    assert recorded[-1][0] == "prepare"
    assert recorded[-1][1]["dataset"] == ["sample"] and recorded[-1][1]["wave"] == 1

    for bad in (["prepare", "--model", "tesseract"], ["launch", "--kind", "bogus"]):
        with pytest.raises(SystemExit) as exc_info:
            cli.main(bad)
        assert exc_info.value.code != 0
