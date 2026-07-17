from __future__ import annotations

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.civic_domain.models import (  # noqa: TC001 - Pydantic resolves these at runtime.
    ContentKind,
    RelevanceType,
    TopicImportance,
)

NonEmptyText = Annotated[str, Field(min_length=1)]
NonNegativeFloat = Annotated[float, Field(ge=0.0)]
NonNegativeInt = Annotated[int, Field(ge=0)]
UnitInterval = Annotated[float, Field(ge=0.0, le=1.0)]


class EnrichmentModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class WindowSegment(EnrichmentModel):
    id: NonEmptyText
    sequence: NonNegativeInt
    start_seconds: NonNegativeFloat | None = None
    end_seconds: NonNegativeFloat | None = None
    speaker_label: NonEmptyText | None = None
    text: NonEmptyText

    @model_validator(mode="after")
    def validate_offsets(self) -> Self:
        if (
            self.start_seconds is not None
            and self.end_seconds is not None
            and self.end_seconds < self.start_seconds
        ):
            msg = "window segment end must not precede start"
            raise ValueError(msg)
        return self


class TranscriptWindow(EnrichmentModel):
    id: NonEmptyText
    ordinal: NonNegativeInt
    meeting_id: NonEmptyText
    segments: tuple[WindowSegment, ...]
    start_seconds: NonNegativeFloat | None = None
    end_seconds: NonNegativeFloat | None = None

    @model_validator(mode="after")
    def validate_segments(self) -> Self:
        if not self.segments:
            msg = "a transcript window requires at least one segment"
            raise ValueError(msg)
        sequences = [segment.sequence for segment in self.segments]
        if sequences != sorted(sequences) or len(sequences) != len(set(sequences)):
            msg = "window segments must have unique ascending sequence values"
            raise ValueError(msg)
        return self


class TopicExtractionInput(EnrichmentModel):
    window: TranscriptWindow


class TopicExtraction(EnrichmentModel):
    label: NonEmptyText
    importance: TopicImportance
    content_kind: ContentKind
    segment_ids: tuple[NonEmptyText, ...]
    confidence: UnitInterval | None = None
    related_concepts: tuple[NonEmptyText, ...] = ()

    @model_validator(mode="after")
    def validate_segment_ids(self) -> Self:
        if not self.segment_ids:
            msg = "an extracted topic requires at least one supporting segment"
            raise ValueError(msg)
        if len(self.segment_ids) != len(set(self.segment_ids)):
            msg = "extracted topic segment identifiers must be distinct"
            raise ValueError(msg)
        return self


class TopicExtractionOutput(EnrichmentModel):
    topics: tuple[TopicExtraction, ...] = ()


class TopicNormalizationInput(EnrichmentModel):
    extracted_labels: tuple[NonEmptyText, ...]

    @model_validator(mode="after")
    def validate_labels(self) -> Self:
        if not self.extracted_labels:
            msg = "normalization requires at least one extracted label"
            raise ValueError(msg)
        if len(self.extracted_labels) != len(set(self.extracted_labels)):
            msg = "normalization input labels must be distinct"
            raise ValueError(msg)
        return self


class NormalizedTopic(EnrichmentModel):
    canonical_topic: NonEmptyText
    extracted_labels: tuple[NonEmptyText, ...]
    related_concepts: tuple[NonEmptyText, ...] = ()

    @model_validator(mode="after")
    def validate_labels(self) -> Self:
        if not self.extracted_labels:
            msg = "a normalized topic requires at least one extracted label"
            raise ValueError(msg)
        if len(self.extracted_labels) != len(set(self.extracted_labels)):
            msg = "normalized topic labels must be distinct"
            raise ValueError(msg)
        return self


class TopicNormalizationOutput(EnrichmentModel):
    topics: tuple[NormalizedTopic, ...]

    @model_validator(mode="after")
    def validate_unique_canonical_topics(self) -> Self:
        canonical_topics = [topic.canonical_topic.casefold() for topic in self.topics]
        if len(canonical_topics) != len(set(canonical_topics)):
            msg = "canonical topics must be unique"
            raise ValueError(msg)
        return self


class RelevanceClassificationInput(EnrichmentModel):
    canonical_topic: NonEmptyText
    extracted_labels: tuple[NonEmptyText, ...]
    segment_ids: tuple[NonEmptyText, ...]
    excerpt: NonEmptyText
    related_concepts: tuple[NonEmptyText, ...] = ()


class RelevanceClassificationOutput(EnrichmentModel):
    relevance: RelevanceType
    confidence: UnitInterval | None = None


class RelevanceClassificationBatchInput(EnrichmentModel):
    inputs: tuple[RelevanceClassificationInput, ...]

    @model_validator(mode="after")
    def validate_inputs(self) -> Self:
        if not self.inputs:
            msg = "batch relevance classification requires at least one input"
            raise ValueError(msg)
        return self


class RelevanceClassificationBatchOutput(EnrichmentModel):
    outputs: tuple[RelevanceClassificationOutput, ...]


class NeutralDescriptionInput(EnrichmentModel):
    canonical_topic: NonEmptyText
    extracted_labels: tuple[NonEmptyText, ...]
    related_concepts: tuple[NonEmptyText, ...] = ()


class NeutralDescriptionOutput(EnrichmentModel):
    description: NonEmptyText


class NeutralDescriptionBatchInput(EnrichmentModel):
    inputs: tuple[NeutralDescriptionInput, ...]

    @model_validator(mode="after")
    def validate_inputs(self) -> Self:
        if not self.inputs:
            msg = "batch neutral description generation requires at least one input"
            raise ValueError(msg)
        return self


class NeutralDescriptionBatchOutput(EnrichmentModel):
    outputs: tuple[NeutralDescriptionOutput, ...]


class TopicEvidence(EnrichmentModel):
    transcript_segment_ids: tuple[NonEmptyText, ...]
    start_seconds: NonNegativeFloat | None = None
    end_seconds: NonNegativeFloat | None = None
    excerpt: NonEmptyText
    relevance: RelevanceType
    importance: TopicImportance
    confidence: UnitInterval | None = None
    estimated_duration_seconds: NonNegativeFloat

    @model_validator(mode="after")
    def validate_evidence(self) -> Self:
        if not self.transcript_segment_ids:
            msg = "topic evidence requires at least one transcript segment"
            raise ValueError(msg)
        if len(self.transcript_segment_ids) != len(set(self.transcript_segment_ids)):
            msg = "topic evidence segment identifiers must be distinct"
            raise ValueError(msg)
        if (
            self.start_seconds is not None
            and self.end_seconds is not None
            and self.end_seconds < self.start_seconds
        ):
            msg = "topic evidence end must not precede start"
            raise ValueError(msg)
        return self


class PromptVersions(EnrichmentModel):
    topic_extraction: NonEmptyText
    topic_normalization: NonEmptyText
    relevance_classification: NonEmptyText
    neutral_description: NonEmptyText


class EnrichedTopic(EnrichmentModel):
    id: NonEmptyText
    meeting_id: NonEmptyText
    canonical_topic: NonEmptyText
    description: NonEmptyText
    extracted_labels: tuple[NonEmptyText, ...]
    related_concepts: tuple[NonEmptyText, ...] = ()
    attention_score: NonNegativeFloat
    estimated_duration_seconds: NonNegativeFloat
    occurrence_count: NonNegativeInt
    primary_occurrence_count: NonNegativeInt
    secondary_occurrence_count: NonNegativeInt
    evidence: tuple[TopicEvidence, ...]
    enrichment_version: NonEmptyText
    model_version: NonEmptyText
    attention_version: NonEmptyText

    @model_validator(mode="after")
    def validate_topic(self) -> Self:
        if not self.extracted_labels:
            msg = "an enriched topic requires at least one extracted label"
            raise ValueError(msg)
        if not self.evidence:
            msg = "an enriched topic requires supporting evidence"
            raise ValueError(msg)
        if self.occurrence_count != len(self.evidence):
            msg = "occurrence count must equal the number of distinct evidence spans"
            raise ValueError(msg)
        if self.primary_occurrence_count + self.secondary_occurrence_count != len(self.evidence):
            msg = "importance counts must equal the number of distinct evidence spans"
            raise ValueError(msg)
        return self


class EnrichmentResult(EnrichmentModel):
    meeting_id: NonEmptyText
    transcript_fingerprint: NonEmptyText
    cache_key: NonEmptyText
    enrichment_version: NonEmptyText
    model_version: NonEmptyText
    prompt_versions: PromptVersions
    attention_version: NonEmptyText
    topics: tuple[EnrichedTopic, ...]
