from __future__ import annotations

import json
from datetime import UTC, datetime
from io import StringIO
from typing import cast

import pytest
from pydantic import ValidationError

from packages.civic_domain.models import MeetingId
from packages.observability import (
    DownloadEvent,
    EventOutcome,
    EventScope,
    ModelCallEvent,
    StructuredJsonLogger,
    TranscriptionEvent,
    event_to_json,
    redact_secrets,
)

NOW = datetime(2026, 7, 16, 12, 30, tzinfo=UTC)


def make_transcription_event() -> TranscriptionEvent:
    return TranscriptionEvent(
        occurred_at=NOW,
        outcome=EventOutcome.SUCCEEDED,
        pipeline_version="transcription-v2",
        duration_seconds=4.25,
        retry_count=1,
        validation_failure_count=0,
        meeting_id=MeetingId("meeting-123"),
        provider="google-cloud-speech",
        model_version="chirp-3",
        audio_minutes=42.5,
        transcript_segment_count=300,
        estimated_cost_usd=0.68,
    )


@pytest.mark.parametrize(
    "event_type",
    [TranscriptionEvent, DownloadEvent],
)
def test_meeting_events_require_a_stable_meeting_id(
    event_type: type[TranscriptionEvent | DownloadEvent],
) -> None:
    common: object = {
        "occurred_at": NOW,
        "outcome": EventOutcome.STARTED,
        "pipeline_version": "pipeline-v1",
    }
    with pytest.raises(ValidationError, match="meeting_id"):
        event_type.model_validate(common)


def test_meeting_scoped_model_calls_require_a_meeting_id() -> None:
    with pytest.raises(ValidationError, match="meeting_id"):
        ModelCallEvent(
            occurred_at=NOW,
            outcome=EventOutcome.SUCCEEDED,
            pipeline_version="enrichment-v1",
            scope=EventScope.MEETING,
            provider="google",
            model_version="gemini-2.5-flash",
            operation="topic-extraction",
            input_tokens=100,
            output_tokens=20,
            estimated_cost_usd=0.01,
        )


def test_secrets_are_redacted_from_every_serialized_string() -> None:
    event = DownloadEvent(
        occurred_at=NOW,
        outcome=EventOutcome.FAILED,
        pipeline_version="ingestion-v1",
        meeting_id=MeetingId("meeting-123"),
        source_url=(
            "https://service-user:service-password@example.test/media?access_token=top-secret"
        ),
        detail="Authorization: Bearer vendor-credential; api_key=another-secret",
    )

    serialized = event_to_json(event)

    assert "service-password" not in serialized
    assert "top-secret" not in serialized
    assert "vendor-credential" not in serialized
    assert "another-secret" not in serialized
    assert serialized.count("[REDACTED]") >= 3


def test_redaction_handles_standalone_vendor_credentials() -> None:
    credential = "AIza" + ("a" * 32)
    jwt = "eyJheader.payload.signature"

    redacted = redact_secrets(f"key={credential}, bearer=Bearer abc123, jwt={jwt}")

    assert credential not in redacted
    assert "abc123" not in redacted
    assert jwt not in redacted


def test_structured_json_is_deterministic_and_line_delimited() -> None:
    event = make_transcription_event()
    sink = StringIO()
    logger = StructuredJsonLogger(sink)

    first = logger.emit(event)
    second = event_to_json(event)
    parsed = cast("dict[str, object]", json.loads(first))

    assert first == second
    assert sink.getvalue() == f"{first}\n"
    assert list(parsed) == sorted(parsed)
    assert parsed["event_name"] == "meeting.transcription"
    assert parsed["meeting_id"] == "meeting-123"
    assert parsed["retry_count"] == 1
    assert parsed["pipeline_version"] == "transcription-v2"
