from __future__ import annotations

from datetime import date, datetime  # noqa: TC003 - Pydantic resolves these at runtime.
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from packages.civic_domain.models import (  # noqa: TC001 - Pydantic resolves these at runtime.
    ProcessingStatus,
    RelevanceType,
    SearchMatchReason,
)

NonEmptyText = Annotated[str, Field(min_length=1)]
NonNegativeInt = Annotated[int, Field(ge=0)]
NonNegativeFloat = Annotated[float, Field(ge=0.0, allow_inf_nan=False)]
UnitInterval = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class HealthResponse(ApiModel):
    status: Literal["ok"] = "ok"


class RankedTopicResponse(ApiModel):
    canonical_topic: NonEmptyText
    description: NonEmptyText | None = None
    total_attention: NonNegativeFloat
    total_duration_seconds: NonNegativeFloat | None = None
    meeting_count: NonNegativeInt


class TopicRankingResponse(ApiModel):
    corpus_limitation: NonEmptyText
    start_date: date
    end_date: date
    corpus_meeting_count: NonNegativeInt
    topics: Annotated[tuple[RankedTopicResponse, ...], Field(max_length=5)]


class EvidenceResponse(ApiModel):
    transcript_segment_ids: tuple[NonEmptyText, ...]
    excerpt: NonEmptyText
    start_seconds: NonNegativeFloat | None = None
    end_seconds: NonNegativeFloat | None = None
    relevance: RelevanceType
    confidence: UnitInterval | None = None
    source_url: HttpUrl
    recording_url: HttpUrl | None = None
    recording_timestamp_url: HttpUrl | None = None


class TopicMeetingResponse(ApiModel):
    meeting_id: NonEmptyText
    title: NonEmptyText
    occurred_at: datetime
    match_type: RelevanceType
    match_reasons: tuple[SearchMatchReason, ...]
    attention_score: NonNegativeFloat
    estimated_duration_seconds: NonNegativeFloat | None = None
    occurrence_count: NonNegativeInt
    extracted_labels: tuple[NonEmptyText, ...]
    source_url: HttpUrl
    recording_url: HttpUrl | None = None
    evidence: tuple[EvidenceResponse, ...]


class TopicDetailResponse(ApiModel):
    canonical_topic: NonEmptyText
    description: NonEmptyText | None = None
    total_attention: NonNegativeFloat
    total_duration_seconds: NonNegativeFloat | None = None
    meeting_count: NonNegativeInt
    start_date: date
    end_date: date
    meetings: tuple[TopicMeetingResponse, ...]


class SearchResultResponse(ApiModel):
    meeting_id: NonEmptyText
    topic_id: NonEmptyText
    canonical_topic: NonEmptyText
    title: NonEmptyText
    occurred_at: datetime
    match_type: RelevanceType
    primary_match_reason: SearchMatchReason
    match_reasons: Annotated[tuple[SearchMatchReason, ...], Field(min_length=1)]
    similarity: UnitInterval | None = None
    attention_score: NonNegativeFloat
    source_url: HttpUrl
    recording_url: HttpUrl | None = None
    evidence: Annotated[tuple[EvidenceResponse, ...], Field(min_length=1)]


class SearchResponse(ApiModel):
    query: NonEmptyText
    start_date: date | None = None
    end_date: date | None = None
    limit: Annotated[int, Field(ge=1, le=100)]
    total_matches: NonNegativeInt
    meeting_count: NonNegativeInt
    results: tuple[SearchResultResponse, ...]


class SpeakerResponse(ApiModel):
    label: NonEmptyText
    source: NonEmptyText


class TranscriptSegmentResponse(ApiModel):
    id: NonEmptyText
    sequence: NonNegativeInt
    start_seconds: NonNegativeFloat | None = None
    end_seconds: NonNegativeFloat | None = None
    speaker: SpeakerResponse | None = None
    text: NonEmptyText
    confidence: UnitInterval | None = None


class TranscriptResponse(ApiModel):
    language: NonEmptyText
    duration_seconds: NonNegativeFloat | None = None
    segments: tuple[TranscriptSegmentResponse, ...]


class MeetingTopicResponse(ApiModel):
    id: NonEmptyText
    canonical_topic: NonEmptyText
    description: NonEmptyText | None = None
    extracted_labels: tuple[NonEmptyText, ...]
    related_concepts: tuple[NonEmptyText, ...]
    attention_score: NonNegativeFloat
    estimated_duration_seconds: NonNegativeFloat | None = None
    occurrence_count: NonNegativeInt
    evidence: tuple[EvidenceResponse, ...]


class MeetingDetailResponse(ApiModel):
    id: NonEmptyText
    city: NonEmptyText
    state: NonEmptyText
    governing_body: NonEmptyText
    title: NonEmptyText
    occurred_at: datetime
    source_url: HttpUrl
    recording_url: HttpUrl | None = None
    agenda_url: HttpUrl | None = None
    minutes_url: HttpUrl | None = None
    processing_status: ProcessingStatus
    transcript: TranscriptResponse
    topics: tuple[MeetingTopicResponse, ...]


class RateMetricResponse(ApiModel):
    successful: NonNegativeInt
    total: NonNegativeInt
    rate: UnitInterval


class DailyProcessingLatencyResponse(ApiModel):
    processing_date: date
    run_count: NonNegativeInt
    average_seconds: NonNegativeFloat
    maximum_seconds: NonNegativeFloat


class StageCostMetricResponse(ApiModel):
    total_usd: Annotated[Decimal, Field(ge=Decimal(0), allow_inf_nan=False)]
    attributed_meeting_count: NonNegativeInt
    average_per_meeting_usd: Annotated[
        Decimal,
        Field(ge=Decimal(0), allow_inf_nan=False),
    ]


class OperationalMetricsResponse(ApiModel):
    corpus_meeting_count: NonNegativeInt
    discovered_meeting_count: NonNegativeInt
    ingestion_success: RateMetricResponse
    transcription_success: RateMetricResponse
    enrichment_success: RateMetricResponse
    daily_processing_latency: tuple[DailyProcessingLatencyResponse, ...]
    transcription_cost: StageCostMetricResponse
    enrichment_cost: StageCostMetricResponse
    failed_job_count: NonNegativeInt
    manually_identified_topic_error_count: NonNegativeInt
    evidence_coverage: RateMetricResponse
    timestamp_coverage: RateMetricResponse
