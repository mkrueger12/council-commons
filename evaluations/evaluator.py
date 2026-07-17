from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from evaluations.schemas import (
    BenchmarkExample,
    BenchmarkManifest,
    EvaluationComparison,
    EvaluationMetricDeltas,
    EvaluationMetrics,
    EvaluationReport,
    EvaluationRun,
    EvaluationSuiteReport,
    ExpectedMajorTopic,
    ForbiddenTopicViolation,
    MeetingEvaluation,
    RateMetric,
    normalize_topic_label,
)
from packages.civic_domain.models import ContentKind

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from pathlib import Path

    from packages.enrichment.models import EnrichedTopic, EnrichmentResult


class EvaluationError(ValueError):
    """Raised when evaluation inputs cannot be compared deterministically."""


@dataclass(frozen=True, slots=True)
class _TopicMatch:
    expected: ExpectedMajorTopic
    actual: EnrichedTopic


def load_benchmark_manifest(path: Path) -> BenchmarkManifest:
    return BenchmarkManifest.model_validate_json(path.read_bytes())


def load_evaluation_run(path: Path) -> EvaluationRun:
    return EvaluationRun.model_validate_json(path.read_bytes())


def evaluate_runs(
    manifest: BenchmarkManifest,
    runs: Sequence[EvaluationRun],
) -> EvaluationSuiteReport:
    if not runs:
        msg = "at least one evaluation run is required"
        raise EvaluationError(msg)
    labels = tuple(run.label for run in runs)
    if len(labels) != len(set(labels)):
        msg = "evaluation run labels must be unique"
        raise EvaluationError(msg)

    reports = tuple(evaluate_run(manifest, run) for run in runs)
    baseline = reports[0]
    comparisons = tuple(_compare_reports(baseline, candidate) for candidate in reports[1:])
    return EvaluationSuiteReport(
        benchmark_version=manifest.benchmark_version,
        reports=reports,
        comparisons=comparisons,
    )


def evaluate_run(manifest: BenchmarkManifest, run: EvaluationRun) -> EvaluationReport:
    examples_by_id = {example.meeting_id: example for example in manifest.examples}
    results_by_id = {result.meeting_id: result for result in run.results}
    unknown_meeting_ids = set(results_by_id) - examples_by_id.keys()
    if unknown_meeting_ids:
        msg = (
            "evaluation results contain meetings absent from the benchmark: "
            f"{', '.join(sorted(unknown_meeting_ids))}"
        )
        raise EvaluationError(msg)

    meetings = tuple(
        _evaluate_meeting(example, results_by_id.get(example.meeting_id))
        for example in manifest.examples
    )
    violations = tuple(
        violation for meeting in meetings for violation in meeting.forbidden_topic_violations
    )
    return EvaluationReport(
        label=run.label,
        benchmark_version=manifest.benchmark_version,
        corpus_kind=manifest.corpus_kind,
        satisfies_real_release_corpus=manifest.satisfies_real_release_corpus,
        version_identity=run.version_identity,
        metrics=_aggregate_metrics(tuple(meeting.metrics for meeting in meetings)),
        meetings=meetings,
        forbidden_topic_violations=violations,
    )


def _evaluate_meeting(
    example: BenchmarkExample,
    result: EnrichmentResult | None,
) -> MeetingEvaluation:
    topics = result.topics if result is not None else ()
    matches = _match_topics(example.expected_major_topics, topics)
    violations = _forbidden_violations(example, topics)

    expected_evidence_count = sum(
        len(topic.expected_evidence_segment_ids) for topic in example.expected_major_topics
    )
    covered_evidence_count = sum(_covered_evidence_count(match) for match in matches)

    procedural_ids = {
        segment.id
        for segment in example.transcript_span.segments
        if segment.content_kind is ContentKind.PROCEDURAL
    }
    cited_ids = {
        segment_id
        for topic in topics
        for evidence in topic.evidence
        for segment_id in evidence.transcript_segment_ids
    }
    excluded_procedural_count = len(procedural_ids - cited_ids)

    canonical_count = sum(
        normalize_topic_label(match.actual.canonical_topic)
        == normalize_topic_label(match.expected.canonical_topic)
        for match in matches
    )
    attention_count = sum(_attention_in_range(match) for match in matches)
    metrics = EvaluationMetrics(
        major_topic_recall=_rate(len(matches), len(example.expected_major_topics)),
        forbidden_topic_violations=len(violations),
        evidence_coverage=_rate(covered_evidence_count, expected_evidence_count),
        attention_range_accuracy=_rate(attention_count, len(matches)),
        procedural_exclusion=_rate(excluded_procedural_count, len(procedural_ids)),
        normalization_fidelity=_rate(canonical_count, len(matches)),
    )
    return MeetingEvaluation(
        meeting_id=example.meeting_id,
        result_missing=result is None,
        metrics=metrics,
        forbidden_topic_violations=violations,
    )


def _match_topics(
    expected_topics: Sequence[ExpectedMajorTopic],
    actual_topics: Sequence[EnrichedTopic],
) -> tuple[_TopicMatch, ...]:
    remaining = list(actual_topics)
    matches: list[_TopicMatch] = []
    for expected in expected_topics:
        ranked_matches = tuple(
            (rank, index)
            for index, actual in enumerate(remaining)
            if (rank := _match_rank(expected, actual)) is not None
        )
        if ranked_matches:
            _, match_index = min(ranked_matches)
            matches.append(_TopicMatch(expected=expected, actual=remaining.pop(match_index)))
    return tuple(matches)


def _match_rank(expected: ExpectedMajorTopic, actual: EnrichedTopic) -> int | None:
    expected_canonical = normalize_topic_label(expected.canonical_topic)
    accepted = {normalize_topic_label(label) for label in expected.accepted_labels}
    actual_canonical = normalize_topic_label(actual.canonical_topic)
    actual_extracted = {normalize_topic_label(label) for label in actual.extracted_labels}
    if actual_canonical == expected_canonical:
        return 0
    if expected_canonical in actual_extracted:
        return 1
    if actual_canonical in accepted:
        return 2
    if accepted.intersection(actual_extracted):
        return 3
    return None


def _covered_evidence_count(match: _TopicMatch) -> int:
    actual_ids = {
        segment_id
        for evidence in match.actual.evidence
        for segment_id in evidence.transcript_segment_ids
    }
    return len(set(match.expected.expected_evidence_segment_ids).intersection(actual_ids))


def _attention_in_range(match: _TopicMatch) -> bool:
    expected = match.expected.attention_range
    actual = match.actual
    duration_matches = (
        expected.minimum_duration_seconds
        <= actual.estimated_duration_seconds
        <= expected.maximum_duration_seconds
    )
    if expected.minimum_attention_score is None or expected.maximum_attention_score is None:
        return duration_matches
    return duration_matches and (
        expected.minimum_attention_score
        <= actual.attention_score
        <= expected.maximum_attention_score
    )


def _forbidden_violations(
    example: BenchmarkExample,
    topics: Sequence[EnrichedTopic],
) -> tuple[ForbiddenTopicViolation, ...]:
    return tuple(
        ForbiddenTopicViolation(
            meeting_id=example.meeting_id,
            forbidden_topic=forbidden.topic,
            predicted_topic=topic.canonical_topic,
        )
        for forbidden in example.forbidden_topics
        for topic in topics
        if {
            normalize_topic_label(label) for label in (forbidden.topic, *forbidden.aliases)
        }.intersection(_actual_labels(topic))
    )


def _actual_labels(topic: EnrichedTopic) -> set[str]:
    return {
        normalize_topic_label(label) for label in (topic.canonical_topic, *topic.extracted_labels)
    }


def _aggregate_metrics(metrics: Iterable[EvaluationMetrics]) -> EvaluationMetrics:
    metric_values = tuple(metrics)
    return EvaluationMetrics(
        major_topic_recall=_sum_rates(tuple(item.major_topic_recall for item in metric_values)),
        forbidden_topic_violations=sum(item.forbidden_topic_violations for item in metric_values),
        evidence_coverage=_sum_rates(tuple(item.evidence_coverage for item in metric_values)),
        attention_range_accuracy=_sum_rates(
            tuple(item.attention_range_accuracy for item in metric_values)
        ),
        procedural_exclusion=_sum_rates(tuple(item.procedural_exclusion for item in metric_values)),
        normalization_fidelity=_sum_rates(
            tuple(item.normalization_fidelity for item in metric_values)
        ),
    )


def _sum_rates(rates: Iterable[RateMetric]) -> RateMetric:
    values = tuple(rates)
    return _rate(
        sum(value.numerator for value in values),
        sum(value.denominator for value in values),
    )


def _rate(numerator: int, denominator: int) -> RateMetric:
    return RateMetric(
        numerator=numerator,
        denominator=denominator,
        rate=None if denominator == 0 else numerator / denominator,
    )


def _compare_reports(
    baseline: EvaluationReport,
    candidate: EvaluationReport,
) -> EvaluationComparison:
    return EvaluationComparison(
        baseline_label=baseline.label,
        candidate_label=candidate.label,
        baseline_version=baseline.version_identity,
        candidate_version=candidate.version_identity,
        deltas=EvaluationMetricDeltas(
            major_topic_recall=_rate_delta(
                baseline.metrics.major_topic_recall,
                candidate.metrics.major_topic_recall,
            ),
            forbidden_topic_violations=(
                candidate.metrics.forbidden_topic_violations
                - baseline.metrics.forbidden_topic_violations
            ),
            evidence_coverage=_rate_delta(
                baseline.metrics.evidence_coverage,
                candidate.metrics.evidence_coverage,
            ),
            attention_range_accuracy=_rate_delta(
                baseline.metrics.attention_range_accuracy,
                candidate.metrics.attention_range_accuracy,
            ),
            procedural_exclusion=_rate_delta(
                baseline.metrics.procedural_exclusion,
                candidate.metrics.procedural_exclusion,
            ),
            normalization_fidelity=_rate_delta(
                baseline.metrics.normalization_fidelity,
                candidate.metrics.normalization_fidelity,
            ),
        ),
    )


def _rate_delta(baseline: RateMetric, candidate: RateMetric) -> float | None:
    if baseline.rate is None or candidate.rate is None:
        return None
    return candidate.rate - baseline.rate
