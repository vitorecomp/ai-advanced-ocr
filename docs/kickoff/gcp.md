# Kickoff Verification: Google Cloud Platform (`infra/`)

> **Verification date:** 2026-12-02  
> **Source policy:** Every external fact below carries its canonical URL and an explicit status label: **confirmed at source** (verified directly on the official documentation, pricing page, or provider repository) or **not confirmed**.

---

## (a) Flex-start Provisioning Model

| Topic | Verified Fact | Status & Source |
|---|---|---|
| Provisioning model name | `FLEX_START` (powered by Dynamic Workload Scheduler / DWS). | **confirmed at source** — [Provisioning models](https://docs.cloud.google.com/compute/docs/instances/provisioning-models), [Create a Flex-start VM](https://docs.cloud.google.com/compute/docs/instances/create-flex-start-vm) |
| Required scheduling & request fields | REST: `scheduling.provisioningModel = "FLEX_START"`, `scheduling.maxRunDuration`, `scheduling.instanceTerminationAction`, `scheduling.onHostMaintenance = "TERMINATE"`, `scheduling.automaticRestart = false`, and `params.requestValidForDuration`.<br>`gcloud`: `--provisioning-model=FLEX_START`, `--max-run-duration`, `--instance-termination-action`, `--maintenance-policy=TERMINATE`, `--no-restart-on-failure`, `--request-valid-for-duration`.<br>Terraform (`google_compute_instance_template`): `scheduling { provisioning_model = "FLEX_START", automatic_restart = false, on_host_maintenance = "TERMINATE", instance_termination_action = "DELETE", max_run_duration { seconds = ... } }`. | **confirmed at source** — [Create a Flex-start VM](https://docs.cloud.google.com/compute/docs/instances/create-flex-start-vm), [Terraform `google_compute_instance_template`](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/compute_instance_template) ([upstream doc](https://raw.githubusercontent.com/hashicorp/terraform-provider-google/main/website/docs/r/compute_instance_template.html.markdown)) |
| Run duration (`maxRunDuration`) | **10 minutes (`600s`) minimum to 7 days (`168h` / `604800s`) maximum** via `gcloud`/REST (Console UI documents `0.01` to `168` hours). Our 15-minute (`900s`) trial sits safely inside both ranges. | **confirmed at source** — [Provisioning models](https://docs.cloud.google.com/compute/docs/instances/provisioning-models), [Create a Flex-start VM](https://docs.cloud.google.com/compute/docs/instances/create-flex-start-vm) |
| Action at end (`instanceTerminationAction`) | `DELETE` or `STOP` for standalone Flex-start VMs. MIGs require `DELETE`. Terraform's `google_compute_instance_template` docs specify `DELETE` when `provisioning_model = "FLEX_START"`. (`STOP` with attached Local SSD requires `discardLocalSsd = true`.) | **confirmed at source** — [About Flex-start VMs](https://docs.cloud.google.com/compute/docs/instances/about-flex-start-vms), [Terraform `google_compute_instance_template`](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/compute_instance_template) |
| Wait time (`requestValidForDuration`) | Standalone VMs: either **`0s`** (immediate allocation only; recommended when any zone in the region is acceptable) or **`90s` to `7,200s` (2 hours)** (VM stays in `PENDING` state until allocated or the wait expires, in which case creation fails). MIG resize/target-size requests wait until capacity is available or cancelled. | **confirmed at source** — [About Flex-start VMs](https://docs.cloud.google.com/compute/docs/instances/about-flex-start-vms), [Create a Flex-start VM](https://docs.cloud.google.com/compute/docs/instances/create-flex-start-vm) |
| Quota drawn on | Draws on **preemptible quota** (vCPUs, memory, GPUs, Local SSDs). `provisioning-models` notes that if a project lacks preemptible quota, **standard quota** is consumed. If quota is insufficient, a standalone Flex-start creation stays `PENDING` until `requestValidForDuration` expires and then fails. | **confirmed at source** — [Provisioning models](https://docs.cloud.google.com/compute/docs/instances/provisioning-models), [About Flex-start VMs](https://docs.cloud.google.com/compute/docs/instances/about-flex-start-vms) |
| Supported machine families & regions | Supported series: **A4, A3, A2, G4, G2**, **N1 with GPUs**, **TPU7x / TPU v6e / TPU v5p**, and **H4D** (i.e., all GPU machine types except A4X/A4X Max). **C4 is NOT supported** (so `cpu16` uses Spot). For GPUs, Flex-start is available in **all zones where the GPU machine type is available**. | **confirmed at source** — [Provisioning models](https://docs.cloud.google.com/compute/docs/instances/provisioning-models), [About Flex-start VMs](https://docs.cloud.google.com/compute/docs/instances/about-flex-start-vms), [GPU regions and zones](https://docs.cloud.google.com/compute/docs/regions-zones/gpu-regions-zones) |
| Price discount | Up to **53%** on **A4, A3, A2, G4, and TPU** (vCPUs, memory, GPUs, Local SSDs); up to **25%** on **H4D**. **Other supported machine types — notably G2 (NVIDIA L4) and N1+GPU — are NOT eligible for a Flex-start discount** and are billed at standard on-demand pricing (`"See on-demand pricing"`). Specifically in `us-central1`: `g4-standard-48` is `$2.25/hr` (**50.0% off** `$4.49993/hr`), `a2-highgpu-1g` is `$2.00/hr` (**45.6% off** `$3.673385/hr`), and `g2-standard-8` shows `N/A` (pays `$0.853624312/hr` on-demand). | **confirmed at source** — [Provisioning models](https://docs.cloud.google.com/compute/docs/instances/provisioning-models), [DWS pricing](https://cloud.google.com/products/dws/pricing), [Accelerator-optimized pricing](https://cloud.google.com/products/compute/pricing/accelerator-optimized) |
| Instance templates with `FLEX_START` | Both global (`instanceTemplates` / `google_compute_instance_template`) and regional (`regionInstanceTemplates` / `google_compute_region_instance_template`) templates support `provisioning_model = "FLEX_START"`, `max_run_duration`, `instance_termination_action = "DELETE"`, `automatic_restart = false`, and `on_host_maintenance = "TERMINATE"`. **`requestValidForDuration` is NOT a template field** — REST states `params.requestValidForDuration` is *"Relevant only for Instances.Insert API"*.<br>For multi-region failover, `google_compute_region_instance_template` is preferred: each template is scoped to its `region` (so `name_prefix` stays `<= 33` chars, safely within Terraform's `<= 37`-char rule for the `YYYYmmddHHSSssss` + 8-digit counter suffix and Compute Engine's 63-char name limit, even for long region names like `southamerica-east1`). `google_compute_region_instance_template` exports `id` (`projects/<project>/regions/<region>/instanceTemplates/<name>`) and `self_link` (full regional URI; it does not export `self_link_unique`), which `gcloud compute instances create --source-instance-template=<regional-uri>` accepts directly. | **confirmed at source** for regional/global template scheduling fields, `name_prefix` length rules (`<= 37` / `38-54` / `63`), `self_link`/`id` attributes, `Instances.Insert`-only `requestValidForDuration`, and regional `--source-instance-template` URI syntax — [REST `instances.insert`](https://docs.cloud.google.com/compute/docs/reference/rest/v1/instances/insert), [Create VM from instance template](https://cloud.google.com/compute/docs/instances/create-vm-from-instance-template), [Create a Flex-start VM](https://docs.cloud.google.com/compute/docs/instances/create-flex-start-vm), [Terraform `google_compute_region_instance_template`](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/compute_region_instance_template) ([upstream doc](https://raw.githubusercontent.com/hashicorp/terraform-provider-google/main/website/docs/r/compute_region_instance_template.html.markdown)). End-to-end live API acceptance of `--source-instance-template` + `FLEX_START` + `--request-valid-for-duration` is **not confirmed** (verified by running `infra/trial/flex_start_trial.sh`). |

---

## (b) Spot VMs: Time Limit & Delete-at-End Fields

| Field | Spot Behavior | Status & Source |
|---|---|---|
| Provisioning model & scheduling | `provisioning_model = "SPOT"`, `preemptible = true`, `automatic_restart = false`, `on_host_maintenance = "TERMINATE"` (required on GPU shapes; valid on C4). | **confirmed at source** — [Spot VMs](https://docs.cloud.google.com/compute/docs/instances/spot), [Terraform `google_compute_instance_template`](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/compute_instance_template) |
| `maxRunDuration` / `max_run_duration` | Supported identically on Spot VMs (REST `scheduling.maxRunDuration`, `gcloud --max-run-duration`, Terraform `max_run_duration { seconds = ... }`). Allowed range: **30 seconds (`30s`) to 120 days (`120d`)**. | **confirmed at source** — [Limit the runtime of a VM](https://docs.cloud.google.com/compute/docs/instances/limit-vm-runtime) |
| `instanceTerminationAction` / `instance_termination_action` | Accepts `DELETE` or `STOP`. Optional on Spot VMs — **defaults to `STOP` if omitted**. Setting `DELETE` explicitly ensures the VM is permanently deleted both on preemption and when `maxRunDuration` expires. | **confirmed at source** — [Limit the runtime of a VM](https://docs.cloud.google.com/compute/docs/instances/limit-vm-runtime), [gcloud `compute instances create`](https://docs.cloud.google.com/sdk/gcloud/reference/compute/instances/create) |
| Quota | Draws on preemptible quota, falling back to standard quota if preemptible quota is absent. | **confirmed at source** — [Provisioning models](https://docs.cloud.google.com/compute/docs/instances/provisioning-models) |

---

## (c) Machine Shapes & Regional Availability

All specifications and zone tables below are **confirmed at source** from [General-purpose machine family](https://docs.cloud.google.com/compute/docs/general-purpose-machines), [Accelerator-optimized machine family](https://docs.cloud.google.com/compute/docs/accelerator-optimized-machines), [Regions and zones](https://docs.cloud.google.com/compute/docs/regions-zones), and [GPU regions and zones](https://docs.cloud.google.com/compute/docs/regions-zones/gpu-regions-zones).

| Shape ID | Machine Type | vCPU | RAM | GPU (VRAM) | Boot Disk Requirement | `us-central1` Zones | `southamerica-east1` Zones |
|---|---|---|---|---|---|---|---|
| `cpu16` | `c4-standard-16` | 16 | 60 GiB | None | **Hyperdisk only** (`hyperdisk-balanced`); Persistent Disk unsupported | **Yes:** `a, b, c, f` | **Yes:** `a, b, c` |
| `l4` | `g2-standard-8` | 8 | 32 GiB | 1× NVIDIA L4 (24 GB) | **Persistent Disk** (`pd-balanced` or `pd-ssd`); `pd-standard` and `hyperdisk-balanced` unsupported | **Yes:** `a, b, c` (not `f`) | **No** (only `G4` and `N1+T4` exist) |
| `rtxpro6000` (recommended `large`) | `g4-standard-48` | 48 | 180 GiB | 1× NVIDIA RTX PRO 6000 Blackwell (96 GB GDDR7) | **Hyperdisk only** (`hyperdisk-balanced` is the only supported boot disk); Persistent Disk unsupported; Titanium SSD optional (up to 1,500 GiB) | **Yes:** `b, c, f` (not `a`) | **Yes:** `a, b` (not `c`) |
| `a100_40gb` (alternative `large`) | `a2-highgpu-1g` | 12 | 85 GiB | 1× NVIDIA A100 (40 GB) | **Persistent Disk** (`pd-balanced`, `pd-ssd`, or `pd-standard`) | **Yes:** `a, b, c, f` | **No** |

**Key operational findings:**
1. **`g4-standard-48` (RTX PRO 6000 96 GB) is the stronger `large` shape:** 2.4× the VRAM of `a2-highgpu-1g`, 50% Flex-start discount (`$2.25/hr`), and available in all curated failover regions plus `southamerica-east1`.
2. **Zone overlap in `us-central1`:** Only **`us-central1-b`** and **`us-central1-c`** offer **all four** machine types (`c4-standard-16`, `g2-standard-8`, `g4-standard-48`, `a2-highgpu-1g`). `us-central1-a` lacks G4; `us-central1-f` lacks G2.
3. **Hyperdisk vs. Persistent Disk:** `infra/templates.tf` and `infra/trial/flex_start_trial.sh` must use `hyperdisk-balanced` on `c4-standard-16` and `g4-standard-48`, and `pd-balanced` on `g2-standard-8` and `a2-highgpu-1g`.

### Curated Multi-Region Failover Pool (`confirmed at source`)

Verified directly on [Regions and zones](https://cloud.google.com/compute/docs/regions-zones) and [GPU regions and zones](https://cloud.google.com/compute/docs/gpus/gpu-regions-zones) (2026-12-02; standard zones only — AI zone `europe-west4-ai1a` is excluded):

| Region | In Default Pool? | `cpu16` (`c4-standard-16`) | `l4` (`g2-standard-8`) | `rtxpro6000` (`g4-standard-48`) | `a100_40gb` (`a2-highgpu-1g`, A2 Standard) |
|---|---|---|---|---|---|
| `us-central1` | **Yes** *(primary)* | `a, b, c, f` | `a, b, c` | `b, c, f` | `a, b, c, f` |
| `us-east1` | **Yes** | `b, c, d` | `b, c` | `b, d` | `b` |
| `us-east4` | **Yes** | `a, b, c` | `a, c` | `b, c` | **No** *(`us-east4-c` has A2 Ultra only)* |
| `us-west1` | **Yes** | `a, b, c` | `a, b` | `a, b, c` | `b` |
| `us-west4` | **Yes** | `a, b, c` | `a, c` | `a, b, c` | `b` |
| `europe-west4` | **Yes** | `a, b, c` | `a, b, c` | `a, b, c` | `a, b` |
| `southamerica-east1` | Optional | `a, b, c` | **No** | `a, b` | **No** |

- Every region in `DEFAULT_REGIONS` (`us-central1`, `us-east1`, `us-east4`, `us-west1`, `us-west4`, `europe-west4`) supports all three primary benchmark shapes (`cpu16`, `l4`, `rtxpro6000`), and 5 of 6 support `a100_40gb`. `infra/templates.tf` filters regional templates by each shape's verified supported regions so unsupported `(region, shape)` combinations are never created.

---

## (d) Hourly Prices & Cloud Billing Catalog Access

### Compute + GPU Hourly List Prices (USD / hour, excluding boot disk)

All compute, GPU, Spot, CUD, and DWS Flex-start rates below are **confirmed at source** from Google Cloud's official pricing pages captured on 2026-12-02:
- [Accelerator-optimized pricing](https://cloud.google.com/products/compute/pricing/accelerator-optimized)
- [General-purpose pricing](https://cloud.google.com/products/compute/pricing/general-purpose)
- [DWS pricing](https://cloud.google.com/products/dws/pricing)
- [Spot VMs pricing](https://cloud.google.com/spot-vms/pricing)

#### Reference region: `us-central1` (Iowa)

| Machine Type | On-Demand | Flex-start (DWS) | Spot | 1-Yr Resource CUD | 3-Yr Resource CUD | 1-Yr Flexible CUD | 3-Yr Flexible CUD |
|---|---:|---:|---:|---:|---:|---:|---:|
| `c4-standard-16` | `$0.79068` | N/A (unsupported) | `$0.47326` | `$0.49814` | `$0.355808` | `$0.5692896` | `$0.4269672` |
| `g2-standard-8` (1× L4) | `$0.853624312` | `$0.853624312` *(no discount)* | `$0.510832` | `$0.537783319` | `$0.38413094` | `$0.674363181` | `$0.486565857` |
| `g4-standard-48` (1× RTX PRO 6000) | `$4.49993` | `$2.2500` *(50.0% off)* | `$1.73788` | `$3.105` | `$1.97945` | `$3.7799412` | `$2.6099594` |
| `a2-highgpu-1g` (1× A100 40 GB) | `$3.673385` | `$2.0000` *(45.6% off)* | `$2.20401` | `$2.31420704` | `$1.285708338` | N/A | N/A |

#### Secondary region: `southamerica-east1` (São Paulo)

| Machine Type | Available? | On-Demand | Flex-start (DWS) | Spot | 1-Yr Resource CUD | 3-Yr Resource CUD | 1-Yr Flexible CUD | 3-Yr Flexible CUD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `c4-standard-16` | **Yes** | `$1.25552084` | N/A (unsupported) | `$0.4572` | `$0.79099656` | `$0.56498746` | `$0.903975008` | `$0.67798126` |
| `g4-standard-48` | **Yes** | `$6.4341` | `$2.2500` *(listed)* | `$3.45962` | `$4.43976` | `$2.8305444` | `$5.404644` | `$3.731778` |
| `g2-standard-8` | **No** *(not offered in any zone)* | — | — | — | — | — | — | — |
| `a2-highgpu-1g` | **No** *(not offered in any zone)* | — | — | — | — | — | — | — |

*(Note: The `dws/pricing` page carries a banner noting Flex-start and Calendar Mode prices are subject to scheduled updates, and Spot prices fluctuate dynamically. In `pricing/gcp/<date>.yaml`, `cud_1y` and `cud_3y` should record Compute Resource CUDs because they represent the deepest machine-specific commitment and are the only CUD tier available across all four shapes.)*

### Boot Disk Hourly Prices (USD / GiB-hour and 100 GiB Boot Disk)

All disk prices below are **confirmed at source** from [Disks and images pricing](https://cloud.google.com/compute/disks-image-pricing) and [About Hyperdisk](https://docs.cloud.google.com/compute/docs/disks/hyperdisks).

- **Hyperdisk Balanced baseline:** Provisioned IOPS up to **3,000 IOPS** and throughput up to **140 MiB/s** are included at **$0 extra**; only capacity above those baselines is billed.

| Disk Type | `us-central1` (/ GiB-hr) | `us-central1` (100 GiB / hr) | `southamerica-east1` (/ GiB-hr) | `southamerica-east1` (100 GiB / hr) |
|---|---:|---:|---:|---:|
| `hyperdisk-balanced` (≤3,000 IOPS, ≤140 MiB/s) | `$0.000109589` (`$0.08/GiB-mo`) | `$0.0109589` | `$0.000173973` (`$0.127/GiB-mo`) | `$0.0173973` |
| `pd-balanced` | `$0.000136986` (`$0.10/GiB-mo`) | `$0.0136986` | `$0.000205479` (`$0.15/GiB-mo`) | `$0.0205479` |

*(For reference, adding a 100 GiB boot disk in `us-central1` adds `$0.0110/hr` to `c4-standard-16` / `g4-standard-48` and `$0.0137/hr` to `g2-standard-8` / `a2-highgpu-1g`.)*

### Can the Cloud Billing Catalog API Be Read Without Project Credentials?

- **No — project credentials are required.** **confirmed at source** — [Cloud Billing Catalog API](https://docs.cloud.google.com/billing/v1/how-tos/catalog-api): *"Before you can use the Cloud Billing Catalog API, you'll need to enable the Cloud Billing API and get an API key."* Calling `GET https://cloudbilling.googleapis.com/v1/services` or `/v1/services/6F81-5844-456A/skus` requires either a GCP project API key (`?key=API_KEY`) or authenticated credentials with a quota project.
- **Unauthenticated fallback:** Google Cloud's public pricing pages (`https://cloud.google.com/products/compute/pricing/*`, `https://cloud.google.com/spot-vms/pricing`, `https://cloud.google.com/compute/disks-image-pricing`) embed the full per-region pricing tables in public HTML and can be captured with zero cloud credentials. Our pricing capture script can support both (Cloud Billing Catalog API when an API key is supplied, and public pricing pages without credentials).

---

## (e) GPU Driver Route on Ubuntu 24.04

| Requirement | Verified Method | Status & Source |
|---|---|---|
| Base OS image | `ubuntu-os-cloud/ubuntu-2404-lts-amd64` with Shielded VM (**Secure Boot**, vTPM, Integrity Monitoring) enabled. | **confirmed at source** (Ubuntu 24.04 GCE image family; proven G4 setup) |
| Minimum NVIDIA driver branch | Google Cloud requires **R580 (`580.95.05` or later)** on Linux for **G4 (NVIDIA RTX PRO 6000)**, **G2 (NVIDIA L4)**, and **A2 (NVIDIA A100)** (CUDA 13.1+ for G4, 13.0+ for G2/A2). | **confirmed at source** — [Install GPU drivers](https://docs.cloud.google.com/compute/docs/gpus/install-drivers-gpu) |
| Open kernel module compatibility | NVIDIA's open GPU kernel modules support Turing and later architectures and explicitly list **NVIDIA RTX PRO 6000 Blackwell Server Edition** (`2BB5`), **NVIDIA L4** (`27B8`), and **NVIDIA A100** (`20B0` / `20B2` / `20B5` / `20F1`). | **confirmed at source** — [NVIDIA `open-gpu-kernel-modules` README](https://raw.githubusercontent.com/NVIDIA/open-gpu-kernel-modules/main/README.md) |
| Secure Boot driver installation | Google's standard Linux GPU installer scripts explicitly do **not** work on Secure Boot VMs. Instead, Canonical ships **pre-built, Secure-Boot-signed** open kernel module packages (`linux-modules-nvidia-<branch>(-server)?-open-$(uname -r)`) matching the GCE `linux-gcp` kernel, avoiding DKMS unsigned-module failures. | **confirmed at source** — [Install GPU drivers (Secure Boot note)](https://docs.cloud.google.com/compute/docs/gpus/install-drivers-gpu), [Ubuntu Server NVIDIA drivers installation](https://ubuntu.com/server/docs/how-to/graphics/install-nvidia-drivers/) |
| Boot sequence (proven on G4) | 1. Install `ubuntu-drivers-common`.<br>2. Query `ubuntu-drivers list --gpgpu` and select the latest `nvidia-driver-<ver>(-server)?-open` package.<br>3. Install both `nvidia-driver-<suffix>` and the matching signed kernel module `linux-modules-nvidia-<suffix>-$(uname -r)` via `apt-get`.<br>4. Run `modprobe nvidia nvidia-uvm nvidia-modeset` and check `nvidia-smi`.<br>5. If `nvidia-smi` fails on first boot, perform **at most one** guarded `systemctl reboot` (sentinel file under `/var/lib/`), disarming any self-delete `EXIT` trap before rebooting. | Method verified from Ubuntu Server docs + a proven G4 Ubuntu 24.04 setup; live execution on L4 and RTX PRO 6000 is verified via `infra/trial/flex_start_trial.sh`. |
| Container GPU passthrough (Podman) | Install `nvidia-container-toolkit`, generate the CDI specification (`nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml`), and pass `--device nvidia.com/gpu=all` to `podman run`. | **confirmed at source** — [NVIDIA Container Toolkit CDI support](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/cdi-support.html) |

---

## (f) Outbound-Only Networking & Prefix-Scoped IAM Condition

### Outbound-Only Networking Without Public IP Addresses

- **No public IPs:** Omit `access_config` from every `network_interface` block in `google_compute_instance_template`.
- **No inbound firewall rules:** Create a dedicated custom-mode VPC (`auto_create_subnetworks = false`) with zero `INGRESS` allow rules (Compute Engine's implied deny-ingress rule blocks all unsolicited inbound connections) and an `EGRESS` allow rule for outbound traffic.
- **Google APIs via Private Google Access:** Set `private_ip_google_access = true` on the regional subnet so VMs without external IPs reach Cloud Storage, Secret Manager, Compute Engine, and Cloud Logging internally. **confirmed at source** — [Private Google Access](https://docs.cloud.google.com/vpc/docs/private-google-access).
- **Internet egress via Cloud NAT:** Attach a regional `google_compute_router` and Public `google_compute_router_nat` (`nat_ip_allocate_option = "AUTO_ONLY"`, `source_subnetwork_ip_ranges_to_nat = "LIST_OF_SUBNETWORKS"`, `source_ip_ranges_to_nat = ["ALL_IP_RANGES"]`) so VMs pull container images (`ghcr.io`), Hugging Face weights, and Ubuntu/NVIDIA packages without public IPs. **confirmed at source** — [Cloud NAT overview](https://docs.cloud.google.com/nat/docs/overview), [Terraform `google_compute_router_nat`](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/compute_router_nat) ([upstream doc](https://raw.githubusercontent.com/hashicorp/terraform-provider-google/main/website/docs/r/compute_router_nat.html.markdown)).

### IAM Condition for Prefix-Scoped Self-Deletion

- **Compute Engine instance `resource.name` format:** `projects/<project-id>/zones/<zone-id>/instances/<instance-id>` with `resource.type == "compute.googleapis.com/Instance"`. **confirmed at source** — [Resource attributes for IAM Conditions](https://docs.cloud.google.com/iam/docs/conditions-resource-attributes).
- **`extract()` support:** `compute.googleapis.com/Instance` is explicitly listed as supporting `resource.name.extract()` in IAM Conditions. **confirmed at source** — [IAM Conditions attribute reference](https://docs.cloud.google.com/iam/docs/conditions-attribute-reference).
- **Least-privilege custom role + conditional binding:** Define a project-level custom role containing only `compute.instances.delete` (plus `compute.instances.get` if needed for status inspection) — never a broad predefined Compute role — and bind it to the VM service account with the zone-agnostic CEL condition:

```cel
resource.type == "compute.googleapis.com/Instance" &&
resource.name.extract("/instances/{name}").startsWith("ocrbench-")
```

- Because the custom role only grants instance-scoped permissions, no `resource.type != "compute.googleapis.com/Instance"` fallback is needed (and omitting it ensures the binding can never apply to any other resource type). For single-zone scoping, `resource.name.startsWith("projects/<project-id>/zones/<zone-id>/instances/ocrbench-")` is also valid and **confirmed at source** at [IAM Conditions attribute reference](https://docs.cloud.google.com/iam/docs/conditions-attribute-reference).
