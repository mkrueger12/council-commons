resource "google_service_account" "api" {
  project      = var.project_id
  account_id   = "cc-${var.environment}-api"
  display_name = "Council Commons API runtime"

  depends_on = [google_project_service.required]
}

resource "google_service_account" "streamlit" {
  project      = var.project_id
  account_id   = "cc-${var.environment}-web"
  display_name = "Council Commons Streamlit runtime"

  depends_on = [google_project_service.required]
}

resource "google_service_account" "worker" {
  project      = var.project_id
  account_id   = "cc-${var.environment}-worker"
  display_name = "Council Commons pipeline worker"

  depends_on = [google_project_service.required]
}

resource "google_service_account" "scheduler" {
  project      = var.project_id
  account_id   = "cc-${var.environment}-scheduler"
  display_name = "Council Commons daily scheduler"

  depends_on = [google_project_service.required]
}

resource "google_service_account" "build" {
  project      = var.project_id
  account_id   = "cc-${var.environment}-build"
  display_name = "Council Commons build and deploy"

  depends_on = [google_project_service.required]
}

locals {
  runtime_service_account_members = {
    api       = google_service_account.api.member
    streamlit = google_service_account.streamlit.member
    worker    = google_service_account.worker.member
  }
  project_role_bindings = {
    api_bigquery_jobs = {
      member = google_service_account.api.member
      role   = "roles/bigquery.jobUser"
    }
    api_logs = {
      member = google_service_account.api.member
      role   = "roles/logging.logWriter"
    }
    api_metrics = {
      member = google_service_account.api.member
      role   = "roles/monitoring.metricWriter"
    }
    streamlit_logs = {
      member = google_service_account.streamlit.member
      role   = "roles/logging.logWriter"
    }
    streamlit_metrics = {
      member = google_service_account.streamlit.member
      role   = "roles/monitoring.metricWriter"
    }
    worker_bigquery_jobs = {
      member = google_service_account.worker.member
      role   = "roles/bigquery.jobUser"
    }
    worker_vertex = {
      member = google_service_account.worker.member
      role   = "roles/aiplatform.user"
    }
    worker_speech = {
      member = google_service_account.worker.member
      role   = "roles/speech.client"
    }
    worker_service_usage = {
      member = google_service_account.worker.member
      role   = "roles/serviceusage.serviceUsageConsumer"
    }
    worker_logs = {
      member = google_service_account.worker.member
      role   = "roles/logging.logWriter"
    }
    worker_metrics = {
      member = google_service_account.worker.member
      role   = "roles/monitoring.metricWriter"
    }
    build_run_developer = {
      member = google_service_account.build.member
      role   = "roles/run.developer"
    }
    build_bigquery_jobs = {
      member = google_service_account.build.member
      role   = "roles/bigquery.jobUser"
    }
    build_logs = {
      member = google_service_account.build.member
      role   = "roles/logging.logWriter"
    }
    build_service_usage = {
      member = google_service_account.build.member
      role   = "roles/serviceusage.serviceUsageConsumer"
    }
  }
  observability_role_bindings = {
    for pair in setproduct(
      var.observability_viewer_members,
      toset(["roles/logging.viewer", "roles/monitoring.viewer"]),
      ) : "${pair[0]}|${pair[1]}" => {
      member = pair[0]
      role   = pair[1]
    }
  }
  secret_access = {
    for access in flatten([
      for environment_name, binding in var.secret_environment : [
        for target in binding.targets : {
          environment_name = environment_name
          target           = target
        }
      ]
    ]) : "${access.environment_name}:${access.target}" => access
  }
}

resource "google_project_iam_member" "runtime" {
  for_each = local.project_role_bindings

  project = var.project_id
  role    = each.value.role
  member  = each.value.member
}

resource "google_project_iam_member" "observability_viewers" {
  for_each = local.observability_role_bindings

  project = var.project_id
  role    = each.value.role
  member  = each.value.member
}

resource "google_bigquery_dataset_iam_member" "api_reader" {
  project    = var.project_id
  dataset_id = google_bigquery_dataset.primary.dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = google_service_account.api.member
}

resource "google_bigquery_dataset_iam_member" "worker_editor" {
  project    = var.project_id
  dataset_id = google_bigquery_dataset.primary.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = google_service_account.worker.member
}

resource "google_bigquery_dataset_iam_member" "build_migrator" {
  project    = var.project_id
  dataset_id = google_bigquery_dataset.primary.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = google_service_account.build.member
}

resource "google_storage_bucket_iam_member" "api_reader" {
  bucket = google_storage_bucket.artifacts.name
  role   = "roles/storage.objectViewer"
  member = google_service_account.api.member
}

resource "google_storage_bucket_iam_member" "worker_writer" {
  bucket = google_storage_bucket.artifacts.name
  role   = "roles/storage.objectAdmin"
  member = google_service_account.worker.member
}

resource "google_artifact_registry_repository_iam_member" "build_writer" {
  project    = var.project_id
  location   = google_artifact_registry_repository.images.location
  repository = google_artifact_registry_repository.images.repository_id
  role       = "roles/artifactregistry.writer"
  member     = google_service_account.build.member
}

resource "google_service_account_iam_member" "build_acts_as_runtime" {
  for_each = {
    api       = google_service_account.api
    streamlit = google_service_account.streamlit
    worker    = google_service_account.worker
  }

  service_account_id = each.value.name
  role               = "roles/iam.serviceAccountUser"
  member             = google_service_account.build.member
}

data "google_secret_manager_secret" "runtime" {
  for_each = var.secret_environment

  project   = var.project_id
  secret_id = each.value.secret_id

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_iam_member" "runtime" {
  for_each = local.secret_access

  project   = var.project_id
  secret_id = data.google_secret_manager_secret.runtime[each.value.environment_name].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = local.runtime_service_account_members[each.value.target]
}
