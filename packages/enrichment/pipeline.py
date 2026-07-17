from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from packages.civic_domain.models import (
    ContentKind,
    ProviderCallUsage,
    TopicImportance,
    Transcript,
)
from packages.enrichment.attention import score_attention
from packages.enrichment.cache import (
    EnrichmentCache,
    enrichment_cache_key,
    transcript_fingerprint,
)
from packages.enrichment.config import EnrichmentConfig
from packages.enrichment.evidence import (
    EvidenceSeed,
    ResolvedEvidenceSpan,
    build_topic_evidence,
    merge_overlapping_evidence,
    resolve_evidence_span,
)
from packages.enrichment.models import (
    EnrichedTopic,
    EnrichmentResult,
    NeutralDescriptionBatchInput,
    NeutralDescriptionInput,
    NeutralDescriptionOutput,
    NormalizedTopic,
    PromptVersions,
    RelevanceClassificationBatchInput,
    RelevanceClassificationInput,
    RelevanceClassificationOutput,
    TopicExtraction,
    TopicExtractionInput,
    TopicNormalizationInput,
    TopicNormalizationOutput,
)
from packages.enrichment.normalization import merge_topic_normalizations
from packages.enrichment.prompt_registry import (
    NEUTRAL_DESCRIPTION_BATCH_PROMPT,
    RELEVANCE_CLASSIFICATION_BATCH_PROMPT,
    TOPIC_EXTRACTION_PROMPT,
    TOPIC_NORMALIZATION_PROMPT,
)
from packages.enrichment.validation import (
    validate_topic_extraction,
    validate_topic_normalization,
)
from packages.enrichment.windows import create_transcript_windows

if TYPE_CHECKING:
    from packages.enrichment.engine import TopicExtractionEngine


@dataclass(frozen=True, slots=True)
class _EvidenceDraft:
    seed: EvidenceSeed
    span: ResolvedEvidenceSpan


@dataclass(frozen=True, slots=True)
class _TopicDraft:
    normalized_topic: NormalizedTopic
    evidence: tuple[_EvidenceDraft, ...]
    related_concepts: tuple[str, ...]


class EnrichmentPipeline:
    def __init__(
        self,
        engine: TopicExtractionEngine,
        *,
        config: EnrichmentConfig | None = None,
        cache: EnrichmentCache | None = None,
    ) -> None:
        self._engine = engine
        self._config = config or EnrichmentConfig()
        self._cache = cache

    def enrich(self, transcript: Transcript) -> EnrichmentResult:
        cache_key = enrichment_cache_key(transcript, self._config.version)
        if self._cache is not None:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached

        windows = create_transcript_windows(
            transcript,
            window_segments=self._config.window_segments,
            overlap=self._config.window_overlap,
        )
        extractions: list[TopicExtraction] = []
        for window in windows:
            prompt_input = TopicExtractionInput(window=window)
            output = self._engine.extract_topics(prompt_input)
            validate_topic_extraction(output, prompt_input)
            extractions.extend(
                topic for topic in output.topics if topic.content_kind is ContentKind.SUBSTANTIVE
            )

        result = self._build_result(transcript, cache_key, tuple(extractions))
        if self._cache is not None:
            self._cache.put(cache_key, result)
        return result

    def drain_usage(self) -> tuple[ProviderCallUsage, ...]:
        return self._engine.drain_usage()

    def _build_result(
        self,
        transcript: Transcript,
        cache_key: str,
        extractions: tuple[TopicExtraction, ...],
    ) -> EnrichmentResult:
        prompt_versions = PromptVersions(
            topic_extraction=TOPIC_EXTRACTION_PROMPT.version,
            topic_normalization=TOPIC_NORMALIZATION_PROMPT.version,
            relevance_classification=RELEVANCE_CLASSIFICATION_BATCH_PROMPT.version,
            neutral_description=NEUTRAL_DESCRIPTION_BATCH_PROMPT.version,
        )
        if not extractions:
            return EnrichmentResult(
                meeting_id=str(transcript.meeting_id),
                transcript_fingerprint=transcript_fingerprint(transcript),
                cache_key=cache_key,
                enrichment_version=self._config.version,
                model_version=self._engine.model_version,
                prompt_versions=prompt_versions,
                attention_version=self._config.attention.version,
                topics=(),
            )

        labels = tuple(dict.fromkeys(extraction.label for extraction in extractions))
        normalization_input = TopicNormalizationInput(extracted_labels=labels)
        normalization_outputs: list[TopicNormalizationOutput] = []
        for start in range(0, len(labels), self._config.normalization_batch_size):
            batch_input = TopicNormalizationInput(
                extracted_labels=labels[start : start + self._config.normalization_batch_size]
            )
            batch_output = self._engine.normalize_topics(batch_input)
            validate_topic_normalization(batch_output, batch_input)
            normalization_outputs.append(batch_output)
        normalization = merge_topic_normalizations(normalization_outputs, normalization_input)
        validate_topic_normalization(normalization, normalization_input)

        drafts = tuple(
            self._build_topic_draft(transcript, normalized_topic, extractions)
            for normalized_topic in normalization.topics
        )
        relevance_inputs = tuple(
            RelevanceClassificationInput(
                canonical_topic=draft.normalized_topic.canonical_topic,
                extracted_labels=evidence.seed.extracted_labels,
                segment_ids=evidence.span.segment_ids,
                excerpt=evidence.span.excerpt,
                related_concepts=evidence.seed.related_concepts,
            )
            for draft in drafts
            for evidence in draft.evidence
        )
        relevance_outputs = self._classify_relevance(relevance_inputs)
        if len(relevance_outputs) != len(relevance_inputs):
            msg = "batch relevance output count does not match evidence count"
            raise ValueError(msg)

        description_inputs = tuple(
            NeutralDescriptionInput(
                canonical_topic=draft.normalized_topic.canonical_topic,
                extracted_labels=draft.normalized_topic.extracted_labels,
                related_concepts=draft.related_concepts,
            )
            for draft in drafts
        )
        descriptions = self._describe_topics(description_inputs)
        if len(descriptions) != len(drafts):
            msg = "batch description output count does not match topic count"
            raise ValueError(msg)

        topics: list[EnrichedTopic] = []
        relevance_offset = 0
        for draft, description in zip(drafts, descriptions, strict=True):
            next_offset = relevance_offset + len(draft.evidence)
            topics.append(
                self._build_topic(
                    transcript,
                    draft,
                    relevance_outputs[relevance_offset:next_offset],
                    description,
                )
            )
            relevance_offset = next_offset
        return EnrichmentResult(
            meeting_id=str(transcript.meeting_id),
            transcript_fingerprint=transcript_fingerprint(transcript),
            cache_key=cache_key,
            enrichment_version=self._config.version,
            model_version=self._engine.model_version,
            prompt_versions=prompt_versions,
            attention_version=self._config.attention.version,
            topics=tuple(
                sorted(topics, key=lambda topic: (-topic.attention_score, topic.canonical_topic))
            ),
        )

    def _classify_relevance(
        self,
        inputs: tuple[RelevanceClassificationInput, ...],
    ) -> tuple[RelevanceClassificationOutput, ...]:
        outputs: list[RelevanceClassificationOutput] = []
        for start in range(0, len(inputs), self._config.transformation_batch_size):
            batch = RelevanceClassificationBatchInput(
                inputs=inputs[start : start + self._config.transformation_batch_size]
            )
            outputs.extend(self._engine.classify_relevance_batch(batch).outputs)
        return tuple(outputs)

    def _describe_topics(
        self,
        inputs: tuple[NeutralDescriptionInput, ...],
    ) -> tuple[NeutralDescriptionOutput, ...]:
        outputs: list[NeutralDescriptionOutput] = []
        for start in range(0, len(inputs), self._config.transformation_batch_size):
            batch = NeutralDescriptionBatchInput(
                inputs=inputs[start : start + self._config.transformation_batch_size]
            )
            outputs.extend(self._engine.describe_topics(batch).outputs)
        return tuple(outputs)

    def _build_topic_draft(
        self,
        transcript: Transcript,
        normalized_topic: NormalizedTopic,
        extractions: tuple[TopicExtraction, ...],
    ) -> _TopicDraft:
        label_set = set(normalized_topic.extracted_labels)
        topic_extractions = tuple(
            extraction for extraction in extractions if extraction.label in label_set
        )
        seeds = tuple(
            EvidenceSeed(
                segment_ids=extraction.segment_ids,
                extracted_labels=(extraction.label,),
                related_concepts=extraction.related_concepts,
                importance=extraction.importance,
                confidence=extraction.confidence,
            )
            for extraction in topic_extractions
        )
        merged_seeds = merge_overlapping_evidence(transcript, seeds)
        related_concepts = tuple(
            dict.fromkeys(
                normalized_topic.related_concepts
                + tuple(
                    concept
                    for extraction in topic_extractions
                    for concept in extraction.related_concepts
                )
            )
        )
        return _TopicDraft(
            normalized_topic=normalized_topic,
            evidence=tuple(
                _EvidenceDraft(
                    seed=seed,
                    span=resolve_evidence_span(
                        transcript,
                        seed.segment_ids,
                        fallback_seconds_per_segment=(
                            self._config.attention.fallback_seconds_per_segment
                        ),
                    ),
                )
                for seed in merged_seeds
            ),
            related_concepts=related_concepts,
        )

    def _build_topic(
        self,
        transcript: Transcript,
        draft: _TopicDraft,
        relevance_outputs: tuple[RelevanceClassificationOutput, ...],
        description: NeutralDescriptionOutput,
    ) -> EnrichedTopic:
        normalized_topic = draft.normalized_topic
        evidence = tuple(
            build_topic_evidence(
                item.span,
                relevance=relevance.relevance,
                importance=item.seed.importance,
                confidence=_combine_confidence(item.seed.confidence, relevance.confidence),
            )
            for item, relevance in zip(draft.evidence, relevance_outputs, strict=True)
        )
        estimated_duration = sum(item.estimated_duration_seconds for item in evidence)
        primary_count = sum(item.importance is TopicImportance.PRIMARY for item in evidence)
        secondary_count = len(evidence) - primary_count
        return EnrichedTopic(
            id=_topic_id(
                str(transcript.meeting_id),
                normalized_topic.canonical_topic,
                self._config.version,
            ),
            meeting_id=str(transcript.meeting_id),
            canonical_topic=normalized_topic.canonical_topic,
            description=description.description,
            extracted_labels=normalized_topic.extracted_labels,
            related_concepts=draft.related_concepts,
            attention_score=score_attention(
                estimated_duration,
                len(evidence),
                self._config.attention,
            ),
            estimated_duration_seconds=estimated_duration,
            occurrence_count=len(evidence),
            primary_occurrence_count=primary_count,
            secondary_occurrence_count=secondary_count,
            evidence=tuple(evidence),
            enrichment_version=self._config.version,
            model_version=self._engine.model_version,
            attention_version=self._config.attention.version,
        )


def _combine_confidence(first: float | None, second: float | None) -> float | None:
    values = tuple(value for value in (first, second) if value is not None)
    return min(values) if values else None


def _topic_id(meeting_id: str, canonical_topic: str, enrichment_version: str) -> str:
    identity = f"{meeting_id}:{canonical_topic.casefold()}:{enrichment_version}"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
    return f"topic:{digest}"
