from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.civic_domain.models import PipelineStage, ProcessingStatus

if TYPE_CHECKING:
    from packages.civic_domain.models import ModelUsage, PipelineRunSummary
    from packages.persistence import Repository

NonNegativeInt = Annotated[int, Field(ge=0)]
NonNegativeFiniteFloat = Annotated[float, Field(ge=0.0, allow_inf_nan=False)]
UnitInterval = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
NonNegativeDecimal = Annotated[Decimal, Field(ge=Decimal(0), allow_inf_nan=False)]

_INGESTED_STATUSES = frozenset(
    {
        ProcessingStatus.RECORDING_AVAILABLE,
        ProcessingStatus.TRANSCRIPTION_PENDING,
        ProcessingStatus.TRANSCRIBED,
        ProcessingStatus.ENRICHMENT_PENDING,
        ProcessingStatus.ENRICHED,
        ProcessingStatus.AGGREGATED,
    }
)
_ENRICHED_STATUSES = frozenset(
    {
        ProcessingStatus.ENRICHED,
        ProcessingStatus.AGGREGATED,
    }
)
_INGESTION_COMPLETED_FAILURE_STAGES = frozenset(
    {
        PipelineStage.TRANSCRIPTION,
        PipelineStage.ENRICHMENT,
        PipelineStage.AGGREGATION,
        PipelineStage.SEARCH_INDEXING,
    }
)
_TRANSCRIPTION_COMPLETED_FAILURE_STAGES = frozenset(
    {
        PipelineStage.ENRICHMENT,
        PipelineStage.AGGREGATION,
        PipelineStage.SEARCH_INDEXING,
    }
)
_ENRICHMENT_COMPLETED_FAILURE_STAGES = frozenset(
    {
        PipelineStage.AGGREGATION,
        PipelineStage.SEARCH_INDEXING,
    }
)
_ZERO = Decimal(0)


class MetricsModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class ManualTopicErrorInput(MetricsModel):
    count: NonNegativeInt


class RateMetric(MetricsModel):
    successful: NonNegativeInt
    total: NonNegativeInt
    rate: UnitInterval

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if self.successful > self.total:
            msg = "successful count must not exceed total count"
            raise ValueError(msg)
        return self

    @classmethod
    def from_counts(cls, successful: int, total: int) -> Self:
        rate = successful / total if total else 0.0
        return cls(successful=successful, total=total, rate=rate)


class DailyProcessingLatency(MetricsModel):
    processing_date: date
    run_count: NonNegativeInt
    average_seconds: NonNegativeFiniteFloat
    maximum_seconds: NonNegativeFiniteFloat


class StageCostMetric(MetricsModel):
    total_usd: NonNegativeDecimal
    attributed_meeting_count: NonNegativeInt
    average_per_meeting_usd: NonNegativeDecimal


class OperationalMetrics(MetricsModel):
    corpus_meeting_count: NonNegativeInt
    discovered_meeting_count: NonNegativeInt
    ingestion_success: RateMetric
    transcription_success: RateMetric
    enrichment_success: RateMetric
    daily_processing_latency: tuple[DailyProcessingLatency, ...]
    transcription_cost: StageCostMetric
    enrichment_cost: StageCostMetric
    failed_job_count: NonNegativeInt
    manually_identified_topic_error_count: NonNegativeInt
    evidence_coverage: RateMetric
    timestamp_coverage: RateMetric


class OperationalMetricsCalculator:
    """
    Calculate V1 operational metrics from one consistent Repository snapshot.

    The corpus is the set of meetings that reached enrichment. Evidence and timestamp
    coverage use meeting topics as the denominator; a topic has timestamp coverage when
    at least one supporting evidence span has a start timestamp.
    """

    def __init__(self, repository: Repository) -> None:
        self._repository = repository

    def calculate(self, manual_topic_errors: ManualTopicErrorInput) -> OperationalMetrics:
        meetings = self._repository.list_meetings()
        transcripts = self._repository.list_transcripts()
        enrichment_versions = {
            meeting.id: meeting.versions.enrichment
            for meeting in meetings
            if meeting.versions.enrichment is not None
        }
        topics = tuple(
            topic
            for topic in self._repository.list_meeting_topics()
            if enrichment_versions.get(topic.meeting_id) == topic.classification_version
        )
        failures = self._repository.list_processing_failures()
        usages = self._repository.list_model_usage()
        runs = self._repository.list_pipeline_run_summaries()

        meeting_ids = {str(meeting.id) for meeting in meetings}
        transcript_meeting_ids = {
            str(transcript.meeting_id)
            for transcript in transcripts
            if str(transcript.meeting_id) in meeting_ids
        }
        topic_meeting_ids = {
            str(topic.meeting_id) for topic in topics if str(topic.meeting_id) in meeting_ids
        }
        ingested_meeting_ids = {
            str(meeting.id)
            for meeting in meetings
            if meeting.processing_status in _INGESTED_STATUSES
        }
        ingested_meeting_ids.update(transcript_meeting_ids)
        ingested_meeting_ids.update(topic_meeting_ids)
        enriched_meeting_ids = {
            str(meeting.id)
            for meeting in meetings
            if meeting.processing_status in _ENRICHED_STATUSES
        }
        enriched_meeting_ids.update(topic_meeting_ids)
        for failure in failures:
            if failure.meeting_id is None or str(failure.meeting_id) not in meeting_ids:
                continue
            meeting_id = str(failure.meeting_id)
            if failure.stage in _INGESTION_COMPLETED_FAILURE_STAGES:
                ingested_meeting_ids.add(meeting_id)
            if failure.stage in _TRANSCRIPTION_COMPLETED_FAILURE_STAGES:
                transcript_meeting_ids.add(meeting_id)
            if failure.stage in _ENRICHMENT_COMPLETED_FAILURE_STAGES:
                enriched_meeting_ids.add(meeting_id)

        topic_count = len(topics)
        topics_with_evidence = sum(bool(topic.evidence) for topic in topics)
        topics_with_timestamps = sum(
            any(evidence.start_seconds is not None for evidence in topic.evidence)
            for topic in topics
        )
        discovered_count = len(meetings)

        return OperationalMetrics(
            corpus_meeting_count=len(enriched_meeting_ids),
            discovered_meeting_count=discovered_count,
            ingestion_success=RateMetric.from_counts(len(ingested_meeting_ids), discovered_count),
            transcription_success=RateMetric.from_counts(
                len(transcript_meeting_ids), discovered_count
            ),
            enrichment_success=RateMetric.from_counts(len(enriched_meeting_ids), discovered_count),
            daily_processing_latency=_daily_latencies(runs),
            transcription_cost=_stage_cost(usages, PipelineStage.TRANSCRIPTION),
            enrichment_cost=_stage_cost(usages, PipelineStage.ENRICHMENT),
            failed_job_count=len(failures),
            manually_identified_topic_error_count=manual_topic_errors.count,
            evidence_coverage=RateMetric.from_counts(topics_with_evidence, topic_count),
            timestamp_coverage=RateMetric.from_counts(topics_with_timestamps, topic_count),
        )


def calculate_operational_metrics(
    repository: Repository,
    *,
    manual_topic_errors: ManualTopicErrorInput,
) -> OperationalMetrics:
    return OperationalMetricsCalculator(repository).calculate(manual_topic_errors)


def _daily_latencies(
    runs: tuple[PipelineRunSummary, ...],
) -> tuple[DailyProcessingLatency, ...]:
    durations_by_date: dict[date, list[float]] = defaultdict(list)
    for run in runs:
        completed_at = run.completed_at
        processing_date = (
            completed_at.astimezone(UTC).date()
            if completed_at.tzinfo is not None and completed_at.utcoffset() is not None
            else completed_at.date()
        )
        durations_by_date[processing_date].append(
            (run.completed_at - run.started_at).total_seconds()
        )
    return tuple(
        DailyProcessingLatency(
            processing_date=processing_date,
            run_count=len(durations),
            average_seconds=sum(durations) / len(durations),
            maximum_seconds=max(durations),
        )
        for processing_date, durations in sorted(durations_by_date.items())
    )


def _stage_cost(usages: tuple[ModelUsage, ...], stage: PipelineStage) -> StageCostMetric:
    matching = tuple(usage for usage in usages if usage.stage is stage)
    total = sum((Decimal(str(usage.estimated_cost_usd)) for usage in matching), start=_ZERO)
    attributed_meetings = {
        str(usage.meeting_id) for usage in matching if usage.meeting_id is not None
    }
    count = len(attributed_meetings)
    average = total / Decimal(count) if count else _ZERO
    return StageCostMetric(
        total_usd=total,
        attributed_meeting_count=count,
        average_per_meeting_usd=average,
    )
