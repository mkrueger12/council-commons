from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from packages.civic_domain.config import Environment, PersistenceBackend
from packages.persistence.serialization import deserialize_document
from packages.search import LocalJsonSearchIndexStore
from scripts.seed_demo import DEMO_MEETING_COUNT, DemoSeedError, main, seed_demo

if TYPE_CHECKING:
    from pathlib import Path


def test_seed_creates_exact_complete_demo_and_is_byte_idempotent(tmp_path: Path) -> None:
    data_path = tmp_path / "local-data.json"
    index_path = tmp_path / "search-index.json"

    first = seed_demo(data_path, index_path)
    first_data = data_path.read_bytes()
    first_index = index_path.read_bytes()
    second = seed_demo(data_path, index_path)

    assert second == first
    assert data_path.read_bytes() == first_data
    assert index_path.read_bytes() == first_index

    document = deserialize_document(first_data)
    assert len(document.meetings) == DEMO_MEETING_COUNT == 30
    assert len(document.transcripts) == DEMO_MEETING_COUNT
    assert len(document.meeting_topics) == DEMO_MEETING_COUNT * 3
    assert len(document.topic_aggregates) == 5
    assert all(
        meeting.title.startswith("[SYNTHETIC DEMO]") for meeting in document.meetings.values()
    )
    assert all(
        "synthetic" in str(meeting.source_url).casefold() for meeting in document.meetings.values()
    )
    assert all(
        segment.start_seconds is not None and segment.end_seconds is not None
        for transcript in document.transcripts.values()
        for segment in transcript.segments
    )
    assert all(
        sum(topic.meeting_id == meeting.id for topic in document.meeting_topics.values()) == 3
        for meeting in document.meetings.values()
    )

    dates = tuple(meeting.occurred_at.date() for meeting in document.meetings.values())
    assert max(dates) - min(dates) >= timedelta(days=30)
    index = LocalJsonSearchIndexStore(index_path).load()
    assert index is not None
    assert index.metadata.document_count == DEMO_MEETING_COUNT * 3
    assert index.metadata.embedding_identity is not None
    assert all(document.embedding is not None for document in index.documents)


def test_seed_refuses_production_before_creating_artifacts(tmp_path: Path) -> None:
    data_path = tmp_path / "local-data.json"
    index_path = tmp_path / "search-index.json"

    with pytest.raises(DemoSeedError, match="disabled in production"):
        seed_demo(
            data_path,
            index_path,
            environment=Environment.PRODUCTION,
        )

    assert not data_path.exists()
    assert not index_path.exists()


def test_seed_refuses_non_local_persistence(tmp_path: Path) -> None:
    with pytest.raises(DemoSeedError, match="only supports the local"):
        seed_demo(
            tmp_path / "local-data.json",
            tmp_path / "search-index.json",
            persistence_backend=PersistenceBackend.BIGQUERY,
        )


def test_seed_refuses_to_overwrite_one_artifact_with_the_other(tmp_path: Path) -> None:
    path = tmp_path / "shared.json"

    with pytest.raises(DemoSeedError, match="paths must be distinct"):
        seed_demo(path, path)

    assert not path.exists()


def test_cli_refuses_production_and_clearly_labels_local_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    data_path = tmp_path / "local-data.json"
    index_path = tmp_path / "search-index.json"
    arguments = (
        "--data-path",
        str(data_path),
        "--search-index-path",
        str(index_path),
    )
    monkeypatch.setenv("COUNCIL_ENVIRONMENT", "production")
    monkeypatch.setenv("COUNCIL_PERSISTENCE_BACKEND", "local")

    assert main(arguments) == 2
    assert "disabled in production" in capsys.readouterr().err
    assert not data_path.exists()
    assert not index_path.exists()

    monkeypatch.setenv("COUNCIL_ENVIRONMENT", "local")
    assert main(arguments) == 0
    output = capsys.readouterr().out
    assert "exactly 30 SYNTHETIC" in output
    assert "does NOT satisfy the required real 30-meeting release corpus" in output
