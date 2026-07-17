from packages.civic_domain.models import Transcript
from packages.enrichment.models import TranscriptWindow, WindowSegment


def create_transcript_windows(
    transcript: Transcript,
    *,
    window_segments: int,
    overlap: int,
) -> tuple[TranscriptWindow, ...]:
    """Split an ordered transcript into deterministic fixed, overlapping windows."""
    if window_segments < 1:
        msg = "window_segments must be at least one"
        raise ValueError(msg)
    if overlap < 0 or overlap >= window_segments:
        msg = "overlap must be non-negative and smaller than window_segments"
        raise ValueError(msg)

    step = window_segments - overlap
    windows: list[TranscriptWindow] = []
    for start_index in range(0, len(transcript.segments), step):
        source_segments = transcript.segments[start_index : start_index + window_segments]
        if not source_segments:
            break
        segments = tuple(
            WindowSegment(
                id=str(segment.id),
                sequence=segment.sequence,
                start_seconds=segment.start_seconds,
                end_seconds=segment.end_seconds,
                speaker_label=segment.speaker.label if segment.speaker is not None else None,
                text=segment.text,
            )
            for segment in source_segments
        )
        starts = [
            segment.start_seconds for segment in segments if segment.start_seconds is not None
        ]
        ends = [segment.end_seconds for segment in segments if segment.end_seconds is not None]
        first_sequence = segments[0].sequence
        last_sequence = segments[-1].sequence
        windows.append(
            TranscriptWindow(
                id=f"{transcript.meeting_id}:window:{first_sequence}-{last_sequence}",
                ordinal=len(windows),
                meeting_id=str(transcript.meeting_id),
                segments=segments,
                start_seconds=min(starts) if starts else None,
                end_seconds=max(ends) if ends else None,
            )
        )
        if start_index + window_segments >= len(transcript.segments):
            break
    return tuple(windows)
