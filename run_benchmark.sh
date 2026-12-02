#!/usr/bin/env bash
# Single entrypoint for the full OCR benchmark cloud lifecycle:
#   default: create/validate infra -> run benchmark -> destroy infra
#   flags:   --infra, --bench, --destroy, --trial (combinable; any flag scopes to selected phases)

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BENCH_BIN="${BENCH_BIN:-${ROOT_DIR}/bench}"
TRIAL_BIN="${TRIAL_BIN:-${ROOT_DIR}/infra/trial/flex_start_trial.sh}"
CONFIG_FILE="${ROOT_DIR}/.bench.local.yaml"
LOG_FILE="${ROOT_DIR}/.bench_work/logs/run_benchmark.log"

DO_INFRA=false DO_BENCH=false DO_DESTROY=false DO_TRIAL=false ANY_PHASE_FLAG=false
PROJECT="" REGION="" REGIONS="" ZONE="" TAG="main"
FORCE=false AUTO_YES=false DRY_RUN=false NO_LOG=false KEEP_INFRA_ON_ERROR=false
INFRA_ACTIVE=false BENCH_STARTED=false DESTROY_DONE=false LOGGING_ACTIVE=false

usage() {
  cat <<'EOF'
Usage: ./run_benchmark.sh [PHASE FLAGS] [OPTIONS]

Run the cloud OCR benchmark lifecycle from a single script.
When NO phase flag (--infra, --bench, --destroy, --trial) is given, the default
runs all three phases in order:
  1. Create or validate Terraform infrastructure (--infra)
  2. Run the benchmark pipeline (--bench)
  3. Destroy leftover VMs and Terraform infrastructure (--destroy)

Phase flags (combinable; passing one or more runs ONLY the selected phases):
  --infra                   Initialize config and create or validate Terraform infra
  --bench                   Validate infra exists and run prepare -> launch -> collect -> score -> report
  --destroy                 Stop leftover VMs, clear lock, and destroy Terraform infra
  --trial                   Run the 15-minute GPU Flex-Start trial (infra/trial/flex_start_trial.sh)

Options:
  --project ID              GCP project ID (passed to ./bench init and trial)
  --region REGION           Primary GCP region for working bucket & pricing (default: us-central1)
  --regions R1,R2,...       Comma-separated candidate GCP regions for multi-region failover
  --zone ZONE               Preferred first GCP zone (default: us-central1-b)
  --tag TAG                 Container image tag for ./bench lock-images (default: main)
  --force                   Re-run tests even if already finished
  --keep-infra-on-error     Skip automatic --destroy if --bench fails during a full run
  --log-file PATH           Save stdout/stderr to PATH (default: .bench_work/logs/run_benchmark.log)
  --no-log                  Disable automatic log file saving
  -y, --yes                 Skip interactive confirmation prompts
  --dry-run                 Print commands without executing cloud/Terraform mutations
  -h, --help                Show this help message and exit

Examples:
  ./run_benchmark.sh --project my-gcp-project
  ./run_benchmark.sh --project my-gcp-project --infra
  ./run_benchmark.sh --project my-gcp-project --bench
  ./run_benchmark.sh --project my-gcp-project --destroy
  ./run_benchmark.sh --project my-gcp-project --infra --trial --destroy
EOF
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    local opt="$1" val="" has_eq=false
    if [[ "$opt" == *=* ]]; then val="${opt#*=}"; opt="${opt%%=*}"; has_eq=true; fi
    case "$opt" in
      --infra)   DO_INFRA=true; ANY_PHASE_FLAG=true ;;
      --bench)   DO_BENCH=true; ANY_PHASE_FLAG=true ;;
      --destroy) DO_DESTROY=true; ANY_PHASE_FLAG=true ;;
      --trial)   DO_TRIAL=true; ANY_PHASE_FLAG=true ;;
      --project|--region|--regions|--zone|--tag|--log-file|--config)
        if [[ "$has_eq" == false ]]; then
          [[ $# -lt 2 ]] && { echo "Error: ${opt} requires a value" >&2; exit 2; }
          val="$2"; shift
        fi
        case "$opt" in
          --project)  PROJECT="$val" ;;
          --region)   REGION="$val" ;;
          --regions)  REGIONS="$val" ;;
          --zone)     ZONE="$val" ;;
          --tag)      TAG="$val" ;;
          --log-file) LOG_FILE="$val" ;;
          --config)   CONFIG_FILE="$val" ;;
        esac ;;
      --force)               FORCE=true ;;
      --keep-infra-on-error) KEEP_INFRA_ON_ERROR=true ;;
      --no-log)              NO_LOG=true ;;
      -y|--yes)              AUTO_YES=true ;;
      --dry-run)             DRY_RUN=true ;;
      -h|--help)             usage; exit 0 ;;
      *) echo "Error: unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
  done

  if [[ "$ANY_PHASE_FLAG" == false ]]; then
    DO_INFRA=true
    DO_BENCH=true
    DO_DESTROY=true
  fi
}

python_bin() {
  if [[ -x "${ROOT_DIR}/.venv/bin/python" ]]; then
    printf '%s\n' "${ROOT_DIR}/.venv/bin/python"
  else
    command -v python3
  fi
}

run_cmd() {
  if [[ "$DRY_RUN" == true ]]; then
    printf '[dry-run] '; printf '%q ' "$@"; printf '\n'
    return 0
  fi
  "$@"
}

bench_stage_flags() {
  local -n _out="$1"
  local stage="$2"
  _out=()
  [[ -n "$PROJECT" ]] && _out+=(--project "$PROJECT")
  [[ -n "$REGION" ]] && _out+=(--region "$REGION")
  if [[ -n "$REGIONS" ]]; then
    case "$stage" in
      init|infra|launch|down) _out+=(--regions "$REGIONS") ;;
    esac
  fi
  [[ -n "$ZONE" ]] && _out+=(--zone "$ZONE")
  [[ "$AUTO_YES" == true ]] && _out+=(--yes)
  return 0
}

setup_logging() {
  if [[ "$DRY_RUN" == true || "$NO_LOG" == true ]]; then return 0; fi
  mkdir -p "$(dirname "$LOG_FILE")"
  echo "[info] Saving run output to ${LOG_FILE}"
  exec > >(tee "$LOG_FILE") 2>&1
  LOGGING_ACTIVE=true
}

ensure_local_config() {
  local flags=()
  bench_stage_flags flags init
  if [[ "$DRY_RUN" == true ]]; then
    run_cmd "$BENCH_BIN" --config "$CONFIG_FILE" init "${flags[@]+"${flags[@]}"}"
    return 0
  fi
  if [[ ! -f "$CONFIG_FILE" || -n "$PROJECT" || -n "$REGION" || -n "$REGIONS" || -n "$ZONE" ]]; then
    echo "==> [infra] Initializing/updating local config (${CONFIG_FILE})"
    "$BENCH_BIN" --config "$CONFIG_FILE" init "${flags[@]+"${flags[@]}"}"
  fi
}

config_project_id() {
  if [[ -n "$PROJECT" ]]; then printf '%s\n' "$PROJECT"; return 0; fi
  if [[ ! -f "$CONFIG_FILE" ]]; then printf '\n'; return 0; fi
  "$(python_bin)" - "$CONFIG_FILE" <<'PY'
import sys
from pathlib import Path
from ocrbench.config import load_local_config
print(load_local_config(Path(sys.argv[1])).project_id)
PY
}

# Returns:
#   0 = Terraform outputs valid AND plan shows zero changes (already created & up to date)
#   2 = Infra missing or needs apply
#   1 = Unexpected error
check_infra_state() {
  local check_plan="${1:-true}"
  if [[ "$DRY_RUN" == true ]]; then
    echo "[dry-run] validate Terraform state/outputs in ${ROOT_DIR}/infra"
    return 2
  fi
  [[ -f "$CONFIG_FILE" ]] || return 2
  "$(python_bin)" - "$ROOT_DIR" "$CONFIG_FILE" "$check_plan" "$REGIONS" <<'PY'
import json, subprocess, sys
from pathlib import Path
from ocrbench.cloud.setup import build_tf_vars
from ocrbench.cloud.subprocess_client import _tf_var_args
from ocrbench.config import load_local_config

repo_root = Path(sys.argv[1])
cfg = load_local_config(Path(sys.argv[2]))
check_plan = sys.argv[3] == "true"
regions_opt = sys.argv[4]
infra_dir = repo_root / "infra"

if not cfg.project_id or not cfg.state_bucket:
    sys.exit(2)

init_cmd = [
    "terraform", f"-chdir={infra_dir}", "init", "-input=false", "-reconfigure",
    f"-backend-config=bucket={cfg.state_bucket}", "-backend-config=prefix=ocrbench/infra",
]
if subprocess.run(init_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
    sys.exit(2)

out_proc = subprocess.run(
    ["terraform", f"-chdir={infra_dir}", "output", "-json"], capture_output=True, text=True
)
if out_proc.returncode != 0:
    sys.exit(2)
try:
    raw = json.loads(out_proc.stdout or "{}")
except json.JSONDecodeError:
    sys.exit(2)
vals = {k: (v["value"] if isinstance(v, dict) and "value" in v else v) for k, v in raw.items()}
if not (vals.get("network_name") and vals.get("working_bucket_name") and vals.get("instance_templates")):
    sys.exit(2)

if not check_plan:
    sys.exit(0)

opts = {"regions": regions_opt} if regions_opt else {}
tf_vars = build_tf_vars(cfg, opts)
plan_cmd = [
    "terraform", f"-chdir={infra_dir}", "plan", "-detailed-exitcode", "-input=false",
    *_tf_var_args(tf_vars),
]
plan_proc = subprocess.run(plan_cmd, capture_output=True, text=True)
if plan_proc.returncode == 0:
    sys.exit(0)
if plan_proc.returncode == 2:
    sys.exit(2)
detail = (plan_proc.stderr or plan_proc.stdout or "").strip()
if detail:
    print(detail, file=sys.stderr)
sys.exit(1)
PY
}

phase_infra() {
  ensure_local_config
  local state_rc=0
  check_infra_state true || state_rc=$?
  if [[ "$state_rc" -eq 0 ]]; then
    echo "==> [infra] Terraform infrastructure is already created and up to date; skipping apply."
    INFRA_ACTIVE=true
    return 0
  fi
  if [[ "$state_rc" -eq 1 ]]; then
    echo "Error: Terraform plan check failed; inspect credentials/config and retry." >&2
    return 1
  fi
  echo "==> [infra] Applying Terraform infrastructure..."
  local flags=()
  bench_stage_flags flags infra
  run_cmd "$BENCH_BIN" --config "$CONFIG_FILE" infra "${flags[@]+"${flags[@]}"}"
  INFRA_ACTIVE=true
}

validate_infra_ready() {
  if [[ "$DRY_RUN" == true ]]; then
    echo "[dry-run] validate existing Terraform infra before running benchmark"
    return 0
  fi
  local state_rc=0
  check_infra_state false || state_rc=$?
  if [[ "$state_rc" -ne 0 ]]; then
    echo "Error: Terraform infrastructure is not created or incomplete." >&2
    echo "Run './run_benchmark.sh --infra' first (or omit --bench to run infra + bench + destroy)." >&2
    return 1
  fi
  echo "==> [bench] Verified existing Terraform infrastructure."
}

images_locked_ok() {
  [[ "$DRY_RUN" == true ]] && return 1
  "$(python_bin)" - "$ROOT_DIR" <<'PY'
import sys
from pathlib import Path
from ocrbench.images import load_images_lock
from ocrbench.manifests import load_all_models, load_all_scorers

root = Path(sys.argv[1])
lock = load_images_lock(root / "images.lock.yaml")
models = load_all_models(root / "models", include_disabled=False)
scorers = load_all_scorers(root / "scorers")
for mid, m in models.items():
    if (m.path is None or (m.path.parent / "Containerfile").is_file()) and mid not in lock.models:
        sys.exit(1)
for sid, s in scorers.items():
    if (s.path is None or (s.path.parent / "Containerfile").is_file()) and sid not in lock.scorers:
        sys.exit(1)
sys.exit(0)
PY
}

phase_trial() {
  local proj
  proj="$(config_project_id)"
  if [[ -z "$proj" ]]; then
    echo "Error: --project is required for --trial (or configure .bench.local.yaml via --infra)." >&2
    return 1
  fi
  echo "==> [trial] Running GPU Flex-Start trial on project '${proj}'..."
  local args=(--project "$proj" --no-log)
  [[ -n "$ZONE" ]] && args+=(--zone "$ZONE")
  [[ "$AUTO_YES" == true ]] && args+=(--yes)
  [[ "$DRY_RUN" == true ]] && args+=(--dry-run)
  run_cmd "$TRIAL_BIN" "${args[@]}"
}

phase_bench() {
  if [[ "$DO_INFRA" != true ]]; then
    validate_infra_ready
  fi
  local flags=() extra=()
  [[ "$FORCE" == true ]] && extra+=(--force)

  if ! images_locked_ok; then
    echo "==> [bench] Locking container image digests (tag=${TAG})..."
    bench_stage_flags flags lock-images
    run_cmd "$BENCH_BIN" --config "$CONFIG_FILE" lock-images --tag "$TAG" "${flags[@]+"${flags[@]}"}"
  else
    echo "==> [bench] images.lock.yaml already covers all enabled models and scorers."
  fi

  BENCH_STARTED=true
  echo "==> [bench] Preparing datasets..."
  bench_stage_flags flags prepare
  run_cmd "$BENCH_BIN" --config "$CONFIG_FILE" prepare "${flags[@]+"${flags[@]}"}" "${extra[@]+"${extra[@]}"}"
  echo "==> [bench] Launching cloud benchmark VMs..."
  bench_stage_flags flags launch
  run_cmd "$BENCH_BIN" --config "$CONFIG_FILE" launch "${flags[@]+"${flags[@]}"}" "${extra[@]+"${extra[@]}"}"
  echo "==> [bench] Collecting results..."
  bench_stage_flags flags collect
  run_cmd "$BENCH_BIN" --config "$CONFIG_FILE" collect "${flags[@]+"${flags[@]}"}" "${extra[@]+"${extra[@]}"}"
  echo "==> [bench] Scoring outputs locally..."
  bench_stage_flags flags score
  run_cmd "$BENCH_BIN" --config "$CONFIG_FILE" score "${flags[@]+"${flags[@]}"}" "${extra[@]+"${extra[@]}"}"
  echo "==> [bench] Building report and GitHub Pages site..."
  run_cmd "$BENCH_BIN" --config "$CONFIG_FILE" report
}

phase_destroy() {
  [[ "$DESTROY_DONE" == true ]] && return 0
  DESTROY_DONE=true
  local flags=()
  bench_stage_flags flags down
  echo "==> [destroy] Stopping leftover VMs and destroying Terraform infrastructure..."
  run_cmd "$BENCH_BIN" --config "$CONFIG_FILE" down --destroy-infra "${flags[@]+"${flags[@]}"}"
}

on_exit() {
  local rc=$?
  if [[ "$rc" -ne 0 && "$DO_DESTROY" == true && "$DESTROY_DONE" == false && "$DRY_RUN" != true ]]; then
    if [[ "$KEEP_INFRA_ON_ERROR" == true ]]; then
      echo "[warn] Leaving infrastructure up (--keep-infra-on-error) after exit code ${rc}." >&2
    elif [[ "$INFRA_ACTIVE" == true || "$BENCH_STARTED" == true ]]; then
      if [[ "$BENCH_STARTED" == true ]]; then
        echo "[warn] Benchmark exited with code ${rc}; running best-effort collect before destroy..." >&2
        local flags=()
        bench_stage_flags flags collect
        "$BENCH_BIN" --config "$CONFIG_FILE" collect "${flags[@]+"${flags[@]}"}" || true
      fi
      echo "[warn] Running automatic teardown (--destroy) before exiting..." >&2
      phase_destroy || echo "[warn] Automatic teardown encountered an error." >&2
    fi
  fi
  if [[ "$LOGGING_ACTIVE" == true ]]; then
    sleep 0.1
    sync
  fi
  exit "$rc"
}

main() {
  parse_args "$@"
  setup_logging
  trap on_exit EXIT

  echo "=== OCR Benchmark Runner ==="
  echo "Phases: infra=${DO_INFRA} trial=${DO_TRIAL} bench=${DO_BENCH} destroy=${DO_DESTROY}"

  if [[ "$DO_INFRA" == true ]]; then phase_infra; fi
  if [[ "$DO_TRIAL" == true ]]; then phase_trial; fi
  if [[ "$DO_BENCH" == true ]]; then phase_bench; fi
  if [[ "$DO_DESTROY" == true ]]; then phase_destroy; fi

  echo "=== OCR Benchmark Runner complete ==="
}

main "$@"
