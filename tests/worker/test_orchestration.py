from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from io import StringIO
from typing import TYPE_CHECKING

import httpx
from pydantic import HttpUrl

from apps.worker.main import parse_command
from apps.worker.models import WorkerPricing
from apps.worker.orchestrator import Worker
from apps.worker.storage import LocalObjectStore
from packages.aggregation import AGGREGATION_VERSION, AggregationPipeline
from packages.civic_domain.models import (
    CityId,
    ContentKind,
    ExternalIdentity,
    Meeting,
    MeetingId,
    PipelineStage,
    PipelineVersions,
    ProcessingStatus,
    ProviderCallUsage,
    RecordingAsset,
    RecordingId,
    RelevanceType,
    TopicId,
    TopicImportance,
)
from packages.enrichment import EnrichmentConfig, EnrichmentPipeline, InMemoryEnrichmentCache
from packages.enrichment.models import (
    NeutralDescriptionBatchInput,
    NeutralDescriptionBatchOutput,
    NeutralDescriptionInput,
    NeutralDescriptionOutput,
    RelevanceClassificationBatchInput,
    RelevanceClassificationBatchOutput,
    RelevanceClassificationInput,
    RelevanceClassificationOutput,
    TopicExtraction,
    TopicExtractionInput,
    TopicExtractionOutput,
    TopicNormalizationInput,
    TopicNormalizationOutput,
)
from packages.enrichment.normalization import deterministic_normalization
from packages.ingestion import (
    MediaDownloadConfig,
    MediaDownloader,
    MeetingDiscoveryResult,
)
from packages.observability import StructuredJsonLogger
from packages.persistence import LocalJsonRepository
from packages.search import DeterministicEmbeddingProvider, LocalJsonSearchIndexStore
from packages.transcription import (
    FakeTranscriptionProvider,
    MemoryTranscriptionCache,
    NormalizedTranscription,
    NormalizedTranscriptSegment,
    ProviderIdentity,
    TranscriptionRequest,
    TranscriptionResult,
)

if TYPE_CHECKING:
    from pathlib import Path

NOW = datetime(2026, 7, 16, 12, tzinfo=UTC)
_NO_KNOWN_MEETINGS: frozenset[MeetingId] = frozenset()
_MEDIA = b"\x00\x00\x00\x18ftypmp42" + (b"civic-media" * 10)


class _SourceAdapter:
    def __init__(self, meetings: tuple[Meeting, ...]) -> None:
        self._meetings = meetings

    @property
    def adapter_name(self) -> str:
        return "test-granicus-v1"

    def discover(
        self,
        *,
        observed_at: datetime | None = None,
        known_meeting_ids: frozenset[MeetingId] = _NO_KNOWN_MEETINGS,
    ) -> MeetingDiscoveryResult:
        del known_meeting_ids
        return MeetingDiscoveryResult(
            meetings=self._meetings,
            observed_at=observed_at or NOW,
        )


class _FlakyTranscriptionProvider:
    def __init__(self, failed_meeting: MeetingId) -> None:
        self._inner = FakeTranscriptionProvider(
            NormalizedTranscription(
                language="en-US",
                duration_seconds=30.0,
                segments=(
                    NormalizedTranscriptSegment(
                        start_seconds=0.0,
                        end_seconds=30.0,
                        text="Council debated affordable housing funding.",
                        speaker_label="Speaker 1",
                        confidence=0.95,
                    ),
                ),
            ),
            identity=ProviderIdentity(
                provider="test-speech",
                model="deterministic",
                version="transcription-test-v1",
            ),
            created_at=NOW,
        )
        self._failed_meeting = failed_meeting
        self._has_failed = False
        self._requests: list[TranscriptionRequest] = []

    @property
    def identity(self) -> ProviderIdentity:
        return self._inner.identity

    @property
    def requests(self) -> tuple[TranscriptionRequest, ...]:
        return tuple(self._requests)

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        self._requests.append(request)
        if request.meeting_id == self._failed_meeting and not self._has_failed:
            self._has_failed = True
            msg = "temporary speech outage"
            raise RuntimeError(msg)
        return self._inner.transcribe(request)


class _DynamicTopicEngine:
    @property
    def model_version(self) -> str:
        return "topic-test-v1"

    def drain_usage(self) -> tuple[ProviderCallUsage, ...]:
        return ()

    def extract_topics(self, value: TopicExtractionInput) -> TopicExtractionOutput:
        return TopicExtractionOutput(
            topics=(
                TopicExtraction(
                    label="Affordable housing",
                    importance=TopicImportance.PRIMARY,
                    content_kind=ContentKind.SUBSTANTIVE,
                    segment_ids=tuple(segment.id for segment in value.window.segments),
                    confidence=0.9,
                    related_concepts=("Housing funding",),
                ),
            )
        )

    def normalize_topics(self, value: TopicNormalizationInput) -> TopicNormalizationOutput:
        return deterministic_normalization(value.extracted_labels)

    def classify_relevance(
        self,
        value: RelevanceClassificationInput,
    ) -> RelevanceClassificationOutput:
        del value
        return RelevanceClassificationOutput(
            relevance=RelevanceType.DIRECT,
            confidence=0.9,
        )

    def classify_relevance_batch(
        self,
        value: RelevanceClassificationBatchInput,
    ) -> RelevanceClassificationBatchOutput:
        return RelevanceClassificationBatchOutput(
            outputs=tuple(self.classify_relevance(item) for item in value.inputs)
        )

    def describe_topic(self, value: NeutralDescriptionInput) -> NeutralDescriptionOutput:
        return NeutralDescriptionOutput(
            description=f"Council discussion concerning {value.canonical_topic.lower()}.",
        )

    def describe_topics(
        self,
        value: NeutralDescriptionBatchInput,
    ) -> NeutralDescriptionBatchOutput:
        return NeutralDescriptionBatchOutput(
            outputs=tuple(self.describe_topic(item) for item in value.inputs)
        )


def _meeting(meeting_id: str, day: int) -> Meeting:
    recording_id = RecordingId(f"recording-{meeting_id}")
    return Meeting(
        id=MeetingId(meeting_id),
        city_id=CityId("san-diego-ca"),
        governing_body="San Diego City Council",
        title=f"City Council meeting {meeting_id}",
        occurred_at=datetime(2026, 7, day, 10, tzinfo=UTC),
        source_url=HttpUrl(f"https://sandiego.granicus.test/meetings/{meeting_id}"),
        recording_url=HttpUrl(f"https://media.granicus.test/{meeting_id}.mp4"),
        caption_url=HttpUrl(f"https://sandiego.granicus.test/{meeting_id}/official.vtt"),
        processing_status=ProcessingStatus.RECORDING_AVAILABLE,
        versions=PipelineVersions(ingestion="test-granicus-v1"),
        external_identities=(
            ExternalIdentity(source="granicus", kind="clip_id", value=meeting_id),
        ),
        recordings=(
            RecordingAsset(
                id=recording_id,
                source_url=HttpUrl(f"https://media.granicus.test/{meeting_id}.mp4"),
                media_type="video/mp4",
            ),
        ),
        first_seen_at=NOW,
        updated_at=NOW,
    )


def _worker(
    tmp_path: Path,
) -> tuple[
    Worker,
    LocalJsonRepository,
    _FlakyTranscriptionProvider,
    LocalJsonSearchIndexStore,
    StringIO,
]:
    meetings = (_meeting("meeting-good", 1), _meeting("meeting-retry", 2))
    repository = LocalJsonRepository(tmp_path / "repository.json")
    object_store = LocalObjectStore(tmp_path / "objects")

    def media_handler(request: httpx.Request) -> httpx.Response:
        content = _MEDIA + (b"retry" if request.url.path.endswith("meeting-retry.mp4") else b"good")
        return httpx.Response(
            200,
            headers={"content-type": "video/mp4"},
            content=content,
            request=request,
        )

    media_downloader = MediaDownloader(
        MediaDownloadConfig(allowed_hosts=("media.granicus.test",)),
        transport=httpx.MockTransport(media_handler),
    )
    provider = _FlakyTranscriptionProvider(MeetingId("meeting-retry"))
    enrichment_config = EnrichmentConfig(
        version="enrichment-test-v1",
        window_segments=1,
        window_overlap=0,
    )
    search_store = LocalJsonSearchIndexStore(tmp_path / "search-index.json")
    log_output = StringIO()
    worker = Worker(
        repository=repository,
        source_adapter=_SourceAdapter(meetings),
        media_downloader=media_downloader,
        object_store=object_store,
        transcription_provider=provider,
        transcription_cache=MemoryTranscriptionCache(),
        enrichment_pipeline=EnrichmentPipeline(
            _DynamicTopicEngine(),
            config=enrichment_config,
            cache=InMemoryEnrichmentCache(),
        ),
        enrichment_version=enrichment_config.version,
        aggregation_pipeline=AggregationPipeline(
            repository,
            pipeline_version=AGGREGATION_VERSION,
        ),
        aggregation_version=AGGREGATION_VERSION,
        embedding_provider=DeterministicEmbeddingProvider(dimensions=16),
        search_index_store=search_store,
        logger=StructuredJsonLogger(log_output),
        pricing=WorkerPricing(speech_usd_per_minute=Decimal("0.003")),
        clock=lambda: NOW,
        run_identity="worker-integration-test",
        closeables=(media_downloader,),
    )
    return worker, repository, provider, search_store, log_output


def test_daily_isolates_failure_then_retry_completes_full_chain(tmp_path: Path) -> None:
    worker, repository, provider, search_store, log_output = _worker(tmp_path)
    try:
        daily = worker.daily(start_date=date(2026, 7, 1), end_date=date(2026, 7, 31))

        summaries = {summary.stage: summary for summary in daily.stages}
        assert summaries[PipelineStage.TRANSCRIPTION].failed == 1
        good_meeting = repository.get_meeting(MeetingId("meeting-good"))
        retry_meeting = repository.get_meeting(MeetingId("meeting-retry"))
        assert good_meeting is not None
        assert retry_meeting is not None
        assert good_meeting.processing_status is ProcessingStatus.AGGREGATED
        assert retry_meeting.processing_status is ProcessingStatus.FAILED
        assert len(repository.list_meeting_topics()) == 1
        first_index = search_store.load()
        assert first_index is not None
        assert first_index.metadata.document_count == 1

        retry_transcription = worker.transcribe()
        retry_enrichment = worker.enrich()
        retry_aggregation = worker.aggregate(
            start_date=date(2026, 7, 1),
            end_date=date(2026, 7, 31),
        )
        retry_index = worker.index()

        assert (retry_transcription.succeeded, retry_transcription.skipped) == (1, 1)
        assert (retry_enrichment.succeeded, retry_enrichment.skipped) == (1, 1)
        assert (retry_aggregation.succeeded, retry_aggregation.skipped) == (1, 1)
        assert (retry_index.succeeded, retry_index.skipped) == (1, 1)
        assert all(
            meeting.processing_status is ProcessingStatus.AGGREGATED
            for meeting in repository.list_meetings()
        )
        assert len(repository.list_transcripts()) == 2
        assert len(repository.list_meeting_topics()) == 2
        assert len(repository.list_topic_aggregates()) == 1
        index = search_store.load()
        assert index is not None
        assert index.metadata.document_count == 2

        _assert_current_enrichment_skips_and_index_recovers(
            worker,
            repository,
            search_store,
            log_output,
        )
        assert len(provider.requests) == 3
        assert len(repository.list_processing_failures()) == 1
        usages = repository.list_model_usage()
        assert len(usages) == 2
        assert all(usage.input_unit_name == "audio_seconds" for usage in usages)
        assert all(usage.input_units == 30 for usage in usages)
        assert sum(Decimal(str(usage.estimated_cost_usd)) for usage in usages) == Decimal("0.003")

        for transcript in repository.list_transcripts():
            assert transcript.provider == "test-speech"
            assert transcript.segments[0].text == ("Council debated affordable housing funding.")
    finally:
        worker.close()


def _assert_current_enrichment_skips_and_index_recovers(
    worker: Worker,
    repository: LocalJsonRepository,
    search_store: LocalJsonSearchIndexStore,
    log_output: StringIO,
) -> None:
    meeting_id = MeetingId("meeting-good")
    current = repository.get_meeting(meeting_id)
    assert current is not None
    repository.upsert_meeting(
        current.model_copy(update={"processing_status": ProcessingStatus.FAILED})
    )
    current_topic = repository.list_meeting_topics(meeting_id=meeting_id)[0]
    repository.upsert_meeting_topic(
        current_topic.model_copy(
            update={
                "id": TopicId("topic-legacy"),
                "classification_version": "enrichment-test-v0",
            }
        )
    )

    enrichment = worker.enrich(meeting_id=meeting_id)
    indexing = worker.index(meeting_id=meeting_id)
    index = search_store.load()
    recovered = repository.get_meeting(meeting_id)
    events = tuple(json.loads(line) for line in log_output.getvalue().splitlines())
    skip_event = next(
        event
        for event in reversed(events)
        if event.get("event_name") == "meeting.enrichment"
        and event.get("meeting_id") == meeting_id
        and event.get("outcome") == "skipped"
    )

    assert enrichment.skipped == 1
    assert skip_event["topic_count"] == 1
    assert indexing.skipped == 1
    assert index is not None
    assert index.metadata.document_count == 2
    assert recovered is not None
    assert recovered.processing_status is ProcessingStatus.AGGREGATED


def test_invalidated_transcript_is_not_enriched_and_stale_index_document_is_pruned(
    tmp_path: Path,
) -> None:
    worker, repository, _provider, search_store, _log_output = _worker(tmp_path)
    meeting_id = MeetingId("meeting-good")
    try:
        worker.daily(start_date=date(2026, 7, 1), end_date=date(2026, 7, 31))
        current = repository.get_meeting(meeting_id)
        assert current is not None
        invalidated = current.model_copy(
            update={
                "processing_status": ProcessingStatus.FAILED,
                "versions": current.versions.model_copy(
                    update={
                        "transcription": None,
                        "enrichment": None,
                        "aggregation": None,
                        "attention": None,
                        "embedding": None,
                    }
                ),
            }
        )
        repository.upsert_meeting(invalidated)

        enrichment = worker.enrich(meeting_id=meeting_id)
        indexing = worker.index()
        index = search_store.load()

        assert enrichment.skipped == 1
        assert enrichment.succeeded == 0
        assert indexing.attempted == 0
        assert index is not None
        assert index.metadata.document_count == 0
        assert repository.list_meeting_topics(meeting_id=meeting_id)
    finally:
        worker.close()


def test_rerunning_completed_stages_is_idempotent_and_skips_provider_calls(
    tmp_path: Path,
) -> None:
    worker, repository, provider, search_store, _ = _worker(tmp_path)
    try:
        worker.daily(start_date=date(2026, 7, 1), end_date=date(2026, 7, 31))
        worker.transcribe()
        worker.enrich()
        worker.aggregate(start_date=date(2026, 7, 1), end_date=date(2026, 7, 31))
        worker.index()
        request_count = len(provider.requests)
        index_before = (tmp_path / "search-index.json").read_bytes()

        transcription = worker.transcribe()
        enrichment = worker.enrich()
        aggregation = worker.aggregate(
            start_date=date(2026, 7, 1),
            end_date=date(2026, 7, 31),
        )
        indexing = worker.index()

        assert transcription.skipped == 2
        assert enrichment.skipped == 2
        assert aggregation.skipped == 2
        assert indexing.skipped == 2
        assert len(provider.requests) == request_count
        assert (tmp_path / "search-index.json").read_bytes() == index_before
        assert len(repository.list_transcripts()) == 2
        assert len(repository.list_meeting_topics()) == 2
        assert search_store.load() is not None
    finally:
        worker.close()


def test_argparse_builds_typed_worker_commands() -> None:
    transcribe = parse_command(("transcribe", "--meeting-id", "meeting-1", "--limit", "30"))
    aggregate = parse_command(
        ("aggregate", "--start-date", "2026-07-01", "--end-date", "2026-07-31")
    )

    assert transcribe.name == "transcribe"
    assert transcribe.meeting_id == MeetingId("meeting-1")
    assert transcribe.limit == 30
    assert aggregate.name == "aggregate"
    assert aggregate.start_date == date(2026, 7, 1)
    assert aggregate.end_date == date(2026, 7, 31)
