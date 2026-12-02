# Optional Cloud Billing budget alert (notifications only; not a hard spend stop).
# Created only when var.billing_account_id is explicitly provided.

locals {
  enable_budget = trimspace(var.billing_account_id) != ""
}

data "google_project" "current" {
  count = local.enable_budget ? 1 : 0

  project_id = var.project_id

  depends_on = [google_project_service.required]
}

resource "google_billing_budget" "benchmark" {
  count = local.enable_budget ? 1 : 0

  billing_account = var.billing_account_id
  display_name    = "${var.name_prefix}-spend-alert"

  budget_filter {
    projects = ["projects/${data.google_project.current[0].number}"]
  }

  amount {
    specified_amount {
      currency_code = "USD"
      units         = tostring(floor(var.budget_amount_usd))
    }
  }

  threshold_rules {
    threshold_percent = 0.5
  }

  threshold_rules {
    threshold_percent = 0.8
  }

  threshold_rules {
    threshold_percent = 1.0
  }

  dynamic "all_updates_rule" {
    for_each = length(var.budget_notification_channels) > 0 ? [1] : []
    content {
      monitoring_notification_channels = var.budget_notification_channels
      disable_default_iam_recipients   = false
    }
  }

  depends_on = [google_project_service.required]
}
