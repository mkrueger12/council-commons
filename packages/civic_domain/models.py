from __future__ import annotations

from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Annotated, NewType, Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

MeetingId = NewType("MeetingId", str)
TranscriptSegmentId = NewType("TranscriptSegmentId", str)
CityId = NewType("CityId", str)
TopicId = NewType("TopicId", str)
RecordingId = NewType("RecordingId", str)

NonEmptyText = Annotated[str, Field(min_length=1)]
UnitInterval = Annotated[float, Field(ge=0.0, le=1.0)]
NonNegativeFloat = Annotated[float, Field(ge=0.0)]
NonNegativeInt = Annotated[int, Field(ge=0)]


class DomainModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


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


class RelevanceType(StrEnum):
    DIRECT = "direct"
    RELATED = "related"


class SearchMatchReason(StrEnum):
    DIRECT = "direct_match"
    CANONICAL_TOPIC = "canonical_topic_match"
    RELATED_CONCEPT = "related_concept"
    TRANSCRIPT_KEYWORD = "transcript_keyword_match"


class TopicImportance(StrEnum):
    PRIMARY = "primary"
    SECONDARY = "secondary"


class ContentKind(StrEnum):
    SUBSTANTIVE = "substantive"
    PROCEDURAL = "procedural"


class PipelineStage(StrEnum):
    DISCOVERY = "discovery"
    METADATA = "metadata"
    DOWNLOAD = "download"
    TRANSCRIPTION = "transcription"
    ENRICHMENT = "enrichment"
    AGGREGATION = "aggregation"
    SEARCH_INDEXING = "search_indexing"


class ExternalIdentity(DomainModel):
    source: NonEmptyText
    kind: NonEmptyText
    value: NonEmptyText


class SourceAttribute(DomainModel):
    name: NonEmptyText
    value: str


class SourceProvenance(DomainModel):
    adapter: NonEmptyText
    source_identity: ExternalIdentity
    fetched_at: datetime
    content_sha256: NonEmptyText | None = None
    attributes: tuple[SourceAttribute, ...] = ()

    @model_validator(mode="after")
    def require_timezone(self) -> Self:
        if self.fetched_at.tzinfo is None:
            msg = "fetched_at must be timezone-aware"
            raise ValueError(msg)
        return self


class PipelineVersions(DomainModel):
    ingestion: NonEmptyText
    transcription: NonEmptyText | None = None
    enrichment: NonEmptyText | None = None
    aggregation: NonEmptyText | None = None
    attention: NonEmptyText | None = None
    embedding: NonEmptyText | None = None


class RecordingAsset(DomainModel):
    id: RecordingId
    source_url: HttpUrl
    stream_url: HttpUrl | None = None
    media_type: NonEmptyText | None = None
    duration_seconds: NonNegativeFloat | None = None
    content_sha256: NonEmptyText | None = None
    object_uri: NonEmptyText | None = None


class Meeting(DomainModel):
    id: MeetingId
    city_id: CityId
    city: NonEmptyText = "San Diego"
    state: NonEmptyText = "CA"
    governing_body: NonEmptyText
    title: NonEmptyText
    occurred_at: datetime
    source_url: HttpUrl
    recording_url: HttpUrl | None = None
    agenda_url: HttpUrl | None = None
    minutes_url: HttpUrl | None = None
    caption_url: HttpUrl | None = None
    processing_status: ProcessingStatus
    versions: PipelineVersions
    external_identities: tuple[ExternalIdentity, ...]
    recordings: tuple[RecordingAsset, ...] = ()
    provenance: tuple[SourceProvenance, ...] = ()
    first_seen_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def validate_meeting(self) -> Self:
        if self.occurred_at.tzinfo is None:
            msg = "occurred_at must be timezone-aware"
            raise ValueError(msg)
        if self.first_seen_at.tzinfo is None or self.updated_at.tzinfo is None:
            msg = "meeting audit timestamps must be timezone-aware"
            raise ValueError(msg)
        if not self.external_identities:
            msg = "a meeting requires at least one stable source identity"
            raise ValueError(msg)
        return self


class SpeakerReference(DomainModel):
    label: NonEmptyText
    source: NonEmptyText = "transcription"


class TranscriptSegment(DomainModel):
    id: TranscriptSegmentId
    sequence: NonNegativeInt
    start_seconds: NonNegativeFloat | None = None
    end_seconds: NonNegativeFloat | None = None
    speaker: SpeakerReference | None = None
    text: NonEmptyText
    confidence: UnitInterval | None = None

    @model_validator(mode="after")
    def validate_offsets(self) -> Self:
        if (
            self.start_seconds is not None
            and self.end_seconds is not None
            and self.end_seconds < self.start_seconds
        ):
            msg = "segment end must not precede start"
            raise ValueError(msg)
        return self


class Transcript(DomainModel):
    meeting_id: MeetingId
    recording_id: RecordingId
    language: NonEmptyText
    duration_seconds: NonNegativeFloat | None = None
    segments: tuple[TranscriptSegment, ...]
    provider: NonEmptyText
    model: NonEmptyText
    transcription_version: NonEmptyText
    source_content_sha256: NonEmptyText | None = None
    created_at: datetime

    @model_validator(mode="after")
    def validate_transcript(self) -> Self:
        sequences = [segment.sequence for segment in self.segments]
        if sequences != sorted(sequences) or len(sequences) != len(set(sequences)):
            msg = "transcript segments must have unique ascending sequence values"
            raise ValueError(msg)
        if self.created_at.tzinfo is None:
            msg = "created_at must be timezone-aware"
            raise ValueError(msg)
        return self


class TopicEvidence(DomainModel):
    transcript_segment_ids: tuple[TranscriptSegmentId, ...]
    start_seconds: NonNegativeFloat | None = None
    end_seconds: NonNegativeFloat | None = None
    excerpt: NonEmptyText
    relevance: RelevanceType
    confidence: UnitInterval | None = None

    @model_validator(mode="after")
    def validate_evidence(self) -> Self:
        if not self.transcript_segment_ids:
            msg = "topic evidence requires at least one transcript segment"
            raise ValueError(msg)
        if (
            self.start_seconds is not None
            and self.end_seconds is not None
            and self.end_seconds < self.start_seconds
        ):
            msg = "evidence end must not precede start"
            raise ValueError(msg)
        return self


class MeetingTopic(DomainModel):
    id: TopicId
    meeting_id: MeetingId
    canonical_topic: NonEmptyText
    description: NonEmptyText | None = None
    extracted_labels: tuple[NonEmptyText, ...]
    related_concepts: tuple[NonEmptyText, ...] = ()
    attention_score: NonNegativeFloat
    estimated_duration_seconds: NonNegativeFloat | None = None
    occurrence_count: NonNegativeInt
    evidence: tuple[TopicEvidence, ...]
    classification_version: NonEmptyText
    prompt_version: NonEmptyText
    model_version: NonEmptyText
    attention_version: NonEmptyText

    @model_validator(mode="after")
    def require_evidence(self) -> Self:
        if not self.extracted_labels:
            msg = "a meeting topic requires at least one extracted label"
            raise ValueError(msg)
        if not self.evidence:
            msg = "a meeting topic requires supporting evidence"
            raise ValueError(msg)
        if self.occurrence_count != len(self.evidence):
            msg = "occurrence_count must equal the number of distinct evidence spans"
            raise ValueError(msg)
        return self


class TopicAggregate(DomainModel):
    canonical_topic: NonEmptyText
    description: NonEmptyText | None = None
    start_date: date
    end_date: date
    total_attention: NonNegativeFloat
    total_duration_seconds: NonNegativeFloat | None = None
    meeting_count: NonNegativeInt
    meeting_topic_ids: tuple[TopicId, ...]
    aggregation_version: NonEmptyText


class DateBucket(DomainModel):
    canonical_topic: NonEmptyText
    bucket_start: date
    bucket_end: date
    total_attention: NonNegativeFloat
    meeting_count: NonNegativeInt


class SearchResult(DomainModel):
    meeting: Meeting
    topic: MeetingTopic
    reason: SearchMatchReason
    similarity: UnitInterval | None = None
    evidence: tuple[TopicEvidence, ...]


class ProcessingFailure(DomainModel):
    meeting_id: MeetingId | None = None
    stage: PipelineStage
    error_type: NonEmptyText
    message: NonEmptyText
    retryable: bool
    retry_count: NonNegativeInt = 0
    occurred_at: datetime
    pipeline_version: NonEmptyText


class ModelUsage(DomainModel):
    meeting_id: MeetingId | None = None
    stage: PipelineStage
    provider: NonEmptyText
    model: NonEmptyText
    operation: NonEmptyText = "unspecified"
    input_units: NonNegativeInt
    output_units: NonNegativeInt
    cached_input_units: NonNegativeInt = 0
    input_unit_name: NonEmptyText = "tokens"
    output_unit_name: NonEmptyText = "tokens"
    estimated_cost_usd: NonNegativeFloat
    duration_seconds: NonNegativeFloat
    occurred_at: datetime


class ProviderCallUsage(DomainModel):
    provider: NonEmptyText
    model: NonEmptyText
    operation: NonEmptyText
    input_units: NonNegativeInt
    output_units: NonNegativeInt = 0
    cached_input_units: NonNegativeInt = 0
    input_unit_name: NonEmptyText = "tokens"
    output_unit_name: NonEmptyText = "tokens"
    duration_seconds: NonNegativeFloat


class PipelineRunSummary(DomainModel):
    stage: PipelineStage
    started_at: datetime
    completed_at: datetime
    attempted: NonNegativeInt
    succeeded: NonNegativeInt
    failed: NonNegativeInt
    skipped: NonNegativeInt
    pipeline_version: NonEmptyText

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if self.succeeded + self.failed + self.skipped != self.attempted:
            msg = "run outcome counts must equal attempted count"
            raise ValueError(msg)
        if self.completed_at < self.started_at:
            msg = "pipeline run completion must follow its start"
            raise ValueError(msg)
        return self


def utc_now() -> datetime:
    return datetime.now(tz=UTC)
