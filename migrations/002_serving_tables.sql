CREATE TABLE IF NOT EXISTS `{{dataset}}.serving_topic_aggregates` (
  aggregate_id STRING NOT NULL,
  canonical_topic STRING NOT NULL,
  start_date DATE NOT NULL,
  end_date DATE NOT NULL,
  total_attention FLOAT64 NOT NULL,
  meeting_count INT64 NOT NULL,
  aggregation_version STRING NOT NULL,
  payload STRING NOT NULL,
  schema_version INT64 NOT NULL,
  stored_at TIMESTAMP NOT NULL
)
PARTITION BY start_date
CLUSTER BY canonical_topic, aggregation_version;

CREATE TABLE IF NOT EXISTS `{{dataset}}.serving_date_buckets` (
  bucket_id STRING NOT NULL,
  canonical_topic STRING NOT NULL,
  bucket_start DATE NOT NULL,
  bucket_end DATE NOT NULL,
  total_attention FLOAT64 NOT NULL,
  meeting_count INT64 NOT NULL,
  payload STRING NOT NULL,
  schema_version INT64 NOT NULL,
  stored_at TIMESTAMP NOT NULL
)
PARTITION BY bucket_start
CLUSTER BY canonical_topic;
