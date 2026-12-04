#!/usr/bin/env bash
# Compute Engine startup script for OCR benchmark worker VMs (docs/design.md).
# Runs model containers offline (--network=none) with host-staged weights,
# uploads startup.log on every exit path, and self-deletes on exit (disarming
# self-delete only for a single guarded NVIDIA driver reboot).

set -uo pipefail
export DEBIAN_FRONTEND=noninteractive
export NEEDRESTART_SUSPEND=1
export PATH="/snap/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
export HOME="${HOME:-/root}"
LOG_FILE="/var/log/ocrbench-startup.log"
JOB_FILE="/tmp/ocrbench-job.json"
REBOOT_SENTINEL="/var/lib/ocrbench-driver-rebooted"
WORK_ROOT="${WORK_ROOT:-/work}"
REBOOTING=false
TEE_PID=""
APT_OPTS=(
  -o DPkg::Lock::Timeout=180
  -o Dpkg::Options::=--force-confdef
  -o Dpkg::Options::=--force-confold
)

PROJECT_ID="" BUCKET="" JOB_URI="" MACHINE_NAME="" ZONE="" HF_SECRET=""
SELF_NAME="" SELF_ZONE=""
RUN_ID="" SHAPE="" MACHINE_TYPE="" PROVISIONING="" IS_GPU="false"
CPU_PLATFORM="" GPU_MODEL="" DRIVER_VERSION=""

usage() {
  cat <<'EOF'
Usage: runner.sh [--help]
Compute Engine startup script for benchmark worker VMs. Reads instance metadata
(ocrbench-job-uri, ocrbench-bucket, ocrbench-machine-name, ocrbench-zone,
optional ocrbench-hf-secret), prepares GPU drivers and Podman, runs each test
container with --network=none, uploads outputs/logs/markers, and self-deletes.
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then usage; exit 0; fi

mds_get() {
  curl -fsSL --max-time 10 -H "Metadata-Flavor: Google" \
    "http://metadata.google.internal/computeMetadata/v1/$1" 2>/dev/null || true
}

upload_startup_log() {
  [[ -z "$BUCKET" || -z "$MACHINE_NAME" || ! -f "$LOG_FILE" ]] && return 0
  local dest="gs://${BUCKET}/machines/${MACHINE_NAME}/startup.log"
  [[ -n "$RUN_ID" && "$RUN_ID" != "null" ]] && dest="gs://${BUCKET}/runs/${RUN_ID}/machines/${MACHINE_NAME}/startup.log"
  timeout 60 gcloud storage cp "$LOG_FILE" "$dest" >/dev/null 2>&1 || true
}

self_delete_vm() {
  if [[ ! "$PROJECT_ID" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] \
    || [[ ! "$SELF_NAME" =~ ^ocrbench-[a-z0-9-]+$ ]] \
    || [[ ! "$SELF_ZONE" =~ ^[a-z0-9-]+$ ]]; then
    echo "[warn] Refusing self-delete: invalid authoritative identity (project='${PROJECT_ID}', name='${SELF_NAME}', zone='${SELF_ZONE}')." >&2
    return 0
  fi
  echo "[runner] Self-deleting VM ${SELF_NAME} in ${SELF_ZONE}..."
  if command -v gcloud >/dev/null 2>&1; then
    timeout 60 gcloud compute instances delete "$SELF_NAME" \
      --project="$PROJECT_ID" --zone="$SELF_ZONE" --quiet >/dev/null 2>&1 && return 0
  fi
  local token
  token="$(mds_get "instance/service-accounts/default/token" | jq -r '.access_token // empty' 2>/dev/null || true)"
  if [[ -n "$token" ]]; then
    curl -fsSL --max-time 30 -X DELETE -H "Authorization: Bearer ${token}" \
      "https://compute.googleapis.com/compute/v1/projects/${PROJECT_ID}/zones/${SELF_ZONE}/instances/${SELF_NAME}" \
      >/dev/null 2>&1 || true
  fi
}

on_exit() {
  local rc=$?
  local banner="=== [runner] Exiting at $(date -Is) (rc=${rc}, rebooting=${REBOOTING}) ==="
  echo "$banner"
  if [[ -n "$TEE_PID" ]]; then
    exec >/dev/null 2>&1
    wait "$TEE_PID" 2>/dev/null || true
    TEE_PID=""
  else
    [[ -f "$LOG_FILE" ]] && printf '%s\n' "$banner" >> "$LOG_FILE"
  fi
  sync
  upload_startup_log
  [[ "$REBOOTING" != "true" ]] && self_delete_vm
}

load_metadata() {
  PROJECT_ID="$(mds_get "project/project-id")"
  CPU_PLATFORM="$(mds_get "instance/cpu-platform")"
  SELF_NAME="$(mds_get "instance/name")"
  local zone_path
  zone_path="$(mds_get "instance/zone")"
  SELF_ZONE="${zone_path##*/}"

  JOB_URI="$(mds_get "instance/attributes/ocrbench-job-uri")"
  BUCKET="$(mds_get "instance/attributes/ocrbench-bucket")"
  MACHINE_NAME="$(mds_get "instance/attributes/ocrbench-machine-name")"
  ZONE="$(mds_get "instance/attributes/ocrbench-zone")"
  HF_SECRET="$(mds_get "instance/attributes/ocrbench-hf-secret")"
  [[ -z "$MACHINE_NAME" ]] && MACHINE_NAME="$SELF_NAME"
  [[ -z "$ZONE" ]] && ZONE="$SELF_ZONE"

  if [[ -z "$JOB_URI" || -z "$BUCKET" || -z "$MACHINE_NAME" || -z "$ZONE" ]] \
    || [[ ! "$BUCKET" =~ ^[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]$ ]]; then
    echo "[fatal] Missing or invalid required instance metadata." >&2
    exit 1
  fi
}

ensure_host_tools() {
  local pkgs=(ca-certificates curl gnupg jq podman python3 python3-yaml)
  if ! dpkg -s "${pkgs[@]}" >/dev/null 2>&1; then
    for _ in $(seq 1 15); do
      curl -fsSLI --max-time 3 https://archive.ubuntu.com >/dev/null 2>&1 && break
      sleep 3
    done
    apt-get "${APT_OPTS[@]}" update -qq || exit 1
    apt-get "${APT_OPTS[@]}" install -y -qq --no-install-recommends "${pkgs[@]}" || exit 1
  fi
  command -v podman >/dev/null 2>&1 && command -v gcloud >/dev/null 2>&1 || { echo "[fatal] podman and gcloud required." >&2; exit 1; }
}

sanitize_cdi_spec() {
  local spec_path="$1"
  python3 - "$spec_path" <<'PY'
import pathlib, sys, yaml

path = pathlib.Path(sys.argv[1])
spec = yaml.safe_load(path.read_text(encoding="utf-8"))
if not isinstance(spec, dict):
    sys.exit(1)

ver = str(spec.get("cdiVersion") or "")
parts = tuple(int(p) for p in ver.split(".") if p.isdigit())
# Ubuntu 24.04 ships Podman 4.9.x, whose CDI parser rejects v0.7+ fields like additionalGids.
if not parts or parts > (0, 6, 0):
    spec["cdiVersion"] = "0.6.0"

allowed_edits = {"env", "deviceNodes", "mounts", "hooks"}


def _clean_edits(edits: object) -> None:
    if isinstance(edits, dict):
        for key in list(edits):
            if key not in allowed_edits:
                edits.pop(key, None)


_clean_edits(spec.get("containerEdits"))
for dev in spec.get("devices") or []:
    if isinstance(dev, dict):
        _clean_edits(dev.get("containerEdits"))

path.write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
PY
}

ensure_gpu_and_cdi() {
  if ! nvidia-smi >/dev/null 2>&1; then
    echo "[runner] Installing Canonical Secure-Boot-signed NVIDIA open kernel driver..."
    apt-get "${APT_OPTS[@]}" update -qq || true
    apt-get "${APT_OPTS[@]}" install -y -qq --no-install-recommends ubuntu-drivers-common || true
    local kernel_rel kernel_re open_drv="" kmod_pkg="" cand suf pkg gpgpu_list
    kernel_rel="$(uname -r)"
    kernel_re="${kernel_rel//./\\.}"
    gpgpu_list="$(ubuntu-drivers list --gpgpu 2>/dev/null || true)"
    for cand in $(printf '%s\n' "$gpgpu_list" | tr ',' '\n' | grep -Eo 'nvidia-driver-[0-9]+(-server)?-open' | sort -Vr); do
      suf="${cand#nvidia-driver-}"
      pkg="linux-modules-nvidia-${suf}-${kernel_rel}"
      if apt-cache show "$pkg" >/dev/null 2>&1; then
        open_drv="$cand"; kmod_pkg="$pkg"; break
      fi
    done
    if [[ -z "$open_drv" ]]; then
      for pkg in $(apt-cache pkgnames "linux-modules-nvidia-" 2>/dev/null | grep -E "^linux-modules-nvidia-[0-9]+(-server)?-open-${kernel_re}$" | sort -Vr); do
        suf="${pkg#linux-modules-nvidia-}"
        suf="${suf%-${kernel_rel}}"
        cand="nvidia-driver-${suf}"
        if apt-cache show "$cand" >/dev/null 2>&1; then
          open_drv="$cand"; kmod_pkg="$pkg"; break
        fi
      done
    fi
    if [[ -n "$open_drv" && -n "$kmod_pkg" ]]; then
      echo "[runner] Selected signed prebuilt open driver: ${open_drv} + ${kmod_pkg}"
      apt-get "${APT_OPTS[@]}" install -y -qq --no-install-recommends "$open_drv" "$kmod_pkg" \
        || apt-get "${APT_OPTS[@]}" install -y -qq --no-install-recommends "$open_drv" || ubuntu-drivers install --gpgpu || true
    else
      ubuntu-drivers install --gpgpu || true
    fi
    modprobe nvidia || true
    modprobe nvidia-uvm || true
    modprobe nvidia-modeset || true
  fi
  if ! nvidia-smi >/dev/null 2>&1; then
    if [[ ! -f "$REBOOT_SENTINEL" ]]; then
      mkdir -p "$(dirname "$REBOOT_SENTINEL")" && touch "$REBOOT_SENTINEL" && sync
      REBOOTING=true
      echo "[runner] Rebooting once to activate signed NVIDIA kernel modules..."
      upload_startup_log; systemctl reboot; exit 0
    fi
    echo "[fatal] nvidia-smi still failed after guarded driver reboot." >&2; exit 1
  fi
  if ! command -v nvidia-ctk >/dev/null 2>&1; then
    echo "[runner] Installing nvidia-container-toolkit for Podman CDI..."
    curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor --yes -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg || exit 1
    curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
      | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
      > /etc/apt/sources.list.d/nvidia-container-toolkit.list || exit 1
    apt-get "${APT_OPTS[@]}" update -qq || exit 1
    apt-get "${APT_OPTS[@]}" install -y -qq --no-install-recommends nvidia-container-toolkit || exit 1
  fi
  systemctl stop nvidia-cdi-refresh.path nvidia-cdi-refresh.service >/dev/null 2>&1 || true
  mkdir -p /etc/cdi
  rm -f /etc/cdi/nvidia.yaml /etc/cdi/nvidia.json /var/run/cdi/nvidia.yaml /var/run/cdi/nvidia.json
  if ! nvidia-ctk cdi generate --feature-flag no-additional-gids-for-device-nodes --output=/etc/cdi/nvidia.yaml >/dev/null 2>&1; then
    nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml >/dev/null || exit 1
  fi
  sanitize_cdi_spec /etc/cdi/nvidia.yaml || exit 1
  echo "[runner] CDI spec ready: $(head -n 2 /etc/cdi/nvidia.yaml | tr '\n' ' ')"
  nvidia-ctk cdi list 2>&1 || true
  GPU_MODEL="$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n 1 | xargs)"
  DRIVER_VERSION="$(nvidia-smi --query-gpu=driver_version --format=csv,noheader | head -n 1 | xargs)"
  echo "[runner] GPU ready: ${GPU_MODEL} (driver ${DRIVER_VERSION})"
}

fetch_hf_token() {
  local secret_id="$1"
  [[ -z "$secret_id" ]] && return 0
  timeout 30 gcloud secrets versions access latest --secret="$secret_id" --project="$PROJECT_ID" 2>/dev/null || true
}

download_hf_repo_pinned() {
  local repo="$1" revision="$2" dest="$3" token="$4"
  HF_TOKEN_LOCAL="$token" python3 - "$repo" "$revision" "$dest" <<'PY'
import json, os, pathlib, sys, urllib.parse, urllib.request
class StripAuthRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req and urllib.parse.urlparse(newurl).netloc != urllib.parse.urlparse(req.full_url).netloc:
            for d in (new_req.headers, new_req.unredirected_hdrs):
                for k in [k for k in d if k.lower() == "authorization"]: del d[k]
        return new_req
opener = urllib.request.build_opener(StripAuthRedirect())
repo, rev, dest_root = sys.argv[1], sys.argv[2], pathlib.Path(sys.argv[3]).resolve()
hdrs = {"User-Agent": "ocrbench-runner"}
if os.environ.get("HF_TOKEN_LOCAL"): hdrs["Authorization"] = f"Bearer {os.environ['HF_TOKEN_LOCAL']}"
api = f"https://huggingface.co/api/models/{repo}/tree/{urllib.parse.quote(rev, safe='')}?recursive=true"
with opener.open(urllib.request.Request(api, headers=hdrs), timeout=60) as resp:
    entries = json.loads(resp.read().decode("utf-8"))
for item in entries:
    if item.get("type") != "file": continue
    target = (dest_root / item["path"]).resolve()
    if not target.is_relative_to(dest_root):
        raise ValueError(f"Unsafe Hugging Face path: {item['path']!r}")
    target.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://huggingface.co/{repo}/resolve/{urllib.parse.quote(rev, safe='')}/{urllib.parse.quote(item['path'], safe='/')}"
    with opener.open(urllib.request.Request(url, headers=hdrs), timeout=600) as r, open(target, "wb") as out:
        while chunk := r.read(1048576): out.write(chunk)
PY
}

stage_weights() {
  local test_json="$1" weights_dir="$2" secret_id="$3"
  local count non_baked=0 from_cache=0 from_origin=0
  count="$(jq '.weights | length' <<< "$test_json")" || return 1
  local i asset baked src repo rev gated aid target cache_uri token
  for ((i = 0; i < count; i++)); do
    asset="$(jq -c ".weights[$i]" <<< "$test_json")" || return 1
    baked="$(jq -r '.baked_in // false' <<< "$asset")"
    [[ "$baked" == "true" ]] && continue
    non_baked=$((non_baked + 1))
    aid="$(jq -r '.id' <<< "$asset")"
    src="$(jq -r '.source' <<< "$asset")"
    repo="$(jq -r '.repo // ""' <<< "$asset")"
    rev="$(jq -r '.revision // ""' <<< "$asset")"
    gated="$(jq -r '.gated // false' <<< "$asset")"
    target="${weights_dir}/${aid}"
    mkdir -p "$target"

    cache_uri="gs://${BUCKET}/weights/${repo}/${rev}"
    if [[ -n "$repo" && -n "$rev" ]] && gcloud storage ls "${cache_uri}/**" >/dev/null 2>&1; then
      gcloud storage cp -r "${cache_uri}/*" "${target}/" >/dev/null || return 1
      from_cache=$((from_cache + 1))
      continue
    fi

    if [[ "$src" == "huggingface" ]]; then
      token=""
      if [[ "$gated" == "true" ]]; then
        token="$(fetch_hf_token "$secret_id")"
        [[ -z "$token" ]] && { echo "[error] Gated HF asset ${repo} requires secret '${secret_id}'." >&2; return 1; }
      fi
      download_hf_repo_pinned "$repo" "$rev" "$target" "$token" || { unset token; return 1; }
      unset token
      from_origin=$((from_origin + 1))
    elif [[ "$src" == "url" ]]; then
      curl -fsSL --max-time 600 "$repo" -o "${target}/asset" || return 1
      from_origin=$((from_origin + 1))
    else
      echo "[error] Unsupported non-baked weight source '${src}' for asset '${aid}'." >&2
      return 1
    fi
  done

  if [[ "$non_baked" -eq 0 ]]; then printf 'baked_in\n'
  elif [[ "$from_cache" -gt 0 && "$from_origin" -eq 0 ]]; then printf 'gcs_cache\n'
  elif [[ "$from_cache" -gt 0 && "$from_origin" -gt 0 ]]; then printf 'mixed\n'
  else printf 'origin\n'
  fi
}

write_final_marker() {
  local out_uri="$1" marker_name="$2" test_key="$3" attempt="$4" status="$5"
  local rc="$6" pull_s="$7" dl_s="$8" w_src="$9" wall_s="${10}" reason_json="${11}"
  local tmp_marker="/tmp/ocrbench-marker.json" actual_zone="${SELF_ZONE:-$ZONE}" actual_region=""
  [[ "$actual_zone" == *-* ]] && actual_region="${actual_zone%-*}"
  jq -n \
    --arg test_key "$test_key" --arg run_id "$RUN_ID" --argjson attempt "$attempt" \
    --arg status "$status" --argjson exit_code "$rc" --arg finished_at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    --arg machine_name "$MACHINE_NAME" --arg zone "$actual_zone" --arg region "$actual_region" --arg shape "$SHAPE" \
    --arg machine_type "$MACHINE_TYPE" --arg provisioning "$PROVISIONING" \
    --arg cpu_platform "$CPU_PLATFORM" --arg gpu_model "$GPU_MODEL" --arg driver_version "$DRIVER_VERSION" \
    --argjson image_pull_seconds "$pull_s" --argjson weight_download_seconds "$dl_s" \
    --arg weights_source "$w_src" --argjson wall_seconds "$wall_s" --argjson failure_reason "$reason_json" \
    '{test_key:$test_key, run_id:$run_id, attempt:$attempt, status:$status, exit_code:$exit_code,
      finished_at:$finished_at, machine_name:$machine_name, zone:$zone, region:$region, shape:$shape,
      machine_type:$machine_type, provisioning:$provisioning, cpu_platform:$cpu_platform,
      gpu_model:($gpu_model|if .=="" then null else . end),
      driver_version:($driver_version|if .=="" then null else . end),
      image_pull_seconds:$image_pull_seconds, weight_download_seconds:$weight_download_seconds,
      weights_source:$weights_source, wall_seconds:$wall_seconds, failure_reason:$failure_reason}' \
    > "$tmp_marker" || return 1
  gcloud storage cp "$tmp_marker" "${out_uri}/${marker_name}" >/dev/null || { rm -f "$tmp_marker"; return 1; }
  rm -f "$tmp_marker"
}

record_failed_attempt() {
  local output_uri="$1" test_key="$2" attempt="$3" rc="$4"
  local pull_s="$5" dl_s="$6" w_src="$7" wall_s="$8" timeout_s="$9"
  local log_src="${10:-${WORK_ROOT}/logs/container.log}" timed_out="false" category="crashed" log_tail
  if [[ "$rc" -eq 124 ]] || [[ "$rc" -eq 137 && "$wall_s" -ge "$timeout_s" ]]; then
    timed_out="true"; category="timeout_exceeded"
  fi
  [[ ! -s "$log_src" && -s "${WORK_ROOT}/logs/pull.log" ]] && log_src="${WORK_ROOT}/logs/pull.log"
  [[ ! -s "$log_src" && -s "${WORK_ROOT}/logs/pre_container.log" ]] && log_src="${WORK_ROOT}/logs/pre_container.log"
  log_tail="$(tail -n 50 "$log_src" 2>/dev/null || true)"
  jq -n --arg run_id "$RUN_ID" --argjson attempt "$attempt" --argjson exit_code "$rc" \
    --argjson timed_out "$timed_out" --arg log_tail "$log_tail" --arg finished_at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    '{run_id:$run_id, attempt:$attempt, exit_code:$exit_code, timed_out:$timed_out, log_tail:$log_tail, finished_at:$finished_at}' \
    > /tmp/ocrbench-attempt.json || return 1
  gcloud storage cp /tmp/ocrbench-attempt.json "${output_uri}/attempts/${attempt}.json" >/dev/null || return 1
  rm -f /tmp/ocrbench-attempt.json
  if [[ "$attempt" -ge 2 ]]; then
    local promo_reason
    promo_reason="$(jq -cn --arg cat "$category" --arg msg "Test failed on attempt ${attempt} (exit ${rc})" '{category:$cat, message:$msg, detail:""}')"
    write_final_marker "$output_uri" "FAILED_PERMANENT.json" "$test_key" "$attempt" "failed_permanent" \
      "$rc" "$pull_s" "$dl_s" "$w_src" "$wall_s" "$promo_reason" || return 1
  fi
}

fail_pre_container() {
  local output_uri="$1" test_key="$2" step="$3" rc="$4"
  local pull_s="$5" dl_s="$6" w_src="$7" timeout_s="$8" err_file="$9"
  echo "[error] Pre-container step '${step}' failed for ${test_key} (rc=${rc}):" >&2
  [[ -s "$err_file" ]] && tail -n 20 "$err_file" >&2
  gcloud storage rsync -r "${WORK_ROOT}/logs" "${output_uri}/logs" >/dev/null 2>&1 || true
  local prior_attempts attempt
  prior_attempts="$(gcloud storage ls "${output_uri}/attempts/*.json" 2>/dev/null | wc -l | tr -d ' ')"
  attempt="$((prior_attempts + 1))"
  record_failed_attempt "$output_uri" "$test_key" "$attempt" "$rc" "$pull_s" "$dl_s" "$w_src" 0 "$timeout_s" "$err_file" || true
}

# Each model brings its own multi-GB image and weights: when a machine runs tests of several
# models, drop the cached images before the boot disk fills up (the next pull fetches again).
free_image_cache_if_low() {
  local min_free_gb="${1:-60}" avail_gb
  avail_gb="$(df --output=avail -BG / 2>/dev/null | tail -n 1 | tr -dc '0-9')"
  if [[ -n "$avail_gb" && "$avail_gb" -lt "$min_free_gb" ]]; then
    echo "[runner] ${avail_gb} GB free on disk: removing cached container images before the next test."
    podman rmi --all --force >/dev/null 2>&1 || true
  fi
}

run_single_test() {
  local test_json="$1" secret_id="$2"
  local test_key kind image_ref input_uri output_uri timeout_s cname
  test_key="$(jq -r '.test_key // empty' <<< "$test_json")"
  kind="$(jq -r '.kind // empty' <<< "$test_json")"
  image_ref="$(jq -r '.image_ref // empty' <<< "$test_json")"
  input_uri="$(jq -r '.input_gcs_uri // empty' <<< "$test_json")"
  output_uri="$(jq -r '.output_gcs_uri // empty' <<< "$test_json")"
  timeout_s="$(jq -r '.timeout_seconds // 7200' <<< "$test_json")"
  output_uri="${output_uri%/}"; input_uri="${input_uri%/}"

  if [[ -z "$test_key" || "$test_key" == "null" || ! "$test_key" =~ ^[a-zA-Z0-9_-]+$ ]] \
    || [[ -z "$kind" || -z "$image_ref" ]] \
    || [[ "$output_uri" != "gs://${BUCKET}/tests/${test_key}" ]] \
    || [[ "$input_uri" != "gs://${BUCKET}/"* || "$input_uri" == "gs://${BUCKET}/" || "$input_uri" == *".."* ]]; then
    echo "[error] Rejecting invalid test payload (test_key='${test_key}', input_uri='${input_uri}', output_uri='${output_uri}')." >&2
    return 1
  fi
  cname="ocrbench-${test_key:0:12}"

  if gcloud storage ls "${output_uri}/DONE.json" >/dev/null 2>&1 \
    || gcloud storage ls "${output_uri}/FAILED_PERMANENT.json" >/dev/null 2>&1; then
    echo "[runner] Skipping ${test_key}: final marker already exists."; return 0
  fi

  echo "[runner] Starting test ${test_key} (kind=${kind}, image=${image_ref})"
  rm -rf "${WORK_ROOT}/input" "${WORK_ROOT}/weights" "${WORK_ROOT}/output" "${WORK_ROOT}/logs"
  mkdir -p "${WORK_ROOT}/input" "${WORK_ROOT}/weights" "${WORK_ROOT}/output" "${WORK_ROOT}/logs"
  free_image_cache_if_low 60

  local t0 t1 dl_s=0 pull_s=0 wall_s=0 w_src="unknown" rc=0
  local pre_log="${WORK_ROOT}/logs/pre_container.log" pull_log="${WORK_ROOT}/logs/pull.log"
  gcloud storage rsync -r "$input_uri" "${WORK_ROOT}/input" >"$pre_log" 2>&1 || { fail_pre_container "$output_uri" "$test_key" "input_rsync" "$?" 0 0 "unknown" "$timeout_s" "$pre_log"; return 1; }
  jq '.model_config' <<< "$test_json" > "${WORK_ROOT}/input/model_config.json" 2>"$pre_log" || { fail_pre_container "$output_uri" "$test_key" "model_config" "$?" 0 0 "unknown" "$timeout_s" "$pre_log"; return 1; }
  t0="$(date +%s)"
  w_src="$(stage_weights "$test_json" "${WORK_ROOT}/weights" "$secret_id" 2>"$pre_log")" || { rc=$?; t1="$(date +%s)"; fail_pre_container "$output_uri" "$test_key" "stage_weights" "$rc" 0 "$((t1 - t0))" "origin" "$timeout_s" "$pre_log"; return 1; }
  t1="$(date +%s)"; dl_s="$((t1 - t0))"
  t0="$(date +%s)"
  podman pull "$image_ref" >"$pull_log" 2>&1 || { rc=$?; t1="$(date +%s)"; fail_pre_container "$output_uri" "$test_key" "podman_pull" "$rc" "$((t1 - t0))" "$dl_s" "$w_src" "$timeout_s" "$pull_log"; return 1; }
  t1="$(date +%s)"; pull_s="$((t1 - t0))"

  local gpu_args=()
  [[ "$IS_GPU" == "true" ]] && gpu_args=(--device nvidia.com/gpu=all --security-opt=label=disable --shm-size=4g)
  podman rm -f "$cname" >/dev/null 2>&1 || true

  t0="$(date +%s)"
  timeout --signal=TERM --kill-after=30 "$timeout_s" \
    podman run --rm --name "$cname" --network=none \
    --env HOME=/tmp --env HF_HUB_OFFLINE=1 --env TRANSFORMERS_OFFLINE=1 --env VLLM_HOST_IP=127.0.0.1 \
    --volume "${WORK_ROOT}/input:/work/input:ro" --volume "${WORK_ROOT}/weights:/work/weights:ro" --volume "${WORK_ROOT}/output:/work/output:rw" \
    "${gpu_args[@]+"${gpu_args[@]}"}" --entrypoint "" "$image_ref" \
    ocrbench-runner --mode "$kind" --input-dir /work/input --output-dir /work/output \
      --model-config /work/input/model_config.json --weights-dir /work/weights \
    >"${WORK_ROOT}/logs/container.log" 2>&1 || rc=$?
  t1="$(date +%s)"; wall_s="$((t1 - t0))"
  podman rm -f "$cname" >/dev/null 2>&1 || true

  gcloud storage rsync -r "${WORK_ROOT}/output" "${output_uri}/outputs" >/dev/null || return 1
  gcloud storage rsync -r "${WORK_ROOT}/logs" "${output_uri}/logs" >/dev/null || return 1

  local prior_attempts attempt
  prior_attempts="$(gcloud storage ls "${output_uri}/attempts/*.json" 2>/dev/null | wc -l | tr -d ' ')"
  attempt="$((prior_attempts + 1))"

  if [[ "$rc" -eq 0 ]]; then
    write_final_marker "$output_uri" "DONE.json" "$test_key" "$attempt" "finished" 0 "$pull_s" "$dl_s" "$w_src" "$wall_s" "null"
  elif [[ "$rc" -eq 2 ]]; then
    local reason_json='{"category":"model_error","message":"runner exited with code 2","detail":""}'
    if [[ -f "${WORK_ROOT}/output/run_meta.json" ]] && jq -e '.failure_reason != null' "${WORK_ROOT}/output/run_meta.json" >/dev/null 2>&1; then
      reason_json="$(jq -c '.failure_reason' "${WORK_ROOT}/output/run_meta.json")"
    fi
    write_final_marker "$output_uri" "FAILED_PERMANENT.json" "$test_key" "$attempt" "failed_permanent" 2 "$pull_s" "$dl_s" "$w_src" "$wall_s" "$reason_json"
  else
    record_failed_attempt "$output_uri" "$test_key" "$attempt" "$rc" "$pull_s" "$dl_s" "$w_src" "$wall_s" "$timeout_s"
  fi
}

main() {
  mkdir -p "$(dirname "$LOG_FILE")"
  local log_pipe="/tmp/ocrbench-log-pipe.$$"
  rm -f "$log_pipe"
  mkfifo "$log_pipe"
  tee -a "$LOG_FILE" < "$log_pipe" &
  TEE_PID=$!
  exec > "$log_pipe" 2>&1
  rm -f "$log_pipe"
  trap on_exit EXIT
  echo "=== [runner] Starting at $(date -Is) on $(hostname) ==="
  load_metadata
  ensure_host_tools
  gcloud storage cp "$JOB_URI" "$JOB_FILE" >/dev/null || exit 1
  RUN_ID="$(jq -r '.run_id // empty' "$JOB_FILE")"
  SHAPE="$(jq -r '.shape // empty' "$JOB_FILE")"
  MACHINE_TYPE="$(jq -r '.machine_type // empty' "$JOB_FILE")"
  PROVISIONING="$(jq -r '.provisioning // empty' "$JOB_FILE")"
  IS_GPU="$(jq -r '.gpu // false' "$JOB_FILE")"
  local job_secret count i test_json
  job_secret="$(jq -r '.hf_secret_name // empty' "$JOB_FILE")"
  [[ -n "$job_secret" ]] && HF_SECRET="$job_secret"
  [[ "$IS_GPU" == "true" ]] && ensure_gpu_and_cdi
  count="$(jq '.tests | length' "$JOB_FILE")" || exit 1
  echo "[runner] Loaded job ${JOB_URI}: run_id=${RUN_ID}, shape=${SHAPE}, tests=${count}"
  for ((i = 0; i < count; i++)); do
    test_json="$(jq -c ".tests[$i]" "$JOB_FILE")"
    run_single_test "$test_json" "$HF_SECRET" || echo "[warn] Test index ${i} hit transient error; continuing."
  done
  echo "=== [runner] Completed job list for ${MACHINE_NAME} ==="
}

main "$@"
