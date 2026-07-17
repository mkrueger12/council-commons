from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from pydantic import HttpUrl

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
    TopicEvidence,
    TopicId,
    Transcript,
    TranscriptSegment,
    TranscriptSegmentId,
)

NOW = datetime(2026, 7, 16, 12, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class SearchRecordSpec:
    meeting_id: str = "meeting-1"
    topic_id: str = "topic-1"
    occurred_at: datetime = NOW
    canonical_topic: str = "Housing costs"
    extracted_labels: tuple[str, ...] = ("Affordable housing",)
    related_concepts: tuple[str, ...] = ("Tenant protections",)
    segment_texts: tuple[str, ...] = (
        "The council debated rent stabilization for low-income residents.",
    )


def make_search_records(
    spec: SearchRecordSpec | None = None,
) -> tuple[Meeting, MeetingTopic, Transcript]:
    spec = spec or SearchRecordSpec()
    meeting = Meeting(
        id=MeetingId(spec.meeting_id),
        city_id=CityId("san-diego"),
        governing_body="San Diego City Council",
        title="Regular meeting",
        occurred_at=spec.occurred_at,
        source_url=HttpUrl(f"https://example.test/meetings/{spec.meeting_id}"),
        recording_url=HttpUrl(f"https://example.test/recordings/{spec.meeting_id}"),
        processing_status=ProcessingStatus.ENRICHED,
        versions=PipelineVersions(
            ingestion="ingestion-v1",
            transcription="transcription-v1",
            enrichment="enrichment-v1",
            attention="attention-v1",
        ),
        external_identities=(
            ExternalIdentity(source="test", kind="meeting", value=spec.meeting_id),
        ),
        first_seen_at=spec.occurred_at - timedelta(days=1),
        updated_at=spec.occurred_at,
    )
    segments = tuple(
        TranscriptSegment(
            id=TranscriptSegmentId(f"{spec.meeting_id}-segment-{index}"),
            sequence=index,
            start_seconds=float(index * 10),
            end_seconds=float((index + 1) * 10),
            text=text,
        )
        for index, text in enumerate(spec.segment_texts)
    )
    transcript = Transcript(
        meeting_id=meeting.id,
        recording_id=RecordingId(f"recording-{spec.meeting_id}"),
        language="en-US",
        duration_seconds=float(len(segments) * 10),
        segments=segments,
        provider="test",
        model="test-transcriber",
        transcription_version="transcription-v1",
        created_at=spec.occurred_at,
    )
    evidence = tuple(
        TopicEvidence(
            transcript_segment_ids=(segment.id,),
            start_seconds=segment.start_seconds,
            end_seconds=segment.end_seconds,
            excerpt=segment.text,
            relevance=RelevanceType.DIRECT,
            confidence=0.9,
        )
        for segment in segments
    )
    topic = MeetingTopic(
        id=TopicId(spec.topic_id),
        meeting_id=meeting.id,
        canonical_topic=spec.canonical_topic,
        extracted_labels=spec.extracted_labels,
        related_concepts=spec.related_concepts,
        attention_score=5.0,
        estimated_duration_seconds=float(len(segments) * 10),
        occurrence_count=len(evidence),
        evidence=evidence,
        classification_version="classification-v1",
        prompt_version="prompt-v1",
        model_version="model-v1",
        attention_version="attention-v1",
    )
    return meeting, topic, transcript
