locals {
  required_apis = toset(concat(
    [
      "compute.googleapis.com",
      "storage.googleapis.com",
      "secretmanager.googleapis.com",
      "logging.googleapis.com",
      "iam.googleapis.com",
      "cloudresourcemanager.googleapis.com",
    ],
    trimspace(var.billing_account_id) != "" ? ["billingbudgets.googleapis.com"] : []
  ))
}

resource "google_project_service" "required" {
  for_each = local.required_apis

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}
