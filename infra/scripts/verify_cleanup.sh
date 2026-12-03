#!/usr/bin/env bash
# Read-only post-run validator for GCP benchmark cleanup.
# Verifies that 0 ephemeral/billable ocrbench resources remain in the target
# GCP project (VMs, disks, routers/NATs, templates, VPC, subnets, firewalls,
# working bucket, static IPs, secrets, service accounts), while allowing the
# persistent Terraform state bucket (*-tfstate).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CONFIG_FILE="${ROOT_DIR}/.bench.local.yaml"
PROJECT=""
PREFIX="ocrbench"
STATE_BUCKET=""
DRY_RUN=false

usage() {
  cat <<'EOF'
Usage: ./infra/scripts/verify_cleanup.sh [OPTIONS]

Read-only verification that no leftover ocrbench GCP resources remain after
teardown (--destroy). Exits 0 when clean, 1 if any leftover resource is found
or a gcloud check fails.

Options:
  --project ID      GCP project ID (defaults to GCP_PROJECT from .env or .bench.local.yaml)
  --prefix NAME     Resource prefix to check (default: ocrbench)
  --config PATH     Path to local config YAML (default: .bench.local.yaml)
  --dry-run         Print the read-only gcloud checks without executing them
  -h, --help        Show this help message and exit

Environment:
  Auto-loads .env from the repository root when present (OCRBENCH_ENV_FILE="" disables).
EOF
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    local opt="$1" val="" has_eq=false
    if [[ "$opt" == *=* ]]; then val="${opt#*=}"; opt="${opt%%=*}"; has_eq=true; fi
    case "$opt" in
      --project|--prefix|--config)
        if [[ "$has_eq" == false ]]; then
          [[ $# -lt 2 ]] && { echo "Error: ${opt} requires a value" >&2; exit 2; }
          val="$2"; shift
        fi
        case "$opt" in
          --project) PROJECT="$val" ;;
          --prefix)  PREFIX="$val" ;;
          --config)  [[ "$val" != /* ]] && val="${PWD}/${val}"; CONFIG_FILE="$val" ;;
        esac ;;
      --dry-run) DRY_RUN=true ;;
      -h|--help) usage; exit 0 ;;
      *) echo "Error: unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
  done
}

load_dotenv_file() {
  local _dotenv_file=""
  if [[ -n "${OCRBENCH_ENV_FILE+x}" ]]; then
    _dotenv_file="$OCRBENCH_ENV_FILE"
    if [[ -n "$_dotenv_file" && "$_dotenv_file" != /* ]]; then
      _dotenv_file="${PWD}/${_dotenv_file}"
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

python_bin() {
  if [[ -x "${ROOT_DIR}/.venv/bin/python" ]]; then printf '%s\n' "${ROOT_DIR}/.venv/bin/python"; else command -v python3; fi
}

resolve_project_and_state_bucket() {
  PROJECT="${PROJECT:-${GCP_PROJECT:-}}"
  if [[ -f "$CONFIG_FILE" ]]; then
    local cfg_vals=""
    cfg_vals="$("$(python_bin)" - "$CONFIG_FILE" <<'PY' 2>/dev/null || true
import sys
from pathlib import Path
from ocrbench.config import load_local_config
cfg = load_local_config(Path(sys.argv[1]))
print(cfg.project_id)
print(cfg.state_bucket)
PY
    )"
    local cfg_proj cfg_state
    cfg_proj="$(sed -n '1p' <<<"$cfg_vals")"
    cfg_state="$(sed -n '2p' <<<"$cfg_vals")"
    PROJECT="${PROJECT:-$cfg_proj}"
    STATE_BUCKET="${STATE_BUCKET:-$cfg_state}"
  fi
  if [[ -z "$PROJECT" ]]; then
    echo "Error: --project is required (or set GCP_PROJECT in .env / project_id in .bench.local.yaml)." >&2
    exit 2
  fi
  STATE_BUCKET="${STATE_BUCKET:-${PROJECT}-${PREFIX}-tfstate}"
}

FAILURES=0
ERRORS=0
CHECKED=0

# Runs a read-only gcloud list command and verifies 0 lines match $filter_re (empty = all non-empty lines).
check_zero() {
  local label="$1" filter_re="$2"
  shift 2
  CHECKED=$((CHECKED + 1))
  if [[ "$DRY_RUN" == true ]]; then
    printf '[dry-run] check %-24s: ' "$label"
    printf '%q ' "$@"
    printf '\n'
    return 0
  fi
  local out_file err_file matched=() line
  out_file="$(mktemp "${TMPDIR:-/tmp}/ocrbench-verify.XXXXXX.out")"
  err_file="$(mktemp "${TMPDIR:-/tmp}/ocrbench-verify.XXXXXX.err")"
  if ! "$@" >"$out_file" 2>"$err_file"; then
    local err_msg
    err_msg="$(head -n 3 "$err_file" | tr '\n' ' ' | xargs || true)"
    printf '[ERROR] %-24s query failed: %s\n' "$label" "$err_msg" >&2
    ERRORS=$((ERRORS + 1))
    rm -f "$out_file" "$err_file"
    return 0
  fi
  while IFS= read -r line; do
    [[ -z "$line" ]] && continue
    if [[ -z "$filter_re" || "$line" =~ $filter_re ]]; then
      matched+=("$line")
    fi
  done < "$out_file"
  rm -f "$out_file" "$err_file"
  if [[ ${#matched[@]} -eq 0 ]]; then
    printf '[PASS]  %-24s 0 leftover\n' "$label"
  else
    printf '[FAIL]  %-24s %d leftover resource(s):\n' "$label" "${#matched[@]}" >&2
    for line in "${matched[@]}"; do
      printf '        - %s\n' "$line" >&2
    done
    FAILURES=$((FAILURES + 1))
  fi
}

check_buckets() {
  CHECKED=$((CHECKED + 1))
  local cmd=(gcloud storage buckets list --project="$PROJECT" --format="value(name)")
  if [[ "$DRY_RUN" == true ]]; then
    printf '[dry-run] check %-24s: ' "GCS working buckets"
    printf '%q ' "${cmd[@]}"
    printf '\n'
    return 0
  fi
  local out_file err_file leftover=() state_kept=() line
  out_file="$(mktemp "${TMPDIR:-/tmp}/ocrbench-verify.XXXXXX.out")"
  err_file="$(mktemp "${TMPDIR:-/tmp}/ocrbench-verify.XXXXXX.err")"
  if ! "${cmd[@]}" >"$out_file" 2>"$err_file"; then
    local err_msg
    err_msg="$(head -n 3 "$err_file" | tr '\n' ' ' | xargs || true)"
    printf '[ERROR] %-24s query failed: %s\n' "GCS working buckets" "$err_msg" >&2
    ERRORS=$((ERRORS + 1))
    rm -f "$out_file" "$err_file"
    return 0
  fi
  while IFS= read -r line; do
    [[ -z "$line" ]] && continue
    [[ "$line" == *"$PREFIX"* ]] || continue
    if [[ "$line" == "$STATE_BUCKET" || "$line" == *"-${PREFIX}-tfstate" ]]; then
      state_kept+=("$line")
    else
      leftover+=("$line")
    fi
  done < "$out_file"
  rm -f "$out_file" "$err_file"
  if [[ ${#leftover[@]} -eq 0 ]]; then
    if [[ ${#state_kept[@]} -gt 0 ]]; then
      printf '[PASS]  %-24s 0 leftover (persistent tfstate kept: %s)\n' \
        "GCS working buckets" "$(IFS=,; echo "${state_kept[*]}")"
    else
      printf '[PASS]  %-24s 0 leftover\n' "GCS working buckets"
    fi
  else
    printf '[FAIL]  %-24s %d leftover bucket(s):\n' "GCS working buckets" "${#leftover[@]}" >&2
    for line in "${leftover[@]}"; do
      printf '        - %s\n' "$line" >&2
    done
    FAILURES=$((FAILURES + 1))
  fi
}

main() {
  parse_args "$@"
  load_dotenv_file
  resolve_project_and_state_bucket

  echo "=== Post-Run GCP Cleanup Verification ==="
  echo "Project: ${PROJECT} | Prefix: ${PREFIX}"

  check_zero "Compute VMs" "^${PREFIX}-" \
    gcloud compute instances list --project="$PROJECT" \
    --filter="name~'^${PREFIX}-'" --format="value(name,zone.basename(),status)"

  check_zero "Compute disks" "^${PREFIX}-" \
    gcloud compute disks list --project="$PROJECT" \
    --filter="name~'^${PREFIX}-'" --format="value(name,zone.basename(),status)"

  check_zero "Cloud Routers / NATs" "^${PREFIX}-" \
    gcloud compute routers list --project="$PROJECT" \
    --filter="name~'^${PREFIX}-'" --format="value(name,region.basename())"

  check_zero "Instance templates" "^${PREFIX}-" \
    gcloud compute instance-templates list --project="$PROJECT" \
    --filter="name~'^${PREFIX}-'" --format="value(name,region.basename())"

  check_zero "VPC network" "^${PREFIX}-vpc$" \
    gcloud compute networks list --project="$PROJECT" \
    --filter="name=${PREFIX}-vpc" --format="value(name)"

  check_zero "Subnetworks" "^${PREFIX}-" \
    gcloud compute networks subnets list --project="$PROJECT" \
    --filter="name~'^${PREFIX}-'" --format="value(name,region.basename())"

  check_zero "Firewall rules" "^${PREFIX}-" \
    gcloud compute firewall-rules list --project="$PROJECT" \
    --filter="name~'^${PREFIX}-'" --format="value(name)"

  check_zero "Static IP addresses" "^${PREFIX}-" \
    gcloud compute addresses list --project="$PROJECT" \
    --filter="name~'^${PREFIX}-'" --format="value(name,region.basename(),address,status)"

  check_buckets

  check_zero "Secret Manager secrets" "^${PREFIX}-" \
    gcloud secrets list --project="$PROJECT" --format="value(name.basename())"

  check_zero "IAM service accounts" "^${PREFIX}-" \
    gcloud iam service-accounts list --project="$PROJECT" \
    --filter="email~'^${PREFIX}-'" --format="value(email)"

  if [[ "$DRY_RUN" == true ]]; then
    echo "=== Dry-run complete (${CHECKED} checks) ==="
    return 0
  fi
  if [[ "$FAILURES" -eq 0 && "$ERRORS" -eq 0 ]]; then
    echo "=== CLEANUP VERIFIED: all ${CHECKED} checks passed (0 leftover resources) ==="
    return 0
  fi
  echo "=== CLEANUP CHECK FAILED: ${FAILURES} check(s) with leftovers, ${ERRORS} query error(s) ===" >&2
  return 1
}

main "$@"
