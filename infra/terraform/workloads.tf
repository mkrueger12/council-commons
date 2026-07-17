locals {
  api_secrets = {
    for name, binding in var.secret_environment : name => binding
    if contains(binding.targets, "api")
  }
  streamlit_secrets = {
    for name, binding in var.secret_environment : name => binding
    if contains(binding.targets, "streamlit")
  }
  worker_secrets = {
    for name, binding in var.secret_environment : name => binding
    if contains(binding.targets, "worker")
  }
  runtime_environment = {
    COUNCIL_ENVIRONMENT            = "production"
    COUNCIL_PERSISTENCE_BACKEND    = "bigquery"
    COUNCIL_GCP_PROJECT            = var.project_id
    COUNCIL_GCP_LOCATION           = var.region
    COUNCIL_BIGQUERY_DATASET       = google_bigquery_dataset.primary.dataset_id
    COUNCIL_ARTIFACT_BUCKET        = google_storage_bucket.artifacts.name
    COUNCIL_GEMINI_MODEL           = var.gemini_model
    COUNCIL_GEMINI_EMBEDDING_MODEL = var.gemini_embedding_model
    COUNCIL_SPEECH_RECOGNIZER      = var.speech_recognizer
  }
}

resource "google_cloud_run_v2_service" "api" {
  project             = var.project_id
  name                = var.api_service_name
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = true
  labels              = local.common_labels

  template {
    service_account                  = google_service_account.api.email
    timeout                          = "60s"
    max_instance_request_concurrency = 80
    labels                           = local.common_labels

    scaling {
      min_instance_count = var.api_min_instances
      max_instance_count = var.api_max_instances
    }

    containers {
      image = var.bootstrap_image

      ports {
        name           = "http1"
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }

      startup_probe {
        initial_delay_seconds = 2
        timeout_seconds       = 3
        period_seconds        = 5
        failure_threshold     = 12

        tcp_socket {
          port = 8080
        }
      }

      liveness_probe {
        timeout_seconds   = 3
        period_seconds    = 30
        failure_threshold = 3

        tcp_socket {
          port = 8080
        }
      }

      dynamic "env" {
        for_each = local.runtime_environment
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.api_secrets
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = data.google_secret_manager_secret.runtime[env.key].secret_id
              version = env.value.version
            }
          }
        }
      }
    }
  }

  traffic {
    type    = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
    percent = 100
  }

  lifecycle {
    ignore_changes = [template[0].containers[0].image]
  }

  depends_on = [
    google_project_iam_member.runtime,
    google_bigquery_dataset_iam_member.api_reader,
    google_storage_bucket_iam_member.api_reader,
    google_secret_manager_secret_iam_member.runtime,
  ]
}

resource "google_cloud_run_v2_service" "streamlit" {
  project             = var.project_id
  name                = var.streamlit_service_name
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = true
  labels              = local.common_labels

  template {
    service_account                  = google_service_account.streamlit.email
    timeout                          = "300s"
    max_instance_request_concurrency = 20
    labels                           = local.common_labels

    scaling {
      min_instance_count = var.streamlit_min_instances
      max_instance_count = var.streamlit_max_instances
    }

    containers {
      image = var.bootstrap_image

      ports {
        name           = "http1"
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }

      startup_probe {
        initial_delay_seconds = 2
        timeout_seconds       = 3
        period_seconds        = 5
        failure_threshold     = 12

        tcp_socket {
          port = 8080
        }
      }

      liveness_probe {
        timeout_seconds   = 3
        period_seconds    = 30
        failure_threshold = 3

        tcp_socket {
          port = 8080
        }
      }

      env {
        name  = "COUNCIL_API_BASE_URL"
        value = google_cloud_run_v2_service.api.uri
      }

      dynamic "env" {
        for_each = local.runtime_environment
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.streamlit_secrets
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = data.google_secret_manager_secret.runtime[env.key].secret_id
              version = env.value.version
            }
          }
        }
      }
    }
  }

  traffic {
    type    = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
    percent = 100
  }

  lifecycle {
    ignore_changes = [template[0].containers[0].image]
  }

  depends_on = [
    google_project_iam_member.runtime,
    google_secret_manager_secret_iam_member.runtime,
  ]
}

resource "google_cloud_run_v2_job" "worker" {
  project             = var.project_id
  name                = var.worker_job_name
  location            = var.region
  deletion_protection = true
  labels              = local.common_labels

  template {
    task_count  = 1
    parallelism = 1

    template {
      service_account = google_service_account.worker.email
      timeout         = var.worker_timeout
      max_retries     = var.worker_max_retries

      containers {
        image   = var.bootstrap_image
        command = ["python"]
        args    = ["-m", "apps.worker.main", "daily"]

        resources {
          limits = {
            cpu    = "2"
            memory = "4Gi"
          }
        }

        dynamic "env" {
          for_each = local.runtime_environment
          content {
            name  = env.key
            value = env.value
          }
        }

        dynamic "env" {
          for_each = local.worker_secrets
          content {
            name = env.key
            value_source {
              secret_key_ref {
                secret  = data.google_secret_manager_secret.runtime[env.key].secret_id
                version = env.value.version
              }
            }
          }
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [template[0].template[0].containers[0].image]
  }

  depends_on = [
    google_project_iam_member.runtime,
    google_bigquery_dataset_iam_member.worker_editor,
    google_storage_bucket_iam_member.worker_writer,
    google_secret_manager_secret_iam_member.runtime,
  ]
}

resource "google_cloud_run_v2_service_iam_member" "public_api" {
  count = var.allow_unauthenticated_api ? 1 : 0

  project  = var.project_id
  location = google_cloud_run_v2_service.api.location
  name     = google_cloud_run_v2_service.api.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_cloud_run_v2_service_iam_member" "public_streamlit" {
  count = var.allow_unauthenticated_streamlit ? 1 : 0

  project  = var.project_id
  location = google_cloud_run_v2_service.streamlit.location
  name     = google_cloud_run_v2_service.streamlit.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_cloud_run_v2_service_iam_member" "streamlit_calls_api" {
  project  = var.project_id
  location = google_cloud_run_v2_service.api.location
  name     = google_cloud_run_v2_service.api.name
  role     = "roles/run.invoker"
  member   = google_service_account.streamlit.member
}
