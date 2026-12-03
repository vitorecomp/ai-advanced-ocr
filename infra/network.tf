# Private outbound-only global VPC network with per-region subnets and Cloud NAT:
# no external IPs on VMs and zero inbound firewall rules (Compute Engine's implied
# deny-ingress rule blocks all unsolicited inbound connections).

locals {
  effective_regions = toset(concat([var.region], var.regions))

  # Static, non-overlapping /24 ranges so appending or reordering regions never
  # forces subnet recreation. Unknown regions receive a deterministic /24 in
  # 10.42.128.0/17 based on md5(region).
  static_region_cidrs = {
    "us-central1"             = "10.42.0.0/24"
    "us-east1"                = "10.42.1.0/24"
    "us-east4"                = "10.42.2.0/24"
    "us-east5"                = "10.42.3.0/24"
    "us-west1"                = "10.42.4.0/24"
    "us-west2"                = "10.42.5.0/24"
    "us-west3"                = "10.42.6.0/24"
    "us-west4"                = "10.42.7.0/24"
    "us-south1"               = "10.42.8.0/24"
    "northamerica-northeast1" = "10.42.9.0/24"
    "northamerica-northeast2" = "10.42.10.0/24"
    "southamerica-east1"      = "10.42.11.0/24"
    "southamerica-west1"      = "10.42.12.0/24"
    "northamerica-south1"     = "10.42.13.0/24"
    "europe-west1"            = "10.42.16.0/24"
    "europe-west2"            = "10.42.17.0/24"
    "europe-west3"            = "10.42.18.0/24"
    "europe-west4"            = "10.42.19.0/24"
    "europe-west6"            = "10.42.20.0/24"
    "europe-west8"            = "10.42.21.0/24"
    "europe-west9"            = "10.42.22.0/24"
    "europe-north1"           = "10.42.23.0/24"
    "europe-central2"         = "10.42.24.0/24"
    "europe-west10"           = "10.42.25.0/24"
    "europe-west12"           = "10.42.26.0/24"
    "europe-southwest1"       = "10.42.27.0/24"
    "europe-north2"           = "10.42.28.0/24"
    "asia-east1"              = "10.42.32.0/24"
    "asia-east2"              = "10.42.33.0/24"
    "asia-northeast1"         = "10.42.34.0/24"
    "asia-northeast2"         = "10.42.35.0/24"
    "asia-northeast3"         = "10.42.36.0/24"
    "asia-south1"             = "10.42.37.0/24"
    "asia-south2"             = "10.42.38.0/24"
    "asia-southeast1"         = "10.42.39.0/24"
    "asia-southeast2"         = "10.42.40.0/24"
    "australia-southeast1"    = "10.42.41.0/24"
    "australia-southeast2"    = "10.42.42.0/24"
    "me-west1"                = "10.42.43.0/24"
    "me-central1"             = "10.42.44.0/24"
    "me-central2"             = "10.42.45.0/24"
    "africa-south1"           = "10.42.46.0/24"
  }

  region_cidrs = {
    for r in local.effective_regions : r => (
      r == var.region && var.subnet_cidr != "10.42.0.0/24"
      ? var.subnet_cidr
      : lookup(
        local.static_region_cidrs,
        r,
        "10.42.${parseint(substr(md5(r), 0, 2), 16) % 120 + 128}.0/24"
      )
    )
  }
}

resource "google_compute_network" "vpc" {
  project                 = var.project_id
  name                    = "${var.name_prefix}-vpc"
  auto_create_subnetworks = false
  routing_mode            = "REGIONAL"

  depends_on = [google_project_service.required]
}

resource "google_compute_subnetwork" "subnet" {
  for_each = local.effective_regions

  project                  = var.project_id
  name                     = "${var.name_prefix}-subnet-${each.key}"
  ip_cidr_range            = local.region_cidrs[each.key]
  region                   = each.key
  network                  = google_compute_network.vpc.id
  private_ip_google_access = true
}

resource "google_compute_router" "router" {
  for_each = local.effective_regions

  project = var.project_id
  name    = "${var.name_prefix}-router-${each.key}"
  region  = each.key
  network = google_compute_network.vpc.id
}

# Public Cloud NAT per region enables outbound HTTPS (GHCR, Hugging Face, Ubuntu/NVIDIA apt repos)
# for benchmark VMs that carry no public IP addresses.
resource "google_compute_router_nat" "nat" {
  for_each = local.effective_regions

  project                            = var.project_id
  name                               = "${var.name_prefix}-nat-${each.key}"
  router                             = google_compute_router.router[each.key].name
  region                             = each.key
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "LIST_OF_SUBNETWORKS"

  subnetwork {
    name                    = google_compute_subnetwork.subnet[each.key].id
    source_ip_ranges_to_nat = ["ALL_IP_RANGES"]
  }

  log_config {
    enable = true
    filter = "ERRORS_ONLY"
  }
}

resource "google_compute_firewall" "allow_egress" {
  project   = var.project_id
  name      = "${var.name_prefix}-allow-egress"
  network   = google_compute_network.vpc.id
  direction = "EGRESS"
  priority  = 1000

  destination_ranges = ["0.0.0.0/0"]
  target_tags        = ["${var.name_prefix}-vm"]

  allow {
    protocol = "all"
  }
}
