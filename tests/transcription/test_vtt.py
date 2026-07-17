from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import HttpUrl, ValidationError

from packages.civic_domain.models import MeetingId, RecordingId, Transcript
from packages.transcription.errors import MalformedTranscriptionResponseError
from packages.transcription.models import transcription_cache_key
from packages.transcription.vtt import (
    MAX_VTT_BYTES,
    OfficialVttTranscriptProvider,
    OfficialVttTranscriptRequest,
    parse_webvtt,
)

_FIXTURE_DIRECTORY = (
    Path(__file__).resolve().parents[2] / "evaluations" / "fixtures" / "transcription"
)
_SOURCE_URL = "https://sandiego.granicus.com/videos/9475/captions.vtt"
_CREATED_AT = datetime(2026, 7, 16, 12, 0, tzinfo=UTC)


def _fixture_bytes(name: str) -> bytes:
    return (_FIXTURE_DIRECTORY / name).read_bytes()


def _request(
    vtt_bytes: bytes,
    *,
    meeting_id: str = "san-diego-city-council:granicus:9475",
    recording_id: str = "granicus-media:a5a3b37a",
) -> OfficialVttTranscriptRequest:
    return OfficialVttTranscriptRequest(
        meeting_id=MeetingId(meeting_id),
        recording_id=RecordingId(recording_id),
        source_url=HttpUrl(_SOURCE_URL),
        content_sha256=hashlib.sha256(vtt_bytes).hexdigest(),
        vtt_bytes=vtt_bytes,
        language_code="en-US",
    )


def test_parser_preserves_timestamps_identifiers_and_settings_in_source_order() -> None:
    parsed = parse_webvtt(
        _fixture_bytes("official_granicus_sample.vtt"),
        capture_speaker_labels=True,
    )

    assert [cue.identifier for cue in parsed.cues] == [
        "opening-cue",
        "public-comment",
        "closing-cue",
    ]
    assert [(cue.start_seconds, cue.end_seconds) for cue in parsed.cues] == [
        (1.25, 3.5),
        (3.5, 6.075),
        (3_723.004, 3_725.25),
    ]
    assert parsed.cues[0].settings == (
        "line:90%",
        "position:50%,middle",
        "align:start",
    )
    assert parsed.cues[1].settings == ("size:80%",)


def test_provider_builds_canonical_official_transcript_with_source_identity() -> None:
    vtt_bytes = _fixture_bytes("official_granicus_sample.vtt")
    request = _request(vtt_bytes)
    provider = OfficialVttTranscriptProvider(
        capture_speaker_labels=True,
        clock=lambda: _CREATED_AT,
    )

    result = provider.transcribe(request)

    assert isinstance(result.transcript, Transcript)
    assert result.recording_content_sha256 == hashlib.sha256(vtt_bytes).hexdigest()
    assert result.transcript.meeting_id == request.meeting_id
    assert result.transcript.recording_id == request.recording_id
    assert result.transcript.duration_seconds == 3_725.25
    assert result.transcript.provider == "official-vtt"
    assert result.transcript.model == "webvtt"
    assert result.transcript.transcription_version == "official-vtt-v2"
    assert result.transcript.segments[0].id == "transcript-segment-0"
    assert "google" not in result.transcript.provider.casefold()
    assert result.cache_key == transcription_cache_key(
        content_sha256=request.content_sha256,
        identity=provider.identity,
        language_code=request.language_code,
    )


def test_markup_is_sanitized_to_plain_text_without_executing_unsafe_containers() -> None:
    vtt_bytes = b"""WEBVTT

cue-1
00:00:01.000 --> 00:00:03.000 align:start
<v Chair><b>Safe</b><script>doBad()</script> &amp; <i>sound</i><00:00:02.000></v>
"""

    parsed = parse_webvtt(vtt_bytes, capture_speaker_labels=True)

    assert parsed.cues[0].text == "Safe & sound"
    assert parsed.cues[0].speaker_label == "Chair"
    assert "<" not in parsed.cues[0].text
    assert "doBad" not in parsed.cues[0].text


def test_speaker_capture_requires_an_explicit_unambiguous_voice_span() -> None:
    vtt_bytes = b"""WEBVTT

00:00:00.000 --> 00:00:01.000
<v Council President>Call to order.

00:00:01.000 --> 00:00:02.000
Council President: This prefix is transcript text.

00:00:02.000 --> 00:00:03.000
<v Speaker A>First</v> <v Speaker B>second</v>
"""

    parsed = parse_webvtt(vtt_bytes, capture_speaker_labels=True)

    assert [cue.speaker_label for cue in parsed.cues] == ["Council President", None, None]
    assert parsed.cues[1].text == "Council President: This prefix is transcript text."


def test_speaker_capture_is_disabled_by_default() -> None:
    parsed = parse_webvtt(_fixture_bytes("official_granicus_sample.vtt"))

    assert all(cue.speaker_label is None for cue in parsed.cues)


@pytest.mark.parametrize(
    "vtt_bytes",
    [
        b"not-webvtt\n\n00:00:00.000 --> 00:00:01.000\nText",
        b"WEBVTT\n00:00:00.000 --> 00:00:01.000\nText",
        b"WEBVTT\n\n00:00:00.000 -> 00:00:01.000\nText",
        b"WEBVTT\n\n00:00:00.000 --> 00:00:01.000 malformed-setting\nText",
        b"WEBVTT\n\n00:60.000 --> 00:61.000\nText",
        b"\xffWEBVTT\n\n",
    ],
)
def test_parser_rejects_malformed_webvtt(vtt_bytes: bytes) -> None:
    with pytest.raises(MalformedTranscriptionResponseError):
        parse_webvtt(vtt_bytes)


@pytest.mark.parametrize(
    ("vtt_bytes", "error_match"),
    [
        (
            b"WEBVTT\n\n00:00:02.000 --> 00:00:01.000\nReversed",
            "reversed",
        ),
        (
            b"WEBVTT\n\n00:00:01.000 --> 00:00:01.000\nZero length",
            "zero-length",
        ),
        (
            b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<b></b>",
            "empty text",
        ),
    ],
)
def test_parser_rejects_invalid_individual_cues(vtt_bytes: bytes, error_match: str) -> None:
    with pytest.raises(MalformedTranscriptionResponseError, match=error_match):
        parse_webvtt(vtt_bytes)


def test_parser_accepts_ordered_overlapping_caption_cues() -> None:
    parsed = parse_webvtt(
        b"WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nFirst\n\n"
        b"00:00:01.000 --> 00:00:03.000\nOverlapping"
    )

    assert len(parsed.cues) == 2


def test_parser_rejects_unordered_cues() -> None:
    vtt_bytes = (
        b"WEBVTT\n\n00:00:02.000 --> 00:00:03.000\nSecond\n\n00:00:00.000 --> 00:00:01.000\nFirst"
    )
    with pytest.raises(MalformedTranscriptionResponseError, match="ordered by start time"):
        parse_webvtt(vtt_bytes)


@pytest.mark.parametrize("vtt_bytes", [b"", b"WEBVTT\n\n"])
def test_parser_rejects_empty_input_or_transcript(vtt_bytes: bytes) -> None:
    with pytest.raises(MalformedTranscriptionResponseError, match=r"empty|no non-empty"):
        parse_webvtt(vtt_bytes)


def test_clip_9410_empty_placeholder_is_not_a_transcript() -> None:
    with pytest.raises(MalformedTranscriptionResponseError, match="no non-empty timed cues"):
        parse_webvtt(_fixture_bytes("granicus_clip_9410_empty.vtt"))


def test_request_rejects_a_content_hash_that_does_not_match_the_vtt() -> None:
    vtt_bytes = _fixture_bytes("official_granicus_sample.vtt")

    with pytest.raises(ValidationError, match="does not match"):
        OfficialVttTranscriptRequest(
            meeting_id=MeetingId("meeting-1"),
            recording_id=RecordingId("recording-1"),
            source_url=HttpUrl(_SOURCE_URL),
            content_sha256="0" * 64,
            vtt_bytes=vtt_bytes,
        )


def test_request_and_parser_reject_oversized_input() -> None:
    oversized = b"x" * (MAX_VTT_BYTES + 1)

    with pytest.raises(ValidationError, match="at most"):
        _request(oversized)
    with pytest.raises(MalformedTranscriptionResponseError, match="exceeds"):
        parse_webvtt(oversized)


def test_cache_identity_is_content_bound_while_segment_ids_remain_readable() -> None:
    first_bytes = b"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nFirst"
    second_bytes = b"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nSecond"
    provider = OfficialVttTranscriptProvider(clock=lambda: _CREATED_AT)

    first = provider.transcribe(_request(first_bytes))
    repeated = provider.transcribe(_request(first_bytes))
    changed = provider.transcribe(_request(second_bytes))

    assert first == repeated
    assert first.recording_content_sha256 == hashlib.sha256(first_bytes).hexdigest()
    assert first.transcript.transcription_version == provider.identity.version
    assert first.transcript.segments[0].id == repeated.transcript.segments[0].id
    assert first.cache_key != changed.cache_key
    assert first.transcript.segments[0].id == changed.transcript.segments[0].id
    assert first.transcript.segments[0].text != changed.transcript.segments[0].text
