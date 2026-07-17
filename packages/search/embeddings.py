from __future__ import annotations

import hashlib
import re
import time
from typing import TYPE_CHECKING, Protocol, cast, runtime_checkable

from google import genai
from google.genai import types
from pydantic import ValidationError

from packages.civic_domain.models import ProviderCallUsage
from packages.search.models import EmbeddingIdentity, EmbeddingVector

if TYPE_CHECKING:
    from packages.civic_domain.config import Settings

_TOKEN_PATTERN = re.compile(r"[^\W_]+", re.UNICODE)


@runtime_checkable
class EmbeddingProvider(Protocol):
    @property
    def identity(self) -> EmbeddingIdentity: ...

    def embed_documents(self, texts: tuple[str, ...]) -> tuple[EmbeddingVector, ...]: ...

    def embed_query(self, text: str) -> EmbeddingVector: ...

    def drain_usage(self) -> tuple[ProviderCallUsage, ...]: ...


class EmbedContent(Protocol):
    def __call__(
        self,
        *,
        model: str,
        contents: list[str],
        config: types.EmbedContentConfig,
    ) -> types.EmbedContentResponse: ...


class EmbeddingProviderResponseError(RuntimeError):
    """Raised when an embedding provider returns malformed vectors."""


class _VertexEmbedContent:
    def __init__(self, *, project: str, location: str) -> None:
        self._client = genai.Client(vertexai=True, project=project, location=location)

    def __call__(
        self,
        *,
        model: str,
        contents: list[str],
        config: types.EmbedContentConfig,
    ) -> types.EmbedContentResponse:
        return self._client.models.embed_content(
            model=model,
            contents=cast("types.ContentListUnion", contents),
            config=config,
        )


class GeminiVertexEmbeddingProvider:
    """Narrow google-genai Vertex AI adapter for offline search embedding jobs."""

    def __init__(
        self,
        *,
        model: str,
        dimensions: int = 768,
        project: str | None = None,
        location: str = "us-central1",
        embed_content: EmbedContent | None = None,
    ) -> None:
        self._identity = EmbeddingIdentity(
            provider="google-vertex-ai",
            model=model,
            dimensions=dimensions,
        )
        if embed_content is None:
            if project is None or not project.strip():
                msg = "a GCP project is required for the Vertex AI embedding adapter"
                raise ValueError(msg)
            embed_content = _VertexEmbedContent(project=project, location=location)
        self._embed_content = embed_content
        self._usage: list[ProviderCallUsage] = []

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        dimensions: int = 768,
    ) -> GeminiVertexEmbeddingProvider:
        return cls(
            model=settings.gemini_embedding_model,
            dimensions=dimensions,
            project=settings.gcp_project,
            location=settings.gcp_location,
        )

    @property
    def identity(self) -> EmbeddingIdentity:
        return self._identity

    def embed_documents(self, texts: tuple[str, ...]) -> tuple[EmbeddingVector, ...]:
        return self._embed(texts, task_type="RETRIEVAL_DOCUMENT")

    def embed_query(self, text: str) -> EmbeddingVector:
        vectors = self._embed((text,), task_type="RETRIEVAL_QUERY")
        return vectors[0]

    def drain_usage(self) -> tuple[ProviderCallUsage, ...]:
        usage = tuple(self._usage)
        self._usage.clear()
        return usage

    def _embed(self, texts: tuple[str, ...], *, task_type: str) -> tuple[EmbeddingVector, ...]:
        if not texts:
            return ()
        if any(not text.strip() for text in texts):
            msg = "embedding input text must be non-empty"
            raise ValueError(msg)
        started_at = time.perf_counter()
        response = self._embed_content(
            model=self.identity.model,
            contents=list(texts),
            config=types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=self.identity.dimensions,
            ),
        )
        embeddings = response.embeddings
        if embeddings is None or len(embeddings) != len(texts):
            msg = "embedding provider returned an unexpected vector count"
            raise EmbeddingProviderResponseError(msg)
        try:
            vectors = tuple(
                EmbeddingVector(values=tuple(embedding.values or ())) for embedding in embeddings
            )
        except ValidationError as error:
            msg = "embedding provider returned an invalid vector"
            raise EmbeddingProviderResponseError(msg) from error
        if any(len(vector.values) != self.identity.dimensions for vector in vectors):
            msg = "embedding provider returned a vector with unexpected dimensions"
            raise EmbeddingProviderResponseError(msg)
        token_count = sum(
            int(embedding.statistics.token_count or 0)
            for embedding in embeddings
            if embedding.statistics is not None
        )
        self._usage.append(
            ProviderCallUsage(
                provider=self.identity.provider,
                model=self.identity.model,
                operation=f"embedding.{task_type.casefold()}",
                input_units=token_count,
                duration_seconds=time.perf_counter() - started_at,
            )
        )
        return vectors


class DeterministicEmbeddingProvider:
    """Stable local fake based on hashed word counts; it performs no network calls."""

    def __init__(self, *, dimensions: int = 64, model: str = "deterministic-hash-v1") -> None:
        self._identity = EmbeddingIdentity(
            provider="deterministic-local",
            model=model,
            dimensions=dimensions,
        )
        self._document_call_count = 0
        self._query_call_count = 0

    @property
    def identity(self) -> EmbeddingIdentity:
        return self._identity

    @property
    def document_call_count(self) -> int:
        return self._document_call_count

    @property
    def query_call_count(self) -> int:
        return self._query_call_count

    def embed_documents(self, texts: tuple[str, ...]) -> tuple[EmbeddingVector, ...]:
        self._document_call_count += 1
        return tuple(self._embed(text) for text in texts)

    def embed_query(self, text: str) -> EmbeddingVector:
        self._query_call_count += 1
        return self._embed(text)

    def drain_usage(self) -> tuple[ProviderCallUsage, ...]:
        return ()

    def _embed(self, text: str) -> EmbeddingVector:
        if not text.strip():
            msg = "embedding input text must be non-empty"
            raise ValueError(msg)
        tokens = _TOKEN_PATTERN.findall(text.casefold()) or [text.casefold()]
        values = [0.0] * self.identity.dimensions
        for token in tokens:
            digest = hashlib.sha256(token.encode()).digest()
            bucket = int.from_bytes(digest[:8], byteorder="big") % self.identity.dimensions
            values[bucket] += 1.0
        return EmbeddingVector(values=tuple(values))
