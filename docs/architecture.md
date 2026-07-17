# Architecture

Council Commons is an offline-first civic data system. One daily Cloud Run job changes data;
FastAPI and Streamlit serve persisted results. The V1 deployment covers San Diego City Council
meetings only and does not infer citywide public opinion.

## System Shape

```text
Granicus RSS/archive/player/captions and OnBase documents
                         |
                         v
        Cloud Run worker: ingestion pipeline
        discovery -> metadata -> media -> transcription
                         |
               GCS artifacts + BigQuery canonical tables
                         |
                         v
        Cloud Run worker: enrichment pipeline
        windows -> topics -> evidence -> normalization -> attention
                         |
               BigQuery canonical topic observations
                         |
                         v
        Cloud Run worker: aggregation pipeline
        rankings -> date buckets -> embeddings/search index
                         |
                 BigQuery serving tables
                         |
                  FastAPI read API
                         |
                 Streamlit civic UI
```

Cloud Scheduler invokes the `apps.worker.main daily` Cloud Run job directly at 02:00
`America/Los_Angeles`. There is no Pub/Sub topic in V1: no implemented fan-out consumer or
event-delivery requirement justifies another delivery system. Work within the daily process is
record-scoped, idempotent, and failure-isolated. Add a queue only when independent consumers or
per-meeting concurrency are implemented and measured to need it.

## Three Pipelines

| Pipeline | Inputs | Responsibilities | Durable outputs |
| --- | --- | --- | --- |
| Ingestion | Granicus video RSS, archive, player, captions, agenda/minutes redirects, recording media | Discover and deduplicate by `clip_id`; preserve source metadata; validate captions and URLs; stage media; run Speech-to-Text V2 dynamic batch; validate the canonical timestamped transcript | `canonical_meetings`, `canonical_transcripts`, source/media artifacts, provenance, failures and usage |
| Enrichment | Canonical transcript and versioned prompts/configuration | Build deterministic 12-segment windows with 2-segment overlap; extract substantive topics; merge duplicate evidence; normalize labels; classify direct/related evidence; calculate attention | `canonical_meeting_topics`, reusable enrichment artifacts, model usage and failures |
| Aggregation | Versioned meeting-topic observations | Sum topic measures across meetings; produce inclusive date buckets and homepage rankings; embed canonical topics and evidence; prepare explainable search candidates | `serving_topic_aggregates`, `serving_date_buckets`, persisted search index, run summaries |

The pipelines are independently runnable through `apps.worker.main ingest`, `transcribe`,
`enrich`, and `aggregate`. `daily` runs them in dependency order but must continue processing other
meetings when one meeting fails. A pipeline version change invalidates only that stage and its
downstream products.

## Provider And Storage Ownership

Ownership means authority for a value, not infrastructure administration.

| Boundary | Owner | Contract |
| --- | --- | --- |
| Meeting publication and original recordings | City of San Diego through Granicus/OnBase | External source remains authoritative; Council Commons stores identifiers, links, hashes, fetch time, and adapter version without claiming ownership |
| Source retrieval | `MeetingSourceAdapter` and bounded HTTP client | Produces validated source-neutral records; HTML/XML and vendor objects do not cross the adapter boundary |
| Canonical transcript | Council Commons transcription pipeline | Google Speech-to-Text V2 is the V1 provider; its response is normalized and Pydantic-validated before becoming canonical |
| Topic transformation | `TopicExtractionEngine` | Gemini on Vertex AI returns schema-constrained data; malformed output is retried then rejected, never silently persisted |
| Structured source of truth | BigQuery | Meetings are central records; transcripts and topics are versioned derived observations; serving rows can be rebuilt |
| Binary and reusable artifacts | Cloud Storage | Recording copies, Speech outputs, and cacheable pipeline artifacts are addressed by `gs://` URI and checksum; GCS is not the query-serving database |
| Read contract | FastAPI | Reads canonical and precomputed serving data; it does not mutate pipelines or call AI providers |
| Presentation | Streamlit | Calls the read API and renders escaped evidence/source links; it does not own canonical data |

Google SDK types are isolated inside provider and persistence adapters. Domain models and stable
identifiers cross boundaries. This keeps a future UI or provider replacement from rewriting the
pipeline.

## Processing State

The validated happy path is:

```text
discovered
  -> metadata_fetched
  -> recording_available
  -> transcription_pending
  -> transcribed
  -> enrichment_pending
  -> enriched
  -> aggregated
```

Any nonterminal state may move to `failed`. `failed` may resume at the last known safe checkpoint
from `discovered` through `enriched`; it cannot jump directly to `aggregated`. Rewriting the same
state is a no-op. All other transitions are rejected by `packages.civic_domain.state.transition`.

| Transition | Required durable condition |
| --- | --- |
| `discovered -> metadata_fetched` | Stable source identity, source URL, occurrence date evidence, and provenance are valid |
| `metadata_fetched -> recording_available` | At least one validated media source or staged object is available |
| `recording_available -> transcription_pending` | An idempotent transcription request and provider/version identity are recorded |
| `transcription_pending -> transcribed` | Ordered, timestamped transcript output passes the canonical model |
| `transcribed -> enrichment_pending` | Transcript fingerprint and enrichment cache key are fixed |
| `enrichment_pending -> enriched` | Structured topics have evidence, model/prompt versions, and attention version |
| `enriched -> aggregated` | Versioned serving rows and search candidates are successfully written |
| `* -> failed` | A record-scoped `ProcessingFailure` contains stage, type, retryability, count, time, and pipeline version |

Stable IDs plus BigQuery `MERGE` writes prevent duplicate logical records. BigQuery does not enforce
primary keys, so writers must use the repository contract rather than ad hoc inserts.

## Serving Path

Normal page requests follow `browser -> Streamlit -> FastAPI -> BigQuery serving/canonical rows`.
Homepage rankings, date buckets, descriptions, embeddings, relevance classifications, and evidence
are generated offline. There is **no Gemini or Speech-to-Text call on a page load or search request**.
A request may calculate deterministic lexical and vector similarity over persisted values, but it
must not generate a new embedding synchronously. Matching canonical labels, extracted labels, or
related concepts seed a centroid of persisted Gemini document vectors for semantic expansion;
otherwise the request uses lexical matching only.

The API service account has BigQuery read/job access and artifact read access. Streamlit has no
direct BigQuery, Storage, Vertex AI, or Speech permission. The worker is the only runtime with data
write and AI-provider permissions.

## Deployment And Observability

Terraform under `infra/terraform` owns required APIs, the regional dataset and bucket, Artifact
Registry, workload identities, IAM, Cloud Run resources, the Scheduler job, a worker-error log
metric, and optional observer access. Cloud Build owns immutable image revisions and runs validation
and forward-only BigQuery migrations before changing workloads. Terraform ignores only image fields
so a later apply does not roll back a release.

Every record-scoped log must include `meeting_id`, `stage`, `pipeline_version`, and a stable run ID.
Provider calls additionally record model/provider, duration, units, retry count, and estimated cost.
Logs never contain credentials or complete raw Gemini responses.
