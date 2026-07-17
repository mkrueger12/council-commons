from __future__ import annotations

import os
import tempfile
from pathlib import Path
from threading import RLock
from typing import Protocol, runtime_checkable

from pydantic import ValidationError

from packages.persistence.contracts import ObjectKey, ObjectStore
from packages.search.models import SearchIndex

_DEFAULT_OBJECT_KEY = ObjectKey("search/search-index.json")


class SearchIndexFormatError(ValueError):
    """Raised when a persisted search index fails its Pydantic boundary."""


@runtime_checkable
class SearchIndexStore(Protocol):
    def save(self, index: SearchIndex) -> None: ...

    def load(self) -> SearchIndex | None: ...


class LocalJsonSearchIndexStore:
    """Atomic local persistence for a separate, precomputed search index file."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = RLock()

    def save(self, index: SearchIndex) -> None:
        ordered = index.model_copy(
            update={
                "documents": tuple(
                    sorted(index.documents, key=lambda document: str(document.topic.id))
                )
            }
        )
        serialized = f"{ordered.model_dump_json(indent=2)}\n".encode()
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=self._path.parent,
                    prefix=f".{self._path.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as temporary_file:
                    temporary_path = Path(temporary_file.name)
                    temporary_file.write(serialized)
                    temporary_file.flush()
                    os.fsync(temporary_file.fileno())
                temporary_path.replace(self._path)
                directory_fd = os.open(self._path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            finally:
                if temporary_path is not None:
                    temporary_path.unlink(missing_ok=True)

    def load(self) -> SearchIndex | None:
        with self._lock:
            if not self._path.exists():
                return None
            try:
                return SearchIndex.model_validate_json(self._path.read_bytes())
            except ValidationError as error:
                msg = f"invalid local search index document: {self._path}"
                raise SearchIndexFormatError(msg) from error


class ObjectStoreSearchIndexStore:
    """Persist the precomputed index through the vendor-neutral artifact boundary."""

    def __init__(
        self,
        object_store: ObjectStore,
        *,
        key: ObjectKey = _DEFAULT_OBJECT_KEY,
    ) -> None:
        self._object_store = object_store
        self._key = key

    def save(self, index: SearchIndex) -> None:
        ordered = index.model_copy(
            update={
                "documents": tuple(
                    sorted(index.documents, key=lambda document: str(document.topic.id))
                )
            }
        )
        content = f"{ordered.model_dump_json(indent=2)}\n".encode()
        uri = self._object_store.uri_for(self._key)
        if self._object_store.exists(uri) and self._object_store.get(uri) == content:
            return
        self._object_store.put(self._key, content, content_type="application/json")

    def load(self) -> SearchIndex | None:
        uri = self._object_store.uri_for(self._key)
        if not self._object_store.exists(uri):
            return None
        try:
            return SearchIndex.model_validate_json(self._object_store.get(uri))
        except ValidationError as error:
            msg = f"invalid object-store search index: {uri}"
            raise SearchIndexFormatError(msg) from error
