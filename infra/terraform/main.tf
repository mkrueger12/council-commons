locals {
  artifact_bucket_name = coalesce(
    var.artifact_bucket_name,
    "${var.project_id}-${var.environment}-cc-artifacts",
  )
  common_labels = merge(
    {
      application = "council-commons"
      environment = var.environment
      managed_by  = "terraform"
    },
    var.labels,
  )
  required_apis = toset([
    "aiplatform.googleapis.com",
    "artifactregistry.googleapis.com",
    "bigquery.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudscheduler.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "serviceusage.googleapis.com",
    "speech.googleapis.com",
    "storage.googleapis.com",
  ])
}

resource "google_project_service" "required" {
  for_each = local.required_apis

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_bigquery_dataset" "primary" {
  project                    = var.project_id
  dataset_id                 = var.bigquery_dataset_id
  friendly_name              = "Council Commons"
  description                = "Canonical, serving, and operational data for Council Commons."
  location                   = var.region
  delete_contents_on_destroy = false
  max_time_travel_hours      = 168
  labels                     = local.common_labels

  depends_on = [google_project_service.required]
}

resource "google_storage_bucket" "artifacts" {
  project                     = var.project_id
  name                        = local.artifact_bucket_name
  location                    = var.region
  force_destroy               = false
  public_access_prevention    = "enforced"
  uniform_bucket_level_access = true
  labels                      = local.common_labels

  versioning {
    enabled = true
  }

  soft_delete_policy {
    retention_duration_seconds = 604800
  }

  lifecycle_rule {
    condition {
      age            = 30
      matches_prefix = ["transient/"]
      with_state     = "LIVE"
    }
    action {
      type = "Delete"
    }
  }

  lifecycle_rule {
    condition {
      age            = 7
      matches_prefix = ["transient/enrichment/"]
      with_state     = "LIVE"
    }
    action {
      type = "Delete"
    }
  }

  lifecycle_rule {
    condition {
      days_since_noncurrent_time = 90
    }
    action {
      type = "Delete"
    }
  }

  depends_on = [google_project_service.required]
}

resource "google_artifact_registry_repository" "images" {
  project       = var.project_id
  location      = var.region
  repository_id = var.artifact_repository_id
  description   = "Council Commons deployable container images"
  format        = "DOCKER"
  labels        = local.common_labels

  depends_on = [google_project_service.required]
}

resource "google_logging_metric" "worker_errors" {
  project = var.project_id
  name    = "council_commons_worker_errors"
  filter  = <<-EOT
    resource.type="cloud_run_job"
    resource.labels.job_name="${var.worker_job_name}"
    (severity>=ERROR OR jsonPayload.outcome="failed")
  EOT

  metric_descriptor {
    metric_kind  = "DELTA"
    value_type   = "INT64"
    display_name = "Council Commons worker failures"
  }

  depends_on = [google_project_service.required]
}
