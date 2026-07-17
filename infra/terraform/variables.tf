variable "project_id" {
  description = "GCP project in which Council Commons is deployed."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid GCP project ID."
  }
}

variable "region" {
  description = "GCP region for Cloud Run, BigQuery, Storage, and Scheduler."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Short environment name used in resource and service-account names."
  type        = string
  default     = "prod"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{0,6}[a-z0-9]$", var.environment))
    error_message = "environment must contain 2-8 lowercase letters, numbers, or hyphens."
  }
}

variable "bigquery_dataset_id" {
  description = "BigQuery dataset containing canonical, serving, and operational tables."
  type        = string
  default     = "council_commons"

  validation {
    condition     = can(regex("^[A-Za-z0-9_]{1,1024}$", var.bigquery_dataset_id))
    error_message = "bigquery_dataset_id may contain only letters, numbers, and underscores."
  }
}

variable "artifact_bucket_name" {
  description = "Globally unique artifact bucket name; null derives one from project and environment."
  type        = string
  default     = null
}

variable "artifact_repository_id" {
  description = "Artifact Registry Docker repository ID."
  type        = string
  default     = "council-commons"
}

variable "api_service_name" {
  description = "Cloud Run API service name."
  type        = string
  default     = "council-commons-api"
}

variable "streamlit_service_name" {
  description = "Cloud Run Streamlit service name."
  type        = string
  default     = "council-commons-web"
}

variable "worker_job_name" {
  description = "Cloud Run daily worker job name."
  type        = string
  default     = "council-commons-worker"
}

variable "scheduler_job_name" {
  description = "Cloud Scheduler job name."
  type        = string
  default     = "council-commons-daily"
}

variable "bootstrap_image" {
  description = "Public image used only until Cloud Build publishes the first application revision."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello:latest"
}

variable "allow_unauthenticated_api" {
  description = "Expose the read-only API publicly. Disable when routing only through an authenticated UI."
  type        = bool
  default     = true
}

variable "allow_unauthenticated_streamlit" {
  description = "Expose the V1 Streamlit application publicly."
  type        = bool
  default     = true
}

variable "api_min_instances" {
  description = "Minimum warm API instances."
  type        = number
  default     = 0
}

variable "api_max_instances" {
  description = "Maximum API instances."
  type        = number
  default     = 5
}

variable "streamlit_min_instances" {
  description = "Minimum warm Streamlit instances."
  type        = number
  default     = 0
}

variable "streamlit_max_instances" {
  description = "Maximum Streamlit instances."
  type        = number
  default     = 3
}

variable "worker_max_retries" {
  description = "Cloud Run task retries after the application-level retry policy is exhausted."
  type        = number
  default     = 2
}

variable "worker_timeout" {
  description = "Maximum duration of one daily worker task."
  type        = string
  default     = "14400s"
}

variable "daily_schedule" {
  description = "Cron schedule for the overnight daily job."
  type        = string
  default     = "0 2 * * *"
}

variable "scheduler_time_zone" {
  description = "IANA time zone used to interpret daily_schedule."
  type        = string
  default     = "America/Los_Angeles"
}

variable "scheduler_paused" {
  description = "Keep overnight execution paused until application images and the media probe are ready."
  type        = bool
  default     = true
}

variable "gemini_model" {
  description = "Vertex AI Gemini model used by offline enrichment."
  type        = string
  default     = "gemini-2.5-flash-lite"
}

variable "gemini_embedding_model" {
  description = "Vertex AI embedding model used by offline search indexing."
  type        = string
  default     = "gemini-embedding-001"
}

variable "speech_recognizer" {
  description = "Speech-to-Text V2 recognizer ID; underscore selects the implicit recognizer."
  type        = string
  default     = "_"
}

variable "secret_environment" {
  description = "Existing Secret Manager secrets exposed as environment variables to selected runtimes."
  type = map(object({
    secret_id = string
    version   = optional(string, "latest")
    targets   = set(string)
  }))
  default = {}

  validation {
    condition = alltrue(flatten([
      for binding in values(var.secret_environment) : [
        for target in binding.targets : contains(["api", "streamlit", "worker"], target)
      ]
    ]))
    error_message = "Secret targets must be api, streamlit, or worker."
  }
}

variable "observability_viewer_members" {
  description = "IAM members granted read-only access to Cloud Logging and Cloud Monitoring."
  type        = set(string)
  default     = []
}

variable "labels" {
  description = "Additional labels applied to label-capable resources."
  type        = map(string)
  default     = {}
}
