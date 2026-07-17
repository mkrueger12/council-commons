from __future__ import annotations

import re
from math import fsum
from typing import TYPE_CHECKING

from packages.search.models import (
    EmbeddingVector,
    IndexedTopicEvidence,
    SearchIndex,
    SearchIndexDocument,
    SearchIndexMetadata,
    SearchRequest,
)

_QUERY_TOKEN_PATTERN = re.compile(r"[^\W_]+", re.UNICODE)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from packages.civic_domain.models import (
        Meeting,
        MeetingId,
        MeetingTopic,
        Transcript,
        TranscriptSegment,
        TranscriptSegmentId,
    )
    from packages.search.embeddings import EmbeddingProvider


class SearchIndexBuildError(ValueError):
    """Raised when canonical records cannot form a complete evidence-backed index."""


def build_search_index(
    meetings: Sequence[Meeting],
    topics: Sequence[MeetingTopic],
    transcripts: Sequence[Transcript],
    *,
    index_version: str,
) -> SearchIndex:
    meeting_by_id = _meetings_by_id(meetings)
    transcript_by_id = _transcripts_by_id(transcripts)
    documents: list[SearchIndexDocument] = []

    seen_topic_ids: set[str] = set()
    for topic in sorted(topics, key=lambda item: str(item.id)):
        topic_id = str(topic.id)
        if topic_id in seen_topic_ids:
            msg = f"duplicate meeting topic identifier: {topic_id}"
            raise SearchIndexBuildError(msg)
        seen_topic_ids.add(topic_id)
        meeting = meeting_by_id.get(topic.meeting_id)
        transcript = transcript_by_id.get(topic.meeting_id)
        if meeting is None or transcript is None:
            missing = "meeting" if meeting is None else "transcript"
            msg = f"topic {topic_id} has no canonical {missing}"
            raise SearchIndexBuildError(msg)
        segments = _segments_by_id(transcript.segments, meeting_id=topic.meeting_id)
        indexed_evidence = tuple(
            IndexedTopicEvidence(
                evidence=evidence,
                transcript_segments=tuple(
                    _required_segment(
                        segments,
                        segment_id=segment_id,
                        topic_id=topic_id,
                    )
                    for segment_id in evidence.transcript_segment_ids
                ),
            )
            for evidence in topic.evidence
        )
        documents.append(
            SearchIndexDocument(
                meeting=meeting,
                topic=topic,
                evidence=indexed_evidence,
                embedding_text=_embedding_text(topic, indexed_evidence),
            )
        )

    return SearchIndex(
        metadata=SearchIndexMetadata(
            index_version=index_version,
            document_count=len(documents),
        ),
        documents=tuple(documents),
    )


def embed_search_index(index: SearchIndex, provider: EmbeddingProvider) -> SearchIndex:
    vectors = provider.embed_documents(
        tuple(document.embedding_text for document in index.documents)
    )
    if len(vectors) != len(index.documents):
        msg = "embedding provider did not return one vector per search document"
        raise SearchIndexBuildError(msg)
    return SearchIndex(
        metadata=SearchIndexMetadata(
            index_version=index.metadata.index_version,
            document_count=index.metadata.document_count,
            embedding_identity=provider.identity,
        ),
        documents=tuple(
            SearchIndexDocument(
                meeting=document.meeting,
                topic=document.topic,
                evidence=document.evidence,
                embedding_text=document.embedding_text,
                embedding=vector,
            )
            for document, vector in zip(index.documents, vectors, strict=True)
        ),
    )


def prepare_query_embedding(
    request: SearchRequest,
    provider: EmbeddingProvider,
) -> SearchRequest:
    """Explicitly prepare semantic input outside the persisted lookup request path."""
    if request.query_embedding is not None:
        return request
    return SearchRequest(
        query=request.query,
        start_date=request.start_date,
        end_date=request.end_date,
        limit=request.limit,
        semantic_similarity_threshold=request.semantic_similarity_threshold,
        query_embedding=provider.embed_query(request.query),
        embedding_identity=provider.identity,
    )


def prepare_persisted_query_embedding(
    request: SearchRequest,
    index: SearchIndex,
) -> SearchRequest:
    """Derive semantic expansion from persisted Gemini document vectors only."""
    if request.query_embedding is not None or index.metadata.embedding_identity is None:
        return request
    query_tokens = frozenset(_query_tokens(request.query))
    seeds = tuple(
        document.embedding
        for document in index.documents
        if document.embedding is not None
        and query_tokens
        <= frozenset(
            _query_tokens(
                " ".join(
                    (
                        document.topic.canonical_topic,
                        *document.topic.extracted_labels,
                        *document.topic.related_concepts,
                    )
                )
            )
        )
    )
    if not seeds:
        return request
    values = tuple(
        fsum(vector.values[dimension] for vector in seeds) / len(seeds)
        for dimension in range(index.metadata.embedding_identity.dimensions)
    )
    vector = EmbeddingVector(values=values) if any(values) else seeds[0]
    return request.model_copy(
        update={
            "query_embedding": vector,
            "embedding_identity": index.metadata.embedding_identity,
        }
    )


def _query_tokens(value: str) -> tuple[str, ...]:
    return tuple(match.group(0).casefold() for match in _QUERY_TOKEN_PATTERN.finditer(value))


def _meetings_by_id(meetings: Sequence[Meeting]) -> dict[MeetingId, Meeting]:
    indexed: dict[MeetingId, Meeting] = {}
    for meeting in meetings:
        if meeting.id in indexed:
            msg = f"duplicate meeting for meeting: {meeting.id}"
            raise SearchIndexBuildError(msg)
        indexed[meeting.id] = meeting
    return indexed


def _transcripts_by_id(transcripts: Sequence[Transcript]) -> dict[MeetingId, Transcript]:
    indexed: dict[MeetingId, Transcript] = {}
    for transcript in transcripts:
        if transcript.meeting_id in indexed:
            msg = f"duplicate transcript for meeting: {transcript.meeting_id}"
            raise SearchIndexBuildError(msg)
        indexed[transcript.meeting_id] = transcript
    return indexed


def _segments_by_id(
    segments: Sequence[TranscriptSegment],
    *,
    meeting_id: MeetingId,
) -> dict[TranscriptSegmentId, TranscriptSegment]:
    indexed: dict[TranscriptSegmentId, TranscriptSegment] = {}
    for segment in segments:
        if segment.id in indexed:
            msg = f"duplicate transcript segment {segment.id} in meeting {meeting_id}"
            raise SearchIndexBuildError(msg)
        indexed[segment.id] = segment
    return indexed


def _required_segment(
    segments: dict[TranscriptSegmentId, TranscriptSegment],
    *,
    segment_id: TranscriptSegmentId,
    topic_id: str,
) -> TranscriptSegment:
    segment = segments.get(segment_id)
    if segment is None:
        msg = f"topic {topic_id} evidence refers to missing segment {segment_id}"
        raise SearchIndexBuildError(msg)
    return segment


def _embedding_text(
    topic: MeetingTopic,
    evidence: tuple[IndexedTopicEvidence, ...],
) -> str:
    sections = [
        f"Canonical topic: {topic.canonical_topic}",
        f"Extracted labels: {'; '.join(topic.extracted_labels)}",
    ]
    if topic.related_concepts:
        sections.append(f"Related concepts: {'; '.join(topic.related_concepts)}")
    transcript_text = " ".join(
        segment.text for item in evidence for segment in item.transcript_segments
    )
    sections.append(f"Transcript evidence: {transcript_text}")
    return "\n".join(sections)
