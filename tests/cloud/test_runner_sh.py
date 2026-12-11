"""Hermetic tests for infra/startup/runner.sh weight validation and resume helpers."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNNER_SH = REPO_ROOT / "infra" / "startup" / "runner.sh"


def _make_safetensors(path: Path, payload: bytes, *, declared_end: int | None = None) -> None:
    end = len(payload) if declared_end is None else declared_end
    header = json.dumps(
        {"w": {"dtype": "F32", "shape": [max(1, end // 4)], "data_offsets": [0, end]}}
    ).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(len(header).to_bytes(8, "little") + header + payload)


def _run_bash(
    script: str, *, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_validate_safetensors_dir_accepts_valid_and_rejects_truncated(tmp_path: Path) -> None:
    good_dir = tmp_path / "good"
    _make_safetensors(good_dir / "model.safetensors", b"\x00" * 16)
    res_ok = _run_bash(f'source "{RUNNER_SH}"; validate_safetensors_dir "{good_dir}"')
    assert res_ok.returncode == 0, res_ok.stderr

    # Truncated payload: header declares 32 bytes, file only has 16 bytes.
    trunc_dir = tmp_path / "trunc"
    _make_safetensors(trunc_dir / "model.safetensors", b"\x00" * 16, declared_end=32)
    res_trunc = _run_bash(f'source "{RUNNER_SH}"; validate_safetensors_dir "{trunc_dir}"')
    assert res_trunc.returncode != 0
    assert "truncated or corrupt safetensors" in res_trunc.stderr

    # Corrupt header length exceeding file size.
    bad_hdr_dir = tmp_path / "bad_hdr"
    bad_hdr_dir.mkdir()
    (bad_hdr_dir / "bad.safetensors").write_bytes((9999).to_bytes(8, "little") + b"{}")
    res_hdr = _run_bash(f'source "{RUNNER_SH}"; validate_safetensors_dir "{bad_hdr_dir}"')
    assert res_hdr.returncode != 0
    assert "invalid safetensors header length" in res_hdr.stderr


def test_stage_weights_redownloads_from_hf_when_gcs_cache_is_corrupt(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    cache_src = tmp_path / "gcs_cache"
    _make_safetensors(cache_src / "model.safetensors", b"\x00" * 16, declared_end=64)

    # Fake gcloud: ls succeeds, cp copies the truncated safetensors file from cache_src.
    fake_gcloud = bin_dir / "gcloud"
    fake_gcloud.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
if [[ "$1" == "storage" && "$2" == "ls" ]]; then
  echo "gs://fake-bucket/weights/org/repo/rev1/model.safetensors"
  exit 0
fi
if [[ "$1" == "storage" && "$2" == "cp" ]]; then
  dest="${{@: -1}}"
  cp -r "{cache_src}/." "$dest"
  exit 0
fi
exit 1
""",
        encoding="utf-8",
    )
    fake_gcloud.chmod(fake_gcloud.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    weights_dir = tmp_path / "weights"
    weights_dir.mkdir()
    marker_file = tmp_path / "hf_called.txt"
    test_json = json.dumps(
        {
            "weights": [
                {
                    "id": "main",
                    "source": "huggingface",
                    "repo": "org/repo",
                    "revision": "rev1",
                    "gated": False,
                    "baked_in": False,
                }
            ]
        }
    )

    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    script = f"""
source "{RUNNER_SH}"
PATH="{bin_dir}:$PATH"
BUCKET="fake-bucket"
download_hf_repo_pinned() {{
  echo "$1@$2->$3" > "{marker_file}"
  python3 -c 'import json, pathlib, sys
p = pathlib.Path(sys.argv[1]) / "model.safetensors"
hdr = json.dumps({{"w": {{"dtype": "F32", "shape": [4], "data_offsets": [0, 16]}}}}).encode()
p.write_bytes(len(hdr).to_bytes(8, "little") + hdr + b"\\x00" * 16)' "$3"
}}
stage_weights '{test_json}' "{weights_dir}" ""
"""
    res = _run_bash(script, env=env)
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "origin"
    assert marker_file.is_file()
    assert "org/repo@rev1->" in marker_file.read_text(encoding="utf-8")
    assert "failed safetensors validation" in res.stderr


def test_count_completed_pages_ignores_failed_timings(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    (out_dir / "pages").mkdir(parents=True)
    (out_dir / "pages" / "p_0.md").write_text("ok", encoding="utf-8")
    (out_dir / "pages" / "p_1.md").write_text("", encoding="utf-8")
    (out_dir / "timings.jsonl").write_text(
        "\n".join(
            [
                json.dumps({"page_id": "p_0", "status": "ok"}),
                json.dumps({"page_id": "p_1", "status": "failed"}),
                json.dumps({"page_id": "p_2", "status": "looped"}),
                "{truncated",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    res = _run_bash(f'source "{RUNNER_SH}"; count_completed_pages "{out_dir}"')
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "2"
