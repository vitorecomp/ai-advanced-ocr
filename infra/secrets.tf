# Empty Secret Manager container for the read-only Hugging Face token.
# Intentionally defines NO google_secret_manager_secret_version resource so
# the token value is written out-of-band by the CLI and never enters Terraform state.

resource "google_secret_manager_secret" "hf_token" {
  project   = var.project_id
  secret_id = "${var.name_prefix}-hf-token"
  labels    = var.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}
