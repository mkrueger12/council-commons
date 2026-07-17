from __future__ import annotations

from dataclasses import dataclass

from packages.civic_domain.models import RelevanceType, TopicImportance, Transcript
from packages.enrichment.models import TopicEvidence


@dataclass(frozen=True, slots=True)
class EvidenceSeed:
    segment_ids: tuple[str, ...]
    extracted_labels: tuple[str, ...]
    related_concepts: tuple[str, ...]
    importance: TopicImportance
    confidence: float | None


@dataclass(frozen=True, slots=True)
class ResolvedEvidenceSpan:
    segment_ids: tuple[str, ...]
    start_seconds: float | None
    end_seconds: float | None
    excerpt: str
    estimated_duration_seconds: float


def merge_overlapping_evidence(
    transcript: Transcript,
    seeds: tuple[EvidenceSeed, ...],
) -> tuple[EvidenceSeed, ...]:
    """Merge overlapping model citations so window overlap cannot inflate occurrences."""
    sequence_by_id = {str(segment.id): segment.sequence for segment in transcript.segments}
    merged: list[EvidenceSeed] = []
    for seed in seeds:
        unknown_ids = set(seed.segment_ids) - sequence_by_id.keys()
        if unknown_ids:
            unknown = ", ".join(sorted(unknown_ids))
            msg = f"evidence cited unknown transcript segments: {unknown}"
            raise ValueError(msg)

        overlapping_indexes = [
            index
            for index, existing in enumerate(merged)
            if set(seed.segment_ids).intersection(existing.segment_ids)
        ]
        combined = seed
        for index in reversed(overlapping_indexes):
            combined = _combine_seeds(combined, merged.pop(index), sequence_by_id)
        merged.append(combined)

    merged.sort(key=lambda item: min(sequence_by_id[segment_id] for segment_id in item.segment_ids))
    return tuple(merged)


def resolve_evidence_span(
    transcript: Transcript,
    segment_ids: tuple[str, ...],
    *,
    fallback_seconds_per_segment: float,
) -> ResolvedEvidenceSpan:
    if fallback_seconds_per_segment <= 0:
        msg = "fallback seconds per segment must be positive"
        raise ValueError(msg)
    requested_ids = set(segment_ids)
    selected = tuple(segment for segment in transcript.segments if str(segment.id) in requested_ids)
    selected_ids = {str(segment.id) for segment in selected}
    unknown_ids = requested_ids - selected_ids
    if unknown_ids:
        unknown = ", ".join(sorted(unknown_ids))
        msg = f"evidence cited unknown transcript segments: {unknown}"
        raise ValueError(msg)
    if not selected:
        msg = "evidence requires at least one transcript segment"
        raise ValueError(msg)

    starts = [segment.start_seconds for segment in selected if segment.start_seconds is not None]
    ends = [segment.end_seconds for segment in selected if segment.end_seconds is not None]
    duration = sum(
        segment.end_seconds - segment.start_seconds
        if segment.start_seconds is not None and segment.end_seconds is not None
        else fallback_seconds_per_segment
        for segment in selected
    )
    return ResolvedEvidenceSpan(
        segment_ids=tuple(str(segment.id) for segment in selected),
        start_seconds=min(starts) if starts else None,
        end_seconds=max(ends) if ends else None,
        excerpt=" ".join(segment.text for segment in selected),
        estimated_duration_seconds=duration,
    )


def build_topic_evidence(
    span: ResolvedEvidenceSpan,
    *,
    relevance: RelevanceType,
    importance: TopicImportance,
    confidence: float | None,
) -> TopicEvidence:
    return TopicEvidence(
        transcript_segment_ids=span.segment_ids,
        start_seconds=span.start_seconds,
        end_seconds=span.end_seconds,
        excerpt=span.excerpt,
        relevance=relevance,
        importance=importance,
        confidence=confidence,
        estimated_duration_seconds=span.estimated_duration_seconds,
    )


def _combine_seeds(
    first: EvidenceSeed,
    second: EvidenceSeed,
    sequence_by_id: dict[str, int],
) -> EvidenceSeed:
    segment_ids = tuple(
        sorted(set(first.segment_ids).union(second.segment_ids), key=sequence_by_id.__getitem__)
    )
    confidence_values = tuple(
        confidence for confidence in (first.confidence, second.confidence) if confidence is not None
    )
    return EvidenceSeed(
        segment_ids=segment_ids,
        extracted_labels=_ordered_unique(first.extracted_labels + second.extracted_labels),
        related_concepts=_ordered_unique(first.related_concepts + second.related_concepts),
        importance=(
            TopicImportance.PRIMARY
            if TopicImportance.PRIMARY in (first.importance, second.importance)
            else TopicImportance.SECONDARY
        ),
        confidence=min(confidence_values) if confidence_values else None,
    )


def _ordered_unique(values: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))
