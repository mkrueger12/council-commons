from __future__ import annotations

from datetime import date, datetime  # noqa: TC003 - Pydantic resolves these at runtime.
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

NonEmptyText = Annotated[str, Field(min_length=1)]
NonNegativeFloat = Annotated[float, Field(ge=0.0, allow_inf_nan=False)]
NonNegativeInt = Annotated[int, Field(ge=0)]
UnitInterval = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]


class UiModel(BaseModel):
    """Strict data accepted from the public read API by the UI."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class Relevance(StrEnum):
    DIRECT = "direct"
    RELATED = "related"


class MatchReason(StrEnum):
    DIRECT = "direct_match"
    CANONICAL_TOPIC = "canonical_topic_match"
    RELATED_CONCEPT = "related_concept"
    TRANSCRIPT_KEYWORD = "transcript_keyword_match"


class ProcessingStatus(StrEnum):
    DISCOVERED = "discovered"
    METADATA_FETCHED = "metadata_fetched"
    RECORDING_AVAILABLE = "recording_available"
    TRANSCRIPTION_PENDING = "transcription_pending"
    TRANSCRIBED = "transcribed"
    ENRICHMENT_PENDING = "enrichment_pending"
    ENRICHED = "enriched"
    AGGREGATED = "aggregated"
    FAILED = "failed"


class Evidence(UiModel):
    transcript_segment_ids: tuple[NonEmptyText, ...]
    excerpt: NonEmptyText
    start_seconds: NonNegativeFloat | None = None
    end_seconds: NonNegativeFloat | None = None
    relevance: Relevance
    confidence: UnitInterval | None = None
    source_url: HttpUrl
    recording_url: HttpUrl | None = None
    recording_timestamp_url: HttpUrl | None = None

    @model_validator(mode="after")
    def validate_offsets(self) -> Self:
        if (
            self.start_seconds is not None
            and self.end_seconds is not None
            and self.end_seconds < self.start_seconds
        ):
            msg = "evidence end must not precede start"
            raise ValueError(msg)
        return self


class TopicSummary(UiModel):
    canonical_topic: NonEmptyText
    description: NonEmptyText | None = None
    total_attention: NonNegativeFloat
    total_duration_seconds: NonNegativeFloat | None = None
    meeting_count: NonNegativeInt


class TopTopicsResponse(UiModel):
    corpus_limitation: NonEmptyText
    start_date: date
    end_date: date
    corpus_meeting_count: NonNegativeInt
    topics: Annotated[tuple[TopicSummary, ...], Field(max_length=5)]

    @model_validator(mode="after")
    def validate_window(self) -> Self:
        if self.end_date < self.start_date:
            msg = "topic response end_date must not precede start_date"
            raise ValueError(msg)
        return self


class TopicMeeting(UiModel):
    meeting_id: NonEmptyText
    title: NonEmptyText
    occurred_at: datetime
    match_type: Relevance
    match_reasons: tuple[MatchReason, ...]
    attention_score: NonNegativeFloat
    estimated_duration_seconds: NonNegativeFloat | None = None
    occurrence_count: NonNegativeInt
    extracted_labels: tuple[NonEmptyText, ...]
    source_url: HttpUrl
    recording_url: HttpUrl | None = None
    evidence: tuple[Evidence, ...]


class TopicDetailResponse(TopicSummary):
    start_date: date
    end_date: date
    meetings: tuple[TopicMeeting, ...]

    @model_validator(mode="after")
    def validate_detail(self) -> Self:
        if self.end_date < self.start_date:
            msg = "topic detail end_date must not precede start_date"
            raise ValueError(msg)
        direct_meeting_count = sum(
            meeting.match_type is Relevance.DIRECT for meeting in self.meetings
        )
        if self.meeting_count != direct_meeting_count:
            msg = "topic meeting_count must equal the number of direct meetings"
            raise ValueError(msg)
        return self


class Speaker(UiModel):
    label: NonEmptyText
    source: NonEmptyText


class TranscriptSegment(UiModel):
    id: NonEmptyText
    sequence: NonNegativeInt
    start_seconds: NonNegativeFloat | None = None
    end_seconds: NonNegativeFloat | None = None
    speaker: Speaker | None = None
    text: NonEmptyText
    confidence: UnitInterval | None = None

    @model_validator(mode="after")
    def validate_offsets(self) -> Self:
        if (
            self.start_seconds is not None
            and self.end_seconds is not None
            and self.end_seconds < self.start_seconds
        ):
            msg = "transcript segment end must not precede start"
            raise ValueError(msg)
        return self


class Transcript(UiModel):
    language: NonEmptyText
    duration_seconds: NonNegativeFloat | None = None
    segments: tuple[TranscriptSegment, ...]

    @model_validator(mode="after")
    def validate_segment_order(self) -> Self:
        sequences = tuple(segment.sequence for segment in self.segments)
        if sequences != tuple(sorted(sequences)) or len(sequences) != len(set(sequences)):
            msg = "transcript segments must have unique ascending sequence values"
            raise ValueError(msg)
        return self


class MeetingTopic(UiModel):
    id: NonEmptyText
    canonical_topic: NonEmptyText
    description: NonEmptyText | None = None
    extracted_labels: tuple[NonEmptyText, ...]
    related_concepts: tuple[NonEmptyText, ...]
    attention_score: NonNegativeFloat
    estimated_duration_seconds: NonNegativeFloat | None = None
    occurrence_count: NonNegativeInt
    evidence: tuple[Evidence, ...]


class MeetingDetailResponse(UiModel):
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
    transcript: Transcript
    topics: tuple[MeetingTopic, ...]


class SearchHit(UiModel):
    meeting_id: NonEmptyText
    topic_id: NonEmptyText
    canonical_topic: NonEmptyText
    title: NonEmptyText
    occurred_at: datetime
    match_type: Relevance
    primary_match_reason: MatchReason
    match_reasons: Annotated[tuple[MatchReason, ...], Field(min_length=1)]
    similarity: UnitInterval | None = None
    attention_score: NonNegativeFloat
    source_url: HttpUrl
    recording_url: HttpUrl | None = None
    evidence: Annotated[tuple[Evidence, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_reason(self) -> Self:
        if self.primary_match_reason not in self.match_reasons:
            msg = "primary search match reason must be included in match_reasons"
            raise ValueError(msg)
        related = self.primary_match_reason is MatchReason.RELATED_CONCEPT
        if related != (self.match_type is Relevance.RELATED):
            msg = "only related-concept search hits may be marked related"
            raise ValueError(msg)
        return self


class SearchResponse(UiModel):
    query: NonEmptyText
    start_date: date | None = None
    end_date: date | None = None
    limit: Annotated[int, Field(ge=1, le=100)]
    total_matches: NonNegativeInt
    meeting_count: NonNegativeInt
    results: tuple[SearchHit, ...]

    @model_validator(mode="after")
    def validate_response(self) -> Self:
        if (
            self.start_date is not None
            and self.end_date is not None
            and self.end_date < self.start_date
        ):
            msg = "search response end_date must not precede start_date"
            raise ValueError(msg)
        if self.total_matches < len(self.results):
            msg = "total_matches must include all returned results"
            raise ValueError(msg)
        if self.meeting_count > self.total_matches:
            msg = "meeting_count cannot exceed total_matches"
            raise ValueError(msg)
        return self
