from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Protocol

from packages.persistence.contracts import ObjectKey

if TYPE_CHECKING:
    from packages.civic_domain.models import Transcript
    from packages.enrichment.models import EnrichmentResult
    from packages.persistence.contracts import ObjectStore


def transcript_fingerprint(transcript: Transcript) -> str:
    serialized = transcript.model_dump_json()
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def enrichment_cache_key(transcript: Transcript, enrichment_version: str) -> str:
    if not enrichment_version.strip():
        msg = "enrichment_version must not be blank"
        raise ValueError(msg)
    identity = f"{transcript_fingerprint(transcript)}:{enrichment_version}"
    return f"enrichment:{hashlib.sha256(identity.encode('utf-8')).hexdigest()}"


class EnrichmentCache(Protocol):
    def get(self, key: str) -> EnrichmentResult | None: ...

    def put(self, key: str, value: EnrichmentResult) -> None: ...


class InMemoryEnrichmentCache:
    def __init__(self) -> None:
        self._values: dict[str, EnrichmentResult] = {}

    def get(self, key: str) -> EnrichmentResult | None:
        return self._values.get(key)

    def put(self, key: str, value: EnrichmentResult) -> None:
        if value.cache_key != key:
            msg = "cache key does not match the enrichment result"
            raise ValueError(msg)
        existing = self._values.get(key)
        if existing is not None and existing != value:
            msg = "an enrichment cache key cannot identify two different results"
            raise ValueError(msg)
        self._values[key] = value


class StructuredOutputCache(Protocol):
    """Content-addressed storage for validated provider outputs."""

    def get(self, key: str) -> str | None: ...

    def put(self, key: str, value: str) -> None: ...


class InMemoryStructuredOutputCache:
    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self._values.get(key)

    def put(self, key: str, value: str) -> None:
        existing = self._values.get(key)
        if existing is not None and existing != value:
            msg = "a structured output cache key cannot identify two different results"
            raise ValueError(msg)
        self._values[key] = value


class ObjectStoreStructuredOutputCache:
    def __init__(
        self,
        object_store: ObjectStore,
        *,
        prefix: str = "transient/enrichment/structured-output",
    ) -> None:
        self._object_store = object_store
        self._prefix = prefix

    def get(self, key: str) -> str | None:
        object_key = self._object_key(key)
        uri = self._object_store.uri_for(object_key)
        if not self._object_store.exists(uri):
            return None
        return self._object_store.get(uri).decode("utf-8")

    def put(self, key: str, value: str) -> None:
        self._object_store.put(
            self._object_key(key),
            value.encode("utf-8"),
            content_type="application/json",
        )

    def _object_key(self, key: str) -> ObjectKey:
        if not key or not key.isalnum():
            msg = "structured output cache keys must be non-empty and alphanumeric"
            raise ValueError(msg)
        return ObjectKey(f"{self._prefix}/{key}.json")
