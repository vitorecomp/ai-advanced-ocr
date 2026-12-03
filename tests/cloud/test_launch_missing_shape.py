"""Launch skips tests whose machine shape has no instance template instead of stopping."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import ocrbench.cloud.placement as placement_mod
from ocrbench.cloud import run_stage
from ocrbench.errors import ConfigError
from tests.cloud.fakes import FakeCloudClient, setup_fake_repo
from tests.cloud.test_multiregion_placement import _complete_job, _regional_templates


def test_launch_skips_shape_without_template_and_runs_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = setup_fake_repo(tmp_path, include_gpu_model=True)
    monkeypatch.setattr(placement_mod.time, "sleep", lambda _seconds: None)
    # The infrastructure has templates for the l4 shape only; fake_ocr needs cpu16.
    client = FakeCloudClient(templates=_regional_templates())
    client.on_vm_create = lambda fc, call: _complete_job(fc, repo, call)

    rc = run_stage(
        "launch",
        {
            "repo_root": repo,
            "client": client,
            "kind": ["accuracy"],
            "regions": ["us-central1"],
            "poll_interval_seconds": 0.0,
        },
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert re.search(r"Warning: Skipping \d+ test\(s\) on machine shape 'cpu16'", out)
    assert re.search(r"skipped_no_template=\d+", out)
    assert client.create_vm_calls, "the l4 tests must still be launched"
    assert all(call["zone"].startswith("us-central1-") for call in client.create_vm_calls)


def test_launch_fails_when_no_planned_shape_has_a_template(tmp_path: Path) -> None:
    repo = setup_fake_repo(tmp_path, include_gpu_model=True)
    client = FakeCloudClient(templates=_regional_templates())
    with pytest.raises(ConfigError, match="Missing Terraform instance template"):
        run_stage(
            "launch",
            {
                "repo_root": repo,
                "client": client,
                "model": ["fake_ocr"],
                "kind": ["accuracy"],
                "regions": ["us-central1"],
                "poll_interval_seconds": 0.0,
            },
        )
    assert client.create_vm_calls == []
