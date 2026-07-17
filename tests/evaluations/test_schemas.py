from pathlib import Path

import pytest
from pydantic import ValidationError

from evaluations import (
    AttentionRange,
    BenchmarkDimensions,
    BenchmarkExample,
    BenchmarkManifest,
    ExpectedMajorTopic,
    load_benchmark_manifest,
)
from evaluations.schemas import BenchmarkCorpusKind, ReviewStatus

MANIFEST_PATH = (
    Path(__file__).resolve().parents[2]
    / "evaluations"
    / "benchmarks"
    / "synthetic_development_v1.json"
)


def test_versioned_manifest_is_explicitly_synthetic_and_covers_dimensions() -> None:
    manifest = load_benchmark_manifest(MANIFEST_PATH)

    assert manifest.schema_version == 1
    assert manifest.benchmark_version == "synthetic-development-v1"
    assert manifest.corpus_kind is BenchmarkCorpusKind.SYNTHETIC_DEVELOPMENT
    assert manifest.satisfies_real_release_corpus is False
    assert "not" in manifest.disclaimer.casefold()
    assert all(
        example.reviewer_notes.status is ReviewStatus.SYNTHETIC_EXPECTATION
        for example in manifest.examples
    )
    assert {example.dimensions.year for example in manifest.examples} == {2024, 2025, 2026}
    assert len({example.dimensions.meeting_type for example in manifest.examples}) == 3
    assert len({example.dimensions.duration for example in manifest.examples}) == 3
    assert len({example.dimensions.recording_quality for example in manifest.examples}) == 3
    assert any(example.dimensions.includes_public_comment for example in manifest.examples)
    assert any(example.dimensions.includes_procedural_content for example in manifest.examples)
    assert any(example.dimensions.ambiguous_topic_boundaries for example in manifest.examples)
    assert any(example.dimensions.related_but_distinct_topics for example in manifest.examples)


def test_strict_models_reject_extra_fields_and_inverted_attention_ranges() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        BenchmarkDimensions.model_validate(
            {
                "year": 2026,
                "meeting_type": "regular",
                "duration": "short",
                "recording_quality": "clean",
                "includes_public_comment": False,
                "includes_procedural_content": True,
                "ambiguous_topic_boundaries": False,
                "related_but_distinct_topics": False,
                "unexpected": True,
            }
        )

    with pytest.raises(ValidationError, match="maximum attention duration"):
        AttentionRange(
            minimum_duration_seconds=20.0,
            maximum_duration_seconds=10.0,
        )


def test_example_rejects_unknown_expected_evidence_segment_ids() -> None:
    example = load_benchmark_manifest(MANIFEST_PATH).examples[0]
    valid_topic = example.expected_major_topics[0]
    invalid_topic = ExpectedMajorTopic(
        canonical_topic=valid_topic.canonical_topic,
        accepted_labels=valid_topic.accepted_labels,
        expected_evidence_segment_ids=("missing-segment",),
        attention_range=valid_topic.attention_range,
        reviewer_notes=valid_topic.reviewer_notes,
    )

    with pytest.raises(ValidationError, match="cites unknown segments"):
        BenchmarkExample(
            meeting_id=example.meeting_id,
            provenance=example.provenance,
            transcript_span=example.transcript_span,
            expected_major_topics=(invalid_topic,),
            forbidden_topics=example.forbidden_topics,
            reviewer_notes=example.reviewer_notes,
            dimensions=example.dimensions,
        )


def test_synthetic_manifest_cannot_claim_release_corpus_status() -> None:
    manifest = load_benchmark_manifest(MANIFEST_PATH)

    with pytest.raises(ValidationError, match="cannot satisfy the real release corpus"):
        BenchmarkManifest(
            benchmark_version=manifest.benchmark_version,
            corpus_kind=manifest.corpus_kind,
            satisfies_real_release_corpus=True,
            disclaimer=manifest.disclaimer,
            examples=manifest.examples,
        )
