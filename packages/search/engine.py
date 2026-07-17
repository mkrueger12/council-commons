from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from packages.civic_domain.models import RelevanceType, SearchMatchReason, TopicEvidence
from packages.search.models import (
    IndexedTopicEvidence,
    SearchHit,
    SearchIndex,
    SearchRequest,
    SearchResponse,
    cosine_similarity,
)

if TYPE_CHECKING:
    from packages.search.models import SearchIndexDocument

_TOKEN_PATTERN = re.compile(r"[^\W_]+", re.UNICODE)
_SEMANTIC_CANDIDATE_LIMIT = 20
_REASON_PRECEDENCE = {
    SearchMatchReason.DIRECT: 0,
    SearchMatchReason.CANONICAL_TOPIC: 1,
    SearchMatchReason.TRANSCRIPT_KEYWORD: 2,
    SearchMatchReason.RELATED_CONCEPT: 3,
}


class EmbeddingCompatibilityError(ValueError):
    """Raised when a query vector cannot be compared with the persisted index."""


@dataclass(frozen=True, slots=True)
class _Candidate:
    hit: SearchHit
    occurred_timestamp: float
    semantic_only: bool


def search(index: SearchIndex, request: SearchRequest) -> SearchResponse:
    _validate_embedding_compatibility(index, request)
    query_tokens = _tokens(request.query)
    candidates: list[_Candidate] = []
    for document in index.documents:
        meeting_date = document.meeting.occurred_at.date()
        if request.start_date is not None and meeting_date < request.start_date:
            continue
        if request.end_date is not None and meeting_date > request.end_date:
            continue

        similarity = _semantic_similarity(document, request)
        reason, evidence, semantic_only = _classify_match(
            document,
            query_tokens=query_tokens,
            similarity=similarity,
            threshold=request.semantic_similarity_threshold,
        )
        if reason is None:
            continue
        match_type = (
            RelevanceType.RELATED
            if reason is SearchMatchReason.RELATED_CONCEPT
            else RelevanceType.DIRECT
        )
        candidates.append(
            _Candidate(
                hit=SearchHit(
                    meeting=document.meeting,
                    topic=document.topic,
                    match_type=match_type,
                    reason=reason,
                    similarity=similarity,
                    evidence=evidence,
                ),
                occurred_timestamp=document.meeting.occurred_at.timestamp(),
                semantic_only=semantic_only,
            )
        )

    semantic_candidates = sorted(
        (candidate for candidate in candidates if candidate.semantic_only),
        key=lambda candidate: (
            -(candidate.hit.similarity or 0.0),
            -candidate.hit.topic.attention_score,
            str(candidate.hit.topic.id),
        ),
    )[:_SEMANTIC_CANDIDATE_LIMIT]
    retained = tuple(candidate for candidate in candidates if not candidate.semantic_only) + tuple(
        semantic_candidates
    )
    ordered = sorted(
        retained,
        key=lambda candidate: (
            _REASON_PRECEDENCE[candidate.hit.reason],
            -(candidate.hit.similarity or 0.0),
            -candidate.hit.topic.attention_score,
            -candidate.occurred_timestamp,
            str(candidate.hit.topic.id),
        ),
    )
    return SearchResponse(
        request=request,
        total_matches=len(ordered),
        total_meetings=len({candidate.hit.meeting.id for candidate in ordered}),
        results=tuple(candidate.hit for candidate in ordered[: request.limit]),
    )


def _validate_embedding_compatibility(index: SearchIndex, request: SearchRequest) -> None:
    if request.query_embedding is None:
        return
    if index.metadata.embedding_identity is None:
        msg = "query embedding cannot be used with an unembedded search index"
        raise EmbeddingCompatibilityError(msg)
    if request.embedding_identity != index.metadata.embedding_identity:
        msg = "query and search index embedding identities must match"
        raise EmbeddingCompatibilityError(msg)


def _semantic_similarity(
    document: SearchIndexDocument,
    request: SearchRequest,
) -> float | None:
    if request.query_embedding is None or document.embedding is None:
        return None
    return cosine_similarity(request.query_embedding, document.embedding)


def _classify_match(
    document: SearchIndexDocument,
    *,
    query_tokens: tuple[str, ...],
    similarity: float | None,
    threshold: float,
) -> tuple[SearchMatchReason | None, tuple[TopicEvidence, ...], bool]:
    if any(_contains_phrase(label, query_tokens) for label in document.topic.extracted_labels):
        return SearchMatchReason.DIRECT, document.topic.evidence, False
    if _contains_phrase(document.topic.canonical_topic, query_tokens):
        return SearchMatchReason.CANONICAL_TOPIC, document.topic.evidence, False

    keyword_evidence = tuple(
        item.evidence
        for item in document.evidence
        if _evidence_matches_keywords(item, query_tokens)
    )
    if keyword_evidence:
        return SearchMatchReason.TRANSCRIPT_KEYWORD, keyword_evidence, False
    if any(_contains_phrase(concept, query_tokens) for concept in document.topic.related_concepts):
        return SearchMatchReason.RELATED_CONCEPT, document.topic.evidence, False
    if similarity is not None and similarity >= threshold:
        return SearchMatchReason.RELATED_CONCEPT, document.topic.evidence, True
    return None, (), False


def _evidence_matches_keywords(
    indexed: IndexedTopicEvidence,
    query_tokens: tuple[str, ...],
) -> bool:
    searchable_tokens = _tokens(
        " ".join(
            (
                indexed.evidence.excerpt,
                *(segment.text for segment in indexed.transcript_segments),
            )
        )
    )
    return _is_contiguous_subsequence(query_tokens, searchable_tokens) or set(query_tokens) <= set(
        searchable_tokens
    )


def _contains_phrase(text: str, query_tokens: tuple[str, ...]) -> bool:
    return _is_contiguous_subsequence(query_tokens, _tokens(text))


def _is_contiguous_subsequence(needle: tuple[str, ...], haystack: tuple[str, ...]) -> bool:
    if len(needle) > len(haystack):
        return False
    return any(
        haystack[start : start + len(needle)] == needle
        for start in range(len(haystack) - len(needle) + 1)
    )


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(_TOKEN_PATTERN.findall(text.casefold()))
