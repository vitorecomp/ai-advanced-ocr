"""Hermetic tests for the single-command ./run_benchmark.sh lifecycle wrapper."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "run_benchmark.sh"


def _make_executable(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _make_fake_env(
    tmp_path: Path,
    *,
    plan_rc: int = 2,
    outputs_json: str = "{}",
    fail_stage: str = "",
) -> tuple[dict[str, str], Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls_file = tmp_path / "calls.log"
    cfg_file = tmp_path / "bench.local.yaml"

    fake_bench = _make_executable(
        bin_dir / "fake-bench",
        f"""#!/usr/bin/env bash
set -euo pipefail
printf 'BENCH %s\\n' "$*" >> "{calls_file}"
stage=""
prev=""
for arg in "$@"; do
  if [[ "$prev" == "--config" ]]; then prev=""; continue; fi
  if [[ "$arg" == "--config" ]]; then prev="--config"; continue; fi
  if [[ "$arg" != -* ]]; then stage="$arg"; break; fi
done
if [[ "$stage" == "init" ]]; then
  cat <<'YAML' > "{cfg_file}"
project_id: demo-proj-123
region: us-central1
zone: us-central1-b
regions:
- us-central1
- us-east1
working_bucket: demo-proj-123-ocrbench-work-us-central1
state_bucket: demo-proj-123-ocrbench-tfstate
private_datasets: {{}}
YAML
fi
if [[ -n "{fail_stage}" && "$stage" == "{fail_stage}" ]]; then
  echo "simulated failure in $stage" >&2
  exit 7
fi
exit 0
""",
    )
    fake_trial = _make_executable(
        bin_dir / "fake-trial",
        f"""#!/usr/bin/env bash
set -euo pipefail
printf 'TRIAL %s\\n' "$*" >> "{calls_file}"
exit 0
""",
    )
    _make_executable(
        bin_dir / "terraform",
        f"""#!/usr/bin/env bash
set -euo pipefail
printf 'TF %s\\n' "$*" >> "{calls_file}"
for arg in "$@"; do
  case "$arg" in
    init) exit 0 ;;
    output) printf '%s\\n' '{outputs_json}'; exit 0 ;;
    plan) exit {plan_rc} ;;
  esac
done
exit 0
""",
    )

    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    env["BENCH_BIN"] = str(fake_bench)
    env["TRIAL_BIN"] = str(fake_trial)
    return env, calls_file, cfg_file


def test_run_benchmark_syntax_and_help() -> None:
    assert SCRIPT.is_file()
    assert os.access(SCRIPT, os.X_OK)
    assert subprocess.run(["bash", "-n", str(SCRIPT)], check=False).returncode == 0
    res = subprocess.run([str(SCRIPT), "--help"], capture_output=True, text=True, check=False)
    assert res.returncode == 0
    for token in ("--infra", "--bench", "--destroy", "--trial", "--dry-run", "--log-file"):
        assert token in res.stdout


def test_run_benchmark_dry_run_phase_selection(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg.yaml"
    base = [str(SCRIPT), "--config", str(cfg), "--project", "demo-proj-123", "--dry-run"]

    default_res = subprocess.run(base, capture_output=True, text=True, check=False)
    assert default_res.returncode == 0
    assert "Phases: infra=true trial=false bench=true destroy=true" in default_res.stdout
    assert " init " in default_res.stdout
    assert " infra " in default_res.stdout
    assert " launch " in default_res.stdout
    assert " down --destroy-infra " in default_res.stdout

    infra_only = subprocess.run([*base, "--infra"], capture_output=True, text=True, check=False)
    assert infra_only.returncode == 0
    assert "Phases: infra=true trial=false bench=false destroy=false" in infra_only.stdout
    assert " infra " in infra_only.stdout
    assert " launch " not in infra_only.stdout
    assert " down --destroy-infra " not in infra_only.stdout

    bench_only = subprocess.run(
        [*base, "--bench", "--regions", "us-central1,us-east1"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bench_only.returncode == 0
    assert "Phases: infra=false trial=false bench=true destroy=false" in bench_only.stdout
    assert "cfg.yaml infra " not in bench_only.stdout
    launch_lines = [line for line in bench_only.stdout.splitlines() if " launch " in line]
    assert len(launch_lines) == 1
    assert "--project demo-proj-123 --regions us-central1" in launch_lines[0]
    assert "us-east1" in launch_lines[0]
    prep_lines = [line for line in bench_only.stdout.splitlines() if " prepare " in line]
    assert len(prep_lines) == 1 and "--regions" not in prep_lines[0]
    assert " down --destroy-infra " not in bench_only.stdout

    destroy_only = subprocess.run([*base, "--destroy"], capture_output=True, text=True, check=False)
    assert destroy_only.returncode == 0
    assert "Phases: infra=false trial=false bench=false destroy=true" in destroy_only.stdout
    assert " down --destroy-infra " in destroy_only.stdout
    assert " launch " not in destroy_only.stdout

    trial_cycle = subprocess.run(
        [*base, "--infra", "--trial", "--destroy"], capture_output=True, text=True, check=False
    )
    assert trial_cycle.returncode == 0
    assert "Phases: infra=true trial=true bench=false destroy=true" in trial_cycle.stdout
    assert "flex_start_trial.sh --project demo-proj-123 --no-log --dry-run" in trial_cycle.stdout


def test_run_benchmark_skips_apply_when_infra_already_valid(tmp_path: Path) -> None:
    valid_outputs = (
        '{"network_name":{"value":"ocrbench-vpc"},'
        '"working_bucket_name":{"value":"demo-work"},'
        '"instance_templates":{"value":{"us-central1__l4_flex":{"id":"t1"}}}}'
    )
    env, calls_file, cfg_file = _make_fake_env(tmp_path, plan_rc=0, outputs_json=valid_outputs)
    log_file = tmp_path / "logs" / "run.log"
    res = subprocess.run(
        [
            str(SCRIPT),
            "--config",
            str(cfg_file),
            "--project",
            "demo-proj-123",
            "--infra",
            "--yes",
            "--log-file",
            str(log_file),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "already created and up to date; skipping apply" in res.stdout
    calls = calls_file.read_text(encoding="utf-8")
    assert " init " in calls
    assert " infra " not in calls
    assert log_file.is_file()
    assert "already created and up to date" in log_file.read_text(encoding="utf-8")


def test_run_benchmark_bench_only_fails_if_infra_missing(tmp_path: Path) -> None:
    env, _, cfg_file = _make_fake_env(tmp_path, plan_rc=2, outputs_json="{}")
    res = subprocess.run(
        [str(SCRIPT), "--config", str(cfg_file), "--bench", "--no-log"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 1
    assert "Terraform infrastructure is not created or incomplete" in res.stderr


def test_run_benchmark_auto_collects_and_destroys_on_bench_error(tmp_path: Path) -> None:
    env, calls_file, cfg_file = _make_fake_env(
        tmp_path, plan_rc=2, outputs_json="{}", fail_stage="launch"
    )
    res = subprocess.run(
        [
            str(SCRIPT),
            "--config",
            str(cfg_file),
            "--project",
            "demo-proj-123",
            "--yes",
            "--no-log",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 7
    calls = calls_file.read_text(encoding="utf-8")
    assert " infra " in calls
    assert " launch " in calls
    assert " collect " in calls
    assert " down --destroy-infra " in calls
