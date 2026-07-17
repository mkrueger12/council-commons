from __future__ import annotations

import math
from datetime import date  # noqa: TC003 - Pydantic resolves boundary annotations at runtime.
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.civic_domain.models import (
    Meeting,
    MeetingTopic,
    RelevanceType,
    SearchMatchReason,
    TopicEvidence,
    TranscriptSegment,
)

NonEmptyText = Annotated[str, Field(min_length=1)]
PositiveInt = Annotated[int, Field(ge=1)]
UnitInterval = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]
VectorValues = Annotated[tuple[FiniteFloat, ...], Field(min_length=1)]
EvidenceTuple = Annotated[tuple[TopicEvidence, ...], Field(min_length=1)]

SEARCH_INDEX_SCHEMA_VERSION = 1


class SearchModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class EmbeddingVector(SearchModel):
    values: VectorValues

    @model_validator(mode="after")
    def require_nonzero_vector(self) -> Self:
        if not any(value != 0.0 for value in self.values):
            msg = "embedding vector must have a non-zero magnitude"
            raise ValueError(msg)
        return self


class EmbeddingIdentity(SearchModel):
    provider: NonEmptyText
    model: NonEmptyText
    dimensions: PositiveInt


class SearchRequest(SearchModel):
    query: NonEmptyText
    start_date: date | None = None
    end_date: date | None = None
    limit: Annotated[int, Field(ge=1, le=100)] = 20
    semantic_similarity_threshold: UnitInterval = 0.70
    query_embedding: EmbeddingVector | None = None
    embedding_identity: EmbeddingIdentity | None = None

    @model_validator(mode="after")
    def validate_request(self) -> Self:
        if not any(character.isalnum() for character in self.query):
            msg = "search query must contain a word or number"
            raise ValueError(msg)
        if (
            self.start_date is not None
            and self.end_date is not None
            and self.end_date < self.start_date
        ):
            msg = "search end_date must not precede start_date"
            raise ValueError(msg)
        if (self.query_embedding is None) != (self.embedding_identity is None):
            msg = "query_embedding and embedding_identity must be provided together"
            raise ValueError(msg)
        if (
            self.query_embedding is not None
            and self.embedding_identity is not None
            and len(self.query_embedding.values) != self.embedding_identity.dimensions
        ):
            msg = "query vector dimensions do not match embedding identity"
            raise ValueError(msg)
        return self


class SearchHit(SearchModel):
    meeting: Meeting
    topic: MeetingTopic
    match_type: RelevanceType
    reason: SearchMatchReason
    similarity: UnitInterval | None = None
    evidence: EvidenceTuple

    @model_validator(mode="after")
    def validate_match(self) -> Self:
        if self.topic.meeting_id != self.meeting.id:
            msg = "search hit meeting and topic must refer to the same meeting"
            raise ValueError(msg)
        is_related_reason = self.reason is SearchMatchReason.RELATED_CONCEPT
        if is_related_reason != (self.match_type is RelevanceType.RELATED):
            msg = "only related-concept matches may be marked related"
            raise ValueError(msg)
        if any(evidence not in self.topic.evidence for evidence in self.evidence):
            msg = "search hit evidence must come from the matched topic"
            raise ValueError(msg)
        return self


class SearchResponse(SearchModel):
    request: SearchRequest
    total_matches: Annotated[int, Field(ge=0)]
    total_meetings: Annotated[int, Field(ge=0)]
    results: tuple[SearchHit, ...]

    @model_validator(mode="after")
    def validate_total(self) -> Self:
        if self.total_matches < len(self.results):
            msg = "total_matches must include every returned result"
            raise ValueError(msg)
        if self.total_meetings > self.total_matches:
            msg = "total_meetings cannot exceed total_matches"
            raise ValueError(msg)
        if len(self.results) > self.request.limit:
            msg = "search response exceeds the requested limit"
            raise ValueError(msg)
        return self


class IndexedTopicEvidence(SearchModel):
    evidence: TopicEvidence
    transcript_segments: Annotated[tuple[TranscriptSegment, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_segments(self) -> Self:
        expected_ids = self.evidence.transcript_segment_ids
        actual_ids = tuple(segment.id for segment in self.transcript_segments)
        if actual_ids != expected_ids:
            msg = "indexed transcript segments must exactly cover the topic evidence"
            raise ValueError(msg)
        return self


class SearchIndexDocument(SearchModel):
    meeting: Meeting
    topic: MeetingTopic
    evidence: Annotated[tuple[IndexedTopicEvidence, ...], Field(min_length=1)]
    embedding_text: NonEmptyText
    embedding: EmbeddingVector | None = None

    @model_validator(mode="after")
    def validate_document(self) -> Self:
        if self.topic.meeting_id != self.meeting.id:
            msg = "search document meeting and topic must refer to the same meeting"
            raise ValueError(msg)
        indexed_evidence = tuple(item.evidence for item in self.evidence)
        if indexed_evidence != self.topic.evidence:
            msg = "search document must index every topic evidence span in order"
            raise ValueError(msg)
        return self


class SearchIndexMetadata(SearchModel):
    format: Literal["council-commons-search-index"] = "council-commons-search-index"
    schema_version: Literal[1] = SEARCH_INDEX_SCHEMA_VERSION
    index_version: NonEmptyText
    document_count: Annotated[int, Field(ge=0)]
    embedding_identity: EmbeddingIdentity | None = None


class SearchIndex(SearchModel):
    metadata: SearchIndexMetadata
    documents: tuple[SearchIndexDocument, ...]

    @model_validator(mode="after")
    def validate_index(self) -> Self:
        if self.metadata.document_count != len(self.documents):
            msg = "search index document_count does not match its documents"
            raise ValueError(msg)
        topic_ids = [str(document.topic.id) for document in self.documents]
        if len(topic_ids) != len(set(topic_ids)):
            msg = "search index topic identifiers must be unique"
            raise ValueError(msg)

        identity = self.metadata.embedding_identity
        embeddings = tuple(document.embedding for document in self.documents)
        if identity is None and any(embedding is not None for embedding in embeddings):
            msg = "embedded search documents require embedding metadata"
            raise ValueError(msg)
        if identity is not None:
            if any(embedding is None for embedding in embeddings):
                msg = "an embedded search index requires every document vector"
                raise ValueError(msg)
            if any(
                embedding is not None and len(embedding.values) != identity.dimensions
                for embedding in embeddings
            ):
                msg = "search document vector dimensions do not match embedding metadata"
                raise ValueError(msg)
        return self


def cosine_similarity(left: EmbeddingVector, right: EmbeddingVector) -> float:
    if len(left.values) != len(right.values):
        msg = "embedding vectors must have equal dimensions"
        raise ValueError(msg)
    left_normalized = _normalized(left)
    right_normalized = _normalized(right)
    similarity = math.fsum(a * b for a, b in zip(left_normalized, right_normalized, strict=True))
    return min(1.0, max(0.0, similarity))


def _normalized(vector: EmbeddingVector) -> tuple[float, ...]:
    scale = max(abs(value) for value in vector.values)
    scaled = tuple(value / scale for value in vector.values)
    magnitude = math.sqrt(math.fsum(value * value for value in scaled))
    return tuple(value / magnitude for value in scaled)
