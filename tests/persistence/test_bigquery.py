import pytest

from packages.persistence import BigQueryRepository, Repository


def test_bigquery_repository_satisfies_vendor_neutral_protocol_without_connecting() -> None:
    repository = BigQueryRepository(project="test-project", dataset="council_commons")
    boundary: Repository = repository

    assert isinstance(boundary, Repository)


@pytest.mark.parametrize(
    ("project", "dataset"),
    [
        ("INVALID", "council_commons"),
        ("test-project", "invalid-dataset"),
    ],
)
def test_bigquery_repository_rejects_unsafe_identifiers(project: str, dataset: str) -> None:
    with pytest.raises(ValueError, match="identifier"):
        BigQueryRepository(project=project, dataset=dataset)
