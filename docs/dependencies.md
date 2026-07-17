# Dependency Review

Council Commons uses the standard library and internal typed boundaries first. Direct dependencies
are accepted only where a mature implementation reduces protocol, validation, framework, or tooling
risk. `uv.lock` is the deployable resolution; as of 2026-07-16 it contains 84 packages. Container
and Cloud Build installs use `uv sync --frozen --no-install-project`, then run source directly, so
runtime and development dependencies come only from the lock and the unbounded build backend is not
fetched into production images.

Maintenance status below means active upstream releases are represented by the current lock, not a
guarantee of future support. License identifiers should be rechecked from wheel metadata during each
upgrade and before redistribution.

## Runtime Dependencies

| Dependency / locked version | Necessity and why not internal | Maintenance and license | Security implications | Transitive impact | Removal or replacement |
| --- | --- | --- | --- | --- | --- |
| `fastapi` 0.139.2 | Typed HTTP routing, validation integration, and OpenAPI for the read API; rebuilding ASGI routing and error semantics is inappropriate | Active; MIT | Public request parsing and schema exposure; keep inputs bounded and disable write/admin routes | Starlette, annotated-doc, Pydantic and typing support | Replace behind API handlers with another ASGI framework; domain/query contracts remain framework-neutral |
| `google-cloud-bigquery` 3.42.2 | Supported ADC, parameterized queries, jobs, and BigQuery result handling; hand-rolling auth/polling is risky | Active Google client; Apache-2.0 | Data-plane read/write and query-cost authority; isolate SDK, parameterize values, validate identifiers | Google API core/auth, protobuf, requests, packaging and date utilities | Implement the repository contract using BigQuery REST or another analytical store, then migrate serving/canonical data |
| `google-cloud-speech` 2.40.0 | Supported Speech V2 batch/stream protocol, long-running operations, protobuf schemas, and ADC | Active Google client; Apache-2.0 | Sends meeting audio to Google and can incur material cost; restrict to worker identity, region, byte/duration budget | Google API core/auth, protobuf, long-running operations and Storage interop | Replace `TranscriptionProvider`; retain normalized transcript contract and rerun transcription versions |
| `google-cloud-storage` 3.13.0 | Supported resumable/object transfer, checksums, ADC, and error handling for artifacts and Speech output | Active Google client; Apache-2.0 | Object read/write authority and untrusted bytes; enforce bucket/key boundary, size, checksum, content type, and private IAM | Google auth/API core, requests, resumable-media, crc32c | Replace `ObjectStore` with another blob store and migrate URIs/artifacts; domain records stay vendor-neutral |
| `google-genai` 1.75.0 | Official typed Gemini/Vertex AI structured-output and embedding client; custom auth/schema transport adds risk | Active Google SDK; Apache-2.0 | Transcript data leaves the process for Vertex AI and calls incur token cost; use worker-only IAM, zero-temperature schemas, retries, and no secret logging | HTTPX, Pydantic, auth/websocket and typing support | Replace `TopicExtractionEngine` and embedding provider; increment model/pipeline versions and rebuild enrichment/indexes |
| `httpx` 0.28.1 | Focused HTTP transport with streaming, timeout, test transport, and explicit redirects for source ingestion | Active; BSD-3-Clause | Main SSRF/resource-exhaustion boundary; require HTTPS allowlist, manual redirects, bounded body, timeout and retries | AnyIO, httpcore, certifi and IDNA | Replace the narrow source client transport with standard-library HTTP or another maintained client after equivalent controls/tests |
| `pydantic` 2.13.4 | Runtime validation, immutable contracts, JSON schemas, and structured AI output boundaries; internal validation would duplicate complex behavior | Active; MIT | Validation is a trust boundary; forbid extras, bound values, avoid unsafe coercion, and treat validation failures as failures | pydantic-core native wheel, annotated-types, typing-inspection/extensions | Replace boundary models gradually with another schema system; persisted payload schemas and prompt response schemas require migration |
| `pydantic-settings` 2.14.2 | Typed environment and `.env` configuration using the same validated models | Active with Pydantic; MIT | Environment values can contain secrets; never serialize full settings or allow unknown production options to change behavior silently | Pydantic and python-dotenv | Replace `Settings` loading with a small standard-library parser while retaining the validated configuration model |
| `streamlit` 1.59.2 | Fast V1 evidence UI and interaction model; internally building a web framework conflicts with prototype scope | Active; Apache-2.0 | Public rendering/session server; escape transcript text, disable unsafe HTML and telemetry, set resource/concurrency limits | Large graph including Tornado, Altair, PyArrow, Pandas, protobuf, GitPython, Pillow, cache/watch utilities | Replace presentation with a production web UI calling the same FastAPI read contract; remove the entire heavy UI graph |
| `uvicorn` 0.51.0 | Mature ASGI server for FastAPI with proxy/header and lifecycle handling | Active; BSD-3-Clause | Internet-facing parser/server; trust forwarded headers only behind Cloud Run and apply time/concurrency limits | Click and h11 in the selected baseline | Replace with another ASGI server without changing API application contracts |

## Development Dependencies

| Dependency / locked version | Necessity and why not internal | Maintenance and license | Security implications | Transitive impact | Removal or replacement |
| --- | --- | --- | --- | --- | --- |
| `pyright` 1.1.411 | Strict static analysis, exhaustiveness, and boundary typing; an internal type checker is not reasonable | Active; MIT | Runs on repository source in CI; Node-based distribution adds toolchain supply-chain surface | Node runtime package plus typing metadata; development only | Replace with another strict checker after achieving equivalent `pyproject.toml` coverage and CI behavior |
| `pytest` 8.4.2 | Fixture discovery, parametrization, failure reporting, and mature plugin contract | Active; MIT | Tests may execute fixtures and plugins; do not run untrusted plugins or production credentials | Packaging, pluggy, pygments and iniconfig; development only | Standard-library `unittest` is possible but would require rewriting tests and fixtures |
| `pytest-cov` 6.3.0 | Coverage integration and report/failure controls for pytest; custom tracing is not justified | Active; MIT | Executes coverage instrumentation and writes reports; keep reports free of secrets/source artifacts | Coverage.py plus pytest; development only | Use Coverage.py directly or remove when coverage reporting is no longer a quality signal |
| `ruff` 0.15.22 | One deterministic native formatter/linter replacing many Python tools | Active; MIT | Parses repository files in CI; pin the binary and review rule/version changes | Single native distribution with minimal Python graph; development only | Replace with formatter/linter equivalents and update deterministic gates together |

## Build Dependency

| Dependency | Necessity and why not internal | Maintenance and license | Security implications | Transitive impact | Removal or replacement |
| --- | --- | --- | --- | --- | --- |
| `hatchling` (`[build-system]`, not in the current uv runtime lock) | Standards-based wheel/sdist backend for packaging `apps` and `packages`; writing a PEP 517 backend is inappropriate | Active; MIT | Build backend executes during package builds; use only in isolated release builds and pin/review before publishing | Packaging, pathspec, pluggy, trove-classifiers and build-hook support when fetched | Switch the PEP 517 backend or remove packaging if deployment remains source-based; production containers intentionally avoid invoking it |

## Maintenance Policy

1. Review direct and transitive updates at least monthly and immediately for relevant security
   advisories; regenerate `uv.lock` in a dedicated change.
2. Inspect release notes, wheel hashes, Python/platform support, license metadata, and transitive diff.
3. Run formatting, lint, strict type checking, tests, provider-contract tests, and affected benchmark
   evaluations before merge.
4. Prefer patch/minor updates within the declared major bounds. Major upgrades require a decision
   entry, migration/rollback analysis, and provider fixture updates.
5. Produce an SBOM and scan final images in the release system. Treat lock hashes as integrity input,
   not a substitute for vulnerability review.
6. Remove unused dependencies promptly and verify the lock shrinks. A dependency is not retained
   merely because it may be useful later.

The project is GPL-3.0. Current direct dependency licenses are permissive and compatible for the
intended distribution, but notices and source obligations must be reviewed when shipping images or
binaries. DocETL, vector databases, queue clients, media wrappers, and migration frameworks are not
dependencies in V1 because current needs are met by typed direct integrations, BigQuery, Cloud Run,
the standard library, and the small checksum migration script.
