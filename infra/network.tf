# Private outbound-only VPC network: no external IPs on VMs and zero inbound firewall rules.
# Compute Engine's implied deny-ingress rule blocks all unsolicited inbound connections.

resource "google_compute_network" "vpc" {
  project                 = var.project_id
  name                    = "${var.name_prefix}-vpc"
  auto_create_subnetworks = false
  routing_mode            = "REGIONAL"

  depends_on = [google_project_service.required]
}

resource "google_compute_subnetwork" "subnet" {
  project                  = var.project_id
  name                     = "${var.name_prefix}-subnet-${var.region}"
  ip_cidr_range            = var.subnet_cidr
  region                   = var.region
  network                  = google_compute_network.vpc.id
  private_ip_google_access = true
}

resource "google_compute_router" "router" {
  project = var.project_id
  name    = "${var.name_prefix}-router-${var.region}"
  region  = var.region
  network = google_compute_network.vpc.id
}

# Public Cloud NAT enables outbound HTTPS (GHCR, Hugging Face, Ubuntu/NVIDIA apt repos)
# for benchmark VMs that carry no public IP addresses.
resource "google_compute_router_nat" "nat" {
  project                            = var.project_id
  name                               = "${var.name_prefix}-nat-${var.region}"
  router                             = google_compute_router.router.name
  region                             = var.region
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "LIST_OF_SUBNETWORKS"

  subnetwork {
    name                    = google_compute_subnetwork.subnet.id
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
