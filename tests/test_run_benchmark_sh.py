"""Hermetic tests for the single-command ./run_benchmark.sh lifecycle wrapper."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "run_benchmark.sh"
GPU_OK_LINE = "startup-script: === OCRBENCH_GPU_CHECK_OK: NVIDIA L4, 23034 MiB, 580.95.05 ==="
GPU_FAIL_LINE = "=== OCRBENCH_GPU_CHECK_FAIL: nvidia-smi failed after driver install ==="


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    for var in ("HF_TOKEN", "GCP_PROJECT", "GCP_REGION", "GCP_REGIONS", "GCP_ZONE"):
        env.pop(var, None)
    env["OCRBENCH_ENV_FILE"] = ""
    return env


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
    large_serial: str = GPU_OK_LINE,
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
case ",{fail_stage}," in
  *,"$stage",*)
    echo "simulated failure in $stage" >&2
    exit 7
    ;;
esac
exit 0
""",
    )
    fake_trial = _make_executable(
        bin_dir / "fake-trial",
        f"""#!/usr/bin/env bash
set -euo pipefail
printf 'TRIAL %s\\n' "$*" >> "{calls_file}"
case " $* " in
  *" --shape l4 "*) touch "{tmp_path}/created-l4" ;;
  *" --shape large "*) touch "{tmp_path}/created-large" ;;
  *) touch "{tmp_path}/created-l4" "{tmp_path}/created-large" ;;
esac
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
    # Each trial VM exists after fake-trial launches its shape and until it is deleted.
    _make_executable(
        bin_dir / "gcloud",
        f"""#!/usr/bin/env bash
printf 'GCLOUD %s\\n' "$*" >> "{calls_file}"
case "$*" in
  *"instances list"*)
    if [[ -f "{tmp_path}/created-l4" && ! -f "{tmp_path}/deleted-l4" ]]; then
      printf 'ocrbench-trial-l4\\tus-central1-b\\n'
    fi
    if [[ -f "{tmp_path}/created-large" && ! -f "{tmp_path}/deleted-large" ]]; then
      printf 'ocrbench-trial-large\\tus-east1-b\\n'
    fi ;;
  *"get-serial-port-output ocrbench-trial-l4"*) echo "{GPU_OK_LINE}" ;;
  *"get-serial-port-output ocrbench-trial-large"*) echo "{large_serial}" ;;
  *"instances delete ocrbench-trial-l4"*) touch "{tmp_path}/deleted-l4" ;;
  *"instances delete ocrbench-trial-large"*) touch "{tmp_path}/deleted-large" ;;
esac
exit 0
""",
    )

    env = _clean_env()
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    env["BENCH_BIN"] = str(fake_bench)
    env["TRIAL_BIN"] = str(fake_trial)
    env["TRIAL_POLL_SECONDS"] = "0.2"
    env["TRIAL_RESULT_TIMEOUT"] = "1"
    return env, calls_file, cfg_file


def test_run_benchmark_syntax_and_help() -> None:
    assert SCRIPT.is_file()
    assert os.access(SCRIPT, os.X_OK)
    assert subprocess.run(["bash", "-n", str(SCRIPT)], check=False).returncode == 0
    res = subprocess.run([str(SCRIPT), "--help"], capture_output=True, text=True, check=False)
    assert res.returncode == 0
    for token in ("--infra", "--bench", "--destroy", "--trial", "--dry-run", "--log-file"):
        assert token in res.stdout
    for token in ("--model", "--dataset", "--kind", "--wave", "--max-spend-usd", "--verbose"):
        assert token in res.stdout
    assert "--max-vms" in res.stdout


def test_run_benchmark_dry_run_phase_selection(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg.yaml"
    env = _clean_env()
    base = [str(SCRIPT), "--config", str(cfg), "--project", "demo-proj-123", "--dry-run"]

    default_res = subprocess.run(base, env=env, capture_output=True, text=True, check=False)
    assert default_res.returncode == 0
    assert "Phases: infra=true trial=false bench=true destroy=true" in default_res.stdout
    assert " init " in default_res.stdout
    assert " infra " in default_res.stdout
    assert " launch " in default_res.stdout
    assert " down --destroy-infra " in default_res.stdout
    # Image digests are locked before any cloud resource is created.
    assert default_res.stdout.index(" lock-images ") < default_res.stdout.index("cfg.yaml infra ")
    assert "--verbose" not in default_res.stdout

    for vflag in ("--verbose", "-v"):
        verbose_res = subprocess.run(
            [*base, vflag], env=env, capture_output=True, text=True, check=False
        )
        assert verbose_res.returncode == 0
        vlines = verbose_res.stdout.splitlines()
        infra_line = next(line for line in vlines if "cfg.yaml infra " in line)
        down_line = next(line for line in vlines if " down --destroy-infra " in line)
        launch_line = next(line for line in vlines if " launch " in line)
        assert "--verbose" in infra_line
        assert "--verbose" in down_line
        assert "--verbose" not in launch_line

    infra_only = subprocess.run(
        [*base, "--infra"], env=env, capture_output=True, text=True, check=False
    )
    assert infra_only.returncode == 0
    assert "Phases: infra=true trial=false bench=false destroy=false" in infra_only.stdout
    assert " infra " in infra_only.stdout
    assert " launch " not in infra_only.stdout
    assert " down --destroy-infra " not in infra_only.stdout

    bench_only = subprocess.run(
        [*base, "--bench", "--regions", "us-central1,us-east1"],
        env=env,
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

    destroy_only = subprocess.run(
        [*base, "--destroy"], env=env, capture_output=True, text=True, check=False
    )
    assert destroy_only.returncode == 0
    assert "Phases: infra=false trial=false bench=false destroy=true" in destroy_only.stdout
    assert " down --destroy-infra " in destroy_only.stdout
    assert " launch " not in destroy_only.stdout

    trial_cycle = subprocess.run(
        [*base, "--infra", "--trial", "--destroy"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert trial_cycle.returncode == 0
    assert "Phases: infra=true trial=true bench=false destroy=true" in trial_cycle.stdout
    assert (
        "flex_start_trial.sh --shape l4 --project demo-proj-123 --no-log --dry-run"
        in trial_cycle.stdout
    )
    assert (
        "flex_start_trial.sh --shape large --project demo-proj-123 --no-log --dry-run"
        in trial_cycle.stdout
    )


def test_run_benchmark_scope_flags_reach_prepare_and_launch(tmp_path: Path) -> None:
    res = subprocess.run(
        [
            str(SCRIPT),
            "--config",
            str(tmp_path / "cfg.yaml"),
            "--dry-run",
            "--bench",
            "--model",
            "tesseract",
            "--model=docling",
            "--dataset",
            "sample",
            "--kind",
            "accuracy",
            "--wave",
            "1",
            "--max-spend-usd",
            "5",
            "--max-vms=8",
        ],
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    lines = res.stdout.splitlines()
    launch = next(line for line in lines if " launch " in line)
    assert (
        "--wave 1 --dataset sample --model tesseract --model docling --kind accuracy "
        "--max-spend-usd 5 --max-vms 8" in launch
    )
    prepare = next(line for line in lines if " prepare " in line)
    assert "--wave 1 --dataset sample" in prepare
    assert "--model" not in prepare and "--kind" not in prepare
    assert "--max-vms" not in prepare
    for stage in (" collect ", " score ", " lock-images "):
        other = next(line for line in lines if stage in line)
        assert "--model" not in other and "--dataset" not in other and "--wave" not in other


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


def test_run_benchmark_skips_destroy_when_best_effort_collect_fails(tmp_path: Path) -> None:
    env, calls_file, cfg_file = _make_fake_env(
        tmp_path, plan_rc=2, outputs_json="{}", fail_stage="launch,collect"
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
    assert " launch " in calls
    assert " collect " in calls
    assert " down --destroy-infra " not in calls
    assert "skipping automatic --destroy" in res.stderr


def test_run_benchmark_destroys_half_applied_infra(tmp_path: Path) -> None:
    env, calls_file, cfg_file = _make_fake_env(tmp_path, fail_stage="infra")
    res = subprocess.run(
        [str(SCRIPT), "--config", str(cfg_file), "--project", "demo-proj-123", "--yes", "--no-log"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 7
    calls = calls_file.read_text(encoding="utf-8")
    assert " prepare " not in calls and " launch " not in calls
    assert " down --destroy-infra " in calls


def _run_trial_cycle(
    tmp_path: Path, large_serial: str
) -> tuple[subprocess.CompletedProcess[str], str]:
    env, calls_file, cfg_file = _make_fake_env(tmp_path, large_serial=large_serial)
    res = subprocess.run(
        [
            str(SCRIPT),
            "--config",
            str(cfg_file),
            "--project",
            "demo-proj-123",
            "--infra",
            "--trial",
            "--destroy",
            "--yes",
            "--no-log",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return res, calls_file.read_text(encoding="utf-8")


def test_run_benchmark_trial_waits_for_gpu_check_then_deletes_vms_then_destroys(
    tmp_path: Path,
) -> None:
    res, calls = _run_trial_cycle(tmp_path, GPU_OK_LINE)
    assert res.returncode == 0, res.stderr
    assert (
        "[trial] ocrbench-trial-l4 (us-central1-b): OCRBENCH_GPU_CHECK_OK: NVIDIA L4" in res.stdout
    )
    assert (
        res.stdout.count("GPU check: 1 OK, 0 failed, 0 without a result (1 trial VM(s) seen)") == 2
    )
    assert "TRIAL --shape l4 --project demo-proj-123 --no-log --yes" in calls
    assert "TRIAL --shape large --project demo-proj-123 --no-log --yes" in calls
    del_l4 = calls.index("GCLOUD compute instances delete ocrbench-trial-l4")
    start_large = calls.index("TRIAL --shape large --project demo-proj-123 --no-log --yes")
    del_large = calls.rindex("GCLOUD compute instances delete ocrbench-trial-large")
    # L4 is checked and deleted before large starts; large is deleted before Terraform destroy.
    assert del_l4 < start_large < del_large < calls.index(" down --destroy-infra ")
    assert "--zone=us-east1-b --quiet" in calls


@pytest.mark.parametrize(
    ("large_serial", "summary"),
    [
        (GPU_FAIL_LINE, "GPU check: 0 OK, 1 failed, 0 without a result (1 trial VM(s) seen)"),
        ("still booting", "GPU check: 0 OK, 0 failed, 1 without a result (1 trial VM(s) seen)"),
    ],
)
def test_run_benchmark_trial_not_passed_still_cleans_up_and_destroys(
    tmp_path: Path, large_serial: str, summary: str
) -> None:
    res, calls = _run_trial_cycle(tmp_path, large_serial)
    assert res.returncode == 1
    assert summary in res.stdout
    assert "The GPU trial did not pass" in res.stderr
    assert "Last " in res.stdout and "serial lines from ocrbench-trial-large" in res.stdout
    assert "GCLOUD compute instances delete ocrbench-trial-large" in calls
    assert " down --destroy-infra " in calls


def test_flex_start_trial_discovers_all_regions_and_loops_until_found(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    attempts = tmp_path / "attempts.log"
    _make_executable(
        bin_dir / "gcloud",
        f"""#!/usr/bin/env bash
case "$*" in
  *"networks describe default"*) exit 1 ;;
  *"networks describe ocrbench-vpc"*) exit 0 ;;
  *"machine-types list"*)
    printf 'us-central1-b\\neurope-west1-b\\nasia-south2-a\\n' ;;
  *"networks subnets list"*)
    printf 'us-central1\\neurope-west1\\nasia-south2\\n' ;;
  *"regions list"*)
    cat <<'JSON'
[
  {{"name": "us-central1",
    "quotas": [{{"metric": "PREEMPTIBLE_NVIDIA_L4_GPUS", "limit": 2, "usage": 0}}]}},
  {{"name": "europe-west1",
    "quotas": [{{"metric": "PREEMPTIBLE_NVIDIA_L4_GPUS", "limit": 2, "usage": 0}}]}},
  {{"name": "asia-south2",
    "quotas": [{{"metric": "PREEMPTIBLE_NVIDIA_L4_GPUS", "limit": 0, "usage": 0}}]}}
]
JSON
    ;;
  *"instances list"*) exit 0 ;;
  *"instances describe"*) exit 1 ;;
  *"routers describe"*) exit 1 ;;
  *"routers nats describe"*) exit 1 ;;
  *"routers list"*) printf '[]\n' ;;
  *"routers create"*)
    printf 'ROUTER %s\\n' "$*" >> "{attempts}"
    exit 0 ;;
  *"routers nats create"*)
    printf 'NAT %s\\n' "$*" >> "{attempts}"
    exit 0 ;;
  *"instance-templates delete"*) exit 0 ;;
  *"instance-templates create"*) exit 0 ;;
  *"instances create"*)
    zone=""
    for arg in "$@"; do
      case "$arg" in --zone=*) zone="${{arg#--zone=}}" ;; esac
    done
    printf '%s\\n' "$zone" >> "{attempts}"
    count="$(grep -cvE '^(ROUTER|NAT) ' "{attempts}")"
    if [[ "$count" -lt 4 ]]; then
      echo "code: ZONE_RESOURCE_POOL_EXHAUSTED_WITH_DETAILS" >&2
      exit 1
    fi
    echo "Created [vm in $zone]"
    exit 0 ;;
esac
exit 0
""",
    )
    env = _clean_env()
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    trial_script = REPO_ROOT / "infra" / "trial" / "flex_start_trial.sh"
    res = subprocess.run(
        [
            str(trial_script),
            "--project",
            "demo-proj-123",
            "--shape",
            "l4",
            "--retry-sleep",
            "0",
            "--yes",
            "--no-log",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    # Skipped 0-quota asia-south2, looped round 1 -> round 2 across us-central1 & europe-west1.
    lines = attempts.read_text(encoding="utf-8").splitlines()
    tried = [line for line in lines if not line.startswith(("ROUTER ", "NAT "))]
    assert tried == ["us-central1-b", "europe-west1-b", "us-central1-b", "europe-west1-b"]
    assert any(
        "ROUTER compute routers create ocrbench-router-europe-west1" in line for line in lines
    )
    assert any(
        "NAT compute routers nats create ocrbench-nat-europe-west1" in line for line in lines
    )
    assert "Discovered 2 zone(s) across 2 region(s) for g2-standard-8" in res.stdout
    assert "Round 2:" in res.stdout


def test_run_benchmark_trial_reports_serial_progress_and_errors(tmp_path: Path) -> None:
    env, _, cfg_file = _make_fake_env(
        tmp_path,
        large_serial="[ocrbench-trial] Installing signed prebuilt open driver...\nstill booting",
    )
    res = subprocess.run(
        [
            str(SCRIPT),
            "--config",
            str(cfg_file),
            "--project",
            "demo-proj-123",
            "--infra",
            "--trial",
            "--destroy",
            "--yes",
            "--no-log",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 1
    assert (
        "[trial] ocrbench-trial-large (us-east1-b): "
        "[ocrbench-trial] Installing signed prebuilt open driver..." in res.stdout
    )
    assert "Last 60 serial lines from ocrbench-trial-large (no GPU check result)" in res.stdout

    # Check flex_start_trial.sh syntax and multi-zone 90s default wait.
    trial_script = REPO_ROOT / "infra" / "trial" / "flex_start_trial.sh"
    assert subprocess.run(["bash", "-n", str(trial_script)], check=False).returncode == 0
    runner_script = REPO_ROOT / "infra" / "startup" / "runner.sh"
    assert subprocess.run(["bash", "-n", str(runner_script)], check=False).returncode == 0
    dry = subprocess.run(
        [str(trial_script), "--project", "demo-proj-123", "--dry-run"],
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry.returncode == 0, dry.stderr
    assert "--request-valid-for-duration=90s" in dry.stdout


def test_run_benchmark_loads_dotenv_with_cli_and_shell_precedence(tmp_path: Path) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text(
        "\n".join(
            [
                "# comment line",
                "HF_TOKEN='hf_dotenv_secret_token'",
                'export GCP_PROJECT="proj-from-dotenv"',
                "GCP_REGION=us-east1  # inline comment",
                "GCP_REGIONS=us-east1,us-west1",
                "GCP_ZONE=us-east1-b",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    token_seen = tmp_path / "hf_seen.txt"
    env, calls_file, cfg_file = _make_fake_env(tmp_path, plan_rc=2, outputs_json="{}")
    fake_bench = Path(env["BENCH_BIN"])
    fake_bench.write_text(
        fake_bench.read_text(encoding="utf-8").replace(
            "printf 'BENCH %s\\n' \"$*\" >>",
            f'printf \'%s\\n\' "${{HF_TOKEN:-}}" >> "{token_seen}"\nprintf \'BENCH %s\\n\' "$*" >>',
        ),
        encoding="utf-8",
    )
    env["OCRBENCH_ENV_FILE"] = str(env_file)
    log_file = tmp_path / "dotenv.log"

    res = subprocess.run(
        [str(SCRIPT), "--config", str(cfg_file), "--infra", "--yes", "--log-file", str(log_file)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    # Secret reached child ./bench via environment, never leaked into stdout or log file.
    assert "hf_dotenv_secret_token" in token_seen.read_text(encoding="utf-8")
    assert "hf_dotenv_secret_token" not in res.stdout
    assert "hf_dotenv_secret_token" not in log_file.read_text(encoding="utf-8")
    calls = calls_file.read_text(encoding="utf-8")
    assert (
        "--project proj-from-dotenv --region us-east1 "
        "--regions us-east1,us-west1 --zone us-east1-b" in calls
    )

    # Shell env beats .env, and CLI flags beat both.
    env_override = _clean_env()
    env_override["OCRBENCH_ENV_FILE"] = str(env_file)
    env_override["GCP_REGION"] = "europe-west4"
    dry = subprocess.run(
        [
            str(SCRIPT),
            "--config",
            str(tmp_path / "cfg2.yaml"),
            "--dry-run",
            "--infra",
            "--project",
            "proj-from-cli",
        ],
        env=env_override,
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry.returncode == 0, dry.stderr
    assert "--project proj-from-cli --region europe-west4" in dry.stdout
    assert "hf_dotenv_secret_token" not in dry.stdout


def test_run_benchmark_starts_stages_without_unreachable_path_directories(
    tmp_path: Path,
) -> None:
    env, calls_file, cfg_file = _make_fake_env(tmp_path, plan_rc=2, outputs_json="{}")
    seen_paths = tmp_path / "seen_paths.log"
    fake_bench = Path(env["BENCH_BIN"])
    fake_bench.write_text(
        fake_bench.read_text(encoding="utf-8").replace(
            "printf 'BENCH %s\\n' \"$*\" >>",
            f'printf \'%s\\n\' "$PATH" >> "{seen_paths}"\nprintf \'BENCH %s\\n\' "$*" >>',
        ),
        encoding="utf-8",
    )
    # A directory that is gone and a plain file stand in for a mount that stopped answering.
    gone_dir = tmp_path / "gone-mount" / "bin"
    plain_file = tmp_path / "not-a-directory"
    plain_file.write_text("", encoding="utf-8")
    usable = env["PATH"]
    env["PATH"] = f"{gone_dir}:{usable}:{plain_file}"

    res = subprocess.run(
        [str(SCRIPT), "--config", str(cfg_file), "--infra", "--destroy", "--yes", "--no-log"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    calls = calls_file.read_text(encoding="utf-8")
    assert " init " in calls and " infra " in calls and " down --destroy-infra " in calls
    seen = seen_paths.read_text(encoding="utf-8").splitlines()
    assert len(seen) >= 3
    expected = ":".join(d for d in usable.split(":") if d == "" or Path(d).is_dir())
    assert str(tmp_path / "bin") in expected.split(":")
    for stage_path in seen:
        assert stage_path == expected
        assert str(gone_dir) not in stage_path.split(":")
        assert str(plain_file) not in stage_path.split(":")


def test_verify_cleanup_script_passes_fails_and_integrates_with_run_benchmark(
    tmp_path: Path,
) -> None:
    verify_script = REPO_ROOT / "infra" / "scripts" / "verify_cleanup.sh"
    assert verify_script.is_file()
    assert os.access(verify_script, os.X_OK)
    assert subprocess.run(["bash", "-n", str(verify_script)], check=False).returncode == 0

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _make_executable(
        bin_dir / "gcloud",
        f"""#!/usr/bin/env bash
case "$*" in
  *"storage buckets list"*)
    printf 'demo-proj-ocrbench-tfstate\\nunrelated-bucket\\n'
    [[ -f "{tmp_path}/leaked-bucket" ]] && printf 'demo-proj-ocrbench-work-us-central1\\n' ;;
  *"compute instances list"*)
    [[ -f "{tmp_path}/leaked-vm" ]] && printf 'ocrbench-leftover-1\\tus-central1-b\\tRUNNING\\n' ;;
  *"compute routers list"*)
    [[ -f "{tmp_path}/leaked-router" ]] && printf 'ocrbench-router-us-central1\\tus-central1\\n' ;;
  *"secrets list"*)
    printf 'unrelated-secret\\n' ;;
esac
exit 0
""",
    )
    env = _clean_env()
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(
        "project_id: demo-proj\nstate_bucket: demo-proj-ocrbench-tfstate\n", encoding="utf-8"
    )

    clean_res = subprocess.run(
        [str(verify_script), "--config", str(cfg)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert clean_res.returncode == 0, clean_res.stderr
    assert "CLEANUP VERIFIED: all 11 checks passed" in clean_res.stdout
    assert "persistent tfstate kept: demo-proj-ocrbench-tfstate" in clean_res.stdout

    # Standalone --verify via run_benchmark.sh
    via_runner = subprocess.run(
        [str(SCRIPT), "--config", str(cfg), "--verify", "--no-log"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert via_runner.returncode == 0, via_runner.stderr
    assert "CLEANUP VERIFIED: all 11 checks passed" in via_runner.stdout

    # Leftover VM, router, or working bucket must fail the cleanup verification.
    (tmp_path / "leaked-vm").touch()
    (tmp_path / "leaked-router").touch()
    (tmp_path / "leaked-bucket").touch()
    dirty_res = subprocess.run(
        [str(verify_script), "--config", str(cfg)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert dirty_res.returncode == 1
    assert "ocrbench-leftover-1" in dirty_res.stderr
    assert "ocrbench-router-us-central1" in dirty_res.stderr
    assert "demo-proj-ocrbench-work-us-central1" in dirty_res.stderr
    assert "CLEANUP CHECK FAILED: 3 check(s) with leftovers" in dirty_res.stderr


def test_runner_sh_sanitize_cdi_spec_downgrades_v07_for_podman_49(tmp_path: Path) -> None:
    import sys

    import yaml

    runner_script = REPO_ROOT / "infra" / "startup" / "runner.sh"
    assert subprocess.run(["bash", "-n", str(runner_script)], check=False).returncode == 0
    spec_file = tmp_path / "nvidia.yaml"
    spec_file.write_text(
        """cdiVersion: 0.7.0
kind: nvidia.com/gpu
containerEdits:
  env:
    - NVIDIA_VISIBLE_DEVICES=void
  additionalGids:
    - 44
    - 993
  intelRdt:
    closID: test
  mounts:
    - containerPath: /usr/lib/libcuda.so
      hostPath: /usr/lib/libcuda.so
devices:
  - name: all
    containerEdits:
      additionalGids:
        - 44
      deviceNodes:
        - path: /dev/nvidia0
      hooks:
        - hookName: createContainer
          path: /usr/bin/nvidia-cdi-hook
""",
        encoding="utf-8",
    )
    # Extract and invoke sanitize_cdi_spec from runner.sh without running main().
    script_text = runner_script.read_text(encoding="utf-8")
    func_start = script_text.index("sanitize_cdi_spec() {")
    func_end = script_text.index("\nensure_gpu_and_cdi()", func_start)
    harness = (
        f"set -euo pipefail\n{script_text[func_start:func_end]}\nsanitize_cdi_spec '{spec_file}'\n"
    )
    env = dict(os.environ)
    env["PATH"] = f"{Path(sys.executable).parent}:{env.get('PATH', '')}"
    res = subprocess.run(
        ["bash", "-c", harness], env=env, capture_output=True, text=True, check=False
    )
    assert res.returncode == 0, res.stderr

    patched = yaml.safe_load(spec_file.read_text(encoding="utf-8"))
    assert patched["cdiVersion"] == "0.6.0"
    assert "additionalGids" not in patched["containerEdits"]
    assert "intelRdt" not in patched["containerEdits"]
    assert patched["containerEdits"]["env"] == ["NVIDIA_VISIBLE_DEVICES=void"]
    assert patched["containerEdits"]["mounts"][0]["containerPath"] == "/usr/lib/libcuda.so"
    dev_edits = patched["devices"][0]["containerEdits"]
    assert "additionalGids" not in dev_edits
    assert dev_edits["deviceNodes"] == [{"path": "/dev/nvidia0"}]
    assert dev_edits["hooks"][0]["hookName"] == "createContainer"


@pytest.mark.parametrize(
    ("free_gb", "expect_prune"), [(31, True), (59, True), (60, False), (88, False)]
)
def test_runner_sh_frees_image_cache_only_when_disk_is_low(
    tmp_path: Path, free_gb: int, expect_prune: bool
) -> None:
    runner_script = REPO_ROOT / "infra" / "startup" / "runner.sh"
    script_text = runner_script.read_text(encoding="utf-8")
    func_start = script_text.index("free_image_cache_if_low() {")
    func_end = script_text.index("\nrun_single_test()", func_start)
    # The check runs before every test, after the previous test's weights were removed.
    assert "\n  free_image_cache_if_low 60\n" in script_text[func_end:]

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "podman_calls.log"
    _make_executable(bin_dir / "df", f"#!/usr/bin/env bash\nprintf 'Avail\\n %sG\\n' {free_gb}\n")
    _make_executable(
        bin_dir / "podman", f'#!/usr/bin/env bash\nprintf \'%s\\n\' "$*" >> "{calls}"\n'
    )
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    harness = f"set -euo pipefail\n{script_text[func_start:func_end]}\nfree_image_cache_if_low 60\n"
    res = subprocess.run(
        ["bash", "-c", harness], env=env, capture_output=True, text=True, check=False
    )
    assert res.returncode == 0, res.stderr
    pruned = calls.is_file() and "rmi --all --force" in calls.read_text(encoding="utf-8")
    assert pruned is expect_prune
    assert ("removing cached container images" in res.stdout) is expect_prune
