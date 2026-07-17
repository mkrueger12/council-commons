from math import inf, nan

import pytest
from google.genai import types
from pydantic import ValidationError

from packages.search import (
    EmbeddingCompatibilityError,
    EmbeddingIdentity,
    EmbeddingProviderResponseError,
    EmbeddingVector,
    GeminiVertexEmbeddingProvider,
    SearchRequest,
    build_search_index,
    embed_search_index,
    prepare_query_embedding,
    search,
)
from tests.search.factories import make_search_records


class StubEmbedContent:
    def __init__(
        self,
        responses: tuple[types.EmbedContentResponse, ...],
        *,
        expected_model: str = "gemini-embedding-test",
    ) -> None:
        self._responses = list(responses)
        self._expected_model = expected_model
        self.configs: list[types.EmbedContentConfig] = []

    def __call__(
        self,
        *,
        model: str,
        contents: list[str],
        config: types.EmbedContentConfig,
    ) -> types.EmbedContentResponse:
        assert model == self._expected_model
        assert contents
        self.configs.append(config)
        return self._responses.pop(0)


@pytest.mark.parametrize(
    "values",
    [(), (0.0, 0.0), (nan, 1.0), (inf, 1.0)],
)
def test_embedding_vector_rejects_invalid_values(values: tuple[float, ...]) -> None:
    with pytest.raises(ValidationError):
        EmbeddingVector(values=values)


def test_search_request_rejects_vector_dimension_mismatch() -> None:
    with pytest.raises(ValidationError, match="dimensions"):
        SearchRequest(
            query="housing",
            query_embedding=EmbeddingVector(values=(1.0, 0.0)),
            embedding_identity=EmbeddingIdentity(
                provider="test",
                model="test",
                dimensions=3,
            ),
        )


def test_gemini_vertex_adapter_uses_distinct_retrieval_tasks() -> None:
    generator = StubEmbedContent(
        (
            types.EmbedContentResponse(
                embeddings=[
                    types.ContentEmbedding(
                        values=[1.0, 0.0, 0.0],
                        statistics=types.ContentEmbeddingStatistics(token_count=7),
                    )
                ]
            ),
            types.EmbedContentResponse(
                embeddings=[
                    types.ContentEmbedding(
                        values=[0.0, 1.0, 0.0],
                        statistics=types.ContentEmbeddingStatistics(token_count=3),
                    )
                ]
            ),
        )
    )
    provider = GeminiVertexEmbeddingProvider(
        model="gemini-embedding-test",
        dimensions=3,
        embed_content=generator,
    )

    assert provider.embed_documents(("document",))[0].values == (1.0, 0.0, 0.0)
    assert provider.embed_query("query").values == (0.0, 1.0, 0.0)
    assert [config.task_type for config in generator.configs] == [
        "RETRIEVAL_DOCUMENT",
        "RETRIEVAL_QUERY",
    ]
    assert all(config.output_dimensionality == 3 for config in generator.configs)
    usage = provider.drain_usage()
    assert [item.input_units for item in usage] == [7, 3]
    assert [item.operation for item in usage] == [
        "embedding.retrieval_document",
        "embedding.retrieval_query",
    ]
    assert provider.drain_usage() == ()


def test_gemini_vertex_adapter_rejects_invalid_provider_vector() -> None:
    generator = StubEmbedContent(
        (types.EmbedContentResponse(embeddings=[types.ContentEmbedding(values=[1.0, 0.0])]),)
    )
    provider = GeminiVertexEmbeddingProvider(
        model="gemini-embedding-test",
        dimensions=3,
        embed_content=generator,
    )

    with pytest.raises(EmbeddingProviderResponseError, match="dimensions"):
        provider.embed_query("query")


def test_search_rejects_query_vector_from_another_embedding_model() -> None:
    meeting, topic, transcript = make_search_records()
    index = build_search_index((meeting,), (topic,), (transcript,), index_version="search-v1")
    index_provider = GeminiVertexEmbeddingProvider(
        model="index-model",
        dimensions=2,
        embed_content=StubEmbedContent(
            (types.EmbedContentResponse(embeddings=[types.ContentEmbedding(values=[1.0, 1.0])]),),
            expected_model="index-model",
        ),
    )
    query_provider = GeminiVertexEmbeddingProvider(
        model="query-model",
        dimensions=2,
        embed_content=StubEmbedContent(
            (types.EmbedContentResponse(embeddings=[types.ContentEmbedding(values=[1.0, 1.0])]),),
            expected_model="query-model",
        ),
    )
    embedded_index = embed_search_index(index, index_provider)
    request = prepare_query_embedding(SearchRequest(query="housing"), query_provider)

    with pytest.raises(EmbeddingCompatibilityError, match="identities"):
        search(embedded_index, request)
