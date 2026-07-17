from __future__ import annotations

import math
import re
from datetime import date  # noqa: TC003 - Pydantic resolves boundary annotations at runtime.
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from packages.civic_domain.models import ContentKind
from packages.enrichment.models import (  # noqa: TC001 - Pydantic resolves these at runtime.
    EnrichmentResult,
    PromptVersions,
)

NonEmptyText = Annotated[str, Field(min_length=1)]
BenchmarkMeetingId = Annotated[
    str,
    Field(min_length=1, max_length=160, pattern=r"^[a-z0-9][a-z0-9._:-]*$"),
]
BenchmarkSegmentId = Annotated[
    str,
    Field(min_length=1, max_length=160, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:-]*$"),
]
NonNegativeFloat = Annotated[float, Field(ge=0.0, allow_inf_nan=False)]


class EvaluationModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        str_strip_whitespace=True,
    )


class BenchmarkCorpusKind(StrEnum):
    SYNTHETIC_DEVELOPMENT = "synthetic_development"
    REVIEWED_REAL = "reviewed_real"


class MeetingType(StrEnum):
    REGULAR = "regular"
    SPECIAL = "special"
    BUDGET_HEARING = "budget_hearing"


class DurationBand(StrEnum):
    SHORT = "short"
    MEDIUM = "medium"
    LONG = "long"


class RecordingQuality(StrEnum):
    CLEAN = "clean"
    MIXED = "mixed"
    DEGRADED = "degraded"


class ReviewStatus(StrEnum):
    SYNTHETIC_EXPECTATION = "synthetic_expectation"
    HUMAN_REVIEWED = "human_reviewed"


class BenchmarkSourceProvenance(EvaluationModel):
    source_url: HttpUrl
    source_label: NonEmptyText
    corpus_kind: BenchmarkCorpusKind
    attribution: NonEmptyText

    @model_validator(mode="after")
    def validate_synthetic_url(self) -> Self:
        if self.corpus_kind is BenchmarkCorpusKind.SYNTHETIC_DEVELOPMENT and not (
            self.source_url.host or ""
        ).endswith(".test"):
            msg = "synthetic benchmark sources must use a reserved .test URL"
            raise ValueError(msg)
        return self


class BenchmarkTranscriptSegment(EvaluationModel):
    id: BenchmarkSegmentId
    sequence: Annotated[int, Field(ge=0)]
    start_seconds: NonNegativeFloat
    end_seconds: NonNegativeFloat
    speaker_label: NonEmptyText | None = None
    text: NonEmptyText
    content_kind: ContentKind

    @model_validator(mode="after")
    def validate_offsets(self) -> Self:
        if self.end_seconds <= self.start_seconds:
            msg = "benchmark segment end must be greater than its start"
            raise ValueError(msg)
        return self


class BenchmarkTranscriptSpan(EvaluationModel):
    start_seconds: NonNegativeFloat
    end_seconds: NonNegativeFloat
    segments: Annotated[tuple[BenchmarkTranscriptSegment, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_span(self) -> Self:
        if self.end_seconds <= self.start_seconds:
            msg = "benchmark transcript span end must be greater than its start"
            raise ValueError(msg)
        sequences = tuple(segment.sequence for segment in self.segments)
        if sequences != tuple(sorted(sequences)) or len(sequences) != len(set(sequences)):
            msg = "benchmark transcript segments must have unique ascending sequences"
            raise ValueError(msg)
        segment_ids = tuple(segment.id for segment in self.segments)
        if len(segment_ids) != len(set(segment_ids)):
            msg = "benchmark transcript segment identifiers must be unique"
            raise ValueError(msg)
        if any(
            segment.start_seconds < self.start_seconds or segment.end_seconds > self.end_seconds
            for segment in self.segments
        ):
            msg = "benchmark transcript segments must be contained by their span"
            raise ValueError(msg)
        return self


class AttentionRange(EvaluationModel):
    minimum_duration_seconds: NonNegativeFloat
    maximum_duration_seconds: NonNegativeFloat
    minimum_attention_score: NonNegativeFloat | None = None
    maximum_attention_score: NonNegativeFloat | None = None

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        if self.maximum_duration_seconds < self.minimum_duration_seconds:
            msg = "maximum attention duration must not be below its minimum"
            raise ValueError(msg)
        score_bounds = (self.minimum_attention_score, self.maximum_attention_score)
        if (score_bounds[0] is None) != (score_bounds[1] is None):
            msg = "attention score bounds must be provided together"
            raise ValueError(msg)
        if (
            score_bounds[0] is not None
            and score_bounds[1] is not None
            and score_bounds[1] < score_bounds[0]
        ):
            msg = "maximum attention score must not be below its minimum"
            raise ValueError(msg)
        return self


class ExpectedMajorTopic(EvaluationModel):
    canonical_topic: NonEmptyText
    accepted_labels: tuple[NonEmptyText, ...] = ()
    expected_evidence_segment_ids: Annotated[tuple[BenchmarkSegmentId, ...], Field(min_length=1)]
    attention_range: AttentionRange
    reviewer_notes: NonEmptyText

    @model_validator(mode="after")
    def validate_topic(self) -> Self:
        labels = (self.canonical_topic, *self.accepted_labels)
        normalized = tuple(normalize_topic_label(label) for label in labels)
        if len(normalized) != len(set(normalized)):
            msg = "expected topic labels must be unique after normalization"
            raise ValueError(msg)
        if len(self.expected_evidence_segment_ids) != len(set(self.expected_evidence_segment_ids)):
            msg = "expected evidence segment identifiers must be unique"
            raise ValueError(msg)
        return self


class ForbiddenTopic(EvaluationModel):
    topic: NonEmptyText
    aliases: tuple[NonEmptyText, ...] = ()
    reason: NonEmptyText

    @model_validator(mode="after")
    def validate_labels(self) -> Self:
        normalized = tuple(normalize_topic_label(label) for label in (self.topic, *self.aliases))
        if len(normalized) != len(set(normalized)):
            msg = "forbidden topic labels must be unique after normalization"
            raise ValueError(msg)
        return self


class ReviewerNotes(EvaluationModel):
    status: ReviewStatus
    reviewer: NonEmptyText
    reviewed_on: date | None = None
    summary: NonEmptyText
    boundary_notes: NonEmptyText | None = None


class BenchmarkDimensions(EvaluationModel):
    year: Annotated[int, Field(ge=1900, le=2100)]
    meeting_type: MeetingType
    duration: DurationBand
    recording_quality: RecordingQuality
    includes_public_comment: bool
    includes_procedural_content: bool
    ambiguous_topic_boundaries: bool
    related_but_distinct_topics: bool


class BenchmarkExample(EvaluationModel):
    meeting_id: BenchmarkMeetingId
    provenance: BenchmarkSourceProvenance
    transcript_span: BenchmarkTranscriptSpan
    expected_major_topics: Annotated[tuple[ExpectedMajorTopic, ...], Field(min_length=1)]
    forbidden_topics: tuple[ForbiddenTopic, ...] = ()
    reviewer_notes: ReviewerNotes
    dimensions: BenchmarkDimensions

    @model_validator(mode="after")
    def validate_expectations(self) -> Self:
        segment_by_id = {segment.id: segment for segment in self.transcript_span.segments}
        for topic in self.expected_major_topics:
            unknown_ids = set(topic.expected_evidence_segment_ids) - segment_by_id.keys()
            if unknown_ids:
                msg = (
                    f"expected topic {topic.canonical_topic!r} cites unknown segments: "
                    f"{', '.join(sorted(unknown_ids))}"
                )
                raise ValueError(msg)
            procedural_ids = tuple(
                segment_id
                for segment_id in topic.expected_evidence_segment_ids
                if segment_by_id[segment_id].content_kind is ContentKind.PROCEDURAL
            )
            if procedural_ids:
                msg = (
                    f"expected topic {topic.canonical_topic!r} cites procedural segments: "
                    f"{', '.join(procedural_ids)}"
                )
                raise ValueError(msg)

        expected_keys = {
            normalize_topic_label(label)
            for topic in self.expected_major_topics
            for label in (topic.canonical_topic, *topic.accepted_labels)
        }
        expected_label_count = sum(
            len((topic.canonical_topic, *topic.accepted_labels))
            for topic in self.expected_major_topics
        )
        if len(expected_keys) != expected_label_count:
            msg = "major topic labels must not overlap across expected topics"
            raise ValueError(msg)
        forbidden_keys = {
            normalize_topic_label(label)
            for topic in self.forbidden_topics
            for label in (topic.topic, *topic.aliases)
        }
        overlap = expected_keys.intersection(forbidden_keys)
        if overlap:
            msg = f"major and forbidden topic labels overlap: {', '.join(sorted(overlap))}"
            raise ValueError(msg)
        return self


class BenchmarkManifest(EvaluationModel):
    format: Literal["council-commons-enrichment-benchmark"] = "council-commons-enrichment-benchmark"
    schema_version: Literal[1] = 1
    benchmark_version: NonEmptyText
    corpus_kind: BenchmarkCorpusKind
    satisfies_real_release_corpus: bool
    disclaimer: NonEmptyText
    examples: Annotated[tuple[BenchmarkExample, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        meeting_ids = tuple(example.meeting_id for example in self.examples)
        if len(meeting_ids) != len(set(meeting_ids)):
            msg = "benchmark meeting identifiers must be unique"
            raise ValueError(msg)
        if any(example.provenance.corpus_kind is not self.corpus_kind for example in self.examples):
            msg = "benchmark example provenance must match the manifest corpus kind"
            raise ValueError(msg)
        if self.corpus_kind is BenchmarkCorpusKind.SYNTHETIC_DEVELOPMENT:
            if self.satisfies_real_release_corpus:
                msg = "synthetic development fixtures cannot satisfy the real release corpus"
                raise ValueError(msg)
            if any(
                example.reviewer_notes.status is not ReviewStatus.SYNTHETIC_EXPECTATION
                for example in self.examples
            ):
                msg = "synthetic development fixtures must use synthetic review status"
                raise ValueError(msg)
            required_words = ("synthetic", "not", "release corpus")
            disclaimer = self.disclaimer.casefold()
            if not all(word in disclaimer for word in required_words):
                msg = "synthetic benchmark disclaimer must state it is not the release corpus"
                raise ValueError(msg)
        elif any(
            example.reviewer_notes.status is not ReviewStatus.HUMAN_REVIEWED
            for example in self.examples
        ):
            msg = "reviewed real benchmark fixtures must use human-reviewed status"
            raise ValueError(msg)
        return self


class EvaluationVersionIdentity(EvaluationModel):
    enrichment_version: NonEmptyText
    model_version: NonEmptyText
    prompt_versions: PromptVersions
    attention_version: NonEmptyText


class EvaluationRun(EvaluationModel):
    label: NonEmptyText
    results: Annotated[tuple[EnrichmentResult, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_results(self) -> Self:
        meeting_ids = tuple(result.meeting_id for result in self.results)
        if len(meeting_ids) != len(set(meeting_ids)):
            msg = "evaluation run meeting identifiers must be unique"
            raise ValueError(msg)
        identities = {_result_identity(result) for result in self.results}
        if len(identities) != 1:
            msg = (
                "an evaluation run must contain one pipeline, prompt, model, and attention version"
            )
            raise ValueError(msg)
        if any(
            topic.enrichment_version != result.enrichment_version
            or topic.model_version != result.model_version
            or topic.attention_version != result.attention_version
            for result in self.results
            for topic in result.topics
        ):
            msg = "enriched topic versions must match their enclosing evaluation result"
            raise ValueError(msg)
        return self

    @property
    def version_identity(self) -> EvaluationVersionIdentity:
        first = self.results[0]
        return EvaluationVersionIdentity(
            enrichment_version=first.enrichment_version,
            model_version=first.model_version,
            prompt_versions=first.prompt_versions,
            attention_version=first.attention_version,
        )


class RateMetric(EvaluationModel):
    numerator: Annotated[int, Field(ge=0)]
    denominator: Annotated[int, Field(ge=0)]
    rate: Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)] | None

    @model_validator(mode="after")
    def validate_rate(self) -> Self:
        if self.numerator > self.denominator:
            msg = "metric numerator must not exceed its denominator"
            raise ValueError(msg)
        expected_rate = None if self.denominator == 0 else self.numerator / self.denominator
        if expected_rate is None:
            if self.rate is not None:
                msg = "a metric with no observations must have a null rate"
                raise ValueError(msg)
        elif self.rate is None or not math.isclose(self.rate, expected_rate):
            msg = "metric rate must equal numerator divided by denominator"
            raise ValueError(msg)
        return self


class ForbiddenTopicViolation(EvaluationModel):
    meeting_id: BenchmarkMeetingId
    forbidden_topic: NonEmptyText
    predicted_topic: NonEmptyText


class EvaluationMetrics(EvaluationModel):
    major_topic_recall: RateMetric
    forbidden_topic_violations: Annotated[int, Field(ge=0)]
    evidence_coverage: RateMetric
    attention_range_accuracy: RateMetric
    procedural_exclusion: RateMetric
    normalization_fidelity: RateMetric


class MeetingEvaluation(EvaluationModel):
    meeting_id: BenchmarkMeetingId
    result_missing: bool
    metrics: EvaluationMetrics
    forbidden_topic_violations: tuple[ForbiddenTopicViolation, ...]


class EvaluationReport(EvaluationModel):
    label: NonEmptyText
    benchmark_version: NonEmptyText
    corpus_kind: BenchmarkCorpusKind
    satisfies_real_release_corpus: bool
    version_identity: EvaluationVersionIdentity
    metrics: EvaluationMetrics
    meetings: tuple[MeetingEvaluation, ...]
    forbidden_topic_violations: tuple[ForbiddenTopicViolation, ...]


class EvaluationMetricDeltas(EvaluationModel):
    major_topic_recall: float | None
    forbidden_topic_violations: int
    evidence_coverage: float | None
    attention_range_accuracy: float | None
    procedural_exclusion: float | None
    normalization_fidelity: float | None


class EvaluationComparison(EvaluationModel):
    baseline_label: NonEmptyText
    candidate_label: NonEmptyText
    baseline_version: EvaluationVersionIdentity
    candidate_version: EvaluationVersionIdentity
    deltas: EvaluationMetricDeltas


class EvaluationSuiteReport(EvaluationModel):
    format: Literal["council-commons-evaluation-report"] = "council-commons-evaluation-report"
    schema_version: Literal[1] = 1
    benchmark_version: NonEmptyText
    reports: Annotated[tuple[EvaluationReport, ...], Field(min_length=1)]
    comparisons: tuple[EvaluationComparison, ...]


def _result_identity(result: EnrichmentResult) -> tuple[str, ...]:
    return (
        result.enrichment_version,
        result.model_version,
        result.prompt_versions.topic_extraction,
        result.prompt_versions.topic_normalization,
        result.prompt_versions.relevance_classification,
        result.prompt_versions.neutral_description,
        result.attention_version,
    )


def normalize_topic_label(label: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", label.casefold()).split())
