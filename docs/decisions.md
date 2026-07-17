# V1 Decisions

This document closes the implementation questions in `spec.md` for V1. A decision can change only
through a versioned code/configuration change with evaluation and downstream rerun impact recorded.

## Resolved Open Questions

| # | Question | V1 decision | Revisit signal |
| ---: | --- | --- | --- |
| 1 | Transcription quality/cost | Google Cloud Speech-to-Text V2 dynamic batch, `long` model, automatic punctuation, word offsets/confidence, and diarization when available | Benchmark quality or measured total cost is materially worse than another provider |
| 2 | Re-transcribe or accept official text | Accept validated official timestamped WEBVTT under `official-vtt-v2`; use Speech V2 when official text is unavailable and publisher-authorized media transfer succeeds | A supported media path enables a controlled Speech-versus-caption quality comparison |
| 3 | Transcript window size | 200 ordered transcript segments | Benchmark shows systematic topic boundary or context failures |
| 4 | Window overlap | 20 segments; merge evidence sharing segment IDs before scoring | Duplicate inflation or boundary misses persist after evaluation |
| 5 | Missing timestamp duration | Sum known segment durations; use 15 seconds for each segment missing either offset; expose the estimate | Enough reviewed data supports a better words-per-second estimate |
| 6 | Attention formula | `duration_seconds * 1.0 + min(distinct_spans * 0.25, 2.0)`, version `attention-v1` | Founder checks show ranking is unintuitive or brief mentions dominate |
| 7 | Normalization aggressiveness | Conservative same-concept canonicalization; preserve extracted labels and keep related-but-distinct topics separate | Benchmark demonstrates persistent fragmentation without semantic collapse |
| 8 | V1 semantic search | Persist Gemini document vectors and derive request-time semantic expansion only from matching persisted vectors; use typed in-process cosine comparison with threshold `0.70`; never call Gemini from the API | Corpus memory/latency or recall cannot meet V1 goals with persisted-index lookup |
| 9 | Canonicalization scope | Conservative meeting-local normalization in `enrichment-v2`; preserve labels and review cross-meeting fragmentation during founder checks | Reviewed fragmentation justifies a versioned corpus-level registry |
| 10 | First-class San Diego adapters | Granicus view 3 video RSS/archive/player/caption surfaces for daily discovery; retain validated agenda/minutes redirects when Granicus publishes them | Historical document coverage requires a bounded OnBase reconciliation project |
| 11 | Streamlit replacement | Keep Streamlit through V1; replace when accounts/collaboration are funded or measured accessibility, UX, performance, or routing needs exceed it | Any listed product requirement becomes committed work |
| 12 | Direct versus related | Similarity `>=0.70` creates a related candidate only. Direct requires canonical/exact evidence or offline Gemini direct classification tied to transcript IDs | Labeled search benchmark supports calibrated class thresholds |
| 13 | Public-comment personal information | V1 prototype serves attributed official public text but prohibits person profiles, sentiment, and search suggestions; keep the scheduler paused pending founder review. Deterministic sensitive-span filtering is required before broader public launch | Legal/source-policy review or measured detection quality requires stricter suppression/redaction |
| 14 | DocETL scope | None in V1. Use direct typed Gemini calls with versioned prompts and Pydantic outputs | Repeated orchestration code materially exceeds a small internal pipeline and DocETL remains inspectable |
| 15 | Minimum ranking evidence | At least one validated, substantive, non-empty evidence span citing known transcript segment IDs; no extra duration cutoff in V1 | Passing mentions still enter rankings at unacceptable frequency |

## Infrastructure Decisions

| Area | V1 decision | Consequence |
| --- | --- | --- |
| Region | Configurable, default `us-central1`; BigQuery, GCS, Cloud Run, Scheduler, Vertex AI, and Speech configuration use the same region | Avoids accidental cross-region processing and simplifies configuration |
| Structured storage | BigQuery owns canonical, serving, and operational records | API can serve persisted analytical results; migrations are forward-only and checksum-guarded |
| Artifact storage | Private regional GCS bucket with uniform access, public prevention, versioning, and transient/noncurrent lifecycle rules | Media and reusable outputs do not become public by bucket configuration |
| Container storage | Regional Artifact Registry | Cloud Build pushes immutable build-ID tags before deployment |
| Runtime split | Public read API, public Streamlit V1 UI, private worker job | Only worker can write data or call Speech/Vertex AI |
| Scheduling | Cloud Scheduler directly invokes the one Cloud Run job with OAuth | Pub/Sub is omitted until an actual asynchronous consumer/fan-out path exists |
| Credentials | Attached service accounts and Secret Manager references; no service-account keys | Credentials do not enter source, Terraform state, or image layers |
| Deploy ownership | Terraform owns configuration and ignores image only; Cloud Build validates, migrates, and deploys images | Infrastructure apply and application release do not roll back each other |
| Migrations | Minimal Python checksum runner over append-only BigQuery SQL | No migration framework dependency; edited applied migrations fail closed |
| AI serving | All Gemini/Speech work is offline in the worker | Normal page loads have predictable latency/cost and no model nondeterminism |

## Deferred Beyond V1

Multi-city scoping, real-time processing, queue-based fan-out, momentum ranking, sentiment, user
accounts, person-level analysis, automated taxonomy rebuilding, and a permanent SaaS frontend remain
non-goals. Their absence is intentional and must not be worked around through hidden behavior in the
V1 pipelines.
