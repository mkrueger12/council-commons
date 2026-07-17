from __future__ import annotations

from datetime import datetime  # noqa: TC003 - Pydantic resolves this at runtime.
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.civic_domain.models import MeetingId

NonEmptyText = Annotated[str, Field(min_length=1)]
MeetingIdentifier = Annotated[MeetingId, Field(min_length=1)]
NonNegativeInt = Annotated[int, Field(ge=0)]
NonNegativeFiniteFloat = Annotated[float, Field(ge=0.0, allow_inf_nan=False)]


class EventOutcome(StrEnum):
    STARTED = "started"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    RETRYING = "retrying"
    SKIPPED = "skipped"


class EventScope(StrEnum):
    MEETING = "meeting"
    SYSTEM = "system"


class ObservabilityEvent(BaseModel):
    """Common, versioned fields emitted by every pipeline event."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        str_strip_whitespace=True,
    )

    schema_version: Literal[1] = 1
    occurred_at: datetime
    outcome: EventOutcome
    pipeline_version: NonEmptyText
    duration_seconds: NonNegativeFiniteFloat | None = None
    retry_count: NonNegativeInt = 0
    validation_failure_count: NonNegativeInt = 0
    detail: NonEmptyText | None = None

    @model_validator(mode="after")
    def require_timezone(self) -> Self:
        if self.occurred_at.tzinfo is None or self.occurred_at.utcoffset() is None:
            msg = "occurred_at must be timezone-aware"
            raise ValueError(msg)
        return self


class MeetingEvent(ObservabilityEvent):
    """Base for events whose work is attributable to one stable meeting."""

    scope: Literal[EventScope.MEETING] = EventScope.MEETING
    meeting_id: MeetingIdentifier


class DiscoveryEvent(MeetingEvent):
    event_name: Literal["meeting.discovery"] = "meeting.discovery"
    source: NonEmptyText


class DownloadEvent(MeetingEvent):
    event_name: Literal["meeting.download"] = "meeting.download"
    source_url: NonEmptyText | None = None
    destination_uri: NonEmptyText | None = None
    bytes_downloaded: NonNegativeInt | None = None


class TranscriptionEvent(MeetingEvent):
    event_name: Literal["meeting.transcription"] = "meeting.transcription"
    provider: NonEmptyText
    model_version: NonEmptyText
    audio_minutes: NonNegativeFiniteFloat | None = None
    transcript_segment_count: NonNegativeInt | None = None
    estimated_cost_usd: NonNegativeFiniteFloat | None = None


class EnrichmentEvent(MeetingEvent):
    event_name: Literal["meeting.enrichment"] = "meeting.enrichment"
    model_version: NonEmptyText
    topic_count: NonNegativeInt | None = None
    input_tokens: NonNegativeInt | None = None
    output_tokens: NonNegativeInt | None = None
    estimated_cost_usd: NonNegativeFiniteFloat | None = None


class AggregationEvent(ObservabilityEvent):
    event_name: Literal["aggregation"] = "aggregation"
    scope: Literal[EventScope.SYSTEM] = EventScope.SYSTEM
    meeting_count: NonNegativeInt
    topic_count: NonNegativeInt


class SearchIndexEvent(MeetingEvent):
    event_name: Literal["meeting.search_index"] = "meeting.search_index"
    indexed_document_count: NonNegativeInt
    embedding_model_version: NonEmptyText | None = None
    input_tokens: NonNegativeInt | None = None
    estimated_cost_usd: NonNegativeFiniteFloat | None = None


class ModelCallEvent(ObservabilityEvent):
    event_name: Literal["model.call"] = "model.call"
    scope: EventScope
    meeting_id: MeetingIdentifier | None = None
    provider: NonEmptyText
    model_version: NonEmptyText
    operation: NonEmptyText
    input_tokens: NonNegativeInt
    output_tokens: NonNegativeInt
    cached_input_tokens: NonNegativeInt = 0
    estimated_cost_usd: NonNegativeFiniteFloat

    @model_validator(mode="after")
    def require_meeting_id_for_meeting_scope(self) -> Self:
        if self.scope is EventScope.MEETING and self.meeting_id is None:
            msg = "meeting-scoped model calls require meeting_id"
            raise ValueError(msg)
        if self.scope is EventScope.SYSTEM and self.meeting_id is not None:
            msg = "system-scoped model calls must not include meeting_id"
            raise ValueError(msg)
        return self


type PipelineEvent = (
    DiscoveryEvent
    | DownloadEvent
    | TranscriptionEvent
    | EnrichmentEvent
    | AggregationEvent
    | SearchIndexEvent
    | ModelCallEvent
)
