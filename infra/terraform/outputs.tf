output "bigquery_dataset" {
  description = "Fully qualified BigQuery dataset."
  value       = "${var.project_id}.${google_bigquery_dataset.primary.dataset_id}"
}

output "artifact_bucket" {
  description = "GCS bucket for recordings, transcripts, and reusable pipeline artifacts."
  value       = google_storage_bucket.artifacts.name
}

output "artifact_registry_repository" {
  description = "Artifact Registry repository prefix for application images."
  value       = "${google_artifact_registry_repository.images.location}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "api_url" {
  description = "Cloud Run API URL."
  value       = google_cloud_run_v2_service.api.uri
}

output "streamlit_url" {
  description = "Cloud Run Streamlit URL."
  value       = google_cloud_run_v2_service.streamlit.uri
}

output "worker_job" {
  description = "Cloud Run worker job resource name."
  value       = google_cloud_run_v2_job.worker.name
}

output "scheduler_job" {
  description = "Cloud Scheduler job name."
  value       = google_cloud_scheduler_job.daily.name
}

output "service_accounts" {
  description = "Runtime and deployment service-account emails."
  value = {
    api       = google_service_account.api.email
    streamlit = google_service_account.streamlit.email
    worker    = google_service_account.worker.email
    scheduler = google_service_account.scheduler.email
    build     = google_service_account.build.email
  }
}

output "worker_logs_url" {
  description = "Cloud Console log view scoped to the worker job."
  value       = "https://console.cloud.google.com/logs/query;query=${urlencode("resource.type=\"cloud_run_job\" resource.labels.job_name=\"${var.worker_job_name}\"")}?project=${var.project_id}"
}

output "worker_error_metric" {
  description = "User-defined log metric that counts worker failures and ERROR entries."
  value       = "logging.googleapis.com/user/${google_logging_metric.worker_errors.name}"
}

output "cloud_build_submit_command" {
  description = "Build, migrate, and deploy with the Terraform-managed build identity."
  value       = "gcloud builds submit --project=${var.project_id} --region=${var.region} --config=cloudbuild.yaml --service-account=${google_service_account.build.name} --substitutions=_REGION=${var.region},_REPOSITORY=${google_artifact_registry_repository.images.repository_id},_BIGQUERY_DATASET=${google_bigquery_dataset.primary.dataset_id},_ARTIFACT_BUCKET=${google_storage_bucket.artifacts.name},_API_SERVICE=${google_cloud_run_v2_service.api.name},_STREAMLIT_SERVICE=${google_cloud_run_v2_service.streamlit.name},_WORKER_JOB=${google_cloud_run_v2_job.worker.name},_WORKER_MAX_RETRIES=${var.worker_max_retries},_WORKER_TIMEOUT=${var.worker_timeout},_BUILD_SERVICE_ACCOUNT=${google_service_account.build.email},_API_SERVICE_ACCOUNT=${google_service_account.api.email},_STREAMLIT_SERVICE_ACCOUNT=${google_service_account.streamlit.email},_WORKER_SERVICE_ACCOUNT=${google_service_account.worker.email}"
}
