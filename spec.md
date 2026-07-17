# Product Requirements Document: Civic Intelligence Platform

**Status:** Draft
**Version:** 0.2
**Last updated:** July 16, 2026
**Initial product owner and user:** Founder
**Target release:** V1 prototype

---

## 1. Executive Summary

The Civic Intelligence Platform is an open-source project that transforms municipal city council meetings into structured, searchable civic information using Google Cloud Platform (GCP) and Gemini models.

The platform will collect public meeting recordings, generate consistent transcripts using Google Cloud Speech-to-Text, identify substantive topics using Gemini, estimate how much attention each topic received, and allow users to explore supporting meetings and transcript evidence.

The initial product should help answer:

> **What topics are top of mind in San Diego right now?**

The V1 experience will focus on San Diego as the first supported city. Users can explore the most-discussed topics across San Diego City Council meetings during a selected date range, inspect which meetings discussed them, and search for other concepts of interest.

The platform is not intended to replace journalism or make authoritative interpretations of public policy. It should help community members find relevant public discussions and investigate the original evidence themselves.

---

## 2. Vision

Make local government activity understandable and discoverable without requiring people to watch hours of public meetings, powered by scalable cloud infrastructure and advanced AI models.

The long-term vision is a civic intelligence platform that allows anyone to understand:

* What communities are discussing.
* How civic priorities differ between cities.
* How public discourse changes over time.
* Which meetings contain relevant discussions.
* How much attention a topic received.
* What evidence supports each result.

The platform should function more like an explorable civic front page than a traditional analytics dashboard.

It should surface what is happening while still requiring and enabling the user to investigate the underlying material.

---

## 3. North Star Question

The product’s primary question is:

> **What topics are top of mind in San Diego right now?**

For V1, this question is operationalized as:

> **What topics received the most substantive attention in San Diego City Council meetings during the selected date range?**

The product must not claim that city council meetings perfectly represent the views or priorities of all residents. The interface should clearly describe the dataset being analyzed.

---

## 4. Supporting Questions

The product should also support the following questions:

1. How many San Diego City Council meetings discussed a particular topic during a selected period?
2. Which meetings discussed that topic?
3. How much attention did each meeting give the topic?
4. Which meetings contain the most substantive discussion of the topic?
5. How did the mix of topics in San Diego change over time?
6. What transcript passages support the system’s classification?
7. What related concepts may also be relevant to the user’s search?

Example questions include:

* How many San Diego City Council meetings discussed housing affordability in the past month?
* What topics received the most attention this month?
* How did discourse in San Diego change over the course of 2025?
* Which meetings spent the most time discussing homelessness?
* Which meetings recently discussed AI infrastructure, energy demand, or data-center development?

---

## 5. Initial Users

### 5.1 Primary V1 User

The founder is the first user.

The initial product should optimize for the founder’s ability to investigate civic topics within San Diego before expanding to additional cities.

### 5.2 Future Users

Potential future users include:

* Community members.
* Local journalists.
* Researchers.
* Civic organizations.
* Government officials and staff.
* Advocacy organizations.
* Policy analysts.

V1 should not require specialized technical or policy knowledge.

---

## 6. Core User Job

> Help me discover which issues the San Diego City Council is spending time discussing and quickly inspect the meetings and evidence behind those results.

The product should reduce a research task that currently takes hours into an investigation that begins in less than one minute.

---

## 7. Product Principles

### 7.1 Attention, Not Mentions

A topic mentioned once should not be treated as equivalent to a topic discussed for an hour.

The system must estimate substantive attention rather than only counting keyword occurrences.

### 7.2 Evidence Before Interpretation

Every topic result must be traceable to:

* A meeting.
* A transcript span.
* A timestamp or approximate location in the recording, when available.

The system should help the user inspect evidence instead of asking them to trust an unexplained AI conclusion.

### 7.3 Discovery and Investigation

The homepage should help users discover important topics.

Search and drill-down pages should help users conduct their own investigation.

### 7.4 Local First

The default experience focuses on San Diego.

Future versions will expand to multi-city and national aggregation.

### 7.5 Transcript as Source of Truth

The transcript is the canonical source used for topic analysis.

Agendas, minutes, captions, and metadata may assist processing, but they must not replace analysis of what was actually said.

### 7.6 Consistent Processing

The platform should generate its own transcript using Google Cloud Speech-to-Text whenever a reliable transcript is not available.

For consistency, the system may eventually choose to transcribe all meetings itself, even when captions exist.

### 7.7 Transparent Semantic Search

Search should support concepts and related terminology using Gemini embeddings and semantic retrieval, not only literal keyword matches.

The UI should distinguish between:

* Direct discussions of the searched topic.
* Semantically related discussions.

### 7.8 Simple Before Sophisticated

V1 should use understandable approximations and avoid premature methodological complexity.

A rough, inspectable attention estimate is preferable to an opaque and overly sophisticated ranking system.

---

## 8. V1 Scope

V1 includes:

* San Diego City Council meetings only.
* Public meeting discovery and ingestion.
* Recording download or streaming-source retrieval.
* Automatic transcription using Google Cloud Speech-to-Text.
* Speaker information when it can be captured reliably.
* Transcript storage in BigQuery or Cloud Storage.
* Topic extraction from transcripts using Gemini.
* Topic normalization using Gemini or embedding clustering.
* Approximate topic attention scoring.
* Topic aggregation within San Diego.
* Date-range filtering.
* Homepage presentation of top topics.
* Topic search powered by Gemini embeddings.
* Semantic retrieval of related concepts.
* Chronological meeting lists for each topic.
* Supporting transcript excerpts.
* Links to the original meeting source.
* Daily batch processing using Cloud Run / Cloud Functions.
* Manual quality evaluation.
* Pipeline and model version tracking.
* A simple Streamlit interface deployed on Cloud Run.

---

## 9. Explicit V1 Non-Goals

The following are out of scope for V1:

* Multi-city aggregation.
* National topic comparisons.
* Alerts or notifications.
* Real-time meeting processing.
* Predictive analytics.
* Forecasting which issues will become important.
* Sentiment analysis of individual politicians.
* Claims about public opinion based solely on council meetings.
* School board meetings.
* County commission meetings.
* State legislative meetings.
* Federal government meetings.
* User accounts.
* Billing.
* Teams or collaboration features.
* Saved searches.
* Personalized recommendations.
* Automated policy conclusions.
* Automated fact-checking.
* Native mobile applications.
* A production-grade SaaS frontend.
* Perfect speaker identification.
* Perfect topic-duration calculation.
* A permanent taxonomy covering every civic issue.
* Ranking topics by fastest growth.

---

## 10. Primary User Experience

### 10.1 Homepage

The homepage should resemble a civic newsroom front page rather than a dense analytics dashboard.

It must show:

* The top five topics for the selected date range.
* A clear description of the San Diego meeting corpus.
* An attention indicator for each topic.
* The number of meetings in which the topic received substantive discussion.
* A search field for arbitrary topics.
* A date-range control.

Each topic card should provide a clear action such as:

> View discussions

### 10.2 Topic Results Page

When a user opens a topic, the page should show:

* The normalized topic name.
* A short neutral description generated by Gemini, when useful.
* Total estimated attention.
* Number of matching meetings.
* The selected date range.
* A chronological list of relevant meetings.
* Whether each result is directly about the topic or conceptually related.
* Estimated attention within each meeting.
* Supporting transcript excerpts.
* Links to the original recording.
* Timestamps when available.

### 10.3 Search

Users must be able to search for any topic.

Example:

> housing affordability

The system should retrieve discussions involving related concepts using Gemini embeddings, such as:

* Rent increases.
* Zoning changes.
* Affordable housing programs.
* Homelessness services.

Results must make clear which discussions are direct matches and which are related.

### 10.4 Meeting Detail

Each meeting page should include:

* City (San Diego).
* Governing body.
* Meeting date.
* Original source URL.
* Recording URL or embedded media when permitted.
* Transcript.
* Speaker labels when available.
* Extracted topics.
* Estimated attention by topic.
* Supporting transcript spans.
* Timestamps or approximate offsets.

---

## 11. Topic Detection

### 11.1 Objective

Identify the substantive civic topics discussed in each transcript and estimate how much attention each topic received.

The system must not rely on a single meeting-level prompt asking Gemini to produce an unstructured list of topics.

Topic processing should be decomposed into smaller, testable stages.

### 11.2 Initial Processing Strategy

The initial approach should:

1. Divide the transcript into manageable windows.
2. Preserve transcript ordering and timestamps.
3. Identify primary and secondary topics in each window.
4. Identify substantive versus procedural content.
5. Normalize similar topic labels.
6. Combine topic evidence across transcript windows.
7. Estimate each topic’s overall attention within the meeting.
8. Store the supporting transcript spans.

Fixed windows are acceptable for V1.

Possible future improvements include:

* Topic-shift boundary detection.
* Agenda-assisted segmentation.
* Speaker-turn segmentation.
* Semantic chunking.
* Hierarchical topic classification.

### 11.3 Agenda Usage

Meeting agendas may be used as a hint for:

* Section boundaries.
* Agenda-item names.
* Known speakers.
* Expected ordering.
* Meeting metadata.

The system must continue to analyze the transcript itself.

An agenda entry does not prove that a topic received substantive discussion.

### 11.4 Topic Normalization

The platform must reconcile semantically similar labels.

Examples:

* Affordable housing.
* Housing affordability.
* Housing costs.
* Cost of housing.

These may be normalized under a canonical topic while preserving the original extracted labels.

Normalization should not collapse meaningfully distinct concepts merely because they are related.

For example:

* Homelessness.
* Affordable housing.
* Residential zoning.

These may be related but should not automatically become one topic.

---

## 12. Attention Scoring

### 12.1 Purpose

The attention score estimates how substantively a topic was discussed.

It is not intended to represent:

* Public support.
* Political importance.
* Sentiment.
* Policy impact.
* The number of people affected.

### 12.2 V1 Inputs

The V1 attention score should combine:

1. Estimated duration of substantive discussion.
2. Number of distinct transcript spans in which the topic appears.

Duration should carry more weight than raw occurrence count.

### 12.3 Conceptual Formula

A simple initial formulation may resemble:

```text
meeting_topic_attention =
    duration_component
    + bounded_occurrence_component
```

The occurrence component should be bounded so repeated brief mentions do not outweigh sustained discussion.

The exact formula should be configurable and versioned.

### 12.4 San Diego Topic Ranking

San Diego ranking should aggregate meeting-level topic attention while considering:

* Total attention across meetings.
* Number of meetings containing substantive discussion.
V1 may begin with a simple aggregate score.

The interface should expose the underlying measures rather than presenting the score as unquestionable truth.

### 12.5 Future Ranking Improvements

Future versions may distinguish:

* Intensity.
* Breadth.
* Geographic spread.
* Momentum.
* Acceleration.
* Persistence.

These are not required for V1.

---

## 13. Data Sources and Ingestion

### 13.1 Scope

V1 ingestion covers San Diego City Council meetings only.

### 13.2 Required Meeting Inputs

Each ingested meeting should include, when available:

* City.
* State.
* Governing body.
* Meeting date and time.
* Source page.
* Recording source.
* Published agenda.
* Published minutes.
* Captions or transcript.
* Meeting title.
* Meeting identifier.

### 13.3 Ingestion Behavior

The ingestion system should:

1. Discover newly published meetings.
2. Collect meeting metadata.
3. Retrieve or reference the recording.
4. Store the raw-source metadata.
5. Queue the meeting for transcription.
6. Avoid duplicate processing.
7. Record ingestion failures.
8. Support safe retries.
9. Run independently from AI enrichment.

### 13.4 Initial City Sample

Before implementing ingestion, conduct a structured sample of San Diego City Council meeting sources and representative historical meetings.

The sample should evaluate:

* Whether recordings are publicly available.
* Whether recordings can be downloaded or streamed.
* Whether captions exist.
* Whether agendas are structured.
* Whether meeting pages have stable identifiers.
* Whether source formats remain consistent.
* How soon meetings are published after occurring.
* Whether speaker labels are available.
* The cost of transcription.
* The effort required to support each publishing platform used by San Diego.

The sample should inform the San Diego ingestion adapter and establish reusable source-adapter contracts for future cities.

---

## 14. Transcription

### 14.1 Canonical Transcript

The platform-generated transcript should be treated as canonical unless an official transcript is demonstrably better and can be incorporated consistently.

### 14.2 Transcript Requirements

A transcript should preserve:

* Ordered text.
* Timestamps.
* Meeting identity.
* Source recording identity.
* Speaker labels when available.
* Confidence or quality metadata when available.

### 14.3 Speaker Data

Speaker information should be captured from the beginning when feasible.

V1 does not require perfect identification of individual council members.

Acceptable initial labels include:

* Speaker 1.
* Speaker 2.
* Council member.
* Staff.
* Public commenter.
* Unknown speaker.

Speaker data may later enable questions such as:

* Which officials discussed a topic?
* How much discussion came from public comment?
* How much discussion came from council deliberation?

### 14.4 Update Frequency

The ingestion and processing pipeline should run once daily, preferably overnight.

Near-real-time processing is not required.

---

## 15. Processing Architecture

The system should contain three major pipelines.

### 15.1 Ingestion Pipeline

Responsibilities:

* Discover meetings.
* Fetch metadata.
* Retrieve recordings.
* Store raw source information.
* Generate or initiate transcription.

The ingestion pipeline should be deterministic, reliable, and independent from the topic-analysis implementation.

### 15.2 Enrichment Pipeline

Responsibilities:

* Prepare transcripts for analysis.
* Create transcript windows.
* Extract topics.
* Identify supporting spans.
* Normalize topic labels.
* Estimate attention.
* Emit a canonical enriched meeting result.

Gemini on Vertex AI should perform structured AI document transformations. DocETL may be evaluated as orchestration support where it materially reduces implementation complexity without obscuring prompts, schemas, or pipeline versions.

### 15.3 Aggregation Pipeline

Responsibilities:

* Aggregate topic attention across meetings.
* Calculate San Diego results.
* Produce date-bucketed views.
* Precompute homepage rankings.
* Prepare search indexes.

The UI should primarily read from persisted and precomputed results rather than calling Gemini during page requests.

---

## 16. Canonical Data Model

The meeting is the central source-of-truth entity.

Topics are derived observations linked to meetings.

### 16.1 Meeting

```python
class Meeting:
    id: MeetingId
    city_id: CityId
    governing_body: str
    title: str
    occurred_at: datetime
    source_url: HttpUrl
    recording_url: HttpUrl | None
    agenda_url: HttpUrl | None
    minutes_url: HttpUrl | None
    processing_status: ProcessingStatus
    ingestion_version: str
    transcription_version: str | None
    enrichment_version: str | None
```

### 16.2 Transcript

```python
class Transcript:
    meeting_id: MeetingId
    language: str
    duration_seconds: float | None
    segments: tuple[TranscriptSegment, ...]
```

### 16.3 Transcript Segment

```python
class TranscriptSegment:
    id: TranscriptSegmentId
    start_seconds: float | None
    end_seconds: float | None
    speaker: SpeakerReference | None
    text: str
```

### 16.4 Meeting Topic

```python
class MeetingTopic:
    meeting_id: MeetingId
    canonical_topic: str
    extracted_labels: tuple[str, ...]
    attention_score: float
    estimated_duration_seconds: float | None
    occurrence_count: int
    evidence: tuple[TopicEvidence, ...]
    classification_version: str
```

### 16.5 Topic Evidence

```python
class TopicEvidence:
    transcript_segment_ids: tuple[TranscriptSegmentId, ...]
    start_seconds: float | None
    end_seconds: float | None
    excerpt: str
    relevance: RelevanceType
    confidence: float | None
```

### 16.6 Storage Policy

Store:

* Meeting metadata.
* Canonical transcript.
* Final extracted topics.
* Attention measurements.
* Supporting transcript evidence.
* Pipeline versions.
* Processing errors.

Do not retain every intermediate Gemini response by default.

Intermediate artifacts may be logged temporarily during development, but the production data model should not depend on them.

---

## 17. Technical Stack

### 17.1 V1 Stack

* **Primary language:** Python.
* **Frontend:** Streamlit.
* **API:** FastAPI.
* **Analytical database:** BigQuery.
* **Artifact storage:** Cloud Storage.
* **Transcription:** Google Cloud Speech-to-Text.
* **AI models:** Gemini on Vertex AI for extraction, normalization, descriptions, relevance classification, and embeddings.
* **AI document transformations:** Direct, typed Gemini integrations; DocETL may be used where appropriate.
* **Package and environment management:** uv.
* **Linting and formatting:** Ruff.
* **Data validation and boundaries:** Pydantic.
* **Type checking:** Strict static type checking, preferably Pyright in strict mode.
* **Testing:** pytest.
* **Database migrations:** A minimal, well-maintained migration tool.
* **Deployment:** Cloud Run services and jobs, with Cloud Scheduler for daily execution and Pub/Sub or Cloud Tasks where asynchronous delivery is required.

### 17.2 Future SaaS Architecture

Streamlit is intentionally temporary.

If the product validates demand and becomes a full SaaS application, the application layer may move to Ruby on Rails or another production web framework.

A future split could be:

* Python owns ingestion, transcription, enrichment, and aggregation.
* Rails owns accounts, billing, authorization, product UI, and SaaS workflows.

V1 should preserve clean boundaries so this transition is possible without rewriting the data pipeline.

---

## 18. Engineering Principles

### 18.1 Optimize for Autonomous Agents

The codebase will be developed substantially by autonomous AI agents.

The repository must therefore optimize for machine readability and deterministic verification.

Required characteristics include:

* Small, focused modules.
* Explicit contracts.
* Strong types.
* Predictable naming.
* Minimal hidden behavior.
* Few global side effects.
* Clear ownership boundaries.
* Tests that describe expected behavior.
* Versioned schemas and prompts.
* Deterministic commands for validation.
* Local reproducibility.

### 18.2 Strict Typing

All production Python code must be statically typed.

Requirements:

* Strict type-checker configuration.
* No implicit `Any`.
* No untyped function definitions.
* No ignored type errors without a written justification.
* No generic dictionaries crossing architectural boundaries.
* Structured Pydantic models at system boundaries.
* Typed identifiers where practical.
* Exhaustive handling of enums and state transitions.

### 18.3 Pydantic at Boundaries

Pydantic models should validate:

* API inputs and outputs.
* Pipeline inputs and outputs.
* External service responses.
* Configuration.
* Persisted structured AI results.
* Job payloads.
* Search requests.
* Topic-analysis results.

Internal implementation code may use immutable dataclasses or other typed models when they provide a clearer domain representation.

### 18.4 Deterministic Quality Gates

A change cannot be considered complete unless all required checks pass.

At minimum:

```bash
uv run ruff format --check .
uv run ruff check .
uv run pyright
uv run pytest
```

CI must block merges when any required check fails.

### 18.5 Version Prompts as Code

Prompts must not be scattered as anonymous strings throughout the codebase.

Each production prompt must have:

* A stable identifier.
* A version.
* A defined input schema.
* A defined output schema.
* Tests.
* Representative evaluation examples.
* A documented purpose.

Prompt changes that affect outputs must increment the enrichment version.

### 18.6 Reproducible Pipelines

Given the same:

* Input transcript.
* Configuration.
* Prompt version.
* Model version.
* Code version.

The system should produce equivalent structured outputs within the limits of model nondeterminism.

Every processed record must indicate which pipeline versions produced it.

### 18.7 Idempotency

Ingestion and enrichment operations must be safely rerunnable.

Repeated execution must not create duplicate meetings, transcripts, or topic observations.

### 18.8 Failure Isolation

A failure processing one meeting must not halt the entire daily pipeline.

Failures should be recorded with enough context to reproduce them locally.

### 18.9 Explicit State Transitions

Meeting processing should use explicit states, such as:

```text
discovered
metadata_fetched
recording_available
transcription_pending
transcribed
enrichment_pending
enriched
aggregated
failed
```

State transitions must be validated.

---

## 19. Dependency Policy

### 19.1 Default Position

Minimize external dependencies.

Every dependency must justify its weight.

The default preference order is:

1. Python standard library.
2. Existing internal module.
3. Small, focused external package.
4. Direct external API integration.
5. Large framework or SDK only when its complexity is justified.

### 19.2 Build Internally When Reasonable

Prefer writing a small internal module when:

* The required behavior is narrow.
* The protocol is stable.
* The external library is significantly larger than the need.
* The library introduces substantial transitive dependencies.
* The implementation can be tested thoroughly.
* Maintenance cost is expected to remain low.

### 19.3 Use Dependencies for High-Complexity Problems

Do not recreate mature tools when the underlying problem is complex.

Examples of acceptable dependencies include:

* DocETL.
* Google Cloud service clients when direct HTTP integration would add authentication, upload, or streaming risk.
* Transcription engines.
* Media-processing tools.
* Cryptographic libraries.
* Mature HTTP and web frameworks.
* Database migration tools.

### 19.4 SDK Policy

Avoid importing full vendor SDKs when only a small portion of an API is required.

Prefer:

* A focused internal API client.
* Direct HTTP requests.
* Typed request and response models.
* Explicit retry and timeout behavior.
* An internal interface isolating vendor-specific details.

Do not manually reimplement:

* Authentication protocols that are easy to misuse.
* Request signing with significant security complexity.
* Streaming protocols with mature supported clients.
* Complex pagination or upload protocols unless justified.

### 19.5 Dependency Encapsulation

Every external service or major library must be wrapped behind an internal interface.

Examples:

```text
TranscriptionProvider  # Google Cloud Speech-to-Text in V1
MeetingSourceAdapter
TopicExtractionEngine
EmbeddingProvider  # Gemini embeddings on Vertex AI in V1
SearchIndex
ObjectStore
```

Domain logic must not directly depend on vendor-specific response objects.

### 19.6 Dependency Review

Every new dependency should document:

* Why it is necessary.
* Why an internal implementation is inappropriate.
* Maintenance activity.
* License.
* Security implications.
* Transitive dependency impact.
* Removal or replacement strategy.

---

## 20. Repository Structure

The repository should be a Python monorepo organized by domain.

An illustrative structure:

```text
/
├── apps/
│   ├── api/
│   ├── streamlit/
│   └── worker/
├── packages/
│   ├── civic_domain/
│   ├── ingestion/
│   ├── transcription/
│   ├── enrichment/
│   ├── aggregation/
│   ├── search/
│   ├── persistence/
│   └── observability/
├── prompts/
│   ├── topic_extraction/
│   ├── topic_normalization/
│   └── relevance_classification/
├── evaluations/
│   ├── fixtures/
│   ├── expected/
│   └── reports/
├── tests/
├── scripts/
├── pyproject.toml
├── uv.lock
└── README.md
```

Avoid organizing the entire repository into generic folders such as:

```text
models/
services/
utils/
helpers/
```

Modules should communicate their domain purpose.

---

## 21. AI Output Requirements

All production Gemini calls must return structured, validated output.

The system must not parse informal prose when a typed structure can be requested.

An extraction result should include:

* Proposed topic label.
* Whether it is primary or secondary.
* Supporting transcript segment identifiers.
* Estimated relevance.
* Whether the content is substantive or procedural.
* Optional confidence.
* Optional related concepts.

Invalid model outputs must fail validation and enter a controlled retry or review path.

The system must not silently accept malformed AI output.

---

## 22. Search Requirements

Search should initially support:

* Canonical topic matching.
* Exact phrase matching.
* Semantic similarity.
* Related-concept retrieval.
* Date filtering.

Every search result must explain why it matched.

Possible labels include:

* Direct match.
* Canonical-topic match.
* Related concept.
* Transcript keyword match.

Search quality should prioritize evidence and transparency over maximum recall.

---

## 23. Quality Evaluation

### 23.1 Initial Evaluation Method

V1 quality evaluation will use systematic founder spot checks.

For each sampled meeting, evaluate:

1. Did the system identify the major topics?
2. Did it miss any topic that received substantial attention?
3. Did it incorrectly elevate a passing mention?
4. Are the evidence spans relevant?
5. Is the attention estimate directionally reasonable?
6. Were procedural sections excluded appropriately?
7. Were related concepts treated transparently?
8. Does the normalized topic label preserve meaning?

### 23.2 Evaluation Dataset

Create a small benchmark corpus containing:

* San Diego meetings from different years and meeting types.
* Different meeting durations.
* Different recording qualities.
* Long single-topic discussions.
* Many short agenda items.
* Public comment.
* Procedural sections.
* Ambiguous topic boundaries.
* Related but distinct civic issues.

The benchmark should grow from real product failures.

### 23.3 Evaluation Records

Each benchmark example should contain:

* Meeting identifier.
* Transcript span.
* Expected major topics.
* Topics that should not be assigned.
* Expected evidence.
* Approximate attention range.
* Reviewer notes.

### 23.4 Quality Threshold for V1

V1 does not require a single perfect accuracy score.

It does require that:

* Major topics are usually identified.
* Passing mentions do not consistently dominate rankings.
* Every result is inspectable.
* Failures can be reproduced.
* Prompt or model changes can be compared against the benchmark.

---

## 24. Success Metrics

### 24.1 Primary Product Metric

A user can begin answering a relevant civic question in under one minute.

Example:

> How many San Diego City Council meetings discussed data centers during the past month?

The user should be able to obtain:

* A meeting count.
* A chronological meeting list.
* Attention estimates.
* Supporting excerpts.

### 24.2 V1 Operational Metrics

Track:

* Number of San Diego meetings available in the corpus.
* Number of meetings discovered.
* Percentage of discovered meetings successfully ingested.
* Percentage successfully transcribed.
* Percentage successfully enriched.
* Daily processing latency.
* Average transcription cost per meeting.
* Average enrichment cost per meeting.
* Number of failed jobs.
* Number of manually identified major topic errors.
* Search-result evidence coverage.
* Percentage of topic results with timestamps.

### 24.3 Initial V1 Target

A reasonable initial vertical slice should include:

* At least 30 processed meetings.
* At least one month of available meeting data where possible.
* Working topic search.
* San Diego topic aggregation.
* Evidence-backed topic pages.
* A repeatable daily batch process.

The interface must clearly state that V1 represents San Diego City Council meetings rather than all San Diego government activity or public opinion.

---

## 25. Security and Privacy

The platform processes public government meeting information.

Even though the sources are public, the system should:

* Preserve source attribution.
* Avoid exposing internal credentials.
* Validate all external URLs.
* Limit media-processing attack surfaces.
* Use timeouts and resource limits.
* Avoid executing untrusted content.
* Sanitize rendered transcript text.
* Record the provenance of imported data.
* Respect source terms and technical restrictions.
* Avoid making unsupported claims about individuals.

Public commenters may share personal or sensitive information during meetings. Future versions may require a policy for search indexing, redaction, or discoverability of such information.

---

## 26. Observability

The system should provide structured logs and metrics for:

* Meeting discovery.
* Downloads.
* Transcription.
* Enrichment.
* Aggregation.
* Search indexing.
* Model calls.
* Token usage.
* Processing duration.
* Cost.
* Retry count.
* Validation failures.
* Pipeline version.

Every log entry associated with a meeting should contain a stable meeting identifier.

Do not log secrets or complete vendor credentials.

---

## 27. Cost Controls

Cost should be managed through offline processing and artifact reuse.

Required strategies:

* Process each transcript once per enrichment version.
* Cache completed enrichment outputs.
* Do not invoke Gemini during normal page loads.
* Avoid re-transcribing unchanged recordings.
* Record token and transcription usage.
* Isolate Gemini behind typed internal interfaces so model versions can be upgraded safely.
* Use smaller models for simple classification tasks when evaluation shows they are sufficient.
* Batch compatible operations.
* Re-run only affected stages after pipeline changes.

The main expected variable costs are:

1. Transcription.
2. Gemini-based enrichment and embeddings.
3. Embeddings or semantic indexing.

Storage and ordinary database queries are expected to be comparatively inexpensive.

---

## 28. Delivery Milestones

### Milestone 1: Source Research

* Sample representative San Diego meetings and historical source formats.
* Document San Diego source formats.
* Estimate ingestion and transcription difficulty.
* Identify common publishing platforms.

### Milestone 2: Single-Meeting Vertical Slice

* Ingest one meeting.
* Retrieve the recording.
* Generate a timestamped transcript.
* Extract topics.
* Estimate attention.
* Display evidence in Streamlit.

### Milestone 3: San Diego Pipeline

* Process multiple San Diego City Council meetings.
* Run ingestion daily.
* Support date filtering.
* Display San Diego’s top topics.
* Search for an arbitrary concept.

### Milestone 4: San Diego Aggregation

* Compute aggregate topic rankings across San Diego meetings.
* Display the top five topics.
* Show meeting counts and attention totals.
* Provide chronological evidence pages.

### Milestone 5: Evaluation and Hardening

* Create the benchmark corpus.
* Run systematic spot checks.
* Add pipeline versioning.
* Add idempotency tests.
* Add cost tracking.
* Add failure recovery.
* Document local and production workflows.

---

## 29. V1 Acceptance Criteria

V1 is complete when all of the following are true.

### Ingestion

* The system supports the San Diego City Council source.
* It discovers and ingests newly published meetings.
* Re-running ingestion does not duplicate records.
* A source failure does not halt unrelated jobs.

### Transcription

* Meetings have timestamped transcripts.
* Transcript segments preserve their ordering.
* Original recordings remain linked.
* Speaker labels are stored when available.

### Enrichment

* Each meeting receives normalized topic results.
* Every topic contains supporting transcript evidence.
* Attention estimates incorporate duration or transcript-span size.
* Procedural content does not consistently dominate topic rankings.
* Enrichment outputs pass Pydantic validation.

### Aggregation

* The system calculates top topics across San Diego City Council meetings.
* Users can select a date range.
* Rankings expose meeting count and attention.

### Search

* Users can search for an arbitrary topic.
* Search supports related concepts.
* Results distinguish direct and related matches.
* Results link to meetings and transcript excerpts.

### Interface

* The homepage displays five top topics.
* Topic pages show a chronological meeting list.
* Meeting pages show transcripts and extracted topics.
* The UI clearly explains corpus limitations.

### Engineering

* The repository uses uv.
* Ruff formatting and linting pass.
* Strict type checking passes.
* Tests pass.
* CI blocks merges on failed checks.
* External dependencies follow the dependency policy.
* Prompts and pipeline versions are tracked.
* Setup and validation commands are documented.

---

## 30. Open Questions

The following questions should be resolved through implementation and evaluation rather than prolonged upfront design:

1. Which transcription provider offers the best quality-to-cost tradeoff?
2. Should all meetings be re-transcribed, or should high-quality official transcripts be accepted?
3. What transcript window size works best?
4. Should transcript windows overlap?
5. How should duration be estimated when timestamps are incomplete?
6. What attention-score formula is most intuitive?
7. How aggressively should topic labels be normalized?
8. Which semantic-search implementation is sufficient for V1?
9. Should topic canonicalization be global or periodically rebuilt?
10. Which San Diego publishing systems and historical formats require first-class adapters?
11. When should the Streamlit frontend be replaced?
12. What threshold distinguishes direct discussion from a related concept?
13. How should public-comment personal information be indexed?
14. How much of the Gemini pipeline should DocETL orchestrate?
15. What minimum evidence should be required before a topic enters the San Diego ranking?

---

## 31. Decision Log

| Decision                   | V1 Choice                                | Rationale                                                             |
| -------------------------- | ---------------------------------------- | --------------------------------------------------------------------- |
| Government-body scope      | San Diego City Council only               | Keeps V1 ingestion and product semantics narrow                       |
| Primary source             | Meeting transcript                       | Reflects what was actually said                                       |
| Cloud platform             | Google Cloud Platform                     | Provides the V1 runtime, storage, analytics, transcription, and AI platform |
| AI model                   | Gemini on Vertex AI                       | Standardizes extraction, normalization, search, and descriptions      |
| Transcription              | Google Cloud Speech-to-Text               | Makes quality and evaluation more predictable                         |
| Data-model center          | Meeting                                  | Topics are derived observations                                       |
| Homepage ranking           | Largest overall topics                   | Easier to understand than momentum in V1                              |
| Ranking signal             | Duration plus bounded occurrence count   | Measures attention rather than mentions                               |
| Topic discovery            | Precomputed topics and arbitrary search  | Supports discovery and investigation                                  |
| Search behavior            | Semantic with direct/related distinction | Captures related concepts transparently                               |
| Topic meeting order        | Chronological                            | Simple and predictable                                                |
| Processing frequency       | Daily overnight batch                    | Appropriate for meeting publication cadence                           |
| AI execution               | Offline enrichment                       | Improves speed, cost, and reproducibility                             |
| Frontend                   | Streamlit                                | Enables rapid validation                                              |
| Primary language           | Python                                   | Fits ingestion, AI, and autonomous-agent development                  |
| Data validation            | Pydantic                                 | Creates explicit machine-readable contracts                           |
| Package management         | uv                                       | Fast and reproducible                                                 |
| Linting and formatting     | Ruff                                     | Consolidates deterministic quality tooling                            |
| External dependencies      | Minimize and justify                     | Keeps the codebase understandable and controllable                    |
| Heavy-complexity libraries | Reuse mature implementations             | Avoids rebuilding orchestration and cloud-service clients             |
| Vendor SDKs                | Prefer focused internal API clients      | Avoids unnecessary SDK weight                                         |
| Intermediate AI artifacts  | Do not persist by default                | Keeps the V1 data model simple                                        |
| Quality evaluation         | Systematic founder spot checks           | Fastest way to build an initial benchmark                             |
| Future SaaS layer          | Potential Rails application              | Rails may better support accounts, billing, and mature SaaS workflows |

---

## 32. Summary

V1 should prove that San Diego City Council recordings can be transformed into trustworthy, explorable civic topic information using GCP and Gemini.

The product succeeds when a non-technical user can arrive at the homepage, discover an important topic, inspect which San Diego City Council meetings discussed it, understand how much attention it received, and verify the result against transcript evidence.

The implementation should prioritize:

* Evidence.
* Traceability.
* Strong contracts.
* Reproducibility.
* Minimal dependencies.
* Strict typing.
* Offline AI enrichment using Gemini on Vertex AI.
* Scalable cloud-native architecture on GCP.
* Simple, inspectable methodology.
* Autonomous-agent-friendly development.
