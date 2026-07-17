from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from packages.civic_domain.models import (
    MeetingId,
    RecordingId,
    Transcript,
    TranscriptSegment,
    TranscriptSegmentId,
)


def test_transcript_requires_ordered_unique_segments() -> None:
    with pytest.raises(ValidationError, match="unique ascending"):
        Transcript(
            meeting_id=MeetingId("meeting-1"),
            recording_id=RecordingId("recording-1"),
            language="en-US",
            segments=(
                TranscriptSegment(id=TranscriptSegmentId("segment-2"), sequence=2, text="Second"),
                TranscriptSegment(id=TranscriptSegmentId("segment-1"), sequence=1, text="First"),
            ),
            provider="test",
            model="test",
            transcription_version="test-v1",
            created_at=datetime.now(tz=UTC),
        )


def test_segment_rejects_reversed_timestamps() -> None:
    with pytest.raises(ValidationError, match="must not precede"):
        TranscriptSegment(
            id=TranscriptSegmentId("segment-1"),
            sequence=0,
            start_seconds=10,
            end_seconds=5,
            text="Invalid offsets",
        )
