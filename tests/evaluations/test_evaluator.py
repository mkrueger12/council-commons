from __future__ import annotations

from datetime import date

import pytest
from pydantic import HttpUrl, ValidationError

from evaluations import (
    AttentionRange,
    BenchmarkDimensions,
    BenchmarkExample,
    BenchmarkManifest,
    BenchmarkSourceProvenance,
    BenchmarkTranscriptSegment,
    BenchmarkTranscriptSpan,
    EvaluationError,
    EvaluationRun,
    ExpectedMajorTopic,
    ForbiddenTopic,
    ReviewerNotes,
    evaluate_run,
    evaluate_runs,
)
from evaluations.schemas import (
    BenchmarkCorpusKind,
    DurationBand,
    MeetingType,
    RecordingQuality,
    ReviewStatus,
)
from packages.civic_domain.models import ContentKind, RelevanceType, TopicImportance
from packages.enrichment.models import (
    EnrichedTopic,
    EnrichmentResult,
    PromptVersions,
    TopicEvidence,
)


def _benchmark() -> BenchmarkManifest:
    return BenchmarkManifest(
        benchmark_version="test-benchmark-v1",
        corpus_kind=BenchmarkCorpusKind.SYNTHETIC_DEVELOPMENT,
        satisfies_real_release_corpus=False,
        disclaimer="Synthetic test data, not the required real release corpus.",
        examples=(
            BenchmarkExample(
                meeting_id="synthetic-evaluator-meeting",
                provenance=BenchmarkSourceProvenance(
                    source_url=HttpUrl("https://evaluator.synthetic.test/meeting"),
                    source_label="Synthetic evaluator fixture",
                    corpus_kind=BenchmarkCorpusKind.SYNTHETIC_DEVELOPMENT,
                    attribution="Test authors",
                ),
                transcript_span=BenchmarkTranscriptSpan(
                    start_seconds=0.0,
                    end_seconds=50.0,
                    segments=(
                        _segment("procedure-open", 0, ContentKind.PROCEDURAL),
                        _segment("housing-1", 1, ContentKind.SUBSTANTIVE),
                        _segment("housing-2", 2, ContentKind.SUBSTANTIVE),
                        _segment("zoning-1", 3, ContentKind.SUBSTANTIVE),
                        _segment("procedure-close", 4, ContentKind.PROCEDURAL),
                    ),
                ),
                expected_major_topics=(
                    ExpectedMajorTopic(
                        canonical_topic="Housing affordability",
                        accepted_labels=("Affordable housing",),
                        expected_evidence_segment_ids=("housing-1", "housing-2"),
                        attention_range=AttentionRange(
                            minimum_duration_seconds=20.0,
                            maximum_duration_seconds=30.0,
                        ),
                        reviewer_notes="Sustained housing discussion.",
                    ),
                    ExpectedMajorTopic(
                        canonical_topic="Residential zoning",
                        accepted_labels=("Zoning reform",),
                        expected_evidence_segment_ids=("zoning-1",),
                        attention_range=AttentionRange(
                            minimum_duration_seconds=8.0,
                            maximum_duration_seconds=12.0,
                        ),
                        reviewer_notes="Distinct zoning discussion.",
                    ),
                ),
                forbidden_topics=(
                    ForbiddenTopic(
                        topic="Transit service",
                        aliases=("Public transit",),
                        reason="Passing mention only.",
                    ),
                ),
                reviewer_notes=ReviewerNotes(
                    status=ReviewStatus.SYNTHETIC_EXPECTATION,
                    reviewer="Test author",
                    reviewed_on=date(2026, 7, 16),
                    summary="Evaluator metric fixture.",
                ),
                dimensions=BenchmarkDimensions(
                    year=2026,
                    meeting_type=MeetingType.REGULAR,
                    duration=DurationBand.SHORT,
                    recording_quality=RecordingQuality.CLEAN,
                    includes_public_comment=False,
                    includes_procedural_content=True,
                    ambiguous_topic_boundaries=False,
                    related_but_distinct_topics=True,
                ),
            ),
        ),
    )


def _segment(
    segment_id: str,
    sequence: int,
    content_kind: ContentKind,
) -> BenchmarkTranscriptSegment:
    return BenchmarkTranscriptSegment(
        id=segment_id,
        sequence=sequence,
        start_seconds=float(sequence * 10),
        end_seconds=float((sequence + 1) * 10),
        speaker_label="Synthetic speaker",
        text=f"Synthetic text for {segment_id}.",
        content_kind=content_kind,
    )


def _topic(
    canonical_topic: str,
    extracted_labels: tuple[str, ...],
    segment_ids: tuple[str, ...],
    *,
    duration: float,
    version: str,
) -> EnrichedTopic:
    evidence = (
        TopicEvidence(
            transcript_segment_ids=segment_ids,
            start_seconds=0.0,
            end_seconds=duration,
            excerpt=f"Evidence for {canonical_topic}.",
            relevance=RelevanceType.DIRECT,
            importance=TopicImportance.PRIMARY,
            confidence=0.9,
            estimated_duration_seconds=duration,
        ),
    )
    return EnrichedTopic(
        id=f"topic-{canonical_topic.casefold().replace(' ', '-')}",
        meeting_id="synthetic-evaluator-meeting",
        canonical_topic=canonical_topic,
        description=f"Description of {canonical_topic}.",
        extracted_labels=extracted_labels,
        attention_score=duration,
        estimated_duration_seconds=duration,
        occurrence_count=1,
        primary_occurrence_count=1,
        secondary_occurrence_count=0,
        evidence=evidence,
        enrichment_version=version,
        model_version=f"model-{version}",
        attention_version="attention-v1",
    )


def _run(label: str, version: str, topics: tuple[EnrichedTopic, ...]) -> EvaluationRun:
    return EvaluationRun(
        label=label,
        results=(
            EnrichmentResult(
                meeting_id="synthetic-evaluator-meeting",
                transcript_fingerprint="fingerprint",
                cache_key=f"cache-{version}",
                enrichment_version=version,
                model_version=f"model-{version}",
                prompt_versions=PromptVersions(
                    topic_extraction=f"extract-{version}",
                    topic_normalization=f"normalize-{version}",
                    relevance_classification=f"relevance-{version}",
                    neutral_description=f"description-{version}",
                ),
                attention_version="attention-v1",
                topics=topics,
            ),
        ),
    )


def _baseline_run() -> EvaluationRun:
    return _run(
        "baseline",
        "enrichment-v1",
        (
            _topic(
                "Affordable housing",
                ("Affordable housing",),
                ("housing-1", "housing-2"),
                duration=25.0,
                version="enrichment-v1",
            ),
            _topic(
                "Residential zoning",
                ("Zoning reform",),
                ("zoning-1",),
                duration=100.0,
                version="enrichment-v1",
            ),
            _topic(
                "Transit service",
                ("Public transit",),
                ("procedure-close",),
                duration=10.0,
                version="enrichment-v1",
            ),
        ),
    )


def _candidate_run() -> EvaluationRun:
    return _run(
        "candidate",
        "enrichment-v2",
        (
            _topic(
                "Housing affordability",
                ("Affordable housing",),
                ("housing-1", "housing-2"),
                duration=25.0,
                version="enrichment-v2",
            ),
            _topic(
                "Residential zoning",
                ("Zoning reform",),
                ("zoning-1",),
                duration=10.0,
                version="enrichment-v2",
            ),
        ),
    )


def test_evaluator_reports_all_required_metrics() -> None:
    report = evaluate_run(_benchmark(), _baseline_run())

    assert report.metrics.major_topic_recall.rate == 1.0
    assert report.metrics.forbidden_topic_violations == 1
    assert report.metrics.evidence_coverage.rate == 1.0
    assert report.metrics.attention_range_accuracy.rate == 0.5
    assert report.metrics.procedural_exclusion.rate == 0.5
    assert report.metrics.normalization_fidelity.rate == 0.5
    assert report.forbidden_topic_violations[0].predicted_topic == "Transit service"


def test_report_comparison_tracks_versioned_metric_deltas_deterministically() -> None:
    suite = evaluate_runs(_benchmark(), (_baseline_run(), _candidate_run()))
    repeated = evaluate_runs(_benchmark(), (_baseline_run(), _candidate_run()))

    assert suite == repeated
    comparison = suite.comparisons[0]
    assert comparison.baseline_version.enrichment_version == "enrichment-v1"
    assert comparison.candidate_version.enrichment_version == "enrichment-v2"
    assert comparison.deltas.major_topic_recall == 0.0
    assert comparison.deltas.forbidden_topic_violations == -1
    assert comparison.deltas.evidence_coverage == 0.0
    assert comparison.deltas.attention_range_accuracy == 0.5
    assert comparison.deltas.procedural_exclusion == 0.5
    assert comparison.deltas.normalization_fidelity == 0.5


def test_unknown_result_meeting_is_rejected() -> None:
    result = _baseline_run().results[0].model_copy(update={"meeting_id": "not-in-benchmark"})
    run = EvaluationRun(label="unknown", results=(result,))

    with pytest.raises(EvaluationError, match="absent from the benchmark"):
        evaluate_run(_benchmark(), run)


def test_run_rejects_mixed_parent_and_topic_versions() -> None:
    result = _candidate_run().results[0]
    mismatched_topic = result.topics[0].model_copy(update={"model_version": "other-model"})
    mismatched_result = result.model_copy(update={"topics": (mismatched_topic, *result.topics[1:])})

    with pytest.raises(ValidationError, match="topic versions must match"):
        EvaluationRun(label="incoherent", results=(mismatched_result,))
