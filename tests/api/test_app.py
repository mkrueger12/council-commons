from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Protocol, cast

import pytest
from pydantic import HttpUrl
from starlette.testclient import TestClient

from apps.api.main import create_app
from apps.api.schemas import (
    HealthResponse,
    MeetingDetailResponse,
    OperationalMetricsResponse,
    SearchResponse,
    TopicDetailResponse,
    TopicRankingResponse,
)
from packages.civic_domain.config import Settings
from packages.civic_domain.models import (
    CityId,
    ExternalIdentity,
    Meeting,
    MeetingId,
    MeetingTopic,
    PipelineVersions,
    ProcessingStatus,
    RecordingId,
    RelevanceType,
    SearchMatchReason,
    SpeakerReference,
    TopicEvidence,
    TopicId,
    Transcript,
    TranscriptSegment,
    TranscriptSegmentId,
)
from packages.persistence import LocalJsonRepository, Repository
from packages.search import (
    DeterministicEmbeddingProvider,
    LocalJsonSearchIndexStore,
    build_search_index,
    embed_search_index,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class ApiContext:
    client: HttpClient
    provider: DeterministicEmbeddingProvider
    repository: Repository


class HttpResponse(Protocol):
    status_code: int
    content: bytes


class HttpClient(Protocol):
    def get(
        self,
        url: str,
        *,
        params: Mapping[str, str | int] | None = None,
    ) -> HttpResponse: ...

    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class RecordSpec:
    meeting_id: str
    topic_id: str
    occurred_on: date
    canonical_topic: str
    attention: float
    duration: float
    segment_text: str
    extracted_labels: tuple[str, ...]
    related_concepts: tuple[str, ...] = ()
    description: str | None = None


def _records(spec: RecordSpec) -> tuple[Meeting, MeetingTopic, Transcript]:
    occurred_at = datetime(
        spec.occurred_on.year,
        spec.occurred_on.month,
        spec.occurred_on.day,
        12,
        tzinfo=UTC,
    )
    meeting = Meeting(
        id=MeetingId(spec.meeting_id),
        city_id=CityId("san-diego"),
        governing_body="San Diego City Council",
        title=f"Council meeting {spec.meeting_id}",
        occurred_at=occurred_at,
        source_url=HttpUrl(f"https://example.test/meetings/{spec.meeting_id}"),
        recording_url=HttpUrl(f"https://example.test/recordings/{spec.meeting_id}"),
        processing_status=ProcessingStatus.AGGREGATED,
        versions=PipelineVersions(
            ingestion="ingestion-v1",
            transcription="transcription-v1",
            enrichment="enrichment-v1",
            aggregation="aggregation-v1",
            attention="attention-v1",
            embedding="embedding-v1",
        ),
        external_identities=(
            ExternalIdentity(source="test", kind="meeting", value=spec.meeting_id),
        ),
        first_seen_at=occurred_at - timedelta(days=1),
        updated_at=occurred_at,
    )
    segment_id = TranscriptSegmentId(f"segment-{spec.meeting_id}")
    segment = TranscriptSegment(
        id=segment_id,
        sequence=0,
        start_seconds=15.0,
        end_seconds=15.0 + spec.duration,
        speaker=SpeakerReference(label="Council member", source="test"),
        text=spec.segment_text,
        confidence=0.96,
    )
    evidence = TopicEvidence(
        transcript_segment_ids=(segment_id,),
        start_seconds=segment.start_seconds,
        end_seconds=segment.end_seconds,
        excerpt=segment.text,
        relevance=RelevanceType.DIRECT,
        confidence=0.91,
    )
    topic = MeetingTopic(
        id=TopicId(spec.topic_id),
        meeting_id=meeting.id,
        canonical_topic=spec.canonical_topic,
        description=spec.description,
        extracted_labels=spec.extracted_labels,
        related_concepts=spec.related_concepts,
        attention_score=spec.attention,
        estimated_duration_seconds=spec.duration,
        occurrence_count=1,
        evidence=(evidence,),
        classification_version="enrichment-v1",
        prompt_version="prompt-v1",
        model_version="gemini-test",
        attention_version="attention-v1",
    )
    transcript = Transcript(
        meeting_id=meeting.id,
        recording_id=RecordingId(f"recording-{spec.meeting_id}"),
        language="en-US",
        duration_seconds=120.0,
        segments=(segment,),
        provider="test",
        model="test-transcriber",
        transcription_version="transcription-v1",
        created_at=occurred_at,
    )
    return meeting, topic, transcript


@pytest.fixture
def api_context(tmp_path: Path) -> Iterator[ApiContext]:
    repository: Repository = LocalJsonRepository(tmp_path / "repository.json")
    records = tuple(
        _records(spec)
        for spec in (
            RecordSpec(
                meeting_id="meeting-early",
                topic_id="housing-early",
                occurred_on=date(2026, 1, 5),
                canonical_topic="Housing affordability",
                attention=2.0,
                duration=20.0,
                segment_text="Housing affordability programs received public testimony.",
                extracted_labels=("Housing affordability", "Affordable housing"),
                related_concepts=("Homelessness services",),
                description="Council discussion of housing costs and affordability programs.",
            ),
            RecordSpec(
                meeting_id="meeting-related",
                topic_id="homelessness-related",
                occurred_on=date(2026, 1, 12),
                canonical_topic="Homelessness services",
                attention=3.0,
                duration=30.0,
                segment_text="Shelter operations and outreach services were reviewed.",
                extracted_labels=("Shelter services",),
                related_concepts=("Housing affordability",),
                description="Council discussion of homelessness programs and services.",
            ),
            RecordSpec(
                meeting_id="meeting-late",
                topic_id="housing-late",
                occurred_on=date(2026, 1, 20),
                canonical_topic="Housing affordability",
                attention=5.0,
                duration=40.0,
                segment_text="Housing affordability funding was discussed in detail.",
                extracted_labels=("Housing affordability",),
                description="Council discussion of housing costs and affordability programs.",
            ),
            RecordSpec(
                meeting_id="meeting-february",
                topic_id="housing-february",
                occurred_on=date(2026, 2, 1),
                canonical_topic="Housing affordability",
                attention=9.0,
                duration=50.0,
                segment_text="Housing affordability remained on the February agenda.",
                extracted_labels=("Housing affordability",),
                description="Council discussion of housing costs and affordability programs.",
            ),
        )
    )
    for meeting, topic, transcript in records:
        repository.upsert_meeting(meeting)
        repository.upsert_meeting_topic(topic)
        repository.upsert_transcript(transcript)

    provider = DeterministicEmbeddingProvider(dimensions=64)
    index = build_search_index(
        tuple(meeting for meeting, _topic, _transcript in records),
        tuple(topic for _meeting, topic, _transcript in records),
        tuple(transcript for _meeting, _topic, transcript in records),
        index_version="search-test-v1",
    )
    index_store = LocalJsonSearchIndexStore(tmp_path / "search-index.json")
    index_store.save(embed_search_index(index, provider))
    settings = Settings.model_validate(
        {
            "environment": "test",
            "local_data_path": tmp_path / "repository.json",
            "local_search_index_path": tmp_path / "search-index.json",
        }
    )
    client = cast(
        "HttpClient",
        TestClient(
            create_app(
                settings=settings,
                repository=repository,
                index_store=index_store,
            )
        ),
    )
    try:
        yield ApiContext(client=client, provider=provider, repository=repository)
    finally:
        client.close()


def test_health_and_top_topics_are_typed_date_scoped_and_transparent(
    api_context: ApiContext,
) -> None:
    health_response = api_context.client.get("/health")
    ranking_response = api_context.client.get(
        "/v1/topics/top",
        params={"start_date": "2026-01-05", "end_date": "2026-01-20"},
    )

    assert health_response.status_code == 200
    assert HealthResponse.model_validate_json(health_response.content).status == "ok"
    assert ranking_response.status_code == 200
    ranking = TopicRankingResponse.model_validate_json(ranking_response.content)
    assert ranking.start_date == date(2026, 1, 5)
    assert ranking.end_date == date(2026, 1, 20)
    assert ranking.corpus_meeting_count == 3
    assert "corpus only" in ranking.corpus_limitation
    assert "public opinion" in ranking.corpus_limitation
    assert len(ranking.topics) <= 5
    assert ranking.topics
    assert ranking.topics[0].canonical_topic == "Housing affordability"
    assert ranking.topics[0].total_attention == 7.0
    assert ranking.topics[0].meeting_count == 2
    assert ranking.topics[0].total_duration_seconds == 60.0


def test_ranking_date_filter_is_inclusive(api_context: ApiContext) -> None:
    response = api_context.client.get(
        "/v1",
        params={"start_date": "2026-01-05", "end_date": "2026-01-05"},
    )

    assert response.status_code == 200
    ranking = TopicRankingResponse.model_validate_json(response.content)
    assert ranking.corpus_meeting_count == 1
    assert len(ranking.topics) == 1
    assert ranking.topics[0].total_attention == 2.0


def test_topic_detail_is_chronological_with_direct_related_and_linked_evidence(
    api_context: ApiContext,
) -> None:
    direct_topic = api_context.repository.list_meeting_topics(
        meeting_id=MeetingId("meeting-early")
    )[0]
    api_context.repository.upsert_meeting_topic(
        direct_topic.model_copy(
            update={
                "id": TopicId("related-in-direct-meeting"),
                "canonical_topic": "Homelessness services",
                "related_concepts": ("Housing affordability",),
                "attention_score": 100.0,
            }
        )
    )
    response = api_context.client.get(
        "/v1/topics/Housing%20affordability",
        params={"start_date": "2026-01-01", "end_date": "2026-01-31"},
    )

    assert response.status_code == 200
    topic = TopicDetailResponse.model_validate_json(response.content)
    assert topic.canonical_topic == "Housing affordability"
    assert topic.description is not None
    assert topic.total_attention == 7.0
    assert topic.total_duration_seconds == 60.0
    assert topic.meeting_count == 2
    assert tuple(item.meeting_id for item in topic.meetings) == (
        "meeting-early",
        "meeting-related",
        "meeting-late",
    )
    assert tuple(item.match_type for item in topic.meetings) == (
        RelevanceType.DIRECT,
        RelevanceType.RELATED,
        RelevanceType.DIRECT,
    )
    assert topic.meetings[1].match_reasons == (SearchMatchReason.RELATED_CONCEPT,)
    assert topic.meetings[0].attention_score == 2.0
    evidence = topic.meetings[0].evidence[0]
    assert evidence.excerpt.startswith("Housing affordability")
    assert evidence.start_seconds == 15.0
    assert evidence.source_url is not None
    assert evidence.recording_url is not None
    assert evidence.recording_timestamp_url is not None
    assert "#t=15" in str(evidence.recording_timestamp_url)


def test_search_uses_only_persisted_embeddings_and_returns_every_match_reason(
    api_context: ApiContext,
) -> None:
    calls_before = api_context.provider.query_call_count

    response = api_context.client.get(
        "/v1/search",
        params={
            "query": "housing affordability",
            "start_date": "2026-01-20",
            "end_date": "2026-01-20",
            "limit": 1,
        },
    )

    assert response.status_code == 200
    result = SearchResponse.model_validate_json(response.content)
    assert api_context.provider.query_call_count == calls_before
    assert result.query == "housing affordability"
    assert result.total_matches == 1
    assert result.meeting_count == 1
    assert len(result.results) == 1
    hit = result.results[0]
    assert hit.meeting_id == "meeting-late"
    assert hit.primary_match_reason is SearchMatchReason.DIRECT
    assert {
        SearchMatchReason.DIRECT,
        SearchMatchReason.CANONICAL_TOPIC,
        SearchMatchReason.TRANSCRIPT_KEYWORD,
    } <= set(hit.match_reasons)
    assert hit.evidence[0].excerpt == ("Housing affordability funding was discussed in detail.")
    assert hit.evidence[0].recording_timestamp_url is not None


def test_meeting_detail_exposes_metadata_transcript_speakers_topics_and_evidence(
    api_context: ApiContext,
) -> None:
    current_topic = api_context.repository.list_meeting_topics(
        meeting_id=MeetingId("meeting-late")
    )[0]
    api_context.repository.upsert_meeting_topic(
        current_topic.model_copy(
            update={
                "id": TopicId("stale-topic"),
                "canonical_topic": "Stale topic",
                "classification_version": "enrichment-v0",
            }
        )
    )
    response = api_context.client.get("/v1/meetings/meeting-late")

    assert response.status_code == 200
    meeting = MeetingDetailResponse.model_validate_json(response.content)
    assert meeting.id == "meeting-late"
    assert meeting.city == "San Diego"
    assert meeting.governing_body == "San Diego City Council"
    assert meeting.recording_url is not None
    assert meeting.transcript.language == "en-US"
    assert meeting.transcript.segments[0].speaker is not None
    assert meeting.transcript.segments[0].speaker.label == "Council member"
    assert meeting.topics[0].canonical_topic == "Housing affordability"
    assert len(meeting.topics) == 1
    assert meeting.topics[0].attention_score == 5.0
    assert meeting.topics[0].evidence[0].start_seconds == 15.0


def test_meeting_detail_rejects_a_transcript_with_invalidated_lineage(
    api_context: ApiContext,
) -> None:
    meeting_id = MeetingId("meeting-late")
    meeting = api_context.repository.get_meeting(meeting_id)
    assert meeting is not None
    api_context.repository.upsert_meeting(
        meeting.model_copy(
            update={
                "versions": meeting.versions.model_copy(update={"transcription": None}),
            }
        )
    )

    response = api_context.client.get(f"/v1/meetings/{meeting_id}")

    assert response.status_code == 404


def test_operational_metrics_are_exposed_without_persistence_objects(
    api_context: ApiContext,
) -> None:
    response = api_context.client.get("/v1/metrics")

    assert response.status_code == 200
    metrics = OperationalMetricsResponse.model_validate_json(response.content)
    assert metrics.discovered_meeting_count == 4
    assert metrics.corpus_meeting_count == 4
    assert metrics.ingestion_success.rate == 1.0
    assert metrics.transcription_success.rate == 1.0
    assert metrics.enrichment_success.rate == 1.0
    assert metrics.evidence_coverage.rate == 1.0
    assert metrics.timestamp_coverage.rate == 1.0


@pytest.mark.parametrize(
    "path",
    [
        "/v1/topics/Unknown%20topic",
        "/v1/meetings/missing-meeting",
    ],
)
def test_missing_records_return_404(api_context: ApiContext, path: str) -> None:
    response = api_context.client.get(path)

    assert response.status_code == 404


@pytest.mark.parametrize(
    ("path", "params"),
    [
        (
            "/v1/topics/top",
            {"start_date": "2026-02-01", "end_date": "2026-01-01"},
        ),
        ("/v1/topics/top", {"start_date": "not-a-date"}),
        ("/v1/search", {"query": "housing", "limit": "0"}),
        ("/v1/search", {"query": "---"}),
    ],
)
def test_invalid_requests_return_422(
    api_context: ApiContext,
    path: str,
    params: dict[str, str],
) -> None:
    response = api_context.client.get(path, params=params)

    assert response.status_code == 422


def test_non_search_reads_never_call_embedding_provider(api_context: ApiContext) -> None:
    calls_before = (
        api_context.provider.document_call_count,
        api_context.provider.query_call_count,
    )
    requests = (
        ("/health", None),
        (
            "/v1/topics/top",
            {"start_date": "2026-01-01", "end_date": "2026-01-31"},
        ),
        (
            "/v1/topics/Housing%20affordability",
            {"start_date": "2026-01-01", "end_date": "2026-01-31"},
        ),
        ("/v1/meetings/meeting-late", None),
        ("/v1/metrics", None),
    )

    for path, params in requests:
        response = api_context.client.get(path, params=params)
        assert response.status_code == 200

    assert (
        api_context.provider.document_call_count,
        api_context.provider.query_call_count,
    ) == calls_before
