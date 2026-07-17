from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING

import pytest
from pydantic import HttpUrl

from packages.aggregation import (
    AggregationPipeline,
    AggregationResult,
    OrphanMeetingTopicError,
    aggregate_topics,
)
from packages.civic_domain.models import (
    CityId,
    ExternalIdentity,
    Meeting,
    MeetingId,
    MeetingTopic,
    PipelineVersions,
    ProcessingStatus,
    RelevanceType,
    TopicEvidence,
    TopicId,
    TranscriptSegmentId,
)
from packages.persistence import LocalJsonRepository

if TYPE_CHECKING:
    from pathlib import Path


def make_meeting(
    meeting_id: str,
    occurred_on: date,
    *,
    city: str = "San Diego",
    state: str = "CA",
    governing_body: str = "San Diego City Council",
) -> Meeting:
    occurred_at = datetime.combine(occurred_on, time(hour=12), tzinfo=UTC)
    return Meeting(
        id=MeetingId(meeting_id),
        city_id=CityId("san-diego-ca"),
        city=city,
        state=state,
        governing_body=governing_body,
        title="Regular meeting",
        occurred_at=occurred_at,
        source_url=HttpUrl(f"https://example.test/meetings/{meeting_id}"),
        processing_status=ProcessingStatus.ENRICHED,
        versions=PipelineVersions(
            ingestion="ingestion-v1",
            transcription="transcription-v1",
            enrichment="enrichment-v1",
            attention="attention-v1",
        ),
        external_identities=(ExternalIdentity(source="test", kind="meeting", value=meeting_id),),
        first_seen_at=occurred_at - timedelta(days=1),
        updated_at=occurred_at,
    )


def make_topic(
    topic_id: str,
    meeting_id: str,
    canonical_topic: str,
    attention: float,
    *,
    duration: float | None = 10.0,
) -> MeetingTopic:
    segment_id = TranscriptSegmentId(f"segment-{topic_id}")
    return MeetingTopic(
        id=TopicId(topic_id),
        meeting_id=MeetingId(meeting_id),
        canonical_topic=canonical_topic,
        description=f"Neutral description of {canonical_topic}.",
        extracted_labels=(canonical_topic,),
        attention_score=attention,
        estimated_duration_seconds=duration,
        occurrence_count=1,
        evidence=(
            TopicEvidence(
                transcript_segment_ids=(segment_id,),
                start_seconds=0.0,
                end_seconds=duration,
                excerpt=f"Discussion of {canonical_topic}.",
                relevance=RelevanceType.DIRECT,
            ),
        ),
        classification_version="classification-v1",
        prompt_version="prompt-v1",
        model_version="model-v1",
        attention_version="attention-v1",
    )


def test_ranks_by_attention_and_returns_exactly_five_casefolded_topics() -> None:
    meeting = make_meeting("meeting-1", date(2026, 5, 15))
    topics = (
        make_topic("housing-1", meeting.id, "housing", 6.0),
        make_topic("housing-2", meeting.id, "HOUSING", 5.0),
        make_topic("homelessness", meeting.id, "Homelessness", 10.0),
        make_topic("transit", meeting.id, "Transit", 9.0),
        make_topic("parks", meeting.id, "Parks", 8.0),
        make_topic("water", meeting.id, "Water", 7.0),
        make_topic("budget", meeting.id, "Budget", 6.0),
        make_topic("zoning", meeting.id, "Residential zoning", 4.0),
    )

    result = aggregate_topics(
        (meeting,),
        tuple(reversed(topics)),
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
    )

    assert isinstance(result, AggregationResult)
    assert len(result.aggregates) == 5
    assert tuple(item.canonical_topic.casefold() for item in result.aggregates) == (
        "housing",
        "homelessness",
        "transit",
        "parks",
        "water",
    )
    assert result.aggregates[0].total_attention == 11.0
    assert result.aggregates[0].meeting_topic_ids == (
        TopicId("housing-1"),
        TopicId("housing-2"),
    )


def test_date_boundaries_are_inclusive_and_non_target_meetings_are_excluded() -> None:
    meetings = (
        make_meeting("before", date(2026, 4, 30)),
        make_meeting("start", date(2026, 5, 1)),
        make_meeting("end", date(2026, 5, 31)),
        make_meeting("after", date(2026, 6, 1)),
        make_meeting("other-city", date(2026, 5, 15), city="Los Angeles"),
        make_meeting(
            "other-body",
            date(2026, 5, 15),
            governing_body="San Diego Planning Commission",
        ),
    )
    topics = tuple(
        make_topic(f"topic-{meeting.id}", meeting.id, "Transit", 1.0) for meeting in meetings
    )

    result = aggregate_topics(
        meetings,
        topics,
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
    )

    assert len(result.aggregates) == 1
    assert result.aggregates[0].meeting_count == 2
    assert result.aggregates[0].meeting_topic_ids == (
        TopicId("topic-end"),
        TopicId("topic-start"),
    )


def test_meeting_count_is_distinct_while_topic_rows_and_durations_are_summed() -> None:
    meetings = (
        make_meeting("meeting-1", date(2026, 5, 10)),
        make_meeting("meeting-2", date(2026, 5, 20)),
    )
    topics = (
        make_topic("topic-1", "meeting-1", "Transit", 2.0, duration=20.0),
        make_topic("topic-2", "meeting-1", "transit", 3.0, duration=30.0),
        make_topic("topic-3", "meeting-2", "TRANSIT", 4.0, duration=40.0),
    )

    result = aggregate_topics(
        meetings,
        topics,
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
    )

    aggregate = result.aggregates[0]
    assert aggregate.total_attention == 9.0
    assert aggregate.total_duration_seconds == 90.0
    assert aggregate.meeting_count == 2
    assert aggregate.meeting_topic_ids == (
        TopicId("topic-1"),
        TopicId("topic-2"),
        TopicId("topic-3"),
    )


def test_builds_chronological_month_buckets_clipped_to_selected_range() -> None:
    meetings = (
        make_meeting("january", date(2026, 1, 15)),
        make_meeting("february-1", date(2026, 2, 1)),
        make_meeting("february-2", date(2026, 2, 20)),
        make_meeting("march", date(2026, 3, 10)),
    )
    topics = (
        make_topic("topic-january", "january", "Transit", 1.0),
        make_topic("topic-february-1", "february-1", "Transit", 2.0),
        make_topic("topic-february-2", "february-2", "transit", 3.0),
        make_topic("topic-march", "march", "Transit", 4.0),
    )

    result = aggregate_topics(
        meetings,
        topics,
        start_date=date(2026, 1, 15),
        end_date=date(2026, 3, 10),
    )

    assert tuple(
        (
            bucket.bucket_start,
            bucket.bucket_end,
            bucket.total_attention,
            bucket.meeting_count,
        )
        for bucket in result.buckets
    ) == (
        (date(2026, 1, 15), date(2026, 1, 31), 1.0, 1),
        (date(2026, 2, 1), date(2026, 2, 28), 5.0, 2),
        (date(2026, 3, 1), date(2026, 3, 10), 4.0, 1),
    )


def test_rejects_orphan_topics_before_date_filtering() -> None:
    topic = make_topic("orphan", "missing-meeting", "Transit", 1.0)

    with pytest.raises(OrphanMeetingTopicError, match="topic orphan -> meeting missing-meeting"):
        aggregate_topics(
            (),
            (topic,),
            start_date=date(2026, 5, 1),
            end_date=date(2026, 5, 31),
        )


def test_repository_pipeline_rerun_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "repository.json"
    repository = LocalJsonRepository(path)
    meeting = make_meeting("meeting-1", date(2026, 5, 15))
    topic = make_topic("topic-1", "meeting-1", "Transit", 4.0)
    repository.upsert_meeting(meeting)
    repository.upsert_meeting_topic(topic)
    pipeline = AggregationPipeline(repository, pipeline_version="aggregation-test-v1")

    first = pipeline.run(start_date=date(2026, 5, 1), end_date=date(2026, 5, 31))
    first_serialization = path.read_bytes()
    second = pipeline.run(start_date=date(2026, 5, 1), end_date=date(2026, 5, 31))

    assert second == first
    assert path.read_bytes() == first_serialization
    assert repository.list_topic_aggregates() == first.aggregates
    assert repository.list_date_buckets() == first.buckets


def test_empty_selected_range_returns_empty_typed_result() -> None:
    result = aggregate_topics(
        (),
        (),
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 31),
        pipeline_version="aggregation-test-v1",
    )

    assert result == AggregationResult(
        aggregates=(),
        buckets=(),
        pipeline_version="aggregation-test-v1",
    )


def test_rejects_inverted_date_range() -> None:
    with pytest.raises(ValueError, match="start_date must be on or before end_date"):
        aggregate_topics(
            (),
            (),
            start_date=date(2026, 6, 1),
            end_date=date(2026, 5, 31),
        )
