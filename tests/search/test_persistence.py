import hashlib
from pathlib import Path

from packages.persistence import ObjectKey, ObjectUri, StoredObject
from packages.search import (
    LocalJsonSearchIndexStore,
    ObjectStoreSearchIndexStore,
    SearchIndexStore,
    build_search_index,
)
from tests.search.factories import make_search_records


class _MemoryObjectStore:
    def __init__(self) -> None:
        self.objects: dict[ObjectUri, bytes] = {}

    def put(
        self,
        key: ObjectKey,
        content: bytes,
        *,
        content_type: str | None = None,
    ) -> StoredObject:
        uri = self.uri_for(key)
        self.objects[uri] = content
        return StoredObject(
            uri=uri,
            key=key,
            size_bytes=len(content),
            content_sha256=hashlib.sha256(content).hexdigest(),
            content_type=content_type,
        )

    def get(self, uri: ObjectUri) -> bytes:
        return self.objects[uri]

    def exists(self, uri: ObjectUri) -> bool:
        return uri in self.objects

    def uri_for(self, key: ObjectKey) -> ObjectUri:
        return ObjectUri(f"gs://test-bucket/{key}")


def test_local_search_index_round_trip_is_separate_and_deterministic(tmp_path: Path) -> None:
    meeting, topic, transcript = make_search_records()
    index = build_search_index((meeting,), (topic,), (transcript,), index_version="search-v1")
    path = tmp_path / "search-index.json"
    store = LocalJsonSearchIndexStore(path)
    boundary: SearchIndexStore = store

    assert boundary.load() is None
    boundary.save(index)
    first_serialization = path.read_bytes()
    boundary.save(index)

    assert boundary.load() == index
    assert path.read_bytes() == first_serialization
    assert tuple(tmp_path.glob("*.tmp")) == ()


def test_object_store_search_index_round_trip_is_idempotent() -> None:
    meeting, topic, transcript = make_search_records()
    index = build_search_index((meeting,), (topic,), (transcript,), index_version="search-v1")
    object_store = _MemoryObjectStore()
    store = ObjectStoreSearchIndexStore(object_store)

    assert store.load() is None
    store.save(index)
    first_content = tuple(object_store.objects.values())
    store.save(index)

    assert store.load() == index
    assert tuple(object_store.objects.values()) == first_content
