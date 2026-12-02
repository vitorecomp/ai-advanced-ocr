locals {
  shape_catalog = {
    cpu16 = {
      machine_type        = "c4-standard-16"
      boot_disk_type      = "hyperdisk-balanced"
      provisioning_models = ["SPOT"]
    }
    l4 = {
      machine_type        = "g2-standard-8"
      boot_disk_type      = "pd-balanced"
      provisioning_models = ["FLEX_START", "SPOT"]
    }
    rtxpro6000 = {
      machine_type        = "g4-standard-48"
      boot_disk_type      = "hyperdisk-balanced"
      provisioning_models = ["FLEX_START", "SPOT"]
    }
    a100_40gb = {
      machine_type        = "a2-highgpu-1g"
      boot_disk_type      = "pd-balanced"
      provisioning_models = ["FLEX_START", "SPOT"]
    }
  }

  template_matrix = merge([
    for shape_id in var.enabled_shapes : {
      for prov in local.shape_catalog[shape_id].provisioning_models :
      "${shape_id}_${lower(prov)}" => {
        shape_id           = shape_id
        machine_type       = local.shape_catalog[shape_id].machine_type
        boot_disk_type     = local.shape_catalog[shape_id].boot_disk_type
        provisioning_model = prov
        short_prov         = prov == "FLEX_START" ? "flex" : lower(prov)
        is_hyperdisk       = startswith(local.shape_catalog[shape_id].boot_disk_type, "hyperdisk")
      }
    }
  ]...)
}

# One instance template per enabled shape and provisioning model.
# Every template enforces:
#   - no external IP address (no access_config block),
#   - Shielded VM with Secure Boot enabled (Ubuntu 24.04 signed NVIDIA open modules),
#   - hard Compute Engine max_run_duration with instance_termination_action = "DELETE",
#   - least-privilege runner service account.
resource "google_compute_instance_template" "runner" {
  for_each = local.template_matrix

  project      = var.project_id
  name_prefix  = "${var.name_prefix}-${replace(each.value.shape_id, "_", "-")}-${each.value.short_prov}-"
  region       = var.region
  machine_type = each.value.machine_type
  tags         = ["${var.name_prefix}-vm"]

  labels = merge(var.labels, {
    ocrbench-shape        = replace(each.value.shape_id, "_", "-")
    ocrbench-provisioning = lower(replace(each.value.provisioning_model, "_", "-"))
  })

  disk {
    boot                   = true
    auto_delete            = true
    type                   = "PERSISTENT"
    mode                   = "READ_WRITE"
    source_image           = var.boot_image
    disk_type              = each.value.boot_disk_type
    disk_size_gb           = var.boot_disk_size_gb
    provisioned_iops       = each.value.is_hyperdisk ? 3000 : null
    provisioned_throughput = each.value.is_hyperdisk ? 140 : null
  }

  network_interface {
    subnetwork = google_compute_subnetwork.subnet.id
    nic_type   = "GVNIC"
  }

  scheduling {
    provisioning_model          = each.value.provisioning_model
    preemptible                 = each.value.provisioning_model == "SPOT"
    automatic_restart           = false
    on_host_maintenance         = "TERMINATE"
    instance_termination_action = "DELETE"

    max_run_duration {
      seconds = var.max_run_seconds
    }
  }

  shielded_instance_config {
    enable_secure_boot          = true
    enable_vtpm                 = true
    enable_integrity_monitoring = true
  }

  service_account {
    email  = google_service_account.runner.email
    scopes = ["https://www.googleapis.com/auth/cloud-platform"]
  }

  metadata = {
    block-project-ssh-keys = "TRUE"
    enable-oslogin         = "FALSE"
    startup-script         = file("${path.module}/startup/runner.sh")
  }

  lifecycle {
    create_before_destroy = true
  }

  depends_on = [
    google_compute_router_nat.nat,
    google_storage_bucket_iam_member.runner_working_bucket,
    google_secret_manager_secret_iam_member.runner_hf_secret,
    google_project_iam_member.runner_log_writer,
    google_project_iam_member.runner_self_delete,
  ]
}
