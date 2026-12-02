terraform {
  required_version = ">= 1.5.0"

  # Configured dynamically via -backend-config="bucket=..." -backend-config="prefix=..."
  # so no project-specific bucket name is ever committed to this public repository.
  backend "gcs" {}

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.0.0, < 8.0.0"
    }
  }
}

provider "google" {
  project               = var.project_id
  region                = var.region
  user_project_override = true
  billing_project       = var.project_id
}
