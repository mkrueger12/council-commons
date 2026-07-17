from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol, Self, cast

from apps.worker.models import DailyRunResult, WorkerPricing
from packages.aggregation import AggregationPipeline
from packages.civic_domain.models import (
    Meeting,
    MeetingId,
    MeetingTopic,
    ModelUsage,
    PipelineRunSummary,
    PipelineStage,
    ProcessingFailure,
    ProcessingStatus,
    ProviderCallUsage,
    RecordingAsset,
    RecordingId,
    TopicEvidence,
    TopicId,
    Transcript,
    TranscriptSegmentId,
    utc_now,
)
from packages.civic_domain.state import InvalidStateTransitionError, transition
from packages.ingestion import (
    MediaAcquisitionError,
    MediaDownloader,
    MediaDownloadRequest,
    MeetingSourceAdapter,
)
from packages.ingestion.source_client import SourceClientError, SourceDocument
from packages.observability import (
    AggregationEvent,
    DiscoveryEvent,
    DownloadEvent,
    EnrichmentEvent,
    EventOutcome,
    EventScope,
    GeminiPricing,
    GeminiUsage,
    ModelCallEvent,
    OperationTimer,
    PipelineEvent,
    SearchIndexEvent,
    SpeechPricing,
    SpeechUsage,
    TranscriptionEvent,
    calculate_gemini_cost,
    calculate_speech_cost,
    redact_secrets,
)
from packages.persistence import (
    FailureId,
    ModelUsageId,
    ObjectStore,
    ObjectUri,
    PipelineRunId,
    Repository,
)
from packages.search import (
    EmbeddingProvider,
    SearchIndex,
    SearchIndexDocument,
    SearchIndexMetadata,
    SearchIndexStore,
    build_search_index,
    embed_search_index,
)
from packages.transcription import (
    OfficialVttTranscriptProvider,
    OfficialVttTranscriptRequest,
    ProviderIdentity,
    TranscriptionCache,
    TranscriptionProvider,
    TranscriptionRequest,
    transcribe_with_cache,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import date, datetime
    from types import TracebackType

    from packages.civic_domain.models import DateBucket, TopicAggregate
    from packages.enrichment import EnrichmentPipeline
    from packages.enrichment.models import (
        EnrichmentResult,
    )
    from packages.enrichment.models import (
        TopicEvidence as EnrichmentTopicEvidence,
    )

SEARCH_INDEX_VERSION = "search-index-v1"
CANONICAL_TRANSCRIPTION_PIPELINE_VERSION = "canonical-transcription-v1"


class EventLogger(Protocol):
    def emit(self, event: PipelineEvent) -> str: ...


class Closeable(Protocol):
    def close(self) -> None: ...


class CaptionLoader(Protocol):
    def get(self, url: str) -> SourceDocument: ...


@dataclass(frozen=True, slots=True)
class _StageCounts:
    attempted: int
    succeeded: int
    failed: int
    skipped: int


@dataclass(frozen=True, slots=True)
class _UsageTotals:
    input_units: int = 0
    output_units: int = 0
    estimated_cost_usd: float = 0.0


class Worker:
    """Record-isolated imperative shell over the typed pipeline packages."""

    def __init__(  # noqa: PLR0913 - Worker composition keeps all side-effect boundaries explicit.
        self,
        *,
        repository: Repository,
        source_adapter: MeetingSourceAdapter,
        media_downloader: MediaDownloader,
        object_store: ObjectStore,
        transcription_provider: TranscriptionProvider,
        transcription_cache: TranscriptionCache,
        enrichment_pipeline: EnrichmentPipeline,
        enrichment_version: str,
        aggregation_pipeline: AggregationPipeline,
        aggregation_version: str,
        embedding_provider: EmbeddingProvider,
        search_index_store: SearchIndexStore,
        logger: EventLogger,
        pricing: WorkerPricing | None = None,
        official_transcript_provider: OfficialVttTranscriptProvider | None = None,
        caption_loader: CaptionLoader | None = None,
        search_index_version: str = SEARCH_INDEX_VERSION,
        clock: Callable[[], datetime] = utc_now,
        run_identity: str | None = None,
        closeables: tuple[Closeable, ...] = (),
    ) -> None:
        self._repository = repository
        self._source_adapter = source_adapter
        self._media_downloader = media_downloader
        self._object_store = object_store
        self._transcription_provider = transcription_provider
        self._transcription_cache = transcription_cache
        self._enrichment_pipeline = enrichment_pipeline
        self._enrichment_version = _require_version(enrichment_version)
        self._aggregation_pipeline = aggregation_pipeline
        self._aggregation_version = _require_version(aggregation_version)
        self._embedding_provider = embedding_provider
        self._search_index_store = search_index_store
        self._search_index_version = _require_version(search_index_version)
        self._logger = logger
        self._pricing = pricing or WorkerPricing()
        self._official_transcript_provider = official_transcript_provider
        self._caption_loader = caption_loader
        self._clock = clock
        self._run_identity = run_identity or os.environ.get(
            "CLOUD_RUN_EXECUTION",
            clock().isoformat(),
        )
        self._closeables = closeables

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        for closeable in reversed(self._closeables):
            closeable.close()

    def ingest(self) -> PipelineRunSummary:
        stage = PipelineStage.DISCOVERY
        version = self._source_adapter.adapter_name
        started_at = self._clock()
        try:
            discovery = self._source_adapter.discover(
                observed_at=started_at,
                known_meeting_ids=frozenset(
                    meeting.id for meeting in self._repository.list_meetings()
                ),
            )
        except Exception as error:  # noqa: BLE001 - A source outage must become a durable run failure.
            failure = self._failure(None, stage, version, error, occurred_at=self._clock())
            self._persist_failure(failure)
            return self._complete(stage, version, started_at, _StageCounts(1, 0, 1, 0))

        for failure in discovery.failures:
            self._persist_failure(failure)
        successful_ids = {meeting.id for meeting in discovery.meetings}
        fatal_failures = tuple(
            failure
            for failure in discovery.failures
            if failure.meeting_id is None or failure.meeting_id not in successful_ids
        )
        succeeded = 0
        skipped = 0
        failed = len(fatal_failures)
        for meeting in discovery.meetings:
            timer = OperationTimer()
            try:
                self._validate_discovered_meeting(meeting)
                existing = self._repository.get_meeting(meeting.id)
                persisted = _merge_discovered_meeting(existing, meeting)
                if persisted == existing:
                    skipped += 1
                    outcome = EventOutcome.SKIPPED
                else:
                    self._repository.upsert_meeting(persisted)
                    succeeded += 1
                    outcome = EventOutcome.SUCCEEDED
                self._logger.emit(
                    DiscoveryEvent(
                        occurred_at=self._clock(),
                        outcome=outcome,
                        pipeline_version=version,
                        duration_seconds=timer.elapsed_seconds(),
                        meeting_id=meeting.id,
                        source=self._source_adapter.adapter_name,
                    )
                )
            except Exception as error:  # noqa: BLE001 - Discovery records are isolated by meeting.
                failed += 1
                self._record_meeting_failure(meeting.id, stage, version, error)
                self._logger.emit(
                    DiscoveryEvent(
                        occurred_at=self._clock(),
                        outcome=EventOutcome.FAILED,
                        pipeline_version=version,
                        duration_seconds=timer.elapsed_seconds(),
                        meeting_id=meeting.id,
                        source=self._source_adapter.adapter_name,
                        detail=_safe_error_message(error),
                    )
                )
        attempted = len(discovery.meetings) + len(fatal_failures)
        return self._complete(
            stage,
            version,
            started_at,
            _StageCounts(attempted, succeeded, failed, skipped),
        )

    def transcribe(
        self,
        *,
        meeting_id: MeetingId | None = None,
        limit: int | None = None,
    ) -> PipelineRunSummary:
        stage = PipelineStage.TRANSCRIPTION
        version = CANONICAL_TRANSCRIPTION_PIPELINE_VERSION
        started_at = self._clock()
        meetings = self._selected_meetings(meeting_id, limit=limit)
        succeeded = 0
        failed = 0
        skipped = 0
        for meeting in meetings:
            timer = OperationTimer()
            try:
                outcome = self._transcribe_meeting(meeting, timer=timer)
            except Exception as error:  # noqa: BLE001 - Provider failures are isolated by meeting.
                failed += 1
                self._record_meeting_failure(meeting.id, stage, version, error)
                self._logger.emit(
                    TranscriptionEvent(
                        occurred_at=self._clock(),
                        outcome=EventOutcome.FAILED,
                        pipeline_version=version,
                        duration_seconds=timer.elapsed_seconds(),
                        retry_count=_retry_count(error),
                        meeting_id=meeting.id,
                        provider=self._transcription_provider.identity.provider,
                        model_version=self._transcription_provider.identity.model,
                        detail=_safe_error_message(error),
                    )
                )
                continue
            if outcome is EventOutcome.SKIPPED:
                skipped += 1
            else:
                succeeded += 1
        return self._complete(
            stage,
            version,
            started_at,
            _StageCounts(len(meetings), succeeded, failed, skipped),
        )

    def enrich(
        self,
        *,
        meeting_id: MeetingId | None = None,
        limit: int | None = None,
    ) -> PipelineRunSummary:
        stage = PipelineStage.ENRICHMENT
        version = self._enrichment_version
        started_at = self._clock()
        meetings = self._selected_meetings(meeting_id, limit=limit)
        succeeded = 0
        failed = 0
        skipped = 0
        for meeting in meetings:
            timer = OperationTimer()
            try:
                outcome = self._enrich_meeting(meeting, timer=timer)
            except Exception as error:  # noqa: BLE001 - Model failures are isolated by meeting.
                failed += 1
                self._record_meeting_failure(meeting.id, stage, version, error)
                self._logger.emit(
                    EnrichmentEvent(
                        occurred_at=self._clock(),
                        outcome=EventOutcome.FAILED,
                        pipeline_version=version,
                        duration_seconds=timer.elapsed_seconds(),
                        meeting_id=meeting.id,
                        model_version="unknown",
                        detail=_safe_error_message(error),
                    )
                )
                continue
            if outcome is EventOutcome.SKIPPED:
                skipped += 1
            else:
                succeeded += 1
        return self._complete(
            stage,
            version,
            started_at,
            _StageCounts(len(meetings), succeeded, failed, skipped),
        )

    def aggregate(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> PipelineRunSummary:
        stage = PipelineStage.AGGREGATION
        version = self._aggregation_version
        started_at = self._clock()
        selected_start, selected_end = self._date_range(start_date, end_date)
        candidates = tuple(
            meeting
            for meeting in self._repository.list_meetings(
                start_date=selected_start,
                end_date=selected_end,
            )
            if meeting.versions.enrichment == self._enrichment_version
            and meeting.processing_status
            in {ProcessingStatus.ENRICHED, ProcessingStatus.AGGREGATED, ProcessingStatus.FAILED}
        )
        timer = OperationTimer()
        try:
            pipeline = self._current_aggregation_pipeline()
            result = pipeline.run(
                start_date=selected_start,
                end_date=selected_end,
            )
        except Exception as error:  # noqa: BLE001 - Persist one reproducible failure per candidate.
            for meeting in candidates:
                self._record_meeting_failure(meeting.id, stage, version, error)
            self._logger.emit(
                AggregationEvent(
                    occurred_at=self._clock(),
                    outcome=EventOutcome.FAILED,
                    pipeline_version=version,
                    duration_seconds=timer.elapsed_seconds(),
                    meeting_count=len(candidates),
                    topic_count=0,
                    detail=_safe_error_message(error),
                )
            )
            return self._complete(
                stage,
                version,
                started_at,
                _StageCounts(len(candidates), 0, len(candidates), 0),
            )

        succeeded = 0
        skipped = 0
        for original in candidates:
            meeting = self._repository.get_meeting(original.id) or original
            if (
                meeting.processing_status is ProcessingStatus.AGGREGATED
                and meeting.versions.aggregation == version
            ):
                skipped += 1
                continue
            enriched = _with_status(meeting, ProcessingStatus.ENRICHED, self._clock())
            aggregated = _with_status(enriched, ProcessingStatus.AGGREGATED, self._clock())
            aggregated = aggregated.model_copy(
                update={"versions": aggregated.versions.model_copy(update={"aggregation": version})}
            )
            self._repository.upsert_meeting(aggregated)
            succeeded += 1
        self._logger.emit(
            AggregationEvent(
                occurred_at=self._clock(),
                outcome=EventOutcome.SUCCEEDED,
                pipeline_version=version,
                duration_seconds=timer.elapsed_seconds(),
                meeting_count=len(candidates),
                topic_count=len(result.aggregates),
            )
        )
        return self._complete(
            stage,
            version,
            started_at,
            _StageCounts(len(candidates), succeeded, 0, skipped),
        )

    def _current_aggregation_pipeline(self) -> AggregationPipeline:
        meetings = self._repository.list_meetings()
        meetings_by_id = {meeting.id: meeting for meeting in meetings}
        topics = self._repository.list_meeting_topics()
        current_topics = tuple(
            topic
            for topic in topics
            if (meeting := meetings_by_id.get(topic.meeting_id)) is not None
            and topic.classification_version == meeting.versions.enrichment
        )
        if current_topics == topics:
            return self._aggregation_pipeline
        view = _AggregationRepositoryView(
            self._repository,
            meetings=meetings,
            topics=current_topics,
        )
        return AggregationPipeline(
            cast("Repository", view),
            pipeline_version=self._aggregation_version,
        )

    def index(
        self,
        *,
        meeting_id: MeetingId | None = None,
        limit: int | None = None,
    ) -> PipelineRunSummary:
        stage = PipelineStage.SEARCH_INDEXING
        version = self._search_index_version
        started_at = self._clock()
        meetings = tuple(
            meeting
            for meeting in self._selected_meetings(meeting_id, limit=limit)
            if meeting.versions.enrichment == self._enrichment_version
            and meeting.processing_status
            in {ProcessingStatus.ENRICHED, ProcessingStatus.AGGREGATED, ProcessingStatus.FAILED}
        )
        embedding_version = _embedding_version(self._embedding_provider)
        try:
            loaded = self._search_index_store.load()
        except Exception as error:  # noqa: BLE001 - A corrupt index is a controlled stage failure.
            for meeting in meetings:
                self._record_meeting_failure(meeting.id, stage, version, error)
            return self._complete(
                stage,
                version,
                started_at,
                _StageCounts(len(meetings), 0, len(meetings), 0),
            )

        reusable = _current_reusable_documents(
            loaded,
            self._embedding_provider,
            self._repository,
            enrichment_version=self._enrichment_version,
        )
        documents = dict(reusable)
        successful_meetings: list[Meeting] = []
        failed = 0
        skipped = 0
        for meeting in meetings:
            timer = OperationTimer()
            self._embedding_provider.drain_usage()
            indexed_meeting = _indexed_meeting(
                meeting,
                embedding_version=embedding_version,
                aggregation_version=self._aggregation_version,
                updated_at=self._clock(),
            )
            topics = tuple(
                topic
                for topic in self._repository.list_meeting_topics(meeting_id=meeting.id)
                if topic.classification_version == self._enrichment_version
            )
            transcript = self._repository.get_transcript(meeting.id)
            try:
                transcript = _require_transcript(indexed_meeting, transcript)
                candidate = build_search_index(
                    (indexed_meeting,),
                    topics,
                    (transcript,),
                    index_version=version,
                )
                reused = _reuse_candidate_documents(candidate.documents, reusable)
                if reused is not None:
                    meeting_documents = reused
                    outcome = EventOutcome.SKIPPED
                    skipped += 1
                else:
                    meeting_documents = embed_search_index(
                        candidate,
                        self._embedding_provider,
                    ).documents
                    outcome = EventOutcome.SUCCEEDED
                usage_totals = self._record_provider_usage(
                    meeting.id,
                    PipelineStage.SEARCH_INDEXING,
                    self._embedding_provider.drain_usage(),
                    input_usd_per_million=(self._pricing.embedding_input_usd_per_million_tokens),
                    output_usd_per_million=Decimal(0),
                )
                documents = {
                    topic_id: document
                    for topic_id, document in documents.items()
                    if document.meeting.id != meeting.id
                }
                documents.update(
                    (str(document.topic.id), document) for document in meeting_documents
                )
                successful_meetings.append(indexed_meeting)
                self._logger.emit(
                    SearchIndexEvent(
                        occurred_at=self._clock(),
                        outcome=outcome,
                        pipeline_version=version,
                        duration_seconds=timer.elapsed_seconds(),
                        meeting_id=meeting.id,
                        indexed_document_count=len(meeting_documents),
                        embedding_model_version=self._embedding_provider.identity.model,
                        input_tokens=usage_totals.input_units,
                        estimated_cost_usd=usage_totals.estimated_cost_usd,
                    )
                )
            except Exception as error:  # noqa: BLE001 - Indexing is isolated by meeting.
                failed_usage = self._record_provider_usage(
                    meeting.id,
                    PipelineStage.SEARCH_INDEXING,
                    self._embedding_provider.drain_usage(),
                    input_usd_per_million=(self._pricing.embedding_input_usd_per_million_tokens),
                    output_usd_per_million=Decimal(0),
                )
                failed += 1
                self._record_meeting_failure(meeting.id, stage, version, error)
                self._logger.emit(
                    SearchIndexEvent(
                        occurred_at=self._clock(),
                        outcome=EventOutcome.FAILED,
                        pipeline_version=version,
                        duration_seconds=timer.elapsed_seconds(),
                        meeting_id=meeting.id,
                        indexed_document_count=0,
                        embedding_model_version=self._embedding_provider.identity.model,
                        input_tokens=failed_usage.input_units,
                        estimated_cost_usd=failed_usage.estimated_cost_usd,
                        detail=_safe_error_message(error),
                    )
                )

        index = SearchIndex(
            metadata=SearchIndexMetadata(
                index_version=version,
                document_count=len(documents),
                embedding_identity=self._embedding_provider.identity,
            ),
            documents=tuple(sorted(documents.values(), key=lambda item: str(item.topic.id))),
        )
        try:
            self._search_index_store.save(index)
        except Exception as error:  # noqa: BLE001 - Storage failure invalidates only this stage.
            for meeting in successful_meetings:
                self._record_meeting_failure(meeting.id, stage, version, error)
            failed += len(successful_meetings)
            successful_meetings.clear()
            skipped = 0

        for meeting in successful_meetings:
            self._repository.upsert_meeting(meeting)
        succeeded = len(successful_meetings) - skipped
        return self._complete(
            stage,
            version,
            started_at,
            _StageCounts(len(meetings), succeeded, failed, skipped),
        )

    def daily(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> DailyRunResult:
        stages = (
            self._daily_stage(
                self.ingest,
                stage=PipelineStage.DISCOVERY,
                version=self._source_adapter.adapter_name,
            ),
            self._daily_stage(
                self.transcribe,
                stage=PipelineStage.TRANSCRIPTION,
                version=CANONICAL_TRANSCRIPTION_PIPELINE_VERSION,
            ),
            self._daily_stage(
                self.enrich,
                stage=PipelineStage.ENRICHMENT,
                version=self._enrichment_version,
            ),
            self._daily_stage(
                lambda: self.aggregate(start_date=start_date, end_date=end_date),
                stage=PipelineStage.AGGREGATION,
                version=self._aggregation_version,
            ),
            self._daily_stage(
                self.index,
                stage=PipelineStage.SEARCH_INDEXING,
                version=self._search_index_version,
            ),
        )
        return DailyRunResult(stages=stages)

    def _transcribe_meeting(
        self,
        meeting: Meeting,
        *,
        timer: OperationTimer,
    ) -> EventOutcome:
        recording = _primary_recording(meeting)
        if recording is None:
            self._emit_transcription_skip(meeting, timer, "meeting has no recording")
            return EventOutcome.SKIPPED
        existing = self._repository.get_transcript(meeting.id)
        if self._can_use_official_transcript(meeting):
            return self._transcribe_official_vtt(
                meeting,
                recording,
                existing,
                timer=timer,
            )
        if _current_transcript(
            existing,
            recording,
            self._transcription_provider,
        ) and _staged_recording_exists(recording, self._object_store):
            if meeting.processing_status in {
                ProcessingStatus.TRANSCRIPTION_PENDING,
                ProcessingStatus.FAILED,
            }:
                recovered = _with_status(meeting, ProcessingStatus.TRANSCRIBED, self._clock())
                self._repository.upsert_meeting(recovered)
            self._emit_transcription_skip(meeting, timer, "current transcript already persisted")
            return EventOutcome.SKIPPED
        if meeting.processing_status in {
            ProcessingStatus.DISCOVERED,
            ProcessingStatus.METADATA_FETCHED,
        }:
            self._emit_transcription_skip(meeting, timer, "recording is not available")
            return EventOutcome.SKIPPED

        acquired = False
        if not _staged_recording_exists(recording, self._object_store):
            media = self._media_downloader.acquire(
                MediaDownloadRequest(source_url=recording.source_url),
                self._object_store,
            )
            recording = recording.model_copy(
                update={
                    "content_sha256": media.content_sha256,
                    "object_uri": media.object_uri,
                    "media_type": media.content_type,
                }
            )
            meeting = _replace_recording(meeting, recording)
            self._repository.upsert_meeting(meeting)
            acquired = True
            self._logger.emit(
                DownloadEvent(
                    occurred_at=self._clock(),
                    outcome=EventOutcome.SUCCEEDED,
                    pipeline_version=meeting.versions.ingestion,
                    duration_seconds=timer.elapsed_seconds(),
                    retry_count=media.retry_count,
                    meeting_id=meeting.id,
                    destination_uri=media.object_uri,
                    bytes_downloaded=media.size_bytes,
                )
            )
        if recording.object_uri is None or recording.content_sha256 is None:
            msg = "recording staging did not produce a URI and content hash"
            raise ValueError(msg)
        if acquired and _current_transcript(
            existing,
            recording,
            self._transcription_provider,
        ):
            recovered = _with_status(meeting, ProcessingStatus.TRANSCRIBED, self._clock())
            self._repository.upsert_meeting(recovered)
            self._emit_transcription_skip(
                meeting,
                timer,
                "current transcript reused after restoring staged media",
            )
            return EventOutcome.SKIPPED

        pending = _with_status(meeting, ProcessingStatus.TRANSCRIPTION_PENDING, self._clock())
        pending = pending.model_copy(
            update={
                "versions": pending.versions.model_copy(
                    update={
                        "transcription": None,
                        "enrichment": None,
                        "aggregation": None,
                        "attention": None,
                        "embedding": None,
                    }
                )
            }
        )
        self._repository.upsert_meeting(pending)
        request = TranscriptionRequest(
            meeting_id=pending.id,
            recording_id=recording.id,
            gcs_uri=recording.object_uri,
            content_sha256=recording.content_sha256,
        )
        result = transcribe_with_cache(
            provider=self._transcription_provider,
            request=request,
            cache=self._transcription_cache,
        )
        self._repository.upsert_transcript(result.transcript)
        transcribed = _with_status(pending, ProcessingStatus.TRANSCRIBED, self._clock())
        transcribed = transcribed.model_copy(
            update={
                "versions": transcribed.versions.model_copy(
                    update={"transcription": self._transcription_provider.identity.version}
                )
            }
        )
        self._repository.upsert_meeting(transcribed)
        transcription_cost = self._record_speech_usage(
            meeting.id,
            result.transcript.duration_seconds,
            segment_count=len(result.transcript.segments),
        )
        self._logger.emit(
            TranscriptionEvent(
                occurred_at=self._clock(),
                outcome=EventOutcome.SUCCEEDED,
                pipeline_version=self._transcription_provider.identity.version,
                duration_seconds=timer.elapsed_seconds(),
                meeting_id=meeting.id,
                provider=self._transcription_provider.identity.provider,
                model_version=self._transcription_provider.identity.model,
                audio_minutes=(
                    result.transcript.duration_seconds / 60.0
                    if result.transcript.duration_seconds is not None
                    else None
                ),
                transcript_segment_count=len(result.transcript.segments),
                estimated_cost_usd=transcription_cost,
                detail="media acquired and transcribed" if acquired else "staged media transcribed",
            )
        )
        return EventOutcome.SUCCEEDED

    def _can_use_official_transcript(self, meeting: Meeting) -> bool:
        return (
            meeting.caption_url is not None
            and self._official_transcript_provider is not None
            and self._caption_loader is not None
        )

    def _transcribe_official_vtt(
        self,
        meeting: Meeting,
        recording: RecordingAsset,
        existing: Transcript | None,
        *,
        timer: OperationTimer,
    ) -> EventOutcome:
        provider = self._official_transcript_provider
        loader = self._caption_loader
        if provider is None or loader is None or meeting.caption_url is None:
            msg = "official transcript dependencies are not configured"
            raise ValueError(msg)
        caption_hash = _caption_content_hash(meeting)
        if (
            existing is not None
            and existing.recording_id == recording.id
            and existing.provider == provider.identity.provider
            and existing.model == provider.identity.model
            and existing.transcription_version == provider.identity.version
            and caption_hash is not None
            and existing.source_content_sha256 == caption_hash
        ):
            if meeting.processing_status in {
                ProcessingStatus.TRANSCRIPTION_PENDING,
                ProcessingStatus.FAILED,
            }:
                self._repository.upsert_meeting(
                    _with_status(meeting, ProcessingStatus.TRANSCRIBED, self._clock())
                )
            self._emit_transcription_skip(
                meeting,
                timer,
                "current official VTT already persisted",
                provider=provider.identity,
            )
            return EventOutcome.SKIPPED

        document = loader.get(str(meeting.caption_url))
        pending = _with_status(meeting, ProcessingStatus.TRANSCRIPTION_PENDING, self._clock())
        self._repository.upsert_meeting(pending)
        result = provider.transcribe(
            OfficialVttTranscriptRequest(
                meeting_id=meeting.id,
                recording_id=recording.id,
                source_url=document.final_url,
                content_sha256=document.content_sha256,
                vtt_bytes=document.body,
            )
        )
        self._repository.upsert_transcript(result.transcript)
        transcribed = _with_status(pending, ProcessingStatus.TRANSCRIBED, self._clock())
        transcribed = transcribed.model_copy(
            update={
                "versions": transcribed.versions.model_copy(
                    update={
                        "transcription": provider.identity.version,
                        "enrichment": None,
                        "aggregation": None,
                        "attention": None,
                        "embedding": None,
                    }
                )
            }
        )
        self._repository.upsert_meeting(transcribed)
        self._logger.emit(
            TranscriptionEvent(
                occurred_at=self._clock(),
                outcome=EventOutcome.SUCCEEDED,
                pipeline_version=provider.identity.version,
                duration_seconds=timer.elapsed_seconds(),
                meeting_id=meeting.id,
                provider=provider.identity.provider,
                model_version=provider.identity.model,
                audio_minutes=None,
                transcript_segment_count=len(result.transcript.segments),
                estimated_cost_usd=0.0,
                detail="validated official WEBVTT incorporated as canonical transcript",
            )
        )
        return EventOutcome.SUCCEEDED

    def _enrich_meeting(
        self,
        meeting: Meeting,
        *,
        timer: OperationTimer,
    ) -> EventOutcome:
        transcript = self._repository.get_transcript(meeting.id)
        if not _transcript_is_current(meeting, transcript):
            self._logger.emit(
                EnrichmentEvent(
                    occurred_at=self._clock(),
                    outcome=EventOutcome.SKIPPED,
                    pipeline_version=self._enrichment_version,
                    duration_seconds=timer.elapsed_seconds(),
                    meeting_id=meeting.id,
                    model_version="not-called",
                    detail="meeting has no current canonical transcript",
                )
            )
            return EventOutcome.SKIPPED
        assert transcript is not None
        if meeting.versions.enrichment == self._enrichment_version:
            self._logger.emit(
                EnrichmentEvent(
                    occurred_at=self._clock(),
                    outcome=EventOutcome.SKIPPED,
                    pipeline_version=self._enrichment_version,
                    duration_seconds=timer.elapsed_seconds(),
                    meeting_id=meeting.id,
                    model_version="cached",
                    topic_count=sum(
                        topic.classification_version == self._enrichment_version
                        for topic in self._repository.list_meeting_topics(meeting_id=meeting.id)
                    ),
                    detail="current enrichment already persisted",
                )
            )
            return EventOutcome.SKIPPED

        transcribed = _with_status(meeting, ProcessingStatus.TRANSCRIBED, self._clock())
        pending = _with_status(transcribed, ProcessingStatus.ENRICHMENT_PENDING, self._clock())
        self._repository.upsert_meeting(pending)
        self._enrichment_pipeline.drain_usage()
        try:
            result = self._enrichment_pipeline.enrich(transcript)
        finally:
            usage_totals = self._record_provider_usage(
                meeting.id,
                PipelineStage.ENRICHMENT,
                self._enrichment_pipeline.drain_usage(),
                input_usd_per_million=self._pricing.gemini_input_usd_per_million_tokens,
                output_usd_per_million=self._pricing.gemini_output_usd_per_million_tokens,
            )
        if result.meeting_id != str(meeting.id):
            msg = "enrichment result belongs to a different meeting"
            raise ValueError(msg)
        self._repository.replace_meeting_topics(
            meeting.id,
            result.enrichment_version,
            _canonical_topics(result),
        )
        enriched = _with_status(pending, ProcessingStatus.ENRICHED, self._clock())
        enriched = enriched.model_copy(
            update={
                "versions": enriched.versions.model_copy(
                    update={
                        "enrichment": result.enrichment_version,
                        "attention": result.attention_version,
                        "aggregation": None,
                        "embedding": None,
                    }
                )
            }
        )
        self._repository.upsert_meeting(enriched)
        self._logger.emit(
            EnrichmentEvent(
                occurred_at=self._clock(),
                outcome=EventOutcome.SUCCEEDED,
                pipeline_version=result.enrichment_version,
                duration_seconds=timer.elapsed_seconds(),
                meeting_id=meeting.id,
                model_version=result.model_version,
                topic_count=len(result.topics),
                input_tokens=usage_totals.input_units,
                output_tokens=usage_totals.output_units,
                estimated_cost_usd=usage_totals.estimated_cost_usd,
            )
        )
        return EventOutcome.SUCCEEDED

    def _record_speech_usage(
        self,
        meeting_id: MeetingId,
        duration_seconds: float | None,
        *,
        segment_count: int,
    ) -> float:
        seconds = duration_seconds or 0.0
        billed_minutes = Decimal(str(seconds)) / Decimal(60)
        cost = calculate_speech_cost(
            SpeechUsage(billed_minutes=billed_minutes),
            SpeechPricing(usd_per_minute=self._pricing.speech_usd_per_minute),
        )
        occurred_at = self._clock()
        usage = ModelUsage(
            meeting_id=meeting_id,
            stage=PipelineStage.TRANSCRIPTION,
            provider=self._transcription_provider.identity.provider,
            model=self._transcription_provider.identity.model,
            operation="dynamic_batch_recognize",
            input_units=math.ceil(seconds),
            output_units=segment_count,
            input_unit_name="audio_seconds",
            output_unit_name="transcript_segments",
            estimated_cost_usd=float(cost.total_usd),
            duration_seconds=seconds,
            occurred_at=occurred_at,
        )
        usage_id = ModelUsageId(
            _stable_id(
                "usage",
                self._run_identity,
                str(meeting_id),
                PipelineStage.TRANSCRIPTION.value,
                self._transcription_provider.identity.version,
            )
        )
        self._repository.upsert_model_usage(usage_id, usage)
        return float(cost.total_usd)

    def _record_provider_usage(
        self,
        meeting_id: MeetingId | None,
        stage: PipelineStage,
        calls: tuple[ProviderCallUsage, ...],
        *,
        input_usd_per_million: Decimal,
        output_usd_per_million: Decimal,
    ) -> _UsageTotals:
        input_units = 0
        output_units = 0
        total_cost = Decimal(0)
        for index, call in enumerate(calls):
            cost = calculate_gemini_cost(
                GeminiUsage(input_units=call.input_units, output_units=call.output_units),
                GeminiPricing(
                    input_usd_per_million_units=input_usd_per_million,
                    output_usd_per_million_units=output_usd_per_million,
                ),
            )
            occurred_at = self._clock()
            usage = ModelUsage(
                meeting_id=meeting_id,
                stage=stage,
                provider=call.provider,
                model=call.model,
                operation=call.operation,
                input_units=call.input_units,
                output_units=call.output_units,
                cached_input_units=call.cached_input_units,
                input_unit_name=call.input_unit_name,
                output_unit_name=call.output_unit_name,
                estimated_cost_usd=float(cost.total_usd),
                duration_seconds=call.duration_seconds,
                occurred_at=occurred_at,
            )
            usage_id = ModelUsageId(
                _stable_id(
                    "usage",
                    self._run_identity,
                    str(meeting_id or "system"),
                    stage.value,
                    call.operation,
                    str(index),
                )
            )
            self._repository.upsert_model_usage(usage_id, usage)
            self._logger.emit(
                ModelCallEvent(
                    occurred_at=occurred_at,
                    outcome=EventOutcome.SUCCEEDED,
                    pipeline_version=(
                        self._enrichment_version
                        if stage is PipelineStage.ENRICHMENT
                        else self._search_index_version
                    ),
                    duration_seconds=call.duration_seconds,
                    scope=(EventScope.MEETING if meeting_id is not None else EventScope.SYSTEM),
                    meeting_id=meeting_id,
                    provider=call.provider,
                    model_version=call.model,
                    operation=call.operation,
                    input_tokens=call.input_units,
                    output_tokens=call.output_units,
                    cached_input_tokens=call.cached_input_units,
                    estimated_cost_usd=float(cost.total_usd),
                )
            )
            input_units += call.input_units
            output_units += call.output_units
            total_cost += cost.total_usd
        return _UsageTotals(
            input_units=input_units,
            output_units=output_units,
            estimated_cost_usd=float(total_cost),
        )

    def _emit_transcription_skip(
        self,
        meeting: Meeting,
        timer: OperationTimer,
        detail: str,
        *,
        provider: ProviderIdentity | None = None,
    ) -> None:
        identity = provider or self._transcription_provider.identity
        self._logger.emit(
            TranscriptionEvent(
                occurred_at=self._clock(),
                outcome=EventOutcome.SKIPPED,
                pipeline_version=identity.version,
                duration_seconds=timer.elapsed_seconds(),
                meeting_id=meeting.id,
                provider=identity.provider,
                model_version=identity.model,
                detail=detail,
            )
        )

    def _selected_meetings(
        self,
        meeting_id: MeetingId | None,
        *,
        limit: int | None = None,
    ) -> tuple[Meeting, ...]:
        if limit is not None and limit < 1:
            msg = "limit must be positive"
            raise ValueError(msg)
        if meeting_id is None:
            meetings = self._repository.list_meetings()
            if limit is None:
                return meetings
            return tuple(
                sorted(
                    meetings,
                    key=lambda meeting: (meeting.occurred_at, str(meeting.id)),
                    reverse=True,
                )[:limit]
            )
        meeting = self._repository.get_meeting(meeting_id)
        return (meeting,) if meeting is not None else ()

    def _date_range(
        self,
        start_date: date | None,
        end_date: date | None,
    ) -> tuple[date, date]:
        meetings = self._repository.list_meetings()
        today = self._clock().date()
        first = min((meeting.occurred_at.date() for meeting in meetings), default=today)
        selected_start = start_date or first
        selected_end = end_date or today
        if selected_start > selected_end:
            msg = "start_date must be on or before end_date"
            raise ValueError(msg)
        return selected_start, selected_end

    def _validate_discovered_meeting(self, meeting: Meeting) -> None:
        current = ProcessingStatus.DISCOVERED
        if meeting.processing_status is current:
            return
        current = transition(current, ProcessingStatus.METADATA_FETCHED)
        if meeting.processing_status is current:
            return
        current = transition(current, ProcessingStatus.RECORDING_AVAILABLE)
        if meeting.processing_status is not current:
            msg = f"source adapter returned invalid discovery status: {meeting.processing_status}"
            raise InvalidStateTransitionError(msg)

    def _record_meeting_failure(
        self,
        meeting_id: MeetingId,
        stage: PipelineStage,
        version: str,
        error: Exception,
    ) -> None:
        failure = self._failure(meeting_id, stage, version, error, occurred_at=self._clock())
        self._persist_failure(failure)
        meeting = self._repository.get_meeting(meeting_id)
        if meeting is not None:
            failed = _with_status(meeting, ProcessingStatus.FAILED, failure.occurred_at)
            self._repository.upsert_meeting(failed)

    @staticmethod
    def _failure(
        meeting_id: MeetingId | None,
        stage: PipelineStage,
        version: str,
        error: Exception,
        *,
        occurred_at: datetime,
    ) -> ProcessingFailure:
        return ProcessingFailure(
            meeting_id=meeting_id,
            stage=stage,
            error_type=type(error).__name__,
            message=_safe_error_message(error),
            retryable=_retryable(error),
            retry_count=_retry_count(error),
            occurred_at=occurred_at,
            pipeline_version=version,
        )

    def _persist_failure(self, failure: ProcessingFailure) -> None:
        failure_id = FailureId(
            _stable_id(
                "failure",
                str(failure.meeting_id or "system"),
                failure.stage.value,
                failure.pipeline_version,
                failure.error_type,
                failure.message,
            )
        )
        self._repository.upsert_processing_failure(failure_id, failure)

    def _complete(
        self,
        stage: PipelineStage,
        version: str,
        started_at: datetime,
        counts: _StageCounts,
    ) -> PipelineRunSummary:
        summary = PipelineRunSummary(
            stage=stage,
            started_at=started_at,
            completed_at=self._clock(),
            attempted=counts.attempted,
            succeeded=counts.succeeded,
            failed=counts.failed,
            skipped=counts.skipped,
            pipeline_version=version,
        )
        run_id = PipelineRunId(_stable_id("run", self._run_identity, stage.value, version))
        self._repository.upsert_pipeline_run_summary(run_id, summary)
        return summary

    def _daily_stage(
        self,
        operation: Callable[[], PipelineRunSummary],
        *,
        stage: PipelineStage,
        version: str,
    ) -> PipelineRunSummary:
        started_at = self._clock()
        try:
            return operation()
        except Exception as error:  # noqa: BLE001 - Daily must continue to independent stages.
            failure = self._failure(None, stage, version, error, occurred_at=self._clock())
            self._persist_failure(failure)
            return self._complete(stage, version, started_at, _StageCounts(1, 0, 1, 0))


def _canonical_topics(result: EnrichmentResult) -> tuple[MeetingTopic, ...]:
    prompt_version = _prompt_version(result)
    return tuple(
        MeetingTopic(
            id=TopicId(topic.id),
            meeting_id=MeetingId(topic.meeting_id),
            canonical_topic=topic.canonical_topic,
            description=topic.description,
            extracted_labels=topic.extracted_labels,
            related_concepts=topic.related_concepts,
            attention_score=topic.attention_score,
            estimated_duration_seconds=topic.estimated_duration_seconds,
            occurrence_count=topic.occurrence_count,
            evidence=tuple(_canonical_evidence(item) for item in topic.evidence),
            classification_version=result.enrichment_version,
            prompt_version=prompt_version,
            model_version=topic.model_version,
            attention_version=topic.attention_version,
        )
        for topic in result.topics
    )


def _canonical_evidence(value: EnrichmentTopicEvidence) -> TopicEvidence:
    return TopicEvidence(
        transcript_segment_ids=tuple(
            TranscriptSegmentId(segment_id) for segment_id in value.transcript_segment_ids
        ),
        start_seconds=value.start_seconds,
        end_seconds=value.end_seconds,
        excerpt=value.excerpt,
        relevance=value.relevance,
        confidence=value.confidence,
    )


def _prompt_version(result: EnrichmentResult) -> str:
    versions = result.prompt_versions
    return (
        f"{versions.topic_extraction}|{versions.topic_normalization}|"
        f"{versions.relevance_classification}|{versions.neutral_description}"
    )


def _require_transcript(meeting: Meeting, transcript: Transcript | None) -> Transcript:
    if not _transcript_is_current(meeting, transcript):
        msg = "an indexed meeting requires a current canonical transcript"
        raise ValueError(msg)
    assert transcript is not None
    return transcript


def _transcript_is_current(meeting: Meeting, transcript: Transcript | None) -> bool:
    recording = _primary_recording(meeting)
    return (
        transcript is not None
        and recording is not None
        and meeting.versions.transcription == transcript.transcription_version
        and transcript.recording_id == recording.id
    )


def _merge_discovered_meeting(existing: Meeting | None, discovered: Meeting) -> Meeting:
    if existing is None:
        return discovered
    existing_recordings = {recording.id: recording for recording in existing.recordings}
    discovered_recordings = tuple(
        _merge_recording(existing_recordings.get(recording.id), recording)
        for recording in discovered.recordings
    )
    discovered_ids = {recording.id for recording in discovered_recordings}
    recordings = discovered_recordings + tuple(
        recording for recording in existing.recordings if recording.id not in discovered_ids
    )
    recording_changed = _recording_source_changed(existing.recordings, discovered.recordings)
    if recording_changed:
        versions = discovered.versions
        status = discovered.processing_status
    else:
        versions = discovered.versions.model_copy(
            update={
                "transcription": existing.versions.transcription,
                "enrichment": existing.versions.enrichment,
                "aggregation": existing.versions.aggregation,
                "attention": existing.versions.attention,
                "embedding": existing.versions.embedding,
            }
        )
        status = _latest_ingestion_status(existing.processing_status, discovered.processing_status)
    return discovered.model_copy(
        update={
            "processing_status": status,
            "versions": versions,
            "recordings": recordings,
            "first_seen_at": min(existing.first_seen_at, discovered.first_seen_at),
        }
    )


def _merge_recording(existing: RecordingAsset | None, discovered: RecordingAsset) -> RecordingAsset:
    if existing is None:
        return discovered
    if _recording_source_identity(existing) != _recording_source_identity(discovered):
        return discovered
    return discovered.model_copy(
        update={
            "content_sha256": existing.content_sha256,
            "object_uri": existing.object_uri,
        }
    )


def _recording_source_changed(
    existing: tuple[RecordingAsset, ...],
    discovered: tuple[RecordingAsset, ...],
) -> bool:
    if not discovered:
        return False
    existing_by_id = {recording.id: recording for recording in existing}
    return any(
        (current := existing_by_id.get(recording.id)) is None
        or _recording_source_identity(current) != _recording_source_identity(recording)
        for recording in discovered
    )


def _recording_source_identity(recording: RecordingAsset) -> tuple[str, str | None]:
    return (
        str(recording.source_url),
        str(recording.stream_url) if recording.stream_url is not None else None,
    )


def _latest_ingestion_status(
    existing: ProcessingStatus,
    discovered: ProcessingStatus,
) -> ProcessingStatus:
    order = {
        ProcessingStatus.DISCOVERED: 0,
        ProcessingStatus.METADATA_FETCHED: 1,
        ProcessingStatus.RECORDING_AVAILABLE: 2,
    }
    if existing not in order:
        return existing
    return max((existing, discovered), key=lambda status: order[status])


def _primary_recording(meeting: Meeting) -> RecordingAsset | None:
    if meeting.recordings:
        return meeting.recordings[0]
    if meeting.recording_url is None:
        return None
    digest = hashlib.sha256(str(meeting.id).encode()).hexdigest()[:20]
    return RecordingAsset(
        id=RecordingId(f"meeting-recording:{digest}"),
        source_url=meeting.recording_url,
        media_type="video/mp4",
    )


def _replace_recording(meeting: Meeting, replacement: RecordingAsset) -> Meeting:
    recordings = tuple(
        replacement if recording.id == replacement.id else recording
        for recording in meeting.recordings
    )
    if not recordings:
        recordings = (replacement,)
    return meeting.model_copy(update={"recordings": recordings})


def _staged_recording_exists(recording: RecordingAsset, store: ObjectStore) -> bool:
    if recording.object_uri is None or recording.content_sha256 is None:
        return False
    return store.exists(ObjectUri(recording.object_uri))


def _current_transcript(
    transcript: Transcript | None,
    recording: RecordingAsset,
    provider: TranscriptionProvider,
) -> bool:
    return (
        transcript is not None
        and transcript.recording_id == recording.id
        and transcript.provider == provider.identity.provider
        and transcript.model == provider.identity.model
        and transcript.transcription_version == provider.identity.version
        and recording.content_sha256 is not None
        and recording.object_uri is not None
        and transcript.source_content_sha256 == recording.content_sha256
    )


def _caption_content_hash(meeting: Meeting) -> str | None:
    return next(
        (
            provenance.content_sha256
            for provenance in meeting.provenance
            if provenance.content_sha256 is not None
            and any(
                attribute.name == "source_kind" and attribute.value == "captions"
                for attribute in provenance.attributes
            )
        ),
        None,
    )


def _with_status(meeting: Meeting, target: ProcessingStatus, updated_at: datetime) -> Meeting:
    current = meeting.processing_status
    try:
        status = transition(current, target)
    except InvalidStateTransitionError:
        failed = transition(current, ProcessingStatus.FAILED)
        status = transition(failed, target)
    return meeting.model_copy(update={"processing_status": status, "updated_at": updated_at})


def _indexed_meeting(
    meeting: Meeting,
    *,
    embedding_version: str,
    aggregation_version: str,
    updated_at: datetime,
) -> Meeting:
    recovered = _with_status(meeting, ProcessingStatus.ENRICHED, updated_at)
    if meeting.versions.aggregation == aggregation_version:
        recovered = _with_status(recovered, ProcessingStatus.AGGREGATED, updated_at)
    return recovered.model_copy(
        update={"versions": recovered.versions.model_copy(update={"embedding": embedding_version})}
    )


def _embedding_version(provider: EmbeddingProvider) -> str:
    identity = provider.identity
    return f"{identity.provider}:{identity.model}:{identity.dimensions}"


def _reusable_documents(
    index: SearchIndex | None,
    provider: EmbeddingProvider,
) -> dict[str, SearchIndexDocument]:
    if index is None or index.metadata.embedding_identity != provider.identity:
        return {}
    return {str(document.topic.id): document for document in index.documents}


def _current_reusable_documents(
    index: SearchIndex | None,
    provider: EmbeddingProvider,
    repository: Repository,
    *,
    enrichment_version: str,
) -> dict[str, SearchIndexDocument]:
    meetings = {
        meeting.id: meeting
        for meeting in repository.list_meetings()
        if meeting.versions.enrichment == enrichment_version
    }
    current_topic_ids = {
        str(topic.id)
        for topic in repository.list_meeting_topics()
        if topic.meeting_id in meetings and topic.classification_version == enrichment_version
    }
    return {
        topic_id: document
        for topic_id, document in _reusable_documents(index, provider).items()
        if topic_id in current_topic_ids
    }


def _reuse_candidate_documents(
    candidates: tuple[SearchIndexDocument, ...],
    reusable: dict[str, SearchIndexDocument],
) -> tuple[SearchIndexDocument, ...] | None:
    reused: list[SearchIndexDocument] = []
    for candidate in candidates:
        existing = reusable.get(str(candidate.topic.id))
        if existing is None or existing.embedding is None:
            return None
        without_embedding = existing.model_copy(update={"embedding": None})
        if without_embedding != candidate:
            return None
        reused.append(existing)
    return tuple(reused)


def _safe_error_message(error: Exception) -> str:
    message = redact_secrets(str(error)).strip()
    return message or type(error).__name__


def _retryable(error: Exception) -> bool:
    if isinstance(error, MediaAcquisitionError):
        return error.retryable
    if isinstance(error, SourceClientError):
        return error.retryable
    return isinstance(error, (ConnectionError, TimeoutError))


def _retry_count(error: Exception) -> int:
    if isinstance(error, MediaAcquisitionError):
        return error.retry_count
    if isinstance(error, SourceClientError):
        return error.retry_count
    return 0


def _stable_id(prefix: str, *parts: str) -> str:
    encoded = json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode()
    return f"{prefix}_{hashlib.sha256(encoded).hexdigest()[:32]}"


def _require_version(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        msg = "pipeline version must be non-empty"
        raise ValueError(msg)
    return normalized


class _AggregationRepositoryView:
    """Narrow repository projection used only by AggregationPipeline's four operations."""

    def __init__(
        self,
        repository: Repository,
        *,
        meetings: tuple[Meeting, ...],
        topics: tuple[MeetingTopic, ...],
    ) -> None:
        self._repository = repository
        self._meetings = meetings
        self._topics = topics

    def list_meetings(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> tuple[Meeting, ...]:
        return tuple(
            meeting
            for meeting in self._meetings
            if (start_date is None or meeting.occurred_at.date() >= start_date)
            and (end_date is None or meeting.occurred_at.date() <= end_date)
        )

    def list_meeting_topics(
        self,
        *,
        meeting_id: MeetingId | None = None,
    ) -> tuple[MeetingTopic, ...]:
        return tuple(
            topic for topic in self._topics if meeting_id is None or topic.meeting_id == meeting_id
        )

    def upsert_topic_aggregate(self, aggregate: TopicAggregate) -> object:
        return self._repository.upsert_topic_aggregate(aggregate)

    def upsert_date_bucket(self, bucket: DateBucket) -> object:
        return self._repository.upsert_date_bucket(bucket)
