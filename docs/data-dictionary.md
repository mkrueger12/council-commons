# Data Dictionary

Council Commons persists validated `packages.civic_domain.models` values. BigQuery tables keep frequently filtered fields as typed columns and the complete validated model as a JSON-encoded `STRING` in `payload`. `schema_version` identifies the payload layout; `stored_at` records the latest successful upsert.

Stable IDs are unique by contract and are used by `MERGE` upserts. BigQuery does not enforce primary keys, so all writes must go through `Repository` implementations.

## Canonical Tables

| Table | Stable ID | Indexed fields | Payload |
| --- | --- | --- | --- |
| `canonical_meetings` | `record_id` (`Meeting.id`) | `city_id`, `occurred_at`, `processing_status`, `updated_at` | Complete `Meeting` |
| `canonical_transcripts` | `meeting_id` | `recording_id`, `created_at` | Complete canonical `Transcript`, including ordered segments |
| `canonical_meeting_topics` | `topic_id` (`MeetingTopic.id`) | `meeting_id`, `canonical_topic`, `attention_score`, `classification_version` | Complete `MeetingTopic`, including evidence |

One canonical transcript is retained per meeting. A rerun replaces that meeting's transcript rather than creating another row.

## Serving Tables

| Table | Stable ID | Indexed fields | Payload |
| --- | --- | --- | --- |
| `serving_topic_aggregates` | SHA-256-derived ID of topic, date range, and aggregation version | `canonical_topic`, `start_date`, `end_date`, `total_attention`, `meeting_count`, `aggregation_version` | Complete `TopicAggregate` |
| `serving_date_buckets` | SHA-256-derived ID of topic and bucket bounds | `canonical_topic`, `bucket_start`, `bucket_end`, `total_attention`, `meeting_count` | Complete `DateBucket` |

Serving rows are precomputed for UI reads. Date-range queries use inclusive bounds; aggregate and bucket list methods return rows whose ranges overlap the requested range.

## Operational Tables

| Table | Stable ID | Indexed fields | Payload |
| --- | --- | --- | --- |
| `operational_processing_failures` | Caller-supplied `failure_id` | `meeting_id`, `stage`, `occurred_at`, `retryable`, `retry_count`, `pipeline_version` | Complete `ProcessingFailure` |
| `operational_model_usage` | Caller-supplied `usage_id` | `meeting_id`, `stage`, `provider`, `model_name`, units, cost, duration, `occurred_at` | Complete `ModelUsage` |
| `operational_pipeline_run_summaries` | Caller-supplied `run_id` | `stage`, timestamps, outcome counts, `pipeline_version` | Complete `PipelineRunSummary` |
| `schema_migrations` | `version` | `name`, `checksum`, `applied_at` | None |

Callers supply operational IDs because the domain events do not contain natural identifiers. A retry must reuse the same ID for idempotency; distinct events must use distinct IDs.

## Local Repository

`LocalJsonRepository` stores the same records in one JSON document. Its `metadata` object contains:

| Field | Current value | Purpose |
| --- | --- | --- |
| `format` | `council-commons-local-repository` | Reject unrelated JSON files |
| `schema_version` | `1` | Validate the document schema |
| `repository_version` | `1` | Identify writer semantics independently of the data schema |

Maps are serialized in stable-ID order. Writes use a flushed same-directory temporary file followed by atomic replacement, so readers observe either the old complete document or the new complete document.

## Artifact URIs

`GCSObjectStore` uses canonical `gs://bucket/key` URIs. Keys are relative UTF-8 paths and may not contain empty, `.` or `..` segments, backslashes, control characters, or leading/trailing slashes. Reads reject non-canonical percent encoding and URIs for a bucket other than the configured bucket.

The object-store result includes the URI, key, byte count, SHA-256 checksum, and optional media type. Google SDK objects never cross the `ObjectStore` boundary.

## Retention Policy

The schema stores final transcripts, topics, evidence, aggregates, failures, usage, and run summaries. There is intentionally no raw Gemini response table. Structured model outputs are validated before persistence; transient provider responses may be logged temporarily but are not part of the persistent contract.
