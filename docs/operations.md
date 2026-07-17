# Operations

Council Commons runs one idempotent overnight Cloud Run job and two read-only Cloud Run services.
This guide distinguishes developer-local commands from production commands and assumes the runtime
entrypoints `apps.api.main:app`, `apps/streamlit/main.py`, and `apps.worker.main` are implemented.

## Local Runtime

Install the exact locked environment with Python 3.12 and uv:

```bash
uv sync --frozen --all-groups
```

Local development uses `COUNCIL_ENVIRONMENT=local`, deterministic providers, and the atomic JSON
repository configured by `COUNCIL_LOCAL_DATA_PATH`. It needs no BigQuery schema migration; the file
repository initializes on first write. Start the read surfaces in separate terminals:

```bash
uv run uvicorn apps.api.main:app --reload
uv run streamlit run apps/streamlit/main.py
```

Run the full pipeline or one stage:

```bash
uv run python -m apps.worker.main daily
uv run python -m apps.worker.main ingest
uv run python -m apps.worker.main transcribe
uv run python -m apps.worker.main enrich
uv run python -m apps.worker.main aggregate
uv run python -m apps.worker.main index
```

Production-provider testing uses Application Default Credentials, never a checked-in service-account
key. Set `COUNCIL_ENVIRONMENT=production`, project, region, dataset, and bucket explicitly before
using a cloud provider from a workstation.

## Provision GCP

Copy `infra/terraform/terraform.tfvars.example` to an untracked tfvars file and set `project_id`.
Terraform state contains resource configuration and secret IDs, but never secret payloads.

```bash
terraform -chdir=infra/terraform init
terraform -chdir=infra/terraform fmt -check
terraform -chdir=infra/terraform validate
terraform -chdir=infra/terraform plan -var-file=terraform.tfvars
terraform -chdir=infra/terraform apply -var-file=terraform.tfvars
```

The first apply deploys a public hello image only to break the image-repository bootstrap cycle and
creates the Scheduler job paused. Do not set `scheduler_paused=false` until Cloud Build has deployed
the application image and the media probe has passed. Terraform creates:

| Resource | Default |
| --- | --- |
| Region | `us-central1` |
| BigQuery dataset | `council_commons` |
| Artifact bucket | `<project>-prod-cc-artifacts` |
| Artifact Registry | `council-commons` |
| API service | `council-commons-api` |
| Streamlit service | `council-commons-web` |
| Worker job | `council-commons-worker` |
| Daily schedule | Paused `0 2 * * *` in `America/Los_Angeles`; enable after release checks |

## Secrets

Google service clients use attached service accounts and ADC. Do not create JSON keys. For a
non-GCP provider secret, create the Secret Manager secret and at least one version out of band, then
map its environment-variable name in Terraform:

```hcl
secret_environment = {
  EXAMPLE_VENDOR_TOKEN = {
    secret_id = "example-vendor-token"
    version   = "latest"
    targets   = ["worker"]
  }
}
```

Terraform grants only listed runtimes `secretAccessor`. Rotating `latest` creates no source or state
change; deploy a new revision or execute a new job so the runtime reads the new value. Prefer a fixed
version for controlled rollouts.

## Build And Deploy

Cloud Build performs locked dependency installation, formatting/lint/type/test validation, three
container builds, three pushes, checksum-guarded BigQuery migrations, and workload deployment. The
build service account may write images, migrate the dataset, deploy Cloud Run revisions, impersonate only
the three runtime identities, and write build logs.

```bash
gcloud builds submit \
  --project=PROJECT_ID \
  --region=REGION \
  --config=cloudbuild.yaml \
  --service-account=projects/PROJECT_ID/serviceAccounts/cc-prod-build@PROJECT_ID.iam.gserviceaccount.com
```

The submitting human or CI principal needs permission to submit builds and `actAs` the build service
account. Terraform deliberately does not guess that principal. If Terraform values differ from
defaults, provide matching substitutions:

```bash
gcloud builds submit \
  --config=cloudbuild.yaml \
  --substitutions=_REGION=REGION,_REPOSITORY=REPOSITORY,_BIGQUERY_DATASET=DATASET,_ARTIFACT_BUCKET=BUCKET,_API_SERVICE=API,_STREAMLIT_SERVICE=WEB,_WORKER_JOB=WORKER,_WORKER_MAX_RETRIES=2,_WORKER_TIMEOUT=14400s,_BUILD_SERVICE_ACCOUNT=BUILD_SA,_API_SERVICE_ACCOUNT=API_SA,_STREAMLIT_SERVICE_ACCOUNT=WEB_SA,_WORKER_SERVICE_ACCOUNT=WORKER_SA
```

Migrations run before workload updates. Migration files are append-only: an applied version with a
changed name or checksum stops deployment. Use expand/contract changes because rollback changes the
image, not the already-applied schema.

## Production Jobs

Run the normal daily sequence manually:

```bash
gcloud run jobs execute council-commons-worker \
  --project=PROJECT_ID --region=REGION --wait
```

Override the Python arguments for a controlled stage rerun:

```bash
gcloud run jobs execute council-commons-worker \
  --project=PROJECT_ID --region=REGION \
  --args=-m,apps.worker.main,enrich --wait
```

Supported stage names are `ingest`, `transcribe`, `enrich`, `aggregate`, and `index`. Stage commands must
accept meeting/date filters when implemented so an operator can rerun the smallest affected set.
Do not rerun downstream stages against mixed versions; complete the selected upstream version first.

Apply BigQuery migrations independently when diagnosing deployment:

```bash
uv run python -m scripts.migrate \
  --project=PROJECT_ID --dataset=council_commons --location=REGION
```

## Retry Model

| Layer | V1 behavior | Exhaustion |
| --- | --- | --- |
| Source HTTP | Retry connection failures and HTTP 408/425/429/500/502/503/504 with bounded exponential backoff; default two retries | Record source/stage failure and continue other meetings |
| Gemini validation | Initial call plus up to three schema/contract retries at temperature zero | Record non-success; persist no malformed topic output |
| Speech operation | One versioned idempotent request per recording; retry only provider-transient failures | Preserve `transcription_pending` checkpoint and failure context |
| Record processing | Isolate each meeting | Daily run continues and summary counts failure |
| Cloud Run task | Two task retries | Execution fails and emits ERROR logs/metric |
| Scheduler dispatch | Three retries over at most one hour | Alert on missed execution; manually execute the job |

Infrastructure retries can rerun the whole daily command, so every write uses stable IDs, versioned
cache keys, and `MERGE`. A retry must not create a second meeting, transcript, topic observation,
usage event, or aggregate. Operational event IDs are reused for the same event attempt lineage.

## Failure Recovery And Stage Reruns

1. Find the execution and its `meeting_id`, failed stage, pipeline version, retryable flag, and last
   valid processing status in Cloud Logging and `operational_processing_failures`.
2. Confirm the cause is transient before retrying. URL-policy, validation, source-identity, checksum,
   and malformed-output failures require data/code review rather than blind retries.
3. Correct configuration, provider availability, or code. Never edit a previously applied migration
   or canonical row directly to make a retry pass.
4. Move a failed meeting only to its last validated checkpoint using the domain transition rules.
5. Execute that stage for the meeting and pinned pipeline version, then run all downstream stages.
6. Verify one stable canonical row, expected serving rows, a successful run summary, and evidence/source
   links before clearing the incident.

Rerun rules:

| Change | Earliest rerun | Downstream work |
| --- | --- | --- |
| Source adapter or metadata | `ingest` | Transcribe only if recording identity/content changed; then enrich and aggregate |
| Recording bytes or transcription model/config | `transcribe` | Enrich and aggregate |
| Prompt, Gemini model, normalization, windowing, or attention config | `enrich` | `aggregate`, then `index` |
| Ranking/date bucket logic | `aggregate` | Search index if candidate payloads changed |
| Embedding model/threshold | `index` | No re-transcription or topic extraction |

## Required Media Probe

Production transcription is blocked until a Cloud Run worker execution in the target region and
worker identity can retrieve bounded representative media. The entrypoint defaults to recent clip
`9475`; run it locally with the locked environment, then also probe historical clip `9410`:

```bash
uv run python -m scripts.media_probe
uv run python -m scripts.media_probe --clip-id 9410
```

To probe already-resolved media, omit `--clip-id` and pass one or both explicit URLs. HTTPS and the
production Granicus media-host allowlist still apply:

```bash
uv run python -m scripts.media_probe \
  --mp4-url 'https://archive-video.granicus.com/sandiego/RECORDING.mp4' \
  --hls-url 'https://archive-stream.granicus.com/sandiego/PLAYLIST.m3u8'
```

Execute each representative clip against the deployed worker image and service account. Cloud Run
overrides the job arguments for only that execution; it does not change the scheduled daily command:

```bash
gcloud run jobs execute council-commons-worker \
  --project=PROJECT_ID --region=REGION \
  --args=-m,scripts.media_probe,--clip-id,9475 --wait

gcloud run jobs execute council-commons-worker \
  --project=PROJECT_ID --region=REGION \
  --args=-m,scripts.media_probe,--clip-id,9410 --wait
```

Each probe process invocation writes exactly one JSON object to stdout. A successful object has
`status="ok"`, a timezone-aware `timestamp`, the selected `clip` (or `null` for explicit URLs),
resolved `urls`, and typed `observations`. Every observation includes requested/final URL, 2xx status,
normalized content type, bytes received, SHA-256, partial-transfer flag, and retry count. MP4 and the
single selected HLS segment are Range requests capped at 65,536 bytes. Each HLS manifest is capped at
1,048,576 bytes; `hls_media_manifest` is `null` when the supplied HLS URL is already a media playlist.

A failure writes exactly one JSON object with `status="error"`, a stable error code and safe message,
optional HTTP `status_code`, and `retryable`, then exits nonzero so `gcloud --wait` fails. Failure
output deliberately excludes exception text, response bodies, and the failing URL. Preserve the
Cloud Run execution ID and this JSON line as release evidence. Confirm all requested observations are
present, byte counts stay within the caps, MP4/segment observations are partial, redirects remain on
allowlisted hosts, and retries are understood. A repeatable Cloud Run 403 blocks that media path;
choose validated HLS transfer or coordinate with the publisher rather than bypassing source controls.
Cloud Run can invoke the process again under the job's configured task-retry policy, so retain every
attempt's JSON line and require the final attempt to succeed. The probe performs no object-store or
database writes and never downloads an entire recording.

After the deployed worker, migration, privacy-filtered production search index, and probe checks
pass, enable the overnight trigger through Terraform and review the plan before applying:

```bash
terraform -chdir=infra/terraform apply \
  -var-file=terraform.tfvars -var=scheduler_paused=false
```

## Observability And Recovery

Use Terraform's `worker_logs_url` output or query by Cloud Run job name. Every pipeline log should
be structured and carry run ID, meeting ID when applicable, stage, version, duration, retry count,
and outcome. Members in `observability_viewer_members` receive only Logging Viewer and Monitoring
Viewer. The `council_commons_worker_errors` metric counts structured `outcome="failed"` events and
ERROR entries.

Monitor daily start/completion, attempted/succeeded/failed/skipped counts, processing latency,
transcription and Gemini usage/cost, validation failures, retry count, evidence coverage, and stale
serving data. Alert when no successful daily run finishes within its overnight window, worker errors
increase, or serving data age exceeds the publication objective.

To roll back, redeploy a known image digest for API, Streamlit, and worker. Do not use mutable source
state or reverse an applied migration. Pause Scheduler during a data-contract incident, repair with
a forward migration, rerun the affected stage, validate serving rows, then resume the schedule.
