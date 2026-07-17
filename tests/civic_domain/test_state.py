import pytest

from packages.civic_domain.models import ProcessingStatus
from packages.civic_domain.state import InvalidStateTransitionError, transition


def test_state_machine_accepts_documented_path() -> None:
    states = list(ProcessingStatus)
    expected_path = [
        ProcessingStatus.DISCOVERED,
        ProcessingStatus.METADATA_FETCHED,
        ProcessingStatus.RECORDING_AVAILABLE,
        ProcessingStatus.TRANSCRIPTION_PENDING,
        ProcessingStatus.TRANSCRIBED,
        ProcessingStatus.ENRICHMENT_PENDING,
        ProcessingStatus.ENRICHED,
        ProcessingStatus.AGGREGATED,
    ]
    assert all(state in states for state in expected_path)
    current = expected_path[0]
    for target in expected_path[1:]:
        current = transition(current, target)
    assert current is ProcessingStatus.AGGREGATED


def test_state_machine_rejects_skipped_stage() -> None:
    with pytest.raises(InvalidStateTransitionError, match="discovered -> enriched"):
        transition(ProcessingStatus.DISCOVERED, ProcessingStatus.ENRICHED)


def test_state_machine_allows_idempotent_transition() -> None:
    assert (
        transition(ProcessingStatus.TRANSCRIBED, ProcessingStatus.TRANSCRIBED)
        is ProcessingStatus.TRANSCRIBED
    )
