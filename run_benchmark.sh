#!/usr/bin/env bash
# Single entrypoint for the full OCR benchmark cloud lifecycle:
#   default: create/validate infra -> run benchmark -> destroy infra
#   flags:   --infra, --bench, --destroy, --trial (combinable; any flag scopes to selected phases)

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BENCH_BIN="${BENCH_BIN:-${ROOT_DIR}/bench}"
TRIAL_BIN="${TRIAL_BIN:-${ROOT_DIR}/infra/trial/flex_start_trial.sh}"
VERIFY_BIN="${VERIFY_BIN:-${ROOT_DIR}/infra/scripts/verify_cleanup.sh}"
CONFIG_FILE="${ROOT_DIR}/.bench.local.yaml"
LOG_FILE="${ROOT_DIR}/.bench_work/logs/run_benchmark.log"
TRIAL_RESULT_TIMEOUT="${TRIAL_RESULT_TIMEOUT:-0}"  # 0 = no timeout; wait until result or VM termination
TRIAL_POLL_SECONDS="${TRIAL_POLL_SECONDS:-20}"

DO_INFRA=false DO_BENCH=false DO_DESTROY=false DO_TRIAL=false DO_VERIFY=false ANY_PHASE_FLAG=false
PROJECT="" REGION="" REGIONS="" ZONE="" TAG="main" WAVE="" MAX_SPEND="" MAX_VMS=""
MODELS=() DATASETS=() KINDS=()
FORCE=false AUTO_YES=false DRY_RUN=false NO_LOG=false KEEP_INFRA_ON_ERROR=false VERBOSE=false
INFRA_ACTIVE=false BENCH_STARTED=false DESTROY_DONE=false LOGGING_ACTIVE=false TRIAL_RC=0

usage() {
  cat <<'EOF'
Usage: ./run_benchmark.sh [PHASE FLAGS] [OPTIONS]

Runs the cloud OCR benchmark lifecycle. With NO phase flag, all three phases run in order:
  1. create or validate the Terraform infrastructure     (--infra)
  2. run the benchmark pipeline                           (--bench)
  3. delete leftover VMs and destroy the infrastructure   (--destroy)

Phase flags (combinable; with any of them, ONLY the selected phases run):
  --infra                   Write the local config and create or validate the Terraform infra
  --bench                   Check the infra exists, then prepare -> launch -> collect -> score -> report
  --destroy                 Delete leftover VMs, clear the run lock, destroy infra, and verify cleanup
  --verify                  Read-only check that 0 leftover ocrbench GCP resources remain
  --trial                   GPU Flex-start trial: start the two trial VMs, wait for their GPU check, delete them

Benchmark scope (default: every pending test of every enabled model and dataset):
  --model ID                Only this model (repeatable)
  --dataset ID              Only this dataset (repeatable)
  --kind KIND               Only this test kind: accuracy, speed or probe (repeatable)
  --wave N                  Only this benchmark wave (1 or 2)
  --max-spend-usd USD       Spending limit compared with the estimated cost (default: 1000)
  --max-vms N               Machines running at the same time, 1 to 8 (default: 4)

Options:
  --project ID              GCP project ID
  --region REGION           Primary GCP region for the working bucket and prices (default: us-central1)
  --regions R1,R2,...       Candidate GCP regions for multi-region failover
  --zone ZONE               Preferred first GCP zone (default: us-central1-b)
  --tag TAG                 Container image tag for lock-images (default: main)
  --force                   Re-run tests even if already finished
  --keep-infra-on-error     Do not destroy the infra automatically when a phase fails
  --log-file PATH           Save the output to PATH (default: .bench_work/logs/run_benchmark.log)
  --no-log                  Do not save the output to a log file
  -v, --verbose             Show full Terraform output on screen (default: summary only)
  -y, --yes                 Skip confirmation prompts
  --dry-run                 Print the commands without running them
  -h, --help                Show this help message and exit

Examples:
  ./run_benchmark.sh --project my-gcp-project --infra --trial --destroy
  ./run_benchmark.sh --project my-gcp-project --model tesseract --dataset sample --kind accuracy
  ./run_benchmark.sh --project my-gcp-project --wave 1

Environment:
  Auto-loads .env from the repository root when present (see .env.example for HF_TOKEN
  and optional GCP_PROJECT/GCP_REGION/GCP_REGIONS/GCP_ZONE defaults). Existing shell
  variables and CLI flags always take precedence. Set OCRBENCH_ENV_FILE="" to disable.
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
      --verify)  DO_VERIFY=true; ANY_PHASE_FLAG=true ;;
      --trial)   DO_TRIAL=true; ANY_PHASE_FLAG=true ;;
      --project|--region|--regions|--zone|--tag|--log-file|--config|--model|--dataset|--kind|--wave|--max-spend-usd|--max-vms)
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
          --model)    MODELS+=("$val") ;;
          --dataset)  DATASETS+=("$val") ;;
          --kind)     KINDS+=("$val") ;;
          --wave)     WAVE="$val" ;;
          --max-spend-usd) MAX_SPEND="$val" ;;
          --max-vms)  MAX_VMS="$val" ;;
          --log-file) [[ "$val" != /* ]] && val="${PWD}/${val}"; LOG_FILE="$val" ;;
          --config)   [[ "$val" != /* ]] && val="${PWD}/${val}"; CONFIG_FILE="$val" ;;
        esac ;;
      --force)               FORCE=true ;;
      --keep-infra-on-error) KEEP_INFRA_ON_ERROR=true ;;
      --no-log)              NO_LOG=true ;;
      -v|--verbose)          VERBOSE=true ;;
      -y|--yes)              AUTO_YES=true ;;
      --dry-run)             DRY_RUN=true ;;
      -h|--help)             usage; exit 0 ;;
      *) echo "Error: unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
  done
  if [[ "$ANY_PHASE_FLAG" == false ]]; then DO_INFRA=true; DO_BENCH=true; DO_DESTROY=true; fi
}

python_bin() {
  if [[ -x "${ROOT_DIR}/.venv/bin/python" ]]; then printf '%s\n' "${ROOT_DIR}/.venv/bin/python"; else command -v python3; fi
}

load_dotenv_file() {
  local _dotenv_file=""
  if [[ -n "${OCRBENCH_ENV_FILE+x}" ]]; then
    _dotenv_file="$OCRBENCH_ENV_FILE"
    if [[ -n "$_dotenv_file" && "$_dotenv_file" != /* ]]; then
      _dotenv_file="${PWD}/${_dotenv_file}"
      OCRBENCH_ENV_FILE="$_dotenv_file"
      export OCRBENCH_ENV_FILE
    fi
  else
    _dotenv_file="${ROOT_DIR}/.env"
  fi
  [[ -n "$_dotenv_file" && -f "$_dotenv_file" ]] || return 0
  local _dotenv_line _dotenv_key _dotenv_val
  while IFS= read -r _dotenv_line || [[ -n "$_dotenv_line" ]]; do
    _dotenv_line="${_dotenv_line%$'\r'}"
    _dotenv_line="${_dotenv_line#"${_dotenv_line%%[![:space:]]*}"}"
    [[ -z "$_dotenv_line" || "$_dotenv_line" == \#* ]] && continue
    if [[ "$_dotenv_line" == export[[:space:]]* ]]; then
      _dotenv_line="${_dotenv_line#export}"
      _dotenv_line="${_dotenv_line#"${_dotenv_line%%[![:space:]]*}"}"
    fi
    [[ "$_dotenv_line" == *=* ]] || continue
    _dotenv_key="${_dotenv_line%%=*}"
    _dotenv_val="${_dotenv_line#*=}"
    _dotenv_key="${_dotenv_key%"${_dotenv_key##*[![:space:]]}"}"
    [[ "$_dotenv_key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    _dotenv_val="${_dotenv_val#"${_dotenv_val%%[![:space:]]*}"}"
    _dotenv_val="${_dotenv_val%"${_dotenv_val##*[![:space:]]}"}"
    if [[ "${#_dotenv_val}" -ge 2 && "${_dotenv_val:0:1}" == '"' && "${_dotenv_val: -1}" == '"' ]]; then
      _dotenv_val="${_dotenv_val:1:${#_dotenv_val}-2}"
    elif [[ "${#_dotenv_val}" -ge 2 && "${_dotenv_val:0:1}" == "'" && "${_dotenv_val: -1}" == "'" ]]; then
      _dotenv_val="${_dotenv_val:1:${#_dotenv_val}-2}"
    elif [[ "$_dotenv_val" == \#* ]]; then
      _dotenv_val=""
    elif [[ "$_dotenv_val" =~ ^(.*[^[:space:]])[[:space:]]+#.*$ ]]; then
      _dotenv_val="${BASH_REMATCH[1]}"
      _dotenv_val="${_dotenv_val%"${_dotenv_val##*[![:space:]]}"}"
    fi
    [[ -z "$_dotenv_val" ]] && continue
    if [[ -z "${!_dotenv_key:-}" ]]; then
      printf -v "$_dotenv_key" '%s' "$_dotenv_val"
      export "$_dotenv_key"
    fi
  done < "$_dotenv_file"
}

# PATH without the directories that cannot be read at this moment. A directory on a network
# mount can stop answering during a long run; `env` then gives up before it reaches bash, and
# no stage started after that moment (collect, score, report, teardown) would start.
reachable_path() {
  local entry kept="" sep=""
  local -a entries=()
  IFS=':' read -r -a entries <<< "$PATH"
  for entry in "${entries[@]+"${entries[@]}"}"; do
    if [[ -z "$entry" || -d "$entry" ]]; then kept+="${sep}${entry}"; sep=":"; fi
  done
  printf '%s' "${kept:-$PATH}"
}

run_cmd() {
  if [[ "$DRY_RUN" == true ]]; then printf '[dry-run] '; printf '%q ' "$@"; printf '\n'; return 0; fi
  PATH="$(reachable_path)" "$@"
}

# Flags accepted by each ./bench stage (project/region/zone/yes everywhere; scope flags where supported).
bench_stage_flags() {
  local -n _out="$1"
  local stage="$2" item
  _out=()
  [[ -n "$PROJECT" ]] && _out+=(--project "$PROJECT")
  [[ -n "$REGION" ]] && _out+=(--region "$REGION")
  if [[ -n "$REGIONS" ]]; then
    case "$stage" in init|infra|launch|down) _out+=(--regions "$REGIONS") ;; esac
  fi
  [[ -n "$ZONE" ]] && _out+=(--zone "$ZONE")
  if [[ "$stage" == prepare || "$stage" == launch ]]; then
    [[ -n "$WAVE" ]] && _out+=(--wave "$WAVE")
    for item in "${DATASETS[@]+"${DATASETS[@]}"}"; do _out+=(--dataset "$item"); done
  fi
  if [[ "$stage" == launch ]]; then
    for item in "${MODELS[@]+"${MODELS[@]}"}"; do _out+=(--model "$item"); done
    for item in "${KINDS[@]+"${KINDS[@]}"}"; do _out+=(--kind "$item"); done
    [[ -n "$MAX_SPEND" ]] && _out+=(--max-spend-usd "$MAX_SPEND")
    [[ -n "$MAX_VMS" ]] && _out+=(--max-vms "$MAX_VMS")
  fi
  if [[ "$VERBOSE" == true ]]; then
    case "$stage" in infra|down) _out+=(--verbose) ;; esac
  fi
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
    PATH="$(reachable_path)" "$BENCH_BIN" --config "$CONFIG_FILE" init "${flags[@]+"${flags[@]}"}"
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
  INFRA_ACTIVE=true  # set before the apply: a half-applied infra is torn down too when --destroy is selected
  run_cmd "$BENCH_BIN" --config "$CONFIG_FILE" infra "${flags[@]+"${flags[@]}"}"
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

# Runs before any cloud resource is created: needs only the container registry.
lock_images_if_needed() {
  local flags=()
  if images_locked_ok; then
    echo "==> [bench] images.lock.yaml already covers all enabled models and scorers."
    return 0
  fi
  echo "==> [bench] Locking container image digests (tag=${TAG})..."
  bench_stage_flags flags lock-images
  run_cmd "$BENCH_BIN" --config "$CONFIG_FILE" lock-images --tag "$TAG" "${flags[@]+"${flags[@]}"}"
}

list_trial_vms() {
  gcloud compute instances list --project="$1" --filter="labels.ocrbench-trial=true" \
    --format="value(name,zone.basename())" 2>/dev/null
}

# Polls serial port 1 of every trial VM until each printed its GPU check line, disappeared,
# or (when TRIAL_RESULT_TIMEOUT > 0) the optional timeout passed.
wait_trial_result() {
  local proj="$1" deadline=0
  local vms name zone line seen="" all="" ok=0 bad=0 pending=0 total=0
  local serial_dir out_file err_file last_prog_file prog prev_prog err_msg
  serial_dir="$(mktemp -d "${TMPDIR:-/tmp}/ocrbench-trial-serial.XXXXXX")"
  if (( TRIAL_RESULT_TIMEOUT > 0 )); then
    deadline=$((SECONDS + TRIAL_RESULT_TIMEOUT))
    echo "==> [trial] Waiting up to ${TRIAL_RESULT_TIMEOUT}s for the GPU check of each trial VM (serial port 1)..."
  else
    echo "==> [trial] Waiting (no timeout) for the GPU check of each trial VM (serial port 1)..."
  fi
  while :; do
    pending=0
    if vms="$(list_trial_vms "$proj")"; then
      while read -r name zone; do
        [[ -z "$name" ]] && continue
        [[ " $all " == *" $name "* ]] || all+=" $name"
        [[ " $seen " == *" $name "* ]] && continue
        out_file="${serial_dir}/${name}.out"
        err_file="${serial_dir}/${name}.err"
        last_prog_file="${serial_dir}/${name}.prog"
        if gcloud compute instances get-serial-port-output "$name" --project="$proj" --zone="$zone" --port=1 >"$out_file" 2>"$err_file"; then
          if [[ "$NO_LOG" != true ]]; then
            mkdir -p "$(dirname "$LOG_FILE")"
            cp "$out_file" "$(dirname "$LOG_FILE")/${name}-serial.log" 2>/dev/null || true
          fi
          prog="$(grep -aEo '\[ocrbench-trial\].*' "$out_file" | tr -d '\r' | tail -n 1 || true)"
          prev_prog="$(cat "$last_prog_file" 2>/dev/null || true)"
          if [[ -n "$prog" && "$prog" != "$prev_prog" ]]; then
            echo "[trial] ${name} (${zone}): ${prog}"
            printf '%s\n' "$prog" > "$last_prog_file"
          fi
          line="$(grep -aEo 'OCRBENCH_GPU_CHECK_(OK|FAIL)[^=]*' "$out_file" | tail -n 1 || true)"
          if [[ -z "$line" ]]; then pending=$((pending + 1)); continue; fi
          echo "[trial] ${name} (${zone}): ${line}"
          seen+=" $name"
          if [[ "$line" == OCRBENCH_GPU_CHECK_OK* ]]; then
            ok=$((ok + 1))
          else
            bad=$((bad + 1))
            echo "--- [trial] Last 40 serial lines from ${name} (${zone}) ---"
            tail -n 40 "$out_file" | tr -d '\r' || true
            echo "--- [trial] End serial tail for ${name} ---"
          fi
        else
          err_msg="$(head -n 3 "$err_file" | tr '\n' ' ' | xargs || true)"
          echo "[trial][warn] get-serial-port-output failed for ${name} (${zone}): ${err_msg}" >&2
          pending=$((pending + 1))
        fi
      done <<< "$vms"
    else
      pending=1
    fi
    if (( pending == 0 )); then break; fi
    if (( TRIAL_RESULT_TIMEOUT > 0 && SECONDS >= deadline )); then break; fi
    sleep "$TRIAL_POLL_SECONDS"
  done
  for name in $all; do
    [[ " $seen " == *" $name "* ]] && continue
    out_file="${serial_dir}/${name}.out"
    if [[ -s "$out_file" ]]; then
      echo "--- [trial] Last 60 serial lines from ${name} (no GPU check result) ---"
      tail -n 60 "$out_file" | tr -d '\r' || true
      echo "--- [trial] End serial tail for ${name} ---"
    else
      echo "[trial][warn] No serial port 1 output was captured for ${name}." >&2
    fi
  done
  rm -rf "$serial_dir"
  total="$(wc -w <<< "$all")"
  echo "[trial] GPU check: ${ok} OK, ${bad} failed, $((total - ok - bad)) without a result (${total} trial VM(s) seen)."
  (( total > 0 && ok == total ))
}

delete_trial_vms() {
  local proj="$1" vms name zone
  vms="$(list_trial_vms "$proj" || true)"
  while read -r name zone; do
    [[ -z "$name" ]] && continue
    echo "==> [trial] Deleting trial VM ${name} (${zone})..."
    gcloud compute instances delete "$name" --project="$proj" --zone="$zone" --quiet >/dev/null 2>&1 \
      || echo "[warn] Could not delete ${name}; it deletes itself when its 15 minutes are over." >&2
  done <<< "$vms"
}

# Run each GPU trial shape sequentially (provision in loop across all available regions ->
# wait for serial port 1 GPU check -> delete VM immediately) so VM #1 never expires while
# VM #2 is searching for capacity.
phase_trial() {
  local proj rc=0 shape shape_rc
  proj="$(config_project_id)"
  if [[ -z "$proj" ]]; then
    echo "Error: --project is required for --trial (or configure .bench.local.yaml / .env)." >&2
    return 1
  fi
  local base_args=(--project "$proj" --no-log)
  [[ "$AUTO_YES" == true ]] && base_args+=(--yes)
  [[ "$DRY_RUN" == true ]] && base_args+=(--dry-run)

  for shape in l4 large; do
    echo "==> [trial] Running GPU Flex-Start trial (${shape}) on project '${proj}'..."
    shape_rc=0
    run_cmd "$TRIAL_BIN" --shape "$shape" "${base_args[@]}" || shape_rc=$?
    if [[ "$DRY_RUN" == true ]]; then
      echo "[dry-run] wait for the GPU check line of ${shape} on serial port 1 (no timeout), then delete the trial VM"
      continue
    fi
    if [[ "$shape_rc" -ne 0 ]]; then
      echo "[warn] The ${shape} trial script exited with code ${shape_rc}; checking any started VM." >&2
      rc=1
    fi
    wait_trial_result "$proj" || rc=1
    delete_trial_vms "$proj"
  done
  return "$rc"
}

phase_bench() {
  if [[ "$DO_INFRA" != true ]]; then validate_infra_ready; fi
  local flags=() extra=()
  [[ "$FORCE" == true ]] && extra+=(--force)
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

phase_verify() {
  local proj="" args=(--config "$CONFIG_FILE")
  proj="$(config_project_id)"
  [[ -n "$proj" ]] && args+=(--project "$proj")
  [[ "$DRY_RUN" == true ]] && args+=(--dry-run)
  echo "==> [verify] Checking GCP project for leftover ocrbench resources..."
  run_cmd "$VERIFY_BIN" "${args[@]}"
}

phase_destroy() {
  [[ "$DESTROY_DONE" == true ]] && return 0
  DESTROY_DONE=true
  local flags=()
  bench_stage_flags flags down
  echo "==> [destroy] Stopping leftover VMs and destroying Terraform infrastructure..."
  run_cmd "$BENCH_BIN" --config "$CONFIG_FILE" down --destroy-infra "${flags[@]+"${flags[@]}"}"
  phase_verify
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
        if ! PATH="$(reachable_path)" "$BENCH_BIN" --config "$CONFIG_FILE" collect \
          "${flags[@]+"${flags[@]}"}"; then
          echo "[warn] Best-effort collect failed; skipping automatic --destroy so the working bucket is not deleted before results are collected." >&2
          echo "[warn] Re-authenticate if needed, then run: ./bench collect --yes && ./run_benchmark.sh --destroy --yes" >&2
          if [[ "$LOGGING_ACTIVE" == true ]]; then sleep 0.1; sync; fi
          exit "$rc"
        fi
      fi
      echo "[warn] Running automatic teardown (--destroy) before exiting..." >&2
      phase_destroy || echo "[warn] Automatic teardown encountered an error." >&2
    fi
  fi
  if [[ "$LOGGING_ACTIVE" == true ]]; then sleep 0.1; sync; fi
  exit "$rc"
}

main() {
  parse_args "$@"
  load_dotenv_file
  PROJECT="${PROJECT:-${GCP_PROJECT:-}}"
  REGION="${REGION:-${GCP_REGION:-}}"
  REGIONS="${REGIONS:-${GCP_REGIONS:-}}"
  ZONE="${ZONE:-${GCP_ZONE:-}}"
  cd "$ROOT_DIR"
  setup_logging
  trap on_exit EXIT

  echo "=== OCR Benchmark Runner ==="
  echo "Phases: infra=${DO_INFRA} trial=${DO_TRIAL} bench=${DO_BENCH} destroy=${DO_DESTROY}"

  if [[ "$DO_BENCH" == true ]]; then lock_images_if_needed; fi
  if [[ "$DO_INFRA" == true ]]; then phase_infra; fi
  if [[ "$DO_TRIAL" == true ]]; then phase_trial || TRIAL_RC=$?; fi
  if [[ "$DO_BENCH" == true && "$TRIAL_RC" -eq 0 ]]; then phase_bench; fi
  if [[ "$DO_DESTROY" == true ]]; then phase_destroy; fi
  if [[ "$DO_VERIFY" == true && "$DO_DESTROY" != true ]]; then phase_verify; fi
  if [[ "$TRIAL_RC" -ne 0 ]]; then
    echo "[warn] The GPU trial did not pass (see the [trial] lines above)." >&2
    exit "$TRIAL_RC"
  fi
  echo "=== OCR Benchmark Runner complete ==="
}

main "$@"
