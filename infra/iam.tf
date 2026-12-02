# Dedicated least-privilege service account for benchmark VMs.
# Holds no project-wide Editor/Owner/Compute Admin roles.

resource "google_service_account" "runner" {
  project      = var.project_id
  account_id   = "${var.name_prefix}-runner"
  display_name = "Benchmark runner VM service account (${var.name_prefix})"

  depends_on = [google_project_service.required]
}

# Read/write objects only inside the benchmark working bucket.
resource "google_storage_bucket_iam_member" "runner_working_bucket" {
  bucket = google_storage_bucket.working.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.runner.email}"
}

# Read only the Hugging Face token secret (never project-wide Secret Manager access).
resource "google_secret_manager_secret_iam_member" "runner_hf_secret" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.hf_token.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runner.email}"
}

# Write structured VM logs to Cloud Logging.
resource "google_project_iam_member" "runner_log_writer" {
  project = var.project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.runner.email}"
}

# Minimal custom role granting only VM instance inspection and deletion.
# role_id cannot contain hyphens per Google Cloud IAM rules.
resource "google_project_iam_custom_role" "vm_self_delete" {
  project     = var.project_id
  role_id     = "${replace(var.name_prefix, "-", "_")}_vm_self_delete"
  title       = "Benchmark VM Prefix-Scoped Self-Delete (${var.name_prefix})"
  description = "Allows benchmark VMs to inspect and delete only Compute Engine instances whose name carries the benchmark prefix."
  permissions = [
    "compute.instances.delete",
    "compute.instances.get",
  ]

  depends_on = [google_project_service.required]
}

# Bind self-delete permission strictly to Compute Engine instances whose name
# starts with "<name_prefix>-", across any zone in the project.
resource "google_project_iam_member" "runner_self_delete" {
  project = var.project_id
  role    = google_project_iam_custom_role.vm_self_delete.name
  member  = "serviceAccount:${google_service_account.runner.email}"

  condition {
    title       = "benchmark-instance-prefix-only"
    description = "Allow instance deletion only when the instance name begins with '${var.name_prefix}-'."
    expression  = "resource.type == \"compute.googleapis.com/Instance\" && resource.name.extract(\"/instances/{name}\").startsWith(\"${var.name_prefix}-\")"
  }
}
