output "network_name" {
  description = "Name of the private outbound-only VPC network."
  value       = google_compute_network.vpc.name
}

output "subnetwork_self_link" {
  description = "Self link of the private regional subnetwork."
  value       = google_compute_subnetwork.subnet.self_link
}

output "working_bucket_name" {
  description = "Name of the disposable GCS working bucket."
  value       = google_storage_bucket.working.name
}

output "runner_service_account_email" {
  description = "Email of the least-privilege benchmark VM service account."
  value       = google_service_account.runner.email
}

output "hf_secret_id" {
  description = "Secret Manager secret ID for the Hugging Face read-only token."
  value       = google_secret_manager_secret.hf_token.secret_id
}

output "instance_templates" {
  description = "Map of benchmark instance templates keyed by <shape>_<provisioning>."
  value = {
    for k, tpl in google_compute_instance_template.runner : k => {
      id                 = tpl.id
      self_link_unique   = tpl.self_link_unique
      shape              = local.template_matrix[k].shape_id
      machine_type       = local.template_matrix[k].machine_type
      provisioning_model = local.template_matrix[k].provisioning_model
      boot_disk_type     = local.template_matrix[k].boot_disk_type
    }
  }
}
