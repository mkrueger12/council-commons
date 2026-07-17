from datetime import date

import pytest

from apps.streamlit.presentation import (
    CORPUS_LIMITATION,
    format_date_range,
    format_timestamp,
    format_timestamp_range,
)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (None, "Timestamp unavailable"),
        (0.0, "00:00"),
        (65.0, "01:05"),
        (3661.0, "1:01:01"),
    ],
)
def test_format_timestamp(seconds: float | None, expected: str) -> None:
    assert format_timestamp(seconds) == expected


def test_format_timestamp_range_handles_partial_offsets() -> None:
    assert format_timestamp_range(None, None) == "Timestamp unavailable"
    assert format_timestamp_range(65.0, None) == "01:05"
    assert format_timestamp_range(65.0, 95.0) == "01:05 - 01:35"


def test_date_range_keeps_the_reporting_year_visible() -> None:
    assert format_date_range(date(2026, 6, 1), date(2026, 6, 30)) == "Jun 1 - Jun 30, 2026"


def test_limitation_copy_names_scope_and_disclaims_public_opinion() -> None:
    assert "San Diego City Council meeting corpus only" in CORPUS_LIMITATION
    assert "all San Diego government activity" in CORPUS_LIMITATION
    assert "public opinion" in CORPUS_LIMITATION
    assert "all San Diego residents" in CORPUS_LIMITATION
