from packages.persistence.serialization import (
    RepositoryDocument,
    deserialize_document,
    serialize_document,
)
from tests.persistence.test_local_json import make_meeting


def test_document_serialization_is_stable_regardless_of_insertion_order() -> None:
    first = make_meeting("meeting-1")
    second = make_meeting("meeting-2")
    forward = RepositoryDocument(meetings={str(first.id): first, str(second.id): second})
    reverse = RepositoryDocument(meetings={str(second.id): second, str(first.id): first})

    serialized = serialize_document(forward)

    assert serialized == serialize_document(reverse)
    assert deserialize_document(serialized) == forward
