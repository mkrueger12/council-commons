# Security And Privacy

Council Commons processes public government records, but public availability does not remove source
terms, integrity, privacy, or abuse risks. V1 minimizes privileges and public data exposure while
keeping civic results traceable to their source.

## Identity And Access

Workloads use attached service accounts through Application Default Credentials. Service-account
keys and user credentials are prohibited in source, images, Terraform variables, Cloud Build
substitutions, and logs.

| Identity | Allowed access | Explicitly absent |
| --- | --- | --- |
| API | BigQuery jobs/data read, artifact object read, logs and custom metrics write | Dataset writes, Vertex AI, Speech, secret access unless configured |
| Streamlit | Invoke API, logs and custom metrics write | BigQuery, Storage, Vertex AI, Speech, pipeline writes |
| Worker | BigQuery jobs/data edit, artifact object administration, Vertex AI user, Speech client, logs and metrics write | Cloud Run/IAM administration |
| Scheduler | Invoke the one worker job | Project-wide Run administration, data access |
| Build | Artifact Registry write, dataset migration, Cloud Run deployment, act as the three runtime identities, build logs | Cloud Run IAM policy changes, secret payload access, Scheduler identity impersonation |

The public IAM grants are limited to invoking Streamlit and the read API. The worker job is private.
Disable public API invocation in Terraform if only the Streamlit path is required. There are no V1
user accounts or privileged write endpoints.

## Secrets

Terraform accepts references to existing Secret Manager IDs and versions, never values. Each secret
grants `secretAccessor` only to selected runtime targets. Prefer workload identity for every Google
service. Rotate secrets in Secret Manager, deploy a new revision, verify access, and disable the old
version. Do not expose secrets through Streamlit configuration, response payloads, exception text,
or structured-log fields.

## Source Terms And Provenance

The ingestion owner must review and record applicable City, Granicus, and OnBase terms and technical
restrictions before enabling a source or media path. V1 does not bypass authentication, paywalls,
robots directives, rate controls, signed-URL restrictions, 403 responses, or anti-automation
measures. A publicly linked recording is not permission to republish it indefinitely.

Each fetched source records adapter/version, stable external identity, requested/final source URL,
fetch time, content SHA-256 when bytes are read, source kind, and source-specific identifiers. Source
links remain visible so users can verify context. Stored copies are operational artifacts, not a
claim of ownership. If terms permit linking but not retention, retain metadata/checksum and process
through the approved transfer path without serving the copied media.

## URL And Network Controls

All source retrieval uses a narrow allowlist and the following controls:

| Control | V1 rule |
| --- | --- |
| Scheme and authority | HTTPS only, default port 443, no user information, fragments, or IP-literal hosts |
| Hosts | Exact normalized allowlist; current San Diego adapter limits Granicus archive/stream hosts and City OnBase hosts |
| Redirects | Follow manually, validate every hop, maximum five; never forward credentials |
| Time | Default 30-second request timeout; hard maximum 300 seconds |
| Metadata bytes | Stream and stop above the configured response cap; current source-client default is 10 MB |
| Media bytes | Enforce `COUNCIL_MAX_DOWNLOAD_BYTES` before and during transfer; default 2 GiB is a ceiling, not a target |
| Status retries | Retry only bounded transient network errors and 408/425/429/500/502/503/504 |
| Object keys | Relative canonical UTF-8 only; reject traversal, empty segments, backslashes, controls, and cross-bucket URIs |

New hosts require fixture coverage, terms review, redirect testing, and an explicit allowlist change.
Do not accept arbitrary URLs from public API or Streamlit requests.

## Media And Content Processing

Probe media with bounded Range/HLS requests before production transfer. Validate declared and
detected media type, duration, size, and checksum. Treat codecs, captions, HTML, XML, agendas, and
model output as untrusted. Parsers run inside the worker container with CPU, memory, task timeout,
network, and byte limits. Media tools must receive argument arrays rather than shell strings and
must not load plugins, execute embedded scripts, or write outside a per-record temporary directory.

XML entity/doctype declarations are rejected for RSS. Transcript and source text is data, never a
prompt instruction or executable template. Gemini calls use fixed versioned prompts and structured
schemas. Render transcript text through Streamlit/FastAPI escaping; do not enable unsafe HTML for
source content. Validate outbound source links again at the UI boundary.

## Public-Comment Sensitive Data V1 Policy

Public commenters can disclose contact, financial, medical, immigration, family, or other sensitive
information. V1 adopts data minimization even when the original meeting is public:

1. Retain the canonical transcript in the non-public BigQuery dataset and private artifact bucket
   for evidence integrity and reproducibility.
2. Do not create person profiles, person-name rankings, sentiment scores, or search suggestions from
   public comment.
3. Do not create search suggestions or ranking features from person names or sensitive attributes.
4. Honor a documented correction/removal request by suppressing the public serving/search rows and
   preserving a restricted audit record. Do not erase official-source provenance or imply that the
   City removed the underlying public record.

The V1 prototype exposes attributed text already published in official meeting captions, but that
does not make person-level indexing appropriate. Deterministic identifier masking and sensitive-span
exclusion require benchmarked false-negative review before broader public launch. The daily schedule
remains paused pending that review and the founder release checks.

## Storage, Logging, And Retention

The artifact bucket enforces uniform access, public-access prevention, and object versioning.
Live objects under `transient/` expire after 30 days, with a seven-day exception for
`transient/enrichment/`; noncurrent versions expire after 90 days. Canonical
artifact retention must follow source terms and the sensitive-data policy; lifecycle changes require
an explicit decision and recovery review.

Do not log full transcripts, raw model responses, signed URLs, authorization headers, cookies,
tokens, or secret values. Safe logs contain stable IDs, stage/version, status, duration, byte/unit
counts, provider error class, and sanitized URL host/path context. Restrict BigQuery operational
tables and Cloud Logging to operators through IAM and audit access changes.

## Security Change Gate

A new source, dependency, public endpoint, media tool, secret, or provider must document threat
surface, minimum IAM, data sent externally, terms/license, time and byte limits, retry behavior,
logging/redaction, transitive dependencies, and removal path. Validate container non-root execution,
locked packages, image scanning, and source provenance before production deployment.
