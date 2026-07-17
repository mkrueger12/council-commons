CREATE TABLE IF NOT EXISTS `{{dataset}}.operational_processing_failures` (
  failure_id STRING NOT NULL,
  meeting_id STRING,
  stage STRING NOT NULL,
  occurred_at TIMESTAMP NOT NULL,
  retryable BOOL NOT NULL,
  retry_count INT64 NOT NULL,
  pipeline_version STRING NOT NULL,
  payload STRING NOT NULL,
  schema_version INT64 NOT NULL,
  stored_at TIMESTAMP NOT NULL
)
PARTITION BY DATE(occurred_at)
CLUSTER BY stage, meeting_id;

CREATE TABLE IF NOT EXISTS `{{dataset}}.operational_model_usage` (
  usage_id STRING NOT NULL,
  meeting_id STRING,
  stage STRING NOT NULL,
  provider STRING NOT NULL,
  model_name STRING NOT NULL,
  input_units INT64 NOT NULL,
  output_units INT64 NOT NULL,
  estimated_cost_usd FLOAT64 NOT NULL,
  duration_seconds FLOAT64 NOT NULL,
  occurred_at TIMESTAMP NOT NULL,
  payload STRING NOT NULL,
  schema_version INT64 NOT NULL,
  stored_at TIMESTAMP NOT NULL
)
PARTITION BY DATE(occurred_at)
CLUSTER BY stage, provider, model_name;

CREATE TABLE IF NOT EXISTS `{{dataset}}.operational_pipeline_run_summaries` (
  run_id STRING NOT NULL,
  stage STRING NOT NULL,
  started_at TIMESTAMP NOT NULL,
  completed_at TIMESTAMP NOT NULL,
  attempted INT64 NOT NULL,
  succeeded INT64 NOT NULL,
  failed INT64 NOT NULL,
  skipped INT64 NOT NULL,
  pipeline_version STRING NOT NULL,
  payload STRING NOT NULL,
  schema_version INT64 NOT NULL,
  stored_at TIMESTAMP NOT NULL
)
PARTITION BY DATE(started_at)
CLUSTER BY stage, pipeline_version;
