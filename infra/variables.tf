variable "project_id" {
  description = "Google Cloud project ID where benchmark infrastructure is deployed."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid 6-30 character Google Cloud project ID."
  }
}

variable "region" {
  description = "Primary Google Cloud region for the working GCS bucket and default pricing reference."
  type        = string
  default     = "us-central1"

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
    error_message = "region must be a valid Google Cloud region (e.g. us-central1)."
  }
}

variable "regions" {
  description = "Ordered list of Google Cloud regions for multi-region private subnets, Cloud NAT, and regional instance templates."
  type        = list(string)
  default     = ["us-central1", "us-east1", "us-east4", "us-west1", "us-west4", "europe-west4"]

  validation {
    condition     = length(var.regions) > 0 && alltrue([for r in var.regions : can(regex("^[a-z]+-[a-z]+[0-9]+$", r))])
    error_message = "regions must be a non-empty list of valid Google Cloud regions (e.g. us-central1)."
  }
}

variable "name_prefix" {
  description = "Prefix applied to benchmark resources and used by the IAM self-delete condition."
  type        = string
  default     = "ocrbench"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{0,14}[a-z0-9]$", var.name_prefix))
    error_message = "name_prefix must start with a lowercase letter, end with a lowercase letter or digit, and contain only lowercase letters, digits, and hyphens (2-16 chars)."
  }
}

variable "subnet_cidr" {
  description = "Primary IPv4 CIDR range for the private benchmark subnetwork."
  type        = string
  default     = "10.42.0.0/24"
}

variable "working_bucket_name" {
  description = "Optional override for the working GCS bucket name. Defaults to <project_id>-<name_prefix>-work-<region>."
  type        = string
  default     = ""
}

variable "working_bucket_retention_days" {
  description = "Number of days after which objects in the working bucket are automatically deleted."
  type        = number
  default     = 30

  validation {
    condition     = var.working_bucket_retention_days >= 1 && var.working_bucket_retention_days <= 365
    error_message = "working_bucket_retention_days must be between 1 and 365."
  }
}

variable "working_bucket_force_destroy" {
  description = "Allow Terraform destroy to delete the working bucket even when it still contains objects."
  type        = bool
  default     = true
}

variable "boot_image" {
  description = "Ubuntu 24.04 LTS boot image used across all benchmark machine templates."
  type        = string
  default     = "ubuntu-os-cloud/ubuntu-2404-lts-amd64"
}

variable "boot_disk_size_gb" {
  description = "Boot disk size in GiB for benchmark VMs."
  type        = number
  default     = 100

  validation {
    condition     = var.boot_disk_size_gb >= 50 && var.boot_disk_size_gb <= 1000
    error_message = "boot_disk_size_gb must be between 50 and 1000 GiB."
  }
}

variable "max_run_seconds" {
  description = "Hard Compute Engine max_run_duration in seconds enforced on every machine template before automatic DELETE."
  type        = number
  default     = 14400

  validation {
    condition     = var.max_run_seconds >= 600 && var.max_run_seconds <= 604800
    error_message = "max_run_seconds must be between 600 (10 min, Flex-start minimum) and 604800 (7 days, Flex-start maximum)."
  }
}

variable "enabled_shapes" {
  description = "Hardware shape IDs to generate instance templates for (subset of cpu16, l4, rtxpro6000, a100_40gb)."
  type        = set(string)
  default     = ["cpu16", "l4", "rtxpro6000"]

  validation {
    condition     = length(setsubtract(var.enabled_shapes, toset(["cpu16", "l4", "rtxpro6000", "a100_40gb"]))) == 0
    error_message = "enabled_shapes may only contain values from: cpu16, l4, rtxpro6000, a100_40gb."
  }
}

variable "shape_regions" {
  description = "Optional map of shape ID -> supported GCP regions (live-discovered by ./bench init). Falls back to the built-in catalog when a shape is omitted."
  type        = map(list(string))
  default     = {}
}

variable "billing_account_id" {
  description = "Optional Cloud Billing account ID (e.g. 012345-6789AB-CDEF01) to create optional budget alerts. Leave empty to skip."
  type        = string
  default     = ""
}

variable "budget_amount_usd" {
  description = "Monthly USD threshold for the optional Cloud Billing budget alert."
  type        = number
  default     = 1000

  validation {
    condition     = var.budget_amount_usd >= 1
    error_message = "budget_amount_usd must be at least 1 USD."
  }
}

variable "budget_notification_channels" {
  description = "Optional Cloud Monitoring notification channel resource names for budget alerts."
  type        = list(string)
  default     = []
}

variable "labels" {
  description = "Labels applied to benchmark resources that support labels."
  type        = map(string)
  default = {
    managed-by = "terraform"
    workload   = "ocrbench"
  }
}
