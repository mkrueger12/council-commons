from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import HttpUrl

from packages.civic_domain.models import (
    CityId,
    DateBucket,
    ExternalIdentity,
    Meeting,
    MeetingId,
    MeetingTopic,
    ModelUsage,
    PipelineRunSummary,
    PipelineStage,
    PipelineVersions,
    ProcessingFailure,
    ProcessingStatus,
    RecordingId,
    RelevanceType,
    TopicAggregate,
    TopicEvidence,
    TopicId,
    Transcript,
    TranscriptSegment,
    TranscriptSegmentId,
)
from packages.persistence import (
    FailureId,
    LocalJsonRepository,
    ModelUsageId,
    PipelineRunId,
    Repository,
)
from packages.persistence.serialization import deserialize_document

NOW = datetime(2026, 7, 16, 12, tzinfo=UTC)


def make_meeting(meeting_id: str = "meeting-1", *, title: str = "Regular meeting") -> Meeting:
    return Meeting(
        id=MeetingId(meeting_id),
        city_id=CityId("san-diego"),
        governing_body="San Diego City Council",
        title=title,
        occurred_at=NOW,
        source_url=HttpUrl("https://example.test/meetings/1"),
        recording_url=HttpUrl("https://example.test/recordings/1"),
        processing_status=ProcessingStatus.ENRICHED,
        versions=PipelineVersions(
            ingestion="ingestion-v1",
            transcription="transcription-v1",
            enrichment="enrichment-v1",
            attention="attention-v1",
        ),
        external_identities=(ExternalIdentity(source="test", kind="meeting", value=meeting_id),),
        first_seen_at=NOW - timedelta(days=1),
        updated_at=NOW,
    )


def make_transcript() -> Transcript:
    return Transcript(
        meeting_id=MeetingId("meeting-1"),
        recording_id=RecordingId("recording-1"),
        language="en-US",
        duration_seconds=60.0,
        segments=(
            TranscriptSegment(
                id=TranscriptSegmentId("segment-1"),
                sequence=0,
                start_seconds=0.0,
                end_seconds=10.0,
                text="The council discussed housing affordability.",
                confidence=0.95,
            ),
        ),
        provider="test",
        model="test-model",
        transcription_version="transcription-v1",
        created_at=NOW,
    )


def make_topic() -> MeetingTopic:
    return MeetingTopic(
        id=TopicId("topic-1"),
        meeting_id=MeetingId("meeting-1"),
        canonical_topic="Housing affordability",
        extracted_labels=("Affordable housing",),
        attention_score=4.5,
        estimated_duration_seconds=10.0,
        occurrence_count=1,
        evidence=(
            TopicEvidence(
                transcript_segment_ids=(TranscriptSegmentId("segment-1"),),
                start_seconds=0.0,
                end_seconds=10.0,
                excerpt="The council discussed housing affordability.",
                relevance=RelevanceType.DIRECT,
                confidence=0.9,
            ),
        ),
        classification_version="classification-v1",
        prompt_version="prompt-v1",
        model_version="model-v1",
        attention_version="attention-v1",
    )


def test_local_repository_round_trips_all_record_types() -> None:
    meeting = make_meeting()
    transcript = make_transcript()
    topic = make_topic()
    aggregate = TopicAggregate(
        canonical_topic=topic.canonical_topic,
        start_date=date(2026, 7, 1),
        end_date=date(2026, 7, 31),
        total_attention=topic.attention_score,
        total_duration_seconds=topic.estimated_duration_seconds,
        meeting_count=1,
        meeting_topic_ids=(topic.id,),
        aggregation_version="aggregation-v1",
    )
    bucket = DateBucket(
        canonical_topic=topic.canonical_topic,
        bucket_start=date(2026, 7, 1),
        bucket_end=date(2026, 7, 31),
        total_attention=topic.attention_score,
        meeting_count=1,
    )
    failure = ProcessingFailure(
        meeting_id=meeting.id,
        stage=PipelineStage.ENRICHMENT,
        error_type="TemporaryError",
        message="Retry later",
        retryable=True,
        retry_count=1,
        occurred_at=NOW,
        pipeline_version="enrichment-v1",
    )
    usage = ModelUsage(
        meeting_id=meeting.id,
        stage=PipelineStage.ENRICHMENT,
        provider="google",
        model="gemini-test",
        input_units=100,
        output_units=20,
        estimated_cost_usd=0.01,
        duration_seconds=2.5,
        occurred_at=NOW,
    )
    summary = PipelineRunSummary(
        stage=PipelineStage.ENRICHMENT,
        started_at=NOW,
        completed_at=NOW + timedelta(minutes=1),
        attempted=2,
        succeeded=1,
        failed=1,
        skipped=0,
        pipeline_version="enrichment-v1",
    )

    with TemporaryDirectory() as directory:
        path = Path(directory) / "repository.json"
        repository = LocalJsonRepository(path)
        assert isinstance(repository, Repository)
        repository_boundary: Repository = repository

        repository_boundary.upsert_meeting(meeting)
        repository_boundary.upsert_transcript(transcript)
        repository_boundary.upsert_meeting_topic(topic)
        aggregate_id = repository_boundary.upsert_topic_aggregate(aggregate)
        bucket_id = repository_boundary.upsert_date_bucket(bucket)
        repository_boundary.upsert_processing_failure(FailureId("failure-1"), failure)
        repository_boundary.upsert_model_usage(ModelUsageId("usage-1"), usage)
        repository_boundary.upsert_pipeline_run_summary(PipelineRunId("run-1"), summary)

        reopened = LocalJsonRepository(path)
        assert reopened.get_meeting(meeting.id) == meeting
        assert reopened.get_transcript(meeting.id) == transcript
        assert reopened.get_meeting_topic(topic.id) == topic
        assert reopened.get_topic_aggregate(aggregate_id) == aggregate
        assert reopened.get_date_bucket(bucket_id) == bucket
        assert reopened.get_processing_failure(FailureId("failure-1")) == failure
        assert reopened.get_model_usage(ModelUsageId("usage-1")) == usage
        assert reopened.get_pipeline_run_summary(PipelineRunId("run-1")) == summary

        document = deserialize_document(path.read_bytes())
        assert document.metadata.schema_version == 1
        assert document.metadata.repository_version == "1"


def test_duplicate_upserts_replace_by_stable_id_and_are_byte_deterministic() -> None:
    with TemporaryDirectory() as directory:
        path = Path(directory) / "repository.json"
        repository = LocalJsonRepository(path)
        original = make_meeting()
        replacement = original.model_copy(update={"title": "Updated meeting"})

        repository.upsert_meeting(original)
        repository.upsert_meeting(replacement)
        first_serialization = path.read_bytes()
        repository.upsert_meeting(replacement)

        assert repository.list_meetings() == (replacement,)
        assert path.read_bytes() == first_serialization
        assert not tuple(path.parent.glob("*.tmp"))


def test_meeting_topic_replacement_removes_only_stale_same_version_topics() -> None:
    with TemporaryDirectory() as directory:
        repository = LocalJsonRepository(Path(directory) / "repository.json")
        topic = make_topic()
        stale = topic.model_copy(update={"id": TopicId("topic-stale")})
        older = topic.model_copy(
            update={
                "id": TopicId("topic-older"),
                "classification_version": "classification-v0",
            }
        )
        replacement = topic.model_copy(
            update={
                "id": TopicId("topic-replacement"),
                "canonical_topic": "Tenant protections",
            }
        )
        repository.upsert_meeting_topic(stale)
        repository.upsert_meeting_topic(older)

        repository.replace_meeting_topics(
            MeetingId("meeting-1"),
            "classification-v1",
            (replacement,),
        )

        assert {item.id for item in repository.list_meeting_topics()} == {
            TopicId("topic-older"),
            TopicId("topic-replacement"),
        }
