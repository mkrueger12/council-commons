"""Versioned benchmark contracts and deterministic enrichment evaluation."""

from evaluations.evaluator import (
    EvaluationError,
    evaluate_run,
    evaluate_runs,
    load_benchmark_manifest,
    load_evaluation_run,
)
from evaluations.schemas import (
    AttentionRange,
    BenchmarkDimensions,
    BenchmarkExample,
    BenchmarkManifest,
    BenchmarkSourceProvenance,
    BenchmarkTranscriptSegment,
    BenchmarkTranscriptSpan,
    EvaluationReport,
    EvaluationRun,
    EvaluationSuiteReport,
    ExpectedMajorTopic,
    ForbiddenTopic,
    ReviewerNotes,
)

__all__ = [
    "AttentionRange",
    "BenchmarkDimensions",
    "BenchmarkExample",
    "BenchmarkManifest",
    "BenchmarkSourceProvenance",
    "BenchmarkTranscriptSegment",
    "BenchmarkTranscriptSpan",
    "EvaluationError",
    "EvaluationReport",
    "EvaluationRun",
    "EvaluationSuiteReport",
    "ExpectedMajorTopic",
    "ForbiddenTopic",
    "ReviewerNotes",
    "evaluate_run",
    "evaluate_runs",
    "load_benchmark_manifest",
    "load_evaluation_run",
]
