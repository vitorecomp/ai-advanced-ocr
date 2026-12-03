#!/usr/bin/env bash
# Flex-start GPU trial: launches L4 (g2-standard-8) and large-GPU (g4-standard-48)
# VMs with FLEX_START, 15m max_run_duration, DELETE on termination, gVNIC, no
# service account, and an Ubuntu 24.04 Secure Boot NVIDIA open-kernel check.
# Discovers ALL GCP regions/zones where each machine is available and loops across
# them until each machine is provisioned (no timeout by default).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
PROJECT="" ZONE="" ZONES_RAW="" EXPLICIT_ZONES=false NETWORK="" SUBNET="" STARTUP_FILE=""
LOG_FILE="${REPO_ROOT}/.bench_work/logs/flex_start_trial.log"
LAUNCHED_ZONE_L4="" LAUNCHED_ZONE_LARGE=""
ZONES_LIST=() REGIONS_LIST=() CREATED_TEMPLATES=()
LARGE_MACHINE_TYPE="g4-standard-48" L4_MACHINE_TYPE="g2-standard-8"
SHAPE_FILTER="both"
WAIT_DURATION="10m" WAIT_DURATION_SET=false MAX_RUN_DURATION="15m" PREFIX="ocrbench-trial"
MAX_ROUNDS=0 RETRY_SLEEP=15
NO_ADDRESS=false USE_TEMPLATE=true DRY_RUN=false CLEANUP_ONLY=false AUTO_YES=false NO_LOG=false
BOOT_IMAGE_FAMILY="ubuntu-2404-lts-amd64" BOOT_IMAGE_PROJECT="ubuntu-os-cloud" BOOT_DISK_SIZE="60GB"
DEFAULT_ZONES="us-central1-b,us-central1-c,us-east1-b,us-east4-c,us-west1-b,us-west4-a,europe-west4-a"
CACHED_QUOTAS_FILE="" CACHED_SUBNET_REGIONS="" LAST_CREATE_ERR=""

usage() {
  cat <<'EOF'
Usage: flex_start_trial.sh [OPTIONS]
Launch L4 (g2-standard-8) and/or large-GPU (default: g4-standard-48) VMs with
FLEX_START, 15m max_run_duration, DELETE, gVNIC, no service account, and an
Ubuntu 24.04 Secure Boot NVIDIA driver check on serial port 1.

By default, discovers ALL live GCP regions/zones where each machine type is
available (intersected with VPC subnets and non-zero GPU quota) and loops across
all candidate regions until each machine is provisioned (no timeout).

Options:
  --project ID              GCP project ID (prompted on TTY if omitted)
  --shape l4|large|both     Which GPU shape(s) to launch (default: both)
  --zone ZONE               Restrict to a single GCP zone (e.g. us-central1-b)
  --zones Z1,Z2,...         Restrict to explicit comma-separated zones
  --large-machine-type TYPE Large-GPU type (default: g4-standard-48; or a2-highgpu-1g)
  --wait-duration DUR       Wait per zone: 0s or 90s..2h (default: 90s multi-zone; 10m single-zone)
  --max-run-duration DUR    Hard VM lifetime before DELETE: 10m..7d (default: 15m)
  --max-rounds N            Max full rounds across all regions (default: 0 = loop until found)
  --retry-sleep SEC         Seconds to wait between full rounds (default: 15)
  --prefix NAME             Resource prefix (default: ocrbench-trial)
  --network / --subnet NAME Optional VPC / subnet (auto-falls back to ocrbench-vpc if default absent)
  --no-address              Omit external IP (requires Cloud NAT per region)
  --direct                  Create VMs directly without temporary templates
  --cleanup                 Delete labeled trial VMs & temp templates, then exit
  --log-file PATH           Save output to PATH (default: .bench_work/logs/flex_start_trial.log)
  --no-log                  Disable automatic log file saving
  -y, --yes                 Skip interactive confirmation prompt
  --dry-run                 Print gcloud commands without executing, prompting, or logging
  -h, --help                Show this help message and exit
EOF
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    local opt="$1" val="" has_eq=false
    if [[ "$opt" == *=* ]]; then val="${opt#*=}"; opt="${opt%%=*}"; has_eq=true; fi
    case "$opt" in
      --project|--shape|--zone|--zones|--large-machine-type|--wait-duration|--max-run-duration|--max-rounds|--retry-sleep|--prefix|--network|--subnet|--log-file)
        if [[ "$has_eq" == false ]]; then
          [[ $# -lt 2 ]] && { echo "Error: ${opt} requires a value" >&2; exit 2; }
          val="$2"; shift
        fi
        case "$opt" in
          --project) PROJECT="$val" ;;
          --shape) SHAPE_FILTER="$val" ;;
          --zone) ZONE="$val"; EXPLICIT_ZONES=true ;;
          --zones) ZONES_RAW="$val"; EXPLICIT_ZONES=true ;;
          --large-machine-type) LARGE_MACHINE_TYPE="$val" ;;
          --wait-duration) WAIT_DURATION="$val"; WAIT_DURATION_SET=true ;;
          --max-run-duration) MAX_RUN_DURATION="$val" ;;
          --max-rounds) MAX_ROUNDS="$val" ;;
          --retry-sleep) RETRY_SLEEP="$val" ;;
          --prefix) PREFIX="$val" ;;
          --network) NETWORK="$val" ;;
          --subnet) SUBNET="$val" ;;
          --log-file) LOG_FILE="$val" ;;
        esac ;;
      --no-address) NO_ADDRESS=true ;;   --direct) USE_TEMPLATE=false ;;
      --cleanup)    CLEANUP_ONLY=true ;; --no-log) NO_LOG=true ;;
      -y|--yes)     AUTO_YES=true ;;     --dry-run) DRY_RUN=true ;;
      -h|--help)    usage; exit 0 ;;
      *) echo "Error: unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
  done
  case "$SHAPE_FILTER" in
    l4|large|both) ;;
    *) echo "Error: --shape must be l4, large, or both (got '${SHAPE_FILTER}')." >&2; exit 2 ;;
  esac
  if [[ ! "$MAX_ROUNDS" =~ ^[0-9]+$ ]]; then
    echo "Error: --max-rounds must be a non-negative integer (got '${MAX_ROUNDS}')." >&2; exit 2
  fi
}

region_from_zone() { printf '%s\n' "${1%-[a-z]}"; }

array_contains() {
  local needle="$1" item; shift
  for item in "$@"; do [[ "$item" == "$needle" ]] && return 0; done
  return 1
}

prompt_missing() {
  if [[ -z "$PROJECT" ]]; then
    [[ "$DRY_RUN" == true || ! -t 0 ]] && { echo "Error: --project is required in non-interactive or --dry-run mode." >&2; exit 2; }
    local default_proj
    default_proj="$(gcloud config get-value project 2>/dev/null || true)"
    [[ "$default_proj" == "(unset)" ]] && default_proj=""
    read -r -p "GCP project ID${default_proj:+ [$default_proj]}: " PROJECT
    PROJECT="${PROJECT:-$default_proj}"
  fi
  if [[ -z "$ZONES_RAW" && -z "$ZONE" ]]; then
    ZONES_RAW="$DEFAULT_ZONES"
  fi
  [[ -z "$PROJECT" ]] && { echo "Error: --project must be non-empty." >&2; exit 2; }
  local combined="" raw_items=() z reg
  [[ -n "$ZONE" ]] && combined="$ZONE"
  [[ -n "$ZONES_RAW" ]] && combined="${combined:+${combined},}${ZONES_RAW}"
  IFS=',' read -r -a raw_items <<< "$combined"
  for z in "${raw_items[@]}"; do
    z="${z// /}"; [[ -z "$z" ]] && continue
    [[ ! "$z" =~ ^[a-z]+-[a-z]+[0-9]+-[a-z]$ ]] && { echo "Error: invalid zone format '$z' (expected e.g. us-central1-b)." >&2; exit 2; }
    if ! array_contains "$z" "${ZONES_LIST[@]+"${ZONES_LIST[@]}"}"; then
      ZONES_LIST+=("$z"); reg="$(region_from_zone "$z")"
      array_contains "$reg" "${REGIONS_LIST[@]+"${REGIONS_LIST[@]}"}" || REGIONS_LIST+=("$reg")
    fi
  done
  [[ ${#ZONES_LIST[@]} -eq 0 ]] && { echo "Error: at least one valid zone is required." >&2; exit 2; }
  ZONE="${ZONES_LIST[0]}"
  if [[ ! "$PREFIX" =~ ^[a-z][a-z0-9-]{0,38}[a-z0-9]$ ]]; then
    echo "Error: invalid --prefix '$PREFIX' (2-40 lowercase alnum/hyphens)." >&2; exit 2
  fi
}

boot_disk_type_for() {
  case "$1" in
    g4-*|c4-*|c4a-*|c4d-*|a4-*|a4x-*) printf 'hyperdisk-balanced\n' ;;
    *)                                printf 'pd-balanced\n' ;;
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

setup_logging() {
  if [[ "$DRY_RUN" == true || "$NO_LOG" == true ]]; then return 0; fi
  mkdir -p "$(dirname "$LOG_FILE")"
  echo "[info] Saving trial output to ${LOG_FILE}"
  exec > >(tee "$LOG_FILE") 2>&1
}

resolve_network() {
  if [[ "$DRY_RUN" == true || "$CLEANUP_ONLY" == true || -n "$NETWORK" ]]; then return 0; fi
  if gcloud compute networks describe default --project="$PROJECT" >/dev/null 2>&1; then return 0; fi
  if gcloud compute networks describe ocrbench-vpc --project="$PROJECT" >/dev/null 2>&1; then
    NETWORK="ocrbench-vpc"; NO_ADDRESS=true
    echo "[info] VPC 'default' not found; using Terraform VPC 'ocrbench-vpc' with regional subnets and --no-address."
    return 0
  fi
  echo "Error: VPC 'default' not found in ${PROJECT} and 'ocrbench-vpc' does not exist yet. Run './bench init --project ${PROJECT}' and './bench infra' first (or pass --network=<VPC>)." >&2
  exit 1
}

# Discovers ALL live GCP zones where machine_type is available, filters by VPC
# subnets (when using a custom VPC) and non-zero GPU quota, and interleaves zones
# round-robin across regions so every region is probed quickly.
discover_zones_for_machine() {
  local -n _out="$1"
  local machine_type="$2"
  _out=("${ZONES_LIST[@]}")
  if [[ "$EXPLICIT_ZONES" == true || "$DRY_RUN" == true ]]; then
    return 0
  fi
  local raw_zones=""
  raw_zones="$(gcloud compute machine-types list --project="$PROJECT" \
    --filter="name=${machine_type}" --format="value(zone.basename())" 2>/dev/null || true)"
  if [[ -z "$raw_zones" ]]; then
    echo "[warn] Live zone discovery for ${machine_type} returned empty; using fallback zones." >&2
    return 0
  fi
  if [[ -n "$NETWORK" && -z "$CACHED_SUBNET_REGIONS" ]]; then
    CACHED_SUBNET_REGIONS="$(gcloud compute networks subnets list --project="$PROJECT" \
      --filter="network~/${NETWORK}$" --format="value(region.basename())" 2>/dev/null | sort -u || true)"
  fi
  if [[ -z "$CACHED_QUOTAS_FILE" ]]; then
    CACHED_QUOTAS_FILE="$(mktemp "${TMPDIR:-/tmp}/ocrbench-quotas.XXXXXX.json")"
    gcloud compute regions list --project="$PROJECT" --format="json(name,quotas)" \
      >"$CACHED_QUOTAS_FILE" 2>/dev/null || printf '[]\n' >"$CACHED_QUOTAS_FILE"
  fi
  local discovered=()
  mapfile -t discovered < <(python3 - "$machine_type" "$CACHED_QUOTAS_FILE" "$CACHED_SUBNET_REGIONS" "$raw_zones" <<'PY'
import json, re, sys

machine_type = sys.argv[1]
quotas_path = sys.argv[2]
subnet_regions = {line.strip() for line in sys.argv[3].splitlines() if line.strip()}
raw_zones = sys.argv[4]
zone_re = re.compile(r"^[a-z]+-[a-z]+[0-9]+-[a-z]$")

zones = sorted({line.strip() for line in raw_zones.splitlines() if zone_re.match(line.strip())})
if subnet_regions:
    filtered = [z for z in zones if z.rsplit("-", 1)[0] in subnet_regions]
    if filtered:
        zones = filtered

metrics: tuple[str, ...] = ()
if machine_type.startswith("g2-"):
    metrics = ("PREEMPTIBLE_NVIDIA_L4_GPUS", "NVIDIA_L4_GPUS")
elif machine_type.startswith("g4-"):
    metrics = ("PREEMPTIBLE_NVIDIA_RTX_PRO_6000_GPUS", "NVIDIA_RTX_PRO_6000_GPUS")
elif machine_type.startswith("a2-"):
    metrics = ("PREEMPTIBLE_NVIDIA_A100_GPUS", "NVIDIA_A100_GPUS")

if metrics:
    try:
        regions_data = json.loads(open(quotas_path, encoding="utf-8").read() or "[]")
    except Exception:
        regions_data = []
    quota_by_region: dict[str, dict[str, float]] = {}
    for entry in regions_data if isinstance(regions_data, list) else []:
        rname = str(entry.get("name", "")).strip()
        qmap: dict[str, float] = {}
        for q in entry.get("quotas") or []:
            m = str(q.get("metric", ""))
            lim = q.get("limit")
            usage = q.get("usage", 0.0)
            if m and isinstance(lim, (int, float)):
                qmap[m] = float(lim) - (float(usage) if isinstance(usage, (int, float)) else 0.0)
        if rname:
            quota_by_region[rname] = qmap
    eligible = []
    for z in zones:
        r = z.rsplit("-", 1)[0]
        qmap = quota_by_region.get(r, {})
        present = [qmap[m] for m in metrics if m in qmap]
        if not present or max(present) >= 1.0:
            eligible.append(z)
    if eligible:
        zones = eligible

by_region: dict[str, list[str]] = {}
for z in zones:
    by_region.setdefault(z.rsplit("-", 1)[0], []).append(z)

preferred = [
    "us-central1", "us-east1", "us-east4", "us-west1", "us-west4",
    "europe-west4", "southamerica-east1",
]
ordered_regions = [r for r in preferred if r in by_region] + sorted(
    r for r in by_region if r not in preferred
)
# Round-robin across regions so every region is tried before a second zone in any region.
max_len = max((len(by_region[r]) for r in ordered_regions), default=0)
for idx in range(max_len):
    for r in ordered_regions:
        if idx < len(by_region[r]):
            print(by_region[r][idx])
PY
  )
  if [[ ${#discovered[@]} -gt 0 ]]; then
    _out=("${discovered[@]}")
    local regs=() z reg
    for z in "${_out[@]}"; do
      reg="$(region_from_zone "$z")"
      array_contains "$reg" "${regs[@]+"${regs[@]}"}" || regs+=("$reg")
    done
    echo "[info] Discovered ${#_out[@]} zone(s) across ${#regs[@]} region(s) for ${machine_type}: $(IFS=,; echo "${regs[*]}")"
  fi
}

verify_existing_trial_vms() {
  if [[ "$DRY_RUN" == true ]]; then
    echo "[dry-run] verify existing ${PREFIX}-{l4,large} VMs carry label ocrbench-trial=true"
    return 0
  fi
  local line name zone label
  while read -r name zone label; do
    [[ -z "$name" ]] && continue
    if [[ "$label" != "true" ]]; then
      echo "Error: existing VM '${name}' in ${zone} lacks label ocrbench-trial=true; refusing to delete." >&2
      exit 1
    fi
  done < <(gcloud compute instances list --project="$PROJECT" \
    --filter="name:(${PREFIX}-l4 ${PREFIX}-large)" \
    --format="value(name,zone.basename(),labels.ocrbench-trial)" 2>/dev/null || true)
}

delete_trial_vm_if_present() {
  local vm_name="$1" zone="$2" label
  if [[ "$DRY_RUN" == true ]]; then
    run_cmd_ignore_missing gcloud compute instances delete "$vm_name" --project="$PROJECT" --zone="$zone" --quiet; return 0
  fi
  if label="$(gcloud compute instances describe "$vm_name" --project="$PROJECT" --zone="$zone" --format="value(labels.ocrbench-trial)" 2>/dev/null)"; then
    [[ "$label" != "true" ]] && { echo "Error: existing VM '${vm_name}' in ${zone} lacks label ocrbench-trial=true; aborting." >&2; exit 1; }
    gcloud compute instances delete "$vm_name" --project="$PROJECT" --zone="$zone" --quiet
  fi
}

confirm_action() {
  local zones_desc answer="" targets=""
  if [[ "$EXPLICIT_ZONES" == true || "$DRY_RUN" == true ]]; then
    zones_desc="$(IFS=,; echo "${ZONES_LIST[*]}")"
  else
    zones_desc="ALL live available GCP regions/zones per machine type"
  fi
  case "$SHAPE_FILTER" in
    l4)    targets="${PREFIX}-l4 (${L4_MACHINE_TYPE})" ;;
    large) targets="${PREFIX}-large (${LARGE_MACHINE_TYPE})" ;;
    both)  targets="${PREFIX}-l4 (${L4_MACHINE_TYPE}), ${PREFIX}-large (${LARGE_MACHINE_TYPE})" ;;
  esac
  echo "=== Flex-start GPU Trial Confirmation ==="
  echo "Project: ${PROJECT} | Candidate zones: ${zones_desc}"
  echo "Will delete (if present AND labeled ocrbench-trial=true): ${PREFIX}-l4, ${PREFIX}-large"
  echo "Will delete temp templates (if present): ${PREFIX}-l4-tpl, ${PREFIX}-large-tpl"
  if [[ "$CLEANUP_ONLY" != true ]]; then
    local rounds_desc="unlimited (loop until found)"
    [[ "$MAX_ROUNDS" -gt 0 ]] && rounds_desc="${MAX_ROUNDS}"
    echo "Will create: ${targets} with FLEX_START (rounds: ${rounds_desc})"
    echo "Billing limit: each VM carries max_run_duration=${MAX_RUN_DURATION} and DELETE on termination."
  fi
  [[ "$DRY_RUN" == true || "$AUTO_YES" == true ]] && return 0
  [[ ! -t 0 ]] && { echo "Error: interactive confirmation required; re-run with --yes or --dry-run." >&2; exit 2; }
  read -r -p "Proceed? [y/N]: " answer
  [[ "$answer" != "y" && "$answer" != "Y" ]] && { echo "Aborted."; exit 0; }
  return 0
}

write_gpu_check_script() {
  cat <<'BOOTEOF' > "$1"
#!/usr/bin/env bash
set -uo pipefail
export DEBIAN_FRONTEND=noninteractive
export NEEDRESTART_SUSPEND=1
export HOME="${HOME:-/root}"

emit() {
  printf '%s\n' "$*"
  printf '%s\n' "$*" >> /dev/console 2>/dev/null || true
}

KERNEL_REL="$(uname -r)"
KERNEL_RE="${KERNEL_REL//./\\.}"
APT_OPTS=(
  -o DPkg::Lock::Timeout=180
  -o Dpkg::Options::=--force-confdef
  -o Dpkg::Options::=--force-confold
)

emit "=== [ocrbench-trial] Boot check started at $(date -Is) on $(hostname) (kernel ${KERNEL_REL}) ==="
command -v mokutil >/dev/null 2>&1 && emit "[ocrbench-trial] Secure Boot: $(mokutil --sb-state 2>&1 || true)"
command -v lspci >/dev/null 2>&1 && emit "[ocrbench-trial] PCI GPU: $(lspci -nn 2>/dev/null | grep -i nvidia | tr '\n' ';' || echo none)"

if ! nvidia-smi >/dev/null 2>&1; then
  emit "[ocrbench-trial] Waiting for outbound internet (Cloud NAT)..."
  for _ in $(seq 1 15); do
    curl -fsSLI --max-time 3 https://archive.ubuntu.com >/dev/null 2>&1 && break
    sleep 3
  done
  emit "[ocrbench-trial] Updating apt metadata..."
  timeout 180 apt-get "${APT_OPTS[@]}" update -qq || emit "[ocrbench-trial] warn: apt-get update exited $?"
  timeout 180 apt-get "${APT_OPTS[@]}" install -y -qq --no-install-recommends ubuntu-drivers-common \
    || emit "[ocrbench-trial] warn: ubuntu-drivers-common install exited $?"

  OPEN_DRV="" KMOD_PKG=""
  GPGPU_LIST="$(ubuntu-drivers list --gpgpu 2>/dev/null || true)"
  emit "[ocrbench-trial] ubuntu-drivers --gpgpu: $(printf '%s' "$GPGPU_LIST" | tr '\n' ' ')"
  for cand in $(printf '%s\n' "$GPGPU_LIST" | tr ',' '\n' | grep -Eo 'nvidia-driver-[0-9]+(-server)?-open' | sort -Vr); do
    suf="${cand#nvidia-driver-}"
    pkg="linux-modules-nvidia-${suf}-${KERNEL_REL}"
    if apt-cache show "$pkg" >/dev/null 2>&1; then
      OPEN_DRV="$cand"; KMOD_PKG="$pkg"; break
    fi
  done
  if [[ -z "$OPEN_DRV" ]]; then
    for pkg in $(apt-cache pkgnames "linux-modules-nvidia-" 2>/dev/null | grep -E "^linux-modules-nvidia-[0-9]+(-server)?-open-${KERNEL_RE}$" | sort -Vr); do
      suf="${pkg#linux-modules-nvidia-}"
      suf="${suf%-${KERNEL_REL}}"
      cand="nvidia-driver-${suf}"
      if apt-cache show "$cand" >/dev/null 2>&1; then
        OPEN_DRV="$cand"; KMOD_PKG="$pkg"; break
      fi
    done
  fi

  if [[ -n "$OPEN_DRV" && -n "$KMOD_PKG" ]]; then
    emit "[ocrbench-trial] Installing signed prebuilt open driver: ${OPEN_DRV} + ${KMOD_PKG}..."
    timeout 360 apt-get "${APT_OPTS[@]}" install -y -qq --no-install-recommends "$OPEN_DRV" "$KMOD_PKG" \
      || emit "[ocrbench-trial] warn: driver apt install exited $?"
  else
    emit "[ocrbench-trial] No prebuilt linux-modules-nvidia-*-open-${KERNEL_REL} found; falling back to ubuntu-drivers..."
    timeout 360 ubuntu-drivers install --gpgpu || emit "[ocrbench-trial] warn: ubuntu-drivers install exited $?"
  fi

  emit "[ocrbench-trial] Loading NVIDIA kernel modules (modprobe)..."
  modprobe nvidia || emit "[ocrbench-trial] warn: modprobe nvidia failed ($?)"
  modprobe nvidia-uvm || true
  modprobe nvidia-modeset || true
fi

if ! nvidia-smi >/dev/null 2>&1 && [[ ! -f /var/lib/ocrbench-trial-rebooted ]]; then
  mkdir -p /var/lib && touch /var/lib/ocrbench-trial-rebooted && sync
  emit "[ocrbench-trial] Rebooting once to activate NVIDIA kernel modules..."
  systemctl reboot; exit 0
fi

if nvidia-smi; then
  GPU_INFO="$(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>&1 | head -n 1 || true)"
  emit "=== OCRBENCH_GPU_CHECK_OK: ${GPU_INFO} ==="
else
  emit "=== OCRBENCH_GPU_CHECK_FAIL: nvidia-smi failed after driver install ==="
fi
emit "=== [ocrbench-trial] Boot check finished at $(date -Is); awaiting Compute Engine auto-DELETE ==="
sync
BOOTEOF
}

cleanup_templates() {
  local entry reg tpl
  [[ ${#CREATED_TEMPLATES[@]} -eq 0 ]] && return 0
  for entry in "${CREATED_TEMPLATES[@]}"; do
    [[ -z "$entry" ]] && continue
    reg="${entry%%:*}"; tpl="${entry#*:}"
    run_cmd_ignore_missing gcloud compute instance-templates delete "$tpl" --project="$PROJECT" --region="$reg" --quiet
  done
  CREATED_TEMPLATES=()
}

on_exit() {
  [[ -n "$STARTUP_FILE" && "$DRY_RUN" != true ]] && rm -f "$STARTUP_FILE"
  [[ -n "$CACHED_QUOTAS_FILE" && "$DRY_RUN" != true ]] && rm -f "$CACHED_QUOTAS_FILE"
  cleanup_templates
  if [[ "$DRY_RUN" != true && "$NO_LOG" != true ]]; then sleep 0.1; sync; fi
}

remove_tracked_template() {
  local target="$1" item updated=()
  for item in "${CREATED_TEMPLATES[@]+"${CREATED_TEMPLATES[@]}"}"; do
    [[ -n "$item" && "$item" != "$target" ]] && updated+=("$item")
  done
  CREATED_TEMPLATES=("${updated[@]+"${updated[@]}"}")
}

cleanup_all() {
  verify_existing_trial_vms
  echo "Cleaning up labeled trial VMs and temp templates with prefix '${PREFIX}'..."
  if [[ "$DRY_RUN" == true ]]; then
    local z reg suffix
    for z in "${ZONES_LIST[@]}"; do
      for suffix in l4 large; do delete_trial_vm_if_present "${PREFIX}-${suffix}" "$z"; done
    done
    for reg in "${REGIONS_LIST[@]}"; do
      for suffix in l4 large; do
        run_cmd_ignore_missing gcloud compute instance-templates delete "${PREFIX}-${suffix}-tpl" \
          --project="$PROJECT" --region="$reg" --quiet
      done
    done
    return 0
  fi
  local name zone reg
  while read -r name zone; do
    [[ -z "$name" ]] && continue
    delete_trial_vm_if_present "$name" "$zone"
  done < <(gcloud compute instances list --project="$PROJECT" \
    --filter="labels.ocrbench-trial=true AND name:(${PREFIX}-l4 ${PREFIX}-large)" \
    --format="value(name,zone.basename())" 2>/dev/null || true)
  while read -r name reg; do
    [[ -z "$name" || -z "$reg" ]] && continue
    run_cmd_ignore_missing gcloud compute instance-templates delete "$name" \
      --project="$PROJECT" --region="$reg" --quiet
  done < <(gcloud compute instance-templates list --project="$PROJECT" \
    --filter="name:(${PREFIX}-l4-tpl ${PREFIX}-large-tpl)" \
    --format="value(name,region.basename())" 2>/dev/null || true)
}

build_network_args() {
  local -n _arr="$1"
  local region="$2" net_parts=("nic-type=GVNIC")
  [[ -n "$NETWORK" ]] && net_parts+=("network=${NETWORK}")
  if [[ -n "$SUBNET" ]]; then net_parts+=("subnet=${SUBNET}")
  elif [[ "$NETWORK" == *-vpc ]]; then
    net_parts+=("subnet=${NETWORK%-vpc}-subnet-${region}")
    _arr+=(--tags="${NETWORK%-vpc}-vm")
  fi
  [[ "$NO_ADDRESS" == true ]] && net_parts+=("no-address")
  _arr+=(--network-interface="$(IFS=,; echo "${net_parts[*]}")")
}

# Creates Cloud Router + Cloud NAT on demand for the winning region only,
# staying well below GCP's 10-router global project quota across 40+ subnets.
ensure_region_nat() {
  local region="$1"
  [[ "$DRY_RUN" == true || "$NO_ADDRESS" != true || "$NETWORK" != *-vpc ]] && return 0
  local net_prefix="${NETWORK%-vpc}"
  local router="${net_prefix}-router-${region}"
  local nat="${net_prefix}-nat-${region}"
  local subnet="${SUBNET:-${net_prefix}-subnet-${region}}"
  if ! gcloud compute routers describe "$router" --region="$region" --project="$PROJECT" >/dev/null 2>&1; then
    local routers_json=""
    routers_json="$(gcloud compute routers list --project="$PROJECT" \
      --filter="name~'^${net_prefix}-router-'" --format="json(name,region,nats)" 2>/dev/null || printf '[]')"
    local active_regions=""
    active_regions="$(gcloud compute instances list --project="$PROJECT" \
      --filter="name~'^${net_prefix}-' AND status!=TERMINATED AND status!=STOPPED" \
      --format="value(zone.basename())" 2>/dev/null || true)"
    while read -r r_name r_reg r_nats; do
      [[ -z "$r_name" || -z "$r_reg" ]] && continue
      local n
      for n in ${r_nats//,/ }; do
        [[ -z "$n" ]] && continue
        gcloud compute routers nats delete "$n" --router="$r_name" --region="$r_reg" --project="$PROJECT" --quiet >/dev/null 2>&1 || true
      done
      gcloud compute routers delete "$r_name" --region="$r_reg" --project="$PROJECT" --quiet >/dev/null 2>&1 || true
    done < <(python3 - "$region" "$routers_json" "$active_regions" <<'PY'
import json, sys
target_reg = sys.argv[1]
try:
    routers = json.loads(sys.argv[2] or "[]")
except Exception:
    routers = []
if not isinstance(routers, list) or len(routers) < 8:
    sys.exit(0)
busy = {z.strip().rsplit("-", 1)[0] for z in sys.argv[3].splitlines() if "-" in z.strip()}
remaining = len(routers)
for entry in routers:
    if remaining < 8:
        break
    name = str(entry.get("name", ""))
    reg = str(entry.get("region", "")).rsplit("/", 1)[-1]
    if not name or not reg or reg == target_reg or reg in busy:
        continue
    nats = ",".join(str(n["name"]) for n in (entry.get("nats") or []) if n.get("name"))
    print(f"{name}\t{reg}\t{nats}")
    remaining -= 1
PY
    )
    echo "[info] Creating on-demand Cloud Router '${router}' in ${region}..."
    gcloud compute routers create "$router" --project="$PROJECT" --region="$region" --network="$NETWORK" --quiet >/dev/null
  fi
  if ! gcloud compute routers nats describe "$nat" --router="$router" --region="$region" --project="$PROJECT" >/dev/null 2>&1; then
    echo "[info] Creating on-demand Cloud NAT '${nat}' for subnet '${subnet}' in ${region}..."
    gcloud compute routers nats create "$nat" --router="$router" --region="$region" --project="$PROJECT" \
      --auto-allocate-nat-external-ips --nat-custom-subnet-ip-ranges="$subnet" \
      --enable-logging --log-filter=ERRORS_ONLY --quiet >/dev/null
  fi
}

try_zone_for_vm() {
  local suffix="$1" machine_type="$2" startup_file="$3" zone="$4" wait_dur="${5:-$WAIT_DURATION}"
  local region vm_name tpl_name disk_type tracked net_args=() err_file="" rc=0
  LAST_CREATE_ERR=""
  region="$(region_from_zone "$zone")"
  vm_name="${PREFIX}-${suffix}"; tpl_name="${PREFIX}-${suffix}-tpl"
  disk_type="$(boot_disk_type_for "$machine_type")"; tracked="${region}:${tpl_name}"
  delete_trial_vm_if_present "$vm_name" "$zone"
  run_cmd_ignore_missing gcloud compute instance-templates delete "$tpl_name" --project="$PROJECT" --region="$region" --quiet
  build_network_args net_args "$region"
  local common_args=(
    --project="$PROJECT" --machine-type="$machine_type"
    --provisioning-model=FLEX_START --max-run-duration="$MAX_RUN_DURATION"
    --instance-termination-action=DELETE --maintenance-policy=TERMINATE
    --no-restart-on-failure --no-service-account --no-scopes
    --image-family="$BOOT_IMAGE_FAMILY" --image-project="$BOOT_IMAGE_PROJECT"
    --boot-disk-type="$disk_type" --boot-disk-size="$BOOT_DISK_SIZE" --boot-disk-auto-delete
    --shielded-secure-boot --shielded-vtpm --shielded-integrity-monitoring
    --labels="ocrbench-trial=true,ocrbench-shape=${suffix}"
    --metadata-from-file="startup-script=${startup_file}" "${net_args[@]+"${net_args[@]}"}"
  )
  if [[ "$DRY_RUN" == true ]]; then
    if [[ "$USE_TEMPLATE" == true ]]; then
      run_cmd gcloud compute instance-templates create "$tpl_name" \
        --instance-template-region="$region" --region="$region" "${common_args[@]}"
      run_cmd gcloud compute instances create "$vm_name" --project="$PROJECT" --zone="$zone" \
        --source-instance-template="projects/${PROJECT}/regions/${region}/instanceTemplates/${tpl_name}" \
        --request-valid-for-duration="$wait_dur"
      run_cmd_ignore_missing gcloud compute instance-templates delete "$tpl_name" --project="$PROJECT" --region="$region" --quiet
    else
      run_cmd gcloud compute instances create "$vm_name" --zone="$zone" --request-valid-for-duration="$wait_dur" "${common_args[@]}"
    fi
    return 0
  fi

  err_file="$(mktemp "${TMPDIR:-/tmp}/ocrbench-create-err.XXXXXX")"
  if [[ "$USE_TEMPLATE" == true ]]; then
    if ! gcloud compute instance-templates create "$tpl_name" \
      --instance-template-region="$region" --region="$region" "${common_args[@]}" 2>"$err_file"; then
      LAST_CREATE_ERR="$(cat "$err_file" 2>/dev/null || true)"
      cat "$err_file" >&2
      rm -f "$err_file"
      return 1
    fi
    CREATED_TEMPLATES+=("$tracked")
    echo "[info] Requesting ${vm_name} (${machine_type}) in ${zone} (wait <= ${wait_dur})..."
    if ! gcloud compute instances create "$vm_name" --project="$PROJECT" --zone="$zone" \
      --source-instance-template="projects/${PROJECT}/regions/${region}/instanceTemplates/${tpl_name}" \
      --request-valid-for-duration="$wait_dur" 2>"$err_file"; then
      rc=1
      LAST_CREATE_ERR="$(cat "$err_file" 2>/dev/null || true)"
      cat "$err_file" >&2
    fi
    rm -f "$err_file"
    run_cmd_ignore_missing gcloud compute instance-templates delete "$tpl_name" --project="$PROJECT" --region="$region" --quiet
    remove_tracked_template "$tracked"
    return "$rc"
  fi
  echo "[info] Requesting ${vm_name} (${machine_type}) in ${zone} (wait <= ${wait_dur})..."
  if ! gcloud compute instances create "$vm_name" --zone="$zone" --request-valid-for-duration="$wait_dur" "${common_args[@]}" 2>"$err_file"; then
    rc=1
    LAST_CREATE_ERR="$(cat "$err_file" 2>/dev/null || true)"
    cat "$err_file" >&2
  fi
  rm -f "$err_file"
  return "$rc"
}

is_non_retryable_error() {
  local msg="${1^^}"
  [[ "$msg" == *"PERMISSION_DENIED"* || "$msg" == *"UNAUTHORIZED"* || "$msg" == *"INVALID_ARGUMENT"* ]] && return 0
  [[ "$msg" == *"GLOBAL/NETWORKS/"*"WAS NOT FOUND"* ]] && return 0
  return 1
}

launch_trial_vm() {
  local suffix="$1" machine_type="$2" startup_file="$3"
  local disk_type z reg probe_wait="$WAIT_DURATION" round=0
  local candidate_zones=() skip_regions=()
  disk_type="$(boot_disk_type_for "$machine_type")"
  echo ""; echo "--- Preparing ${PREFIX}-${suffix} (${machine_type}, boot disk: ${disk_type}) ---"
  discover_zones_for_machine candidate_zones "$machine_type"
  # Zonal FLEX_START requires >= 90s for DWS scheduling (0s fails immediately on stockout).
  [[ ${#candidate_zones[@]} -gt 1 && "$WAIT_DURATION_SET" == false ]] && probe_wait="90s"

  while :; do
    round=$((round + 1))
    skip_regions=()
    echo "[info] Round ${round}: searching ${#candidate_zones[@]} zone(s) for ${PREFIX}-${suffix} (${machine_type}, wait=${probe_wait})..."
    for z in "${candidate_zones[@]}"; do
      reg="$(region_from_zone "$z")"
      if array_contains "$reg" "${skip_regions[@]+"${skip_regions[@]}"}"; then
        continue
      fi
      if try_zone_for_vm "$suffix" "$machine_type" "$startup_file" "$z" "$probe_wait"; then
        [[ "$suffix" == "l4" ]] && LAUNCHED_ZONE_L4="$z" || LAUNCHED_ZONE_LARGE="$z"
        ensure_region_nat "$reg"
        if [[ "$DRY_RUN" == true && ${#candidate_zones[@]} -gt 1 ]]; then
          echo "[dry-run] Fallback zones if ${z} lacks capacity (${probe_wait} wait each, looping until found): $(IFS=,; echo "${candidate_zones[*]:1}")"
        fi
        return 0
      fi
      if is_non_retryable_error "$LAST_CREATE_ERR"; then
        echo "[error] Non-retryable error provisioning ${PREFIX}-${suffix} in ${z}; stopping loop." >&2
        return 1
      fi
      if [[ "${LAST_CREATE_ERR^^}" == *"QUOTA_EXCEEDED"* ]]; then
        echo "[warn] Quota exceeded in ${reg} for ${PREFIX}-${suffix}; skipping remaining zones in ${reg} this round." >&2
        skip_regions+=("$reg")
      else
        echo "[warn] ${PREFIX}-${suffix} could not provision in ${z} (wait=${probe_wait}); trying next candidate zone..." >&2
      fi
    done
    if [[ "$MAX_ROUNDS" -gt 0 && "$round" -ge "$MAX_ROUNDS" ]]; then
      return 1
    fi
    echo "[info] Round ${round} checked all ${#candidate_zones[@]} zone(s) for ${PREFIX}-${suffix}; retrying in ${RETRY_SLEEP}s until a machine is found..."
    sleep "$RETRY_SLEEP"
  done
}

print_followup_guide() {
  echo ""; echo "=== Reading the Flex-start trial results ==="
  echo "1. Watch VM status (PENDING -> RUNNING -> auto-deleted after ${MAX_RUN_DURATION}):"
  echo "   gcloud compute instances list --project=${PROJECT} --filter=\"labels.ocrbench-trial=true\" \\"
  echo "     --format=\"table(name,zone,machineType.basename(),status,scheduling.provisioningModel,scheduling.terminationTimestamp)\""
  echo "2. Read the GPU check from serial port 1 (no SSH; allow ~2-5 min for driver install + optional reboot):"
  if [[ "$SHAPE_FILTER" == "both" || "$SHAPE_FILTER" == "l4" ]]; then
    if [[ -n "$LAUNCHED_ZONE_L4" ]]; then
      echo "   gcloud compute instances get-serial-port-output ${PREFIX}-l4 --project=${PROJECT} --zone=${LAUNCHED_ZONE_L4} --port=1 | grep -E \"OCRBENCH_GPU_CHECK|NVIDIA|Driver\""
    else echo "   ${PREFIX}-l4: (not provisioned)"; fi
  fi
  if [[ "$SHAPE_FILTER" == "both" || "$SHAPE_FILTER" == "large" ]]; then
    if [[ -n "$LAUNCHED_ZONE_LARGE" ]]; then
      echo "   gcloud compute instances get-serial-port-output ${PREFIX}-large --project=${PROJECT} --zone=${LAUNCHED_ZONE_LARGE} --port=1 | grep -E \"OCRBENCH_GPU_CHECK|NVIDIA|Driver\""
    else echo "   ${PREFIX}-large: (not provisioned)"; fi
  fi
  echo "3. Clean up early:"
  echo "   $0 --cleanup --project=${PROJECT} --prefix=${PREFIX}"
}

main() {
  parse_args "$@"; prompt_missing; confirm_action
  setup_logging
  if [[ "$DRY_RUN" != true ]]; then trap on_exit EXIT; fi
  if [[ "$CLEANUP_ONLY" == true ]]; then cleanup_all; exit 0; fi
  resolve_network
  verify_existing_trial_vms
  STARTUP_FILE="/tmp/ocrbench-trial-gpu-check.sh"
  if [[ "$DRY_RUN" != true ]]; then
    STARTUP_FILE="$(mktemp /tmp/ocrbench-trial-gpu-check.XXXXXX.sh)"
    write_gpu_check_script "$STARTUP_FILE"
  fi
  local failures=0
  if [[ "$SHAPE_FILTER" == "both" || "$SHAPE_FILTER" == "l4" ]]; then
    launch_trial_vm "l4" "$L4_MACHINE_TYPE" "$STARTUP_FILE" || { echo "[warn] L4 trial VM failed." >&2; failures=$((failures + 1)); }
  fi
  if [[ "$SHAPE_FILTER" == "both" || "$SHAPE_FILTER" == "large" ]]; then
    launch_trial_vm "large" "$LARGE_MACHINE_TYPE" "$STARTUP_FILE" || { echo "[warn] Large-GPU trial VM failed." >&2; failures=$((failures + 1)); }
  fi
  print_followup_guide
  [[ "$failures" -gt 0 ]] && exit 1
  return 0
}

main "$@"
