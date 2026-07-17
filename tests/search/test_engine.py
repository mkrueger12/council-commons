from datetime import date

import pytest

from packages.civic_domain.models import RelevanceType, SearchMatchReason, TopicId
from packages.search import (
    DeterministicEmbeddingProvider,
    SearchIndex,
    SearchRequest,
    build_search_index,
    embed_search_index,
    prepare_persisted_query_embedding,
    prepare_query_embedding,
    search,
)
from tests.search.factories import SearchRecordSpec, make_search_records


def _index() -> SearchIndex:
    meeting, topic, transcript = make_search_records(
        SearchRecordSpec(
            segment_texts=(
                "The council debated rent stabilization for low-income residents.",
                "Staff presented an unrelated budget status update.",
            )
        )
    )
    return build_search_index((meeting,), (topic,), (transcript,), index_version="search-v1")


@pytest.mark.parametrize(
    ("query", "reason", "match_type"),
    [
        ("affordable housing", SearchMatchReason.DIRECT, RelevanceType.DIRECT),
        ("housing costs", SearchMatchReason.CANONICAL_TOPIC, RelevanceType.DIRECT),
        (
            "rent stabilization",
            SearchMatchReason.TRANSCRIPT_KEYWORD,
            RelevanceType.DIRECT,
        ),
        ("tenant protections", SearchMatchReason.RELATED_CONCEPT, RelevanceType.RELATED),
    ],
)
def test_hybrid_lexical_matches_have_one_transparent_reason(
    query: str,
    reason: SearchMatchReason,
    match_type: RelevanceType,
) -> None:
    response = search(_index(), SearchRequest(query=query))

    assert response.total_matches == 1
    assert response.total_meetings == 1
    assert len(response.results) == 1
    assert response.results[0].reason is reason
    assert response.results[0].match_type is match_type
    assert response.results[0].evidence


def test_transcript_keyword_returns_only_supporting_evidence() -> None:
    response = search(_index(), SearchRequest(query="rent stabilization"))

    assert len(response.results[0].evidence) == 1
    assert "rent stabilization" in response.results[0].evidence[0].excerpt


def test_unrelated_query_is_not_returned() -> None:
    response = search(_index(), SearchRequest(query="airport runway expansion"))

    assert response.total_matches == 0
    assert response.total_meetings == 0
    assert response.results == ()


def test_reason_precedence_is_direct_then_canonical_then_keyword_then_related() -> None:
    meeting, topic, transcript = make_search_records(
        SearchRecordSpec(
            canonical_topic="Climate action",
            extracted_labels=("Climate action",),
            related_concepts=("Climate action", "emissions policy"),
            segment_texts=("Climate action and emissions policy were discussed.",),
        )
    )
    index = build_search_index((meeting,), (topic,), (transcript,), index_version="search-v1")

    direct = search(index, SearchRequest(query="climate action"))
    keyword_before_related = search(index, SearchRequest(query="emissions policy"))

    assert direct.results[0].reason is SearchMatchReason.DIRECT
    assert keyword_before_related.results[0].reason is SearchMatchReason.TRANSCRIPT_KEYWORD


def test_semantic_match_is_related_and_lookup_does_not_call_provider() -> None:
    provider = DeterministicEmbeddingProvider(dimensions=512)
    embedded_index = embed_search_index(_index(), provider)
    request = prepare_query_embedding(
        SearchRequest(query="housing emergency", semantic_similarity_threshold=0.01),
        provider,
    )
    calls_before_lookup = (provider.document_call_count, provider.query_call_count)

    response = search(embedded_index, request)

    assert response.results[0].reason is SearchMatchReason.RELATED_CONCEPT
    assert response.results[0].match_type is RelevanceType.RELATED
    assert response.results[0].similarity is not None
    assert response.results[0].similarity >= request.semantic_similarity_threshold
    assert (provider.document_call_count, provider.query_call_count) == calls_before_lookup


def test_persisted_document_vectors_prepare_semantic_search_without_provider_call() -> None:
    provider = DeterministicEmbeddingProvider(dimensions=512)
    embedded_index = embed_search_index(_index(), provider)
    prepared = prepare_persisted_query_embedding(
        SearchRequest(query="affordable housing", semantic_similarity_threshold=0.01),
        embedded_index,
    )

    assert prepared.query_embedding is not None
    assert prepared.embedding_identity == embedded_index.metadata.embedding_identity
    assert provider.query_call_count == 0


def test_similarity_only_expansion_is_bounded_to_twenty_candidates() -> None:
    provider = DeterministicEmbeddingProvider(dimensions=512)
    embedded = embed_search_index(_index(), provider)
    document = embedded.documents[0]
    documents = tuple(
        document.model_copy(
            update={"topic": document.topic.model_copy(update={"id": TopicId(f"topic-{index}")})}
        )
        for index in range(25)
    )
    expanded = embedded.model_copy(
        update={
            "metadata": embedded.metadata.model_copy(update={"document_count": len(documents)}),
            "documents": documents,
        }
    )
    request = prepare_query_embedding(
        SearchRequest(query="airport runway", semantic_similarity_threshold=0.0, limit=100),
        provider,
    )

    response = search(expanded, request)

    assert response.total_matches == 20
    assert len(response.results) == 20


def test_date_filter_is_inclusive_and_excludes_outside_dates() -> None:
    index = _index()

    included = search(
        index,
        SearchRequest(
            query="affordable housing",
            start_date=date(2026, 7, 16),
            end_date=date(2026, 7, 16),
        ),
    )
    excluded = search(
        index,
        SearchRequest(query="affordable housing", start_date=date(2026, 7, 17)),
    )

    assert included.total_matches == 1
    assert excluded.total_matches == 0
