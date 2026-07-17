"""Evidence-backed persisted hybrid search."""

from packages.search.embeddings import (
    DeterministicEmbeddingProvider,
    EmbeddingProvider,
    EmbeddingProviderResponseError,
    GeminiVertexEmbeddingProvider,
)
from packages.search.engine import EmbeddingCompatibilityError, search
from packages.search.indexing import (
    SearchIndexBuildError,
    build_search_index,
    embed_search_index,
    prepare_persisted_query_embedding,
    prepare_query_embedding,
)
from packages.search.models import (
    EmbeddingIdentity,
    EmbeddingVector,
    IndexedTopicEvidence,
    SearchHit,
    SearchIndex,
    SearchIndexDocument,
    SearchIndexMetadata,
    SearchRequest,
    SearchResponse,
    cosine_similarity,
)
from packages.search.persistence import (
    LocalJsonSearchIndexStore,
    ObjectStoreSearchIndexStore,
    SearchIndexFormatError,
    SearchIndexStore,
)

__all__ = [
    "DeterministicEmbeddingProvider",
    "EmbeddingCompatibilityError",
    "EmbeddingIdentity",
    "EmbeddingProvider",
    "EmbeddingProviderResponseError",
    "EmbeddingVector",
    "GeminiVertexEmbeddingProvider",
    "IndexedTopicEvidence",
    "LocalJsonSearchIndexStore",
    "ObjectStoreSearchIndexStore",
    "SearchHit",
    "SearchIndex",
    "SearchIndexBuildError",
    "SearchIndexDocument",
    "SearchIndexFormatError",
    "SearchIndexMetadata",
    "SearchIndexStore",
    "SearchRequest",
    "SearchResponse",
    "build_search_index",
    "cosine_similarity",
    "embed_search_index",
    "prepare_persisted_query_embedding",
    "prepare_query_embedding",
    "search",
]
