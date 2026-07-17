from datetime import UTC, datetime

from packages.civic_domain.models import (
    MeetingId,
    RecordingId,
    Transcript,
    TranscriptSegment,
    TranscriptSegmentId,
)

SegmentSpec = tuple[float | None, float | None, str]


def make_transcript(
    *segments: SegmentSpec,
    meeting_id: str = "meeting-1",
) -> Transcript:
    end_times = [end for _, end, _ in segments if end is not None]
    return Transcript(
        meeting_id=MeetingId(meeting_id),
        recording_id=RecordingId(f"recording-{meeting_id}"),
        language="en-US",
        duration_seconds=max(end_times) if end_times else None,
        segments=tuple(
            TranscriptSegment(
                id=TranscriptSegmentId(f"segment-{index}"),
                sequence=index,
                start_seconds=start,
                end_seconds=end,
                text=text,
            )
            for index, (start, end, text) in enumerate(segments)
        ),
        provider="test",
        model="test-transcriber",
        transcription_version="transcription-v1",
        created_at=datetime(2026, 7, 16, tzinfo=UTC),
    )
