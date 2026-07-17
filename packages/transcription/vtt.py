from __future__ import annotations

import hashlib
import re
from html import unescape
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Annotated, Self

from pydantic import Field, HttpUrl, ValidationError, model_validator

from packages.civic_domain.models import (
    MeetingId,
    RecordingId,
    SpeakerReference,
    Transcript,
    TranscriptSegment,
    TranscriptSegmentId,
    utc_now,
)
from packages.transcription.errors import MalformedTranscriptionResponseError
from packages.transcription.models import (
    LanguageCode,
    NonEmptyText,
    NonNegativeFiniteFloat,
    ProviderIdentity,
    Sha256Digest,
    TranscriptionBoundaryModel,
    TranscriptionResult,
    transcription_cache_key,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from datetime import datetime

MAX_VTT_BYTES = 8 * 1024 * 1024

_PROVIDER_IDENTITY = ProviderIdentity(
    provider="official-vtt",
    model="webvtt",
    version="official-vtt-v2",
)
_TIMESTAMP_SOURCE = r"(?:\d{2,9}:)?\d{2}:\d{2}\.\d{3}"
_TIMING_PATTERN = re.compile(
    rf"^(?P<start>{_TIMESTAMP_SOURCE})[ \t]+-->[ \t]+"
    rf"(?P<end>{_TIMESTAMP_SOURCE})(?:[ \t]+(?P<settings>.*\S))?[ \t]*$"
)
_TIMESTAMP_TAG_PATTERN = re.compile(rf"<{_TIMESTAMP_SOURCE}>")
_SETTING_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9-]*:[^\s]+$")
_VOICE_TAG_PATTERN = re.compile(
    r"^<v(?:\.[^\s.>]+)*[ \t]+(?P<label>[^>]*)>$",
    re.IGNORECASE,
)
_HEADER_PATTERN = re.compile(r"^WEBVTT(?:[ \t].*)?$")
_WHITESPACE_PATTERN = re.compile(r"\s+")
_UNSAFE_CONTAINER_TAGS = frozenset({"iframe", "math", "object", "script", "style", "svg"})
_MAX_CUE_IDENTIFIER_LENGTH = 1_024
_MAX_SPEAKER_LABEL_LENGTH = 200
_ASCII_CONTROL_LIMIT = 32
_ASCII_DELETE = 127
_SHORT_TIMESTAMP_COMPONENT_COUNT = 2
_MAX_MINUTE_OR_SECOND = 59

VttBytes = Annotated[bytes, Field(min_length=1, max_length=MAX_VTT_BYTES)]
CueIdentifier = Annotated[str, Field(min_length=1, max_length=_MAX_CUE_IDENTIFIER_LENGTH)]
SpeakerLabel = Annotated[str, Field(min_length=1, max_length=_MAX_SPEAKER_LABEL_LENGTH)]


class OfficialVttTranscriptRequest(TranscriptionBoundaryModel):
    meeting_id: MeetingId
    recording_id: RecordingId
    source_url: HttpUrl
    content_sha256: Sha256Digest
    vtt_bytes: VttBytes
    language_code: LanguageCode = "en-US"

    @model_validator(mode="after")
    def validate_content_hash(self) -> Self:
        actual_hash = hashlib.sha256(self.vtt_bytes).hexdigest()
        if actual_hash != self.content_sha256:
            msg = "content_sha256 does not match the supplied VTT bytes"
            raise ValueError(msg)
        return self


class ParsedVttCue(TranscriptionBoundaryModel):
    identifier: CueIdentifier | None = None
    start_seconds: NonNegativeFiniteFloat
    end_seconds: NonNegativeFiniteFloat
    settings: tuple[NonEmptyText, ...] = ()
    text: NonEmptyText
    speaker_label: SpeakerLabel | None = None

    @model_validator(mode="after")
    def validate_offsets(self) -> Self:
        if self.end_seconds <= self.start_seconds:
            msg = "WEBVTT cue end must follow its start"
            raise ValueError(msg)
        return self


class ParsedVttTranscript(TranscriptionBoundaryModel):
    cues: Annotated[tuple[ParsedVttCue, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_timeline(self) -> Self:
        for previous, current in zip(self.cues, self.cues[1:], strict=False):
            if current.start_seconds < previous.start_seconds:
                msg = "WEBVTT cues must be ordered by start time"
                raise ValueError(msg)
        return self


class OfficialVttTranscriptProvider:
    def __init__(
        self,
        *,
        capture_speaker_labels: bool = False,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._capture_speaker_labels = capture_speaker_labels
        self._clock = clock

    @property
    def identity(self) -> ProviderIdentity:
        return _PROVIDER_IDENTITY

    def transcribe(self, request: OfficialVttTranscriptRequest) -> TranscriptionResult:
        parsed = parse_webvtt(
            request.vtt_bytes,
            capture_speaker_labels=self._capture_speaker_labels,
        )
        cache_key = transcription_cache_key(
            content_sha256=request.content_sha256,
            identity=self.identity,
            language_code=request.language_code,
        )
        segments = tuple(
            TranscriptSegment(
                id=_segment_id(sequence),
                sequence=sequence,
                start_seconds=cue.start_seconds,
                end_seconds=cue.end_seconds,
                speaker=(
                    SpeakerReference(label=cue.speaker_label, source=self.identity.provider)
                    if cue.speaker_label is not None
                    else None
                ),
                text=cue.text,
                confidence=None,
            )
            for sequence, cue in enumerate(parsed.cues)
        )
        transcript = Transcript(
            meeting_id=request.meeting_id,
            recording_id=request.recording_id,
            language=request.language_code,
            duration_seconds=parsed.cues[-1].end_seconds,
            segments=segments,
            provider=self.identity.provider,
            model=self.identity.model,
            transcription_version=self.identity.version,
            source_content_sha256=request.content_sha256,
            created_at=self._clock(),
        )
        return TranscriptionResult(
            cache_key=cache_key,
            recording_content_sha256=request.content_sha256,
            transcript=transcript,
        )


def parse_webvtt(
    vtt_bytes: bytes,
    *,
    capture_speaker_labels: bool = False,
) -> ParsedVttTranscript:
    document = _decode_webvtt(vtt_bytes)
    lines = document.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    body_start = _validate_header(lines)
    cues: list[ParsedVttCue] = []
    for cue_index, block in enumerate(_blocks(lines[body_start:])):
        if _is_metadata_block(block):
            continue
        cue = _parse_cue(
            block,
            cue_index=cue_index,
            capture_speaker_labels=capture_speaker_labels,
        )
        if cue is not None:
            cues.append(cue)

    if not cues:
        msg = "WEBVTT input contained no non-empty timed cues"
        raise MalformedTranscriptionResponseError(msg)
    try:
        return ParsedVttTranscript(cues=tuple(cues))
    except ValidationError as exc:
        msg = "WEBVTT cues must be ordered by start time"
        raise MalformedTranscriptionResponseError(msg) from exc


def _decode_webvtt(vtt_bytes: bytes) -> str:
    if not vtt_bytes:
        msg = "WEBVTT input must not be empty"
        raise MalformedTranscriptionResponseError(msg)
    if len(vtt_bytes) > MAX_VTT_BYTES:
        msg = f"WEBVTT input exceeds the {MAX_VTT_BYTES}-byte limit"
        raise MalformedTranscriptionResponseError(msg)
    try:
        document = vtt_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        msg = "WEBVTT input must be valid UTF-8"
        raise MalformedTranscriptionResponseError(msg) from exc
    if "\x00" in document:
        msg = "WEBVTT input must not contain NUL characters"
        raise MalformedTranscriptionResponseError(msg)
    if any(
        (ord(character) < _ASCII_CONTROL_LIMIT and character not in "\t\n\r")
        or ord(character) == _ASCII_DELETE
        for character in document
    ):
        msg = "WEBVTT input contains unsupported control characters"
        raise MalformedTranscriptionResponseError(msg)
    return document


def _validate_header(lines: list[str]) -> int:
    if not lines or _HEADER_PATTERN.fullmatch(lines[0]) is None or "-->" in lines[0]:
        msg = "WEBVTT input must begin with a valid WEBVTT header"
        raise MalformedTranscriptionResponseError(msg)
    separator = next(
        (index for index, line in enumerate(lines[1:], start=1) if not line.strip()),
        None,
    )
    if separator is None:
        if len(lines) == 1:
            return 1
        msg = "WEBVTT header must be followed by a blank line"
        raise MalformedTranscriptionResponseError(msg)
    if any("-->" in line for line in lines[1:separator]):
        msg = "WEBVTT header metadata contains a cue timing line"
        raise MalformedTranscriptionResponseError(msg)
    return separator + 1


def _blocks(lines: list[str]) -> Iterator[tuple[str, ...]]:
    current: list[str] = []
    for line in lines:
        if line.strip():
            current.append(line)
        elif current:
            yield tuple(current)
            current = []
    if current:
        yield tuple(current)


def _is_metadata_block(block: tuple[str, ...]) -> bool:
    first_line = block[0]
    return (
        first_line == "NOTE"
        or first_line.startswith(("NOTE ", "NOTE\t"))
        or first_line in {"REGION", "STYLE"}
    )


def _parse_cue(
    block: tuple[str, ...],
    *,
    cue_index: int,
    capture_speaker_labels: bool,
) -> ParsedVttCue | None:
    identifier: str | None = None
    timing_index = 0
    if "-->" not in block[0]:
        identifier = block[0].strip()
        timing_index = 1
    if timing_index >= len(block):
        msg = f"WEBVTT cue {cue_index} has no timing line"
        raise MalformedTranscriptionResponseError(msg)

    start_milliseconds, end_milliseconds, settings = _parse_timing_line(
        block[timing_index], cue_index=cue_index
    )
    raw_text = "\n".join(block[timing_index + 1 :])
    text, speaker_label = _plain_cue_text(
        raw_text,
        capture_speaker_labels=capture_speaker_labels,
    )
    if not text:
        if (
            start_milliseconds == 0
            and end_milliseconds == 0
            and identifier is None
            and not settings
        ):
            return None
        msg = f"WEBVTT cue {cue_index} contains empty text"
        raise MalformedTranscriptionResponseError(msg)
    if end_milliseconds <= start_milliseconds:
        msg = f"WEBVTT cue {cue_index} has reversed or zero-length timestamps"
        raise MalformedTranscriptionResponseError(msg)
    try:
        return ParsedVttCue(
            identifier=identifier,
            start_seconds=start_milliseconds / 1_000,
            end_seconds=end_milliseconds / 1_000,
            settings=settings,
            text=text,
            speaker_label=speaker_label,
        )
    except ValidationError as exc:
        msg = f"WEBVTT cue {cue_index} failed validation"
        raise MalformedTranscriptionResponseError(msg) from exc


def _parse_timing_line(line: str, *, cue_index: int) -> tuple[int, int, tuple[str, ...]]:
    match = _TIMING_PATTERN.fullmatch(line.strip())
    if match is None:
        msg = f"WEBVTT cue {cue_index} has a malformed timing line"
        raise MalformedTranscriptionResponseError(msg)
    start_milliseconds = _timestamp_milliseconds(match.group("start"), cue_index=cue_index)
    end_milliseconds = _timestamp_milliseconds(match.group("end"), cue_index=cue_index)
    raw_settings = match.group("settings")
    settings = tuple(raw_settings.split()) if raw_settings is not None else ()
    if any(_SETTING_PATTERN.fullmatch(setting) is None for setting in settings):
        msg = f"WEBVTT cue {cue_index} has malformed cue settings"
        raise MalformedTranscriptionResponseError(msg)
    setting_names = [setting.partition(":")[0] for setting in settings]
    if len(setting_names) != len(set(setting_names)):
        msg = f"WEBVTT cue {cue_index} has duplicate cue settings"
        raise MalformedTranscriptionResponseError(msg)
    return start_milliseconds, end_milliseconds, settings


def _timestamp_milliseconds(value: str, *, cue_index: int) -> int:
    components = value.split(":")
    if len(components) == _SHORT_TIMESTAMP_COMPONENT_COUNT:
        hours = 0
        minutes_text, seconds_and_milliseconds = components
    else:
        hours_text, minutes_text, seconds_and_milliseconds = components
        hours = int(hours_text)
    seconds_text, milliseconds_text = seconds_and_milliseconds.split(".")
    minutes = int(minutes_text)
    seconds = int(seconds_text)
    if minutes > _MAX_MINUTE_OR_SECOND or seconds > _MAX_MINUTE_OR_SECOND:
        msg = f"WEBVTT cue {cue_index} timestamp components exceed 59"
        raise MalformedTranscriptionResponseError(msg)
    return (((hours * 60) + minutes) * 60 + seconds) * 1_000 + int(milliseconds_text)


class _CueTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.text_voice_labels: list[str | None] = []
        self._active_voice: str | None = None
        self._voice_stack: list[str | None] = []
        self._suppression_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        base_tag = tag.partition(".")[0].casefold()
        if self._suppression_depth:
            self._suppression_depth += 1
            return
        if base_tag in _UNSAFE_CONTAINER_TAGS:
            self.parts.append(" ")
            self._suppression_depth = 1
            return
        if base_tag == "v":
            self._voice_stack.append(self._active_voice)
            self._active_voice = _voice_label(self.get_starttag_text())

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if self._suppression_depth:
            self._suppression_depth -= 1
            return
        if tag.partition(".")[0].casefold() == "v":
            self._active_voice = self._voice_stack.pop() if self._voice_stack else None

    def handle_data(self, data: str) -> None:
        if self._suppression_depth:
            return
        self.parts.append(data)
        if data.strip():
            self.text_voice_labels.append(self._active_voice)


def _plain_cue_text(
    value: str,
    *,
    capture_speaker_labels: bool,
) -> tuple[str, str | None]:
    parser = _CueTextParser()
    parser.feed(_TIMESTAMP_TAG_PATTERN.sub("", value))
    parser.close()
    text = _WHITESPACE_PATTERN.sub(" ", "".join(parser.parts)).strip()
    if not capture_speaker_labels or not parser.text_voice_labels:
        return text, None
    labels = set(parser.text_voice_labels)
    speaker_label = labels.pop() if len(labels) == 1 else None
    return text, speaker_label


def _voice_label(raw_tag: str | None) -> str | None:
    if raw_tag is None:
        return None
    match = _VOICE_TAG_PATTERN.fullmatch(raw_tag)
    if match is None:
        return None
    label = _WHITESPACE_PATTERN.sub(" ", unescape(match.group("label"))).strip()
    if (
        not label
        or len(label) > _MAX_SPEAKER_LABEL_LENGTH
        or "<" in label
        or ">" in label
        or any(
            ord(character) < _ASCII_CONTROL_LIMIT or ord(character) == _ASCII_DELETE
            for character in label
        )
    ):
        return None
    return label


def _segment_id(sequence: int) -> TranscriptSegmentId:
    return TranscriptSegmentId(f"transcript-segment-{sequence}")
