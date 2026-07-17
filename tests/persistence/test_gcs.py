import pytest

from packages.persistence import ObjectKey, ObjectStore, ObjectUri
from packages.persistence.gcs import (
    GCSObjectStore,
    parse_gcs_uri,
    validate_bucket_name,
    validate_object_key,
)


def test_gcs_uri_round_trip_uses_canonical_encoding() -> None:
    store = GCSObjectStore(bucket="council-artifacts")
    store_boundary: ObjectStore = store
    key = validate_object_key("transcripts/meeting 1.json")

    uri = store_boundary.uri_for(key)

    assert uri == "gs://council-artifacts/transcripts/meeting%201.json"
    assert parse_gcs_uri(str(uri)).key == key


@pytest.mark.parametrize(
    "key",
    ["", "/absolute", "trailing/", "a//b", "a/../b", "a/./b", "a\\b"],
)
def test_object_key_rejects_unsafe_paths(key: str) -> None:
    with pytest.raises(ValueError, match="object key"):
        validate_object_key(key)


@pytest.mark.parametrize(
    "uri",
    [
        "https://council-artifacts/object",
        "gs://council-artifacts/a/../b",
        "gs://council-artifacts/a%2fb",
        "gs://council-artifacts/object?generation=1",
        "gs://council-artifacts/object#fragment",
    ],
)
def test_gcs_uri_rejects_ambiguous_or_unsafe_forms(uri: str) -> None:
    with pytest.raises(ValueError, match=r"URI|object key"):
        parse_gcs_uri(uri)


def test_store_rejects_cross_bucket_uri_before_accessing_cloud() -> None:
    store = GCSObjectStore(bucket="council-artifacts")

    with pytest.raises(ValueError, match="different bucket"):
        store.get(ObjectUri("gs://other-artifacts/object.json"))


def test_typed_key_is_revalidated_at_store_boundary() -> None:
    store = GCSObjectStore(bucket="council-artifacts")

    with pytest.raises(ValueError, match="object key"):
        store.uri_for(ObjectKey("../unsafe"))


def test_bucket_name_rejects_ip_addresses() -> None:
    with pytest.raises(ValueError, match="IP address"):
        validate_bucket_name("127.0.0.1")


def test_store_rejects_nonpositive_upload_timeout() -> None:
    with pytest.raises(ValueError, match="timeout"):
        GCSObjectStore(bucket="council-artifacts", upload_timeout_seconds=0)
