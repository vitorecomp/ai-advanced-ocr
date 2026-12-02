locals {
  effective_working_bucket_name = trim(
    lower(
      trimspace(var.working_bucket_name) != "" ? trimspace(var.working_bucket_name) : substr(
        replace(lower("${var.project_id}-${var.name_prefix}-work-${var.region}"), "/[^a-z0-9-]/", "-"),
        0,
        63
      )
    ),
    "-"
  )
}

# Disposable working bucket for prepared dataset pages, job lists, in-flight outputs, and VM logs.
resource "google_storage_bucket" "working" {
  project                     = var.project_id
  name                        = local.effective_working_bucket_name
  location                    = upper(var.region)
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.working_bucket_force_destroy
  labels                      = var.labels

  lifecycle_rule {
    condition {
      age = var.working_bucket_retention_days
    }
    action {
      type = "Delete"
    }
  }

  depends_on = [google_project_service.required]
}
