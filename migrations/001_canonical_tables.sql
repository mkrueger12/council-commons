CREATE TABLE IF NOT EXISTS `{{dataset}}.canonical_meetings` (
  record_id STRING NOT NULL,
  city_id STRING NOT NULL,
  occurred_at TIMESTAMP NOT NULL,
  processing_status STRING NOT NULL,
  updated_at TIMESTAMP NOT NULL,
  payload STRING NOT NULL,
  schema_version INT64 NOT NULL,
  stored_at TIMESTAMP NOT NULL
)
PARTITION BY DATE(occurred_at)
CLUSTER BY city_id, processing_status;

CREATE TABLE IF NOT EXISTS `{{dataset}}.canonical_transcripts` (
  meeting_id STRING NOT NULL,
  recording_id STRING NOT NULL,
  created_at TIMESTAMP NOT NULL,
  payload STRING NOT NULL,
  schema_version INT64 NOT NULL,
  stored_at TIMESTAMP NOT NULL
)
PARTITION BY DATE(created_at)
CLUSTER BY meeting_id, recording_id;

CREATE TABLE IF NOT EXISTS `{{dataset}}.canonical_meeting_topics` (
  topic_id STRING NOT NULL,
  meeting_id STRING NOT NULL,
  canonical_topic STRING NOT NULL,
  attention_score FLOAT64 NOT NULL,
  classification_version STRING NOT NULL,
  payload STRING NOT NULL,
  schema_version INT64 NOT NULL,
  stored_at TIMESTAMP NOT NULL
)
CLUSTER BY meeting_id, canonical_topic;
