#!/usr/bin/env bash
# Flex-start GPU trial: launches one L4 VM and one large-GPU VM with
# FLEX_START, a 15-minute max run duration, DELETE on termination, no VM
# service account, and an Ubuntu 24.04 Secure Boot NVIDIA open-kernel check.
# Safe to run twice; checks ocrbench-trial=true before deleting any existing VM.

set -euo pipefail

PROJECT="" ZONE=""
LARGE_MACHINE_TYPE="g4-standard-48"
L4_MACHINE_TYPE="g2-standard-8"
WAIT_DURATION="10m"
MAX_RUN_DURATION="15m"
PREFIX="ocrbench-trial"
NETWORK="" SUBNET=""
NO_ADDRESS=false USE_TEMPLATE=true DRY_RUN=false CLEANUP_ONLY=false AUTO_YES=false
BOOT_IMAGE_FAMILY="ubuntu-2404-lts-amd64"
BOOT_IMAGE_PROJECT="ubuntu-os-cloud"
BOOT_DISK_SIZE="60GB"

STARTUP_FILE=""
CREATED_TEMPLATES=()

usage() {
  cat <<'EOF'
Usage: flex_start_trial.sh [OPTIONS]
Launch one L4 VM (g2-standard-8) and one large-GPU VM (default: g4-standard-48)
with FLEX_START, 15m max_run_duration, DELETE on termination, no service account,
and an Ubuntu 24.04 Secure Boot NVIDIA driver check on serial port 1.
Options:
  --project ID              GCP project ID (prompted on TTY if omitted)
  --zone ZONE               GCP zone (e.g. us-central1-b or us-central1-c)
  --large-machine-type TYPE Large-GPU type (default: g4-standard-48; or a2-highgpu-1g)
  --wait-duration DUR       Flex-start wait: 0s or 90s..2h (default: 10m)
  --max-run-duration DUR    Hard lifetime before DELETE: 10m..7d (default: 15m)
  --prefix NAME             Resource prefix (default: ocrbench-trial)
  --network / --subnet NAME Optional VPC network / regional subnetwork
  --no-address              Omit external IP (requires Cloud NAT)
  --direct                  Create VMs directly without temporary templates
  --cleanup                 Delete labeled trial VMs & temp templates, then exit
  -y, --yes                 Skip interactive confirmation prompt
  --dry-run                 Print gcloud commands without executing or prompting
  -h, --help                Show this help message and exit
EOF
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    local opt="$1" val="" has_eq=false
    if [[ "$opt" == *=* ]]; then val="${opt#*=}"; opt="${opt%%=*}"; has_eq=true; fi
    case "$opt" in
      --project|--zone|--large-machine-type|--wait-duration|--max-run-duration|--prefix|--network|--subnet)
        if [[ "$has_eq" == false ]]; then
          [[ $# -lt 2 ]] && { echo "Error: ${opt} requires a value" >&2; exit 2; }
          val="$2"; shift
        fi
        case "$opt" in
          --project) PROJECT="$val" ;;             --zone) ZONE="$val" ;;
          --large-machine-type) LARGE_MACHINE_TYPE="$val" ;;
          --wait-duration) WAIT_DURATION="$val" ;; --max-run-duration) MAX_RUN_DURATION="$val" ;;
          --prefix) PREFIX="$val" ;;               --network) NETWORK="$val" ;;
          --subnet) SUBNET="$val" ;;
        esac
        ;;
      --no-address) NO_ADDRESS=true ;;
      --direct)     USE_TEMPLATE=false ;;
      --cleanup)    CLEANUP_ONLY=true ;;
      -y|--yes)     AUTO_YES=true ;;
      --dry-run)    DRY_RUN=true ;;
      -h|--help)    usage; exit 0 ;;
      *) echo "Error: unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
  done
}

prompt_missing() {
  if [[ -z "$PROJECT" ]]; then
    if [[ "$DRY_RUN" == true || ! -t 0 ]]; then
      echo "Error: --project is required in non-interactive or --dry-run mode." >&2
      exit 2
    fi
    local default_proj=""
    default_proj="$(gcloud config get-value project 2>/dev/null || true)"
    [[ "$default_proj" == "(unset)" ]] && default_proj=""
    read -r -p "GCP project ID${default_proj:+ [$default_proj]}: " PROJECT
    PROJECT="${PROJECT:-$default_proj}"
  fi
  if [[ -z "$ZONE" ]]; then
    if [[ "$DRY_RUN" == true || ! -t 0 ]]; then
      echo "Error: --zone is required in non-interactive or --dry-run mode." >&2
      exit 2
    fi
    read -r -p "GCP zone [us-central1-b]: " ZONE
    ZONE="${ZONE:-us-central1-b}"
  fi
  if [[ -z "$PROJECT" || -z "$ZONE" ]]; then
    echo "Error: both --project and --zone must be non-empty." >&2
    exit 2
  fi
  if [[ ! "$ZONE" =~ ^[a-z]+-[a-z]+[0-9]+-[a-z]$ ]]; then
    echo "Error: invalid zone format '$ZONE' (expected e.g. us-central1-b)." >&2
    exit 2
  fi
  if [[ ! "$PREFIX" =~ ^[a-z][a-z0-9-]{0,38}[a-z0-9]$ ]]; then
    echo "Error: invalid --prefix '$PREFIX' (2-40 lowercase alnum/hyphens, no trailing hyphen)." >&2
    exit 2
  fi
}

region_from_zone() { printf '%s\n' "${1%-[a-z]}"; }

boot_disk_type_for() {
  case "$1" in
    g4-*|c4-*|c4a-*|c4d-*|a4-*|a4x-*) printf 'hyperdisk-balanced\n' ;;
    *)                                printf 'pd-balanced\n' ;;
  esac
}

zones_hint_for() {
  case "$1" in
    g4-*) printf 'us-central1-{b,c,f} and southamerica-east1-{a,b}\n' ;;
    a2-*) printf 'us-central1-{a,b,c,f} (not southamerica-east1)\n' ;;
    *)    printf 'check gcloud compute machine-types list --zones=%s\n' "$ZONE" ;;
  esac
}

run_cmd() {
  if [[ "$DRY_RUN" == true ]]; then printf '[dry-run] '; printf '%q ' "$@"; printf '\n'; return 0; fi
  "$@"
}

run_cmd_ignore_missing() {
  if [[ "$DRY_RUN" == true ]]; then printf '[dry-run] '; printf '%q ' "$@"; printf ' || true\n'; return 0; fi
  "$@" >/dev/null 2>&1 || true
}

# Verify all target VMs up front so nothing is deleted if any belongs to another workload.
verify_existing_trial_vms() {
  local suffix vm_name label
  for suffix in l4 large; do
    vm_name="${PREFIX}-${suffix}"
    if [[ "$DRY_RUN" == true ]]; then
      printf '[dry-run] check label ocrbench-trial=true on %s: ' "$vm_name"
      printf '%q ' gcloud compute instances describe "$vm_name" --project="$PROJECT" --zone="$ZONE" --format="value(labels.ocrbench-trial)"
      printf '\n'
      continue
    fi
    if label="$(gcloud compute instances describe "$vm_name" --project="$PROJECT" --zone="$ZONE" --format="value(labels.ocrbench-trial)" 2>/dev/null)"; then
      if [[ "$label" != "true" ]]; then
        echo "Error: existing VM '${vm_name}' in ${ZONE} lacks label ocrbench-trial=true; refusing to delete anything." >&2
        exit 1
      fi
    fi
  done
}

delete_trial_vm_if_present() {
  local vm_name="$1" label
  if [[ "$DRY_RUN" == true ]]; then
    run_cmd_ignore_missing gcloud compute instances delete "$vm_name" --project="$PROJECT" --zone="$ZONE" --quiet
    return 0
  fi
  if label="$(gcloud compute instances describe "$vm_name" --project="$PROJECT" --zone="$ZONE" --format="value(labels.ocrbench-trial)" 2>/dev/null)"; then
    [[ "$label" != "true" ]] && { echo "Error: existing VM '${vm_name}' in ${ZONE} lacks label ocrbench-trial=true; aborting." >&2; exit 1; }
    gcloud compute instances delete "$vm_name" --project="$PROJECT" --zone="$ZONE" --quiet
  fi
}

confirm_action() {
  local region answer=""
  region="$(region_from_zone "$ZONE")"
  echo "=== Flex-start GPU Trial Confirmation ==="
  echo "Project: ${PROJECT} | Zone: ${ZONE} (region: ${region})"
  echo "Will delete (if present AND labeled ocrbench-trial=true): ${PREFIX}-l4, ${PREFIX}-large"
  echo "Will delete temp templates (if present): ${PREFIX}-l4-tpl, ${PREFIX}-large-tpl"
  if [[ "$CLEANUP_ONLY" != true ]]; then
    echo "Will create: ${PREFIX}-l4 (${L4_MACHINE_TYPE}), ${PREFIX}-large (${LARGE_MACHINE_TYPE}) with FLEX_START"
    echo "Billing limit: each VM carries max_run_duration=${MAX_RUN_DURATION} and DELETE on termination (billed at most ${MAX_RUN_DURATION})."
  fi
  [[ "$DRY_RUN" == true || "$AUTO_YES" == true ]] && return 0
  [[ ! -t 0 ]] && { echo "Error: interactive confirmation required; re-run with --yes or --dry-run." >&2; exit 2; }
  read -r -p "Proceed? [y/N]: " answer
  [[ "$answer" != "y" && "$answer" != "Y" ]] && { echo "Aborted."; exit 0; }
  return 0
}

write_gpu_check_script() {
  local out_file="$1"
  cat <<'BOOTEOF' > "$out_file"
#!/usr/bin/env bash
set -uo pipefail
export DEBIAN_FRONTEND=noninteractive
exec > >(tee -a /var/log/ocrbench-gpu-trial.log /dev/console) 2>&1

echo "=== [ocrbench-trial] Boot check started at $(date -Is) on $(hostname) ==="
echo "[ocrbench-trial] Kernel: $(uname -r)"
command -v mokutil >/dev/null 2>&1 && echo "[ocrbench-trial] Secure Boot: $(mokutil --sb-state 2>&1 || true)"

if ! nvidia-smi >/dev/null 2>&1; then
  echo "[ocrbench-trial] Installing Ubuntu prebuilt signed NVIDIA open kernel driver..."
  apt-get -o DPkg::Lock::Timeout=180 update -qq || true
  apt-get -o DPkg::Lock::Timeout=180 install -y -qq --no-install-recommends ubuntu-drivers-common || true
  OPEN_DRV="$(ubuntu-drivers list --gpgpu 2>/dev/null | tr ',' '\n' | grep -Eo 'nvidia-driver-[0-9]+(-server)?-open' | sort -V | tail -n 1 || true)"
  if [[ -n "$OPEN_DRV" ]]; then
    DRV_SUFFIX="${OPEN_DRV#nvidia-driver-}"
    KMOD_PKG="linux-modules-nvidia-${DRV_SUFFIX}-$(uname -r)"
    apt-get -o DPkg::Lock::Timeout=180 install -y -qq "$OPEN_DRV" "$KMOD_PKG" \
      || apt-get -o DPkg::Lock::Timeout=180 install -y -qq "$OPEN_DRV" \
      || ubuntu-drivers install --gpgpu || true
  else
    ubuntu-drivers install --gpgpu || true
  fi
  modprobe nvidia nvidia-uvm nvidia-modeset || true
fi

if ! nvidia-smi >/dev/null 2>&1 && [[ ! -f /var/lib/ocrbench-trial-rebooted ]]; then
  mkdir -p /var/lib && touch /var/lib/ocrbench-trial-rebooted && sync
  echo "[ocrbench-trial] Rebooting once to activate NVIDIA kernel modules..."
  systemctl reboot
  exit 0
fi

if nvidia-smi; then
  GPU_INFO="$(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>&1 || true)"
  echo "=== OCRBENCH_GPU_CHECK_OK: ${GPU_INFO} ==="
else
  echo "=== OCRBENCH_GPU_CHECK_FAIL: nvidia-smi failed after driver install ==="
fi
echo "=== [ocrbench-trial] Boot check finished at $(date -Is); awaiting Compute Engine auto-DELETE ==="
BOOTEOF
}

on_exit() {
  if [[ -n "$STARTUP_FILE" && "$DRY_RUN" != true ]]; then
    rm -f "$STARTUP_FILE"
  fi
  cleanup_templates
}

cleanup_templates() {
  local region tpl
  region="$(region_from_zone "$ZONE")"
  [[ ${#CREATED_TEMPLATES[@]} -eq 0 ]] && return 0
  for tpl in "${CREATED_TEMPLATES[@]}"; do
    [[ -z "$tpl" ]] && continue
    run_cmd_ignore_missing gcloud compute instance-templates delete "$tpl" \
      --project="$PROJECT" --region="$region" --quiet
  done
  CREATED_TEMPLATES=()
}

remove_tracked_template() {
  local target="$1" tpl updated=()
  for tpl in "${CREATED_TEMPLATES[@]}"; do
    [[ -n "$tpl" && "$tpl" != "$target" ]] && updated+=("$tpl")
  done
  CREATED_TEMPLATES=("${updated[@]}")
}

cleanup_all() {
  local region suffix
  region="$(region_from_zone "$ZONE")"
  verify_existing_trial_vms
  echo "Cleaning up labeled trial VMs and temp templates with prefix '${PREFIX}'..."
  for suffix in l4 large; do
    delete_trial_vm_if_present "${PREFIX}-${suffix}"
    run_cmd_ignore_missing gcloud compute instance-templates delete "${PREFIX}-${suffix}-tpl" \
      --project="$PROJECT" --region="$region" --quiet
  done
}

build_network_args() {
  local -n _arr="$1"
  local net_parts=()
  [[ -n "$NETWORK" ]] && net_parts+=("network=${NETWORK}")
  [[ -n "$SUBNET" ]] && net_parts+=("subnet=${SUBNET}")
  [[ "$NO_ADDRESS" == true ]] && net_parts+=("no-address")
  if [[ ${#net_parts[@]} -gt 0 ]]; then
    local joined
    joined="$(IFS=,; echo "${net_parts[*]}")"
    _arr+=(--network-interface="$joined")
  fi
}

launch_trial_vm() {
  local suffix="$1" machine_type="$2" startup_file="$3"
  local region vm_name tpl_name disk_type
  region="$(region_from_zone "$ZONE")"
  vm_name="${PREFIX}-${suffix}"
  tpl_name="${PREFIX}-${suffix}-tpl"
  disk_type="$(boot_disk_type_for "$machine_type")"

  echo ""
  echo "--- Preparing ${vm_name} (${machine_type}, boot disk: ${disk_type}) ---"
  delete_trial_vm_if_present "$vm_name"
  run_cmd_ignore_missing gcloud compute instance-templates delete "$tpl_name" \
    --project="$PROJECT" --region="$region" --quiet

  local net_args=()
  build_network_args net_args

  local common_args=(
    --project="$PROJECT" --machine-type="$machine_type"
    --provisioning-model=FLEX_START --max-run-duration="$MAX_RUN_DURATION"
    --instance-termination-action=DELETE --maintenance-policy=TERMINATE
    --no-restart-on-failure --no-service-account --no-scopes
    --image-family="$BOOT_IMAGE_FAMILY" --image-project="$BOOT_IMAGE_PROJECT"
    --boot-disk-type="$disk_type" --boot-disk-size="$BOOT_DISK_SIZE" --boot-disk-auto-delete
    --shielded-secure-boot --shielded-vtpm --shielded-integrity-monitoring
    --labels="ocrbench-trial=true,ocrbench-shape=${suffix}"
    --metadata-from-file="startup-script=${startup_file}"
    "${net_args[@]}"
  )

  if [[ "$USE_TEMPLATE" == true ]]; then
    if ! run_cmd gcloud compute instance-templates create "$tpl_name" \
      --instance-template-region="$region" --region="$region" "${common_args[@]}"; then
      return 1
    fi
    CREATED_TEMPLATES+=("$tpl_name")

    echo "[info] Requesting ${vm_name} (${machine_type}); this Flex-start call may wait up to ${WAIT_DURATION} for capacity..."
    local rc=0
    run_cmd gcloud compute instances create "$vm_name" \
      --project="$PROJECT" --zone="$ZONE" \
      --source-instance-template="projects/${PROJECT}/regions/${region}/instanceTemplates/${tpl_name}" \
      --request-valid-for-duration="$WAIT_DURATION" || rc=$?

    run_cmd_ignore_missing gcloud compute instance-templates delete "$tpl_name" \
      --project="$PROJECT" --region="$region" --quiet
    remove_tracked_template "$tpl_name"
    return "$rc"
  else
    echo "[info] Requesting ${vm_name} (${machine_type}); this Flex-start call may wait up to ${WAIT_DURATION} for capacity..."
    run_cmd gcloud compute instances create "$vm_name" \
      --zone="$ZONE" --request-valid-for-duration="$WAIT_DURATION" "${common_args[@]}" || return 1
  fi
}

print_followup_guide() {
  local large_zones
  large_zones="$(zones_hint_for "$LARGE_MACHINE_TYPE")"
  cat <<EOF

=== Reading the Flex-start trial results ===
1. Watch VM status (PENDING -> RUNNING -> auto-deleted after ${MAX_RUN_DURATION}):
   gcloud compute instances list --project=${PROJECT} \\
     --filter="labels.ocrbench-trial=true" \\
     --format="table(name,zone,machineType.basename(),status,scheduling.provisioningModel,scheduling.terminationTimestamp)"
2. Read the GPU check from serial port 1 (no SSH; allow ~3-5 min for driver install + optional reboot):
   gcloud compute instances get-serial-port-output ${PREFIX}-l4 --project=${PROJECT} --zone=${ZONE} --port=1 | grep -E "OCRBENCH_GPU_CHECK|NVIDIA|Driver"
   gcloud compute instances get-serial-port-output ${PREFIX}-large --project=${PROJECT} --zone=${ZONE} --port=1 | grep -E "OCRBENCH_GPU_CHECK|NVIDIA|Driver"
3. Verify automatic deletion after ${MAX_RUN_DURATION} (should list 0 VMs), or clean up early:
   $0 --cleanup --project=${PROJECT} --zone=${ZONE} --prefix=${PREFIX}

If a Flex-start request is NOT served:
- PENDING until --wait-duration (${WAIT_DURATION}) expires, then fails: either preemptible/standard GPU quota is missing in this region, or Flex-start capacity is exhausted in ${ZONE} (try us-central1-b or us-central1-c, raise --wait-duration up to 2h, or use Spot fallback).
- Immediate "machine type not found": ${L4_MACHINE_TYPE} is in us-central1-{a,b,c} (not f, not southamerica-east1); ${LARGE_MACHINE_TYPE} is in ${large_zones}.
- Immediate failure on --source-instance-template + FLEX_START: re-run with --direct to isolate template vs standalone behavior.
EOF
}

main() {
  parse_args "$@"
  prompt_missing
  confirm_action
  if [[ "$CLEANUP_ONLY" == true ]]; then
    cleanup_all
    exit 0
  fi

  verify_existing_trial_vms
  STARTUP_FILE="/tmp/ocrbench-trial-gpu-check.sh"
  if [[ "$DRY_RUN" != true ]]; then
    STARTUP_FILE="$(mktemp /tmp/ocrbench-trial-gpu-check.XXXXXX.sh)"
    trap on_exit EXIT
    write_gpu_check_script "$STARTUP_FILE"
  fi

  local failures=0
  launch_trial_vm "l4" "$L4_MACHINE_TYPE" "$STARTUP_FILE" || { echo "[warn] L4 trial VM creation failed." >&2; failures=$((failures + 1)); }
  launch_trial_vm "large" "$LARGE_MACHINE_TYPE" "$STARTUP_FILE" || { echo "[warn] Large-GPU trial VM creation failed." >&2; failures=$((failures + 1)); }
  print_followup_guide
  [[ "$failures" -gt 0 ]] && exit 1
  return 0
}

main "$@"
