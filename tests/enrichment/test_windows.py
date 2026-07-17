import pytest

from packages.enrichment.windows import create_transcript_windows
from tests.enrichment.factories import make_transcript


def test_fixed_windows_preserve_order_timestamps_and_overlap() -> None:
    transcript = make_transcript(
        (0.0, 10.0, "First"),
        (10.0, 20.0, "Second"),
        (20.0, 30.0, "Third"),
        (30.0, 40.0, "Fourth"),
        (40.0, 50.0, "Fifth"),
    )

    windows = create_transcript_windows(transcript, window_segments=3, overlap=1)

    assert [[segment.id for segment in window.segments] for window in windows] == [
        ["segment-0", "segment-1", "segment-2"],
        ["segment-2", "segment-3", "segment-4"],
    ]
    assert [(window.start_seconds, window.end_seconds) for window in windows] == [
        (0.0, 30.0),
        (20.0, 50.0),
    ]
    assert [window.ordinal for window in windows] == [0, 1]


@pytest.mark.parametrize(
    ("window_segments", "overlap"),
    [(0, 0), (2, -1), (2, 2), (2, 3)],
)
def test_invalid_window_configuration_is_rejected(
    window_segments: int,
    overlap: int,
) -> None:
    transcript = make_transcript((0.0, 1.0, "Only"))

    with pytest.raises(ValueError, match=r"window_segments|overlap"):
        create_transcript_windows(
            transcript,
            window_segments=window_segments,
            overlap=overlap,
        )
