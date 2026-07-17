from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from pydantic import HttpUrl

from packages.civic_domain.models import (
    CityId,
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
    TopicEvidence,
    TopicId,
    Transcript,
    TranscriptSegment,
    TranscriptSegmentId,
)
from packages.observability import ManualTopicErrorInput, OperationalMetricsCalculator
from packages.persistence import (
    FailureId,
    LocalJsonRepository,
    ModelUsageId,
    PipelineRunId,
    Repository,
)

if TYPE_CHECKING:
    from pathlib import Path

NOW = datetime(2026, 7, 16, 12, tzinfo=UTC)


def make_meeting(meeting_id: str, status: ProcessingStatus) -> Meeting:
    return Meeting(
        id=MeetingId(meeting_id),
        city_id=CityId("san-diego"),
        governing_body="San Diego City Council",
        title=f"Meeting {meeting_id}",
        occurred_at=NOW,
        source_url=HttpUrl(f"https://example.test/meetings/{meeting_id}"),
        recording_url=HttpUrl(f"https://example.test/recordings/{meeting_id}"),
        processing_status=status,
        versions=PipelineVersions(
            ingestion="ingestion-v1",
            transcription="transcription-v1",
            enrichment="enrichment-v1",
        ),
        external_identities=(ExternalIdentity(source="test", kind="meeting", value=meeting_id),),
        first_seen_at=NOW - timedelta(days=1),
        updated_at=NOW,
    )


def make_transcript(meeting_id: str) -> Transcript:
    return Transcript(
        meeting_id=MeetingId(meeting_id),
        recording_id=RecordingId(f"recording-{meeting_id}"),
        language="en-US",
        duration_seconds=120.0,
        segments=(
            TranscriptSegment(
                id=TranscriptSegmentId(f"segment-{meeting_id}"),
                sequence=0,
                start_seconds=0.0,
                end_seconds=30.0,
                text="The council discussed housing.",
            ),
        ),
        provider="test",
        model="test-model",
        transcription_version="transcription-v1",
        created_at=NOW,
    )


def make_topic(topic_id: str, *, timestamped: bool) -> MeetingTopic:
    return MeetingTopic(
        id=TopicId(topic_id),
        meeting_id=MeetingId("meeting-1"),
        canonical_topic=f"Topic {topic_id}",
        extracted_labels=(f"Label {topic_id}",),
        attention_score=3.0,
        estimated_duration_seconds=20.0,
        occurrence_count=1,
        evidence=(
            TopicEvidence(
                transcript_segment_ids=(TranscriptSegmentId("segment-meeting-1"),),
                start_seconds=10.0 if timestamped else None,
                end_seconds=20.0 if timestamped else None,
                excerpt="Supporting evidence.",
                relevance=RelevanceType.DIRECT,
            ),
        ),
        classification_version="enrichment-v1",
        prompt_version="prompt-v1",
        model_version="model-v1",
        attention_version="attention-v1",
    )


def add_usage(
    repository: Repository,
    usage_id: str,
    *,
    meeting_id: str,
    stage: PipelineStage,
    cost: float,
) -> None:
    repository.upsert_model_usage(
        ModelUsageId(usage_id),
        ModelUsage(
            meeting_id=MeetingId(meeting_id),
            stage=stage,
            provider="google",
            model="test-model",
            input_units=100,
            output_units=20,
            estimated_cost_usd=cost,
            duration_seconds=2.0,
            occurred_at=NOW,
        ),
    )


def test_operational_metrics_calculate_rates_costs_latency_and_coverage(tmp_path: Path) -> None:
    repository: Repository = LocalJsonRepository(tmp_path / "repository.json")
    repository.upsert_meeting(make_meeting("meeting-1", ProcessingStatus.AGGREGATED))
    repository.upsert_meeting(make_meeting("meeting-2", ProcessingStatus.TRANSCRIBED))
    repository.upsert_meeting(make_meeting("meeting-3", ProcessingStatus.DISCOVERED))
    repository.upsert_transcript(make_transcript("meeting-1"))
    repository.upsert_transcript(make_transcript("meeting-2"))
    repository.upsert_meeting_topic(make_topic("topic-1", timestamped=True))
    repository.upsert_meeting_topic(make_topic("topic-2", timestamped=False))

    add_usage(
        repository,
        "usage-t1",
        meeting_id="meeting-1",
        stage=PipelineStage.TRANSCRIPTION,
        cost=0.3,
    )
    add_usage(
        repository,
        "usage-t2",
        meeting_id="meeting-2",
        stage=PipelineStage.TRANSCRIPTION,
        cost=0.5,
    )
    add_usage(
        repository,
        "usage-e1",
        meeting_id="meeting-1",
        stage=PipelineStage.ENRICHMENT,
        cost=0.9,
    )
    add_usage(
        repository,
        "usage-e2",
        meeting_id="meeting-1",
        stage=PipelineStage.ENRICHMENT,
        cost=0.3,
    )
    repository.upsert_processing_failure(
        FailureId("failure-1"),
        ProcessingFailure(
            meeting_id=MeetingId("meeting-3"),
            stage=PipelineStage.DOWNLOAD,
            error_type="DownloadError",
            message="Timed out",
            retryable=True,
            retry_count=2,
            occurred_at=NOW,
            pipeline_version="ingestion-v1",
        ),
    )
    repository.upsert_pipeline_run_summary(
        PipelineRunId("run-1"),
        PipelineRunSummary(
            stage=PipelineStage.TRANSCRIPTION,
            started_at=NOW,
            completed_at=NOW + timedelta(minutes=1),
            attempted=2,
            succeeded=2,
            failed=0,
            skipped=0,
            pipeline_version="transcription-v1",
        ),
    )
    repository.upsert_pipeline_run_summary(
        PipelineRunId("run-2"),
        PipelineRunSummary(
            stage=PipelineStage.ENRICHMENT,
            started_at=NOW + timedelta(minutes=2),
            completed_at=NOW + timedelta(minutes=5),
            attempted=1,
            succeeded=1,
            failed=0,
            skipped=0,
            pipeline_version="enrichment-v1",
        ),
    )

    metrics = OperationalMetricsCalculator(repository).calculate(ManualTopicErrorInput(count=3))

    assert metrics.discovered_meeting_count == 3
    assert metrics.corpus_meeting_count == 1
    assert metrics.ingestion_success.rate == 2 / 3
    assert metrics.transcription_success.rate == 2 / 3
    assert metrics.enrichment_success.rate == 1 / 3
    assert metrics.transcription_cost.total_usd == Decimal("0.8")
    assert metrics.transcription_cost.average_per_meeting_usd == Decimal("0.4")
    assert metrics.enrichment_cost.total_usd == Decimal("1.2")
    assert metrics.enrichment_cost.average_per_meeting_usd == Decimal("1.2")
    assert metrics.failed_job_count == 1
    assert metrics.manually_identified_topic_error_count == 3
    assert metrics.evidence_coverage.rate == 1.0
    assert metrics.timestamp_coverage.rate == 0.5
    assert len(metrics.daily_processing_latency) == 1
    assert metrics.daily_processing_latency[0].run_count == 2
    assert metrics.daily_processing_latency[0].average_seconds == 120.0
    assert metrics.daily_processing_latency[0].maximum_seconds == 180.0


def test_empty_repository_uses_zero_for_all_zero_denominators(tmp_path: Path) -> None:
    repository: Repository = LocalJsonRepository(tmp_path / "repository.json")

    metrics = OperationalMetricsCalculator(repository).calculate(ManualTopicErrorInput(count=0))

    assert metrics.corpus_meeting_count == 0
    assert metrics.discovered_meeting_count == 0
    assert metrics.ingestion_success.rate == 0.0
    assert metrics.transcription_success.rate == 0.0
    assert metrics.enrichment_success.rate == 0.0
    assert metrics.evidence_coverage.rate == 0.0
    assert metrics.timestamp_coverage.rate == 0.0
    assert metrics.transcription_cost.average_per_meeting_usd == Decimal(0)
    assert metrics.enrichment_cost.average_per_meeting_usd == Decimal(0)
    assert metrics.daily_processing_latency == ()


def test_failure_stage_preserves_success_for_completed_upstream_stages(tmp_path: Path) -> None:
    repository: Repository = LocalJsonRepository(tmp_path / "repository.json")
    repository.upsert_meeting(make_meeting("meeting-1", ProcessingStatus.FAILED))
    repository.upsert_processing_failure(
        FailureId("failure-1"),
        ProcessingFailure(
            meeting_id=MeetingId("meeting-1"),
            stage=PipelineStage.ENRICHMENT,
            error_type="ModelError",
            message="Enrichment failed",
            retryable=True,
            retry_count=1,
            occurred_at=NOW,
            pipeline_version="enrichment-v1",
        ),
    )

    metrics = OperationalMetricsCalculator(repository).calculate(ManualTopicErrorInput(count=0))

    assert metrics.ingestion_success.rate == 1.0
    assert metrics.transcription_success.rate == 1.0
    assert metrics.enrichment_success.rate == 0.0
