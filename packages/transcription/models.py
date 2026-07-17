from __future__ import annotations

import hashlib
import json
import re
from typing import TYPE_CHECKING, Annotated, Self
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from packages.civic_domain.models import (
    MeetingId,
    RecordingId,
    SpeakerReference,
    Transcript,
    TranscriptSegment,
    TranscriptSegmentId,
)

if TYPE_CHECKING:
    from datetime import datetime

_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_LANGUAGE_CODE_PATTERN = re.compile(r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$")
_GCS_BUCKET_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]$")
_GENERIC_SPEAKER_PATTERN = re.compile(r"^Speaker [1-9][0-9]*$")
_CACHE_KEY_PATTERN = re.compile(r"^transcription:v1:[0-9a-f]{64}$")
_ASCII_CONTROL_LIMIT = 32
_ASCII_DELETE = 127


def _normalize_sha256(value: str) -> str:
    normalized = value.lower()
    if _SHA256_PATTERN.fullmatch(normalized) is None:
        msg = "content_sha256 must contain exactly 64 hexadecimal characters"
        raise ValueError(msg)
    return normalized


def _validate_language_code(value: str) -> str:
    if _LANGUAGE_CODE_PATTERN.fullmatch(value) is None:
        msg = "language_code must be a BCP-47 language tag"
        raise ValueError(msg)
    return value


def _validate_gcs_uri(value: str, *, require_object: bool) -> str:
    parsed = urlsplit(value)
    object_name = parsed.path.removeprefix("/")
    if parsed.scheme != "gs" or not parsed.netloc:
        msg = "GCS URI must use the gs:// scheme and include a bucket"
        raise ValueError(msg)
    if parsed.username is not None or parsed.password is not None or parsed.port is not None:
        msg = "GCS URI must not contain credentials or a port"
        raise ValueError(msg)
    if parsed.query or parsed.fragment:
        msg = "GCS URI must not contain a query string or fragment"
        raise ValueError(msg)
    if _GCS_BUCKET_PATTERN.fullmatch(parsed.netloc) is None or ".." in parsed.netloc:
        msg = "GCS URI contains an invalid bucket name"
        raise ValueError(msg)
    if require_object and not object_name:
        msg = "recording GCS URI must include an object name"
        raise ValueError(msg)
    if any(
        ord(character) < _ASCII_CONTROL_LIMIT or ord(character) == _ASCII_DELETE
        for character in object_name
    ):
        msg = "GCS URI object name must not contain control characters"
        raise ValueError(msg)
    return value


def _validate_gcs_object_uri(value: str) -> str:
    return _validate_gcs_uri(value, require_object=True)


def _validate_gcs_prefix_uri(value: str) -> str:
    return _validate_gcs_uri(value, require_object=False)


def _validate_generic_speaker(value: str) -> str:
    if _GENERIC_SPEAKER_PATTERN.fullmatch(value) is None:
        msg = "speaker_label must use the generic 'Speaker N' form"
        raise ValueError(msg)
    return value


def _validate_cache_key(value: str) -> str:
    if _CACHE_KEY_PATTERN.fullmatch(value) is None:
        msg = "cache_key is not a transcription v1 cache key"
        raise ValueError(msg)
    return value


Sha256Digest = Annotated[str, AfterValidator(_normalize_sha256)]
LanguageCode = Annotated[str, AfterValidator(_validate_language_code)]
GcsObjectUri = Annotated[str, AfterValidator(_validate_gcs_object_uri)]
GcsPrefixUri = Annotated[str, AfterValidator(_validate_gcs_prefix_uri)]
GenericSpeakerLabel = Annotated[str, AfterValidator(_validate_generic_speaker)]
TranscriptionCacheKey = Annotated[str, AfterValidator(_validate_cache_key)]
NonEmptyText = Annotated[str, Field(min_length=1)]
NonNegativeFiniteFloat = Annotated[float, Field(ge=0.0, allow_inf_nan=False)]
UnitInterval = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]


class TranscriptionBoundaryModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        str_strip_whitespace=True,
    )


class ProviderIdentity(TranscriptionBoundaryModel):
    provider: NonEmptyText
    model: NonEmptyText
    version: NonEmptyText


class TranscriptionRequest(TranscriptionBoundaryModel):
    meeting_id: MeetingId
    recording_id: RecordingId
    gcs_uri: GcsObjectUri
    content_sha256: Sha256Digest
    language_code: LanguageCode = "en-US"


class NormalizedTranscriptSegment(TranscriptionBoundaryModel):
    start_seconds: NonNegativeFiniteFloat
    end_seconds: NonNegativeFiniteFloat
    text: NonEmptyText
    speaker_label: GenericSpeakerLabel | None = None
    confidence: UnitInterval | None = None

    @model_validator(mode="after")
    def validate_offsets(self) -> Self:
        if self.end_seconds <= self.start_seconds:
            msg = "normalized segment end must follow its start"
            raise ValueError(msg)
        return self


class NormalizedTranscription(TranscriptionBoundaryModel):
    language: LanguageCode
    duration_seconds: NonNegativeFiniteFloat | None = None
    segments: Annotated[tuple[NormalizedTranscriptSegment, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_timeline(self) -> Self:
        starts = [segment.start_seconds for segment in self.segments]
        if starts != sorted(starts):
            msg = "normalized transcript segments must be ordered by start time"
            raise ValueError(msg)
        final_end = max(segment.end_seconds for segment in self.segments)
        if self.duration_seconds is not None and self.duration_seconds < final_end:
            msg = "transcript duration must include every segment"
            raise ValueError(msg)
        return self


class TranscriptionResult(TranscriptionBoundaryModel):
    cache_key: TranscriptionCacheKey
    recording_content_sha256: Sha256Digest
    transcript: Transcript
    cache_hit: bool = False

    @model_validator(mode="after")
    def validate_cache_identity(self) -> Self:
        identity = ProviderIdentity(
            provider=self.transcript.provider,
            model=self.transcript.model,
            version=self.transcript.transcription_version,
        )
        expected = transcription_cache_key(
            content_sha256=self.recording_content_sha256,
            identity=identity,
            language_code=self.transcript.language,
        )
        if self.cache_key != expected:
            msg = "cache_key does not match the transcript processing identity"
            raise ValueError(msg)
        return self


class TranscriptionJobPayload(TranscriptionBoundaryModel):
    request: TranscriptionRequest
    provider: ProviderIdentity
    cache_key: TranscriptionCacheKey

    @model_validator(mode="after")
    def validate_cache_key(self) -> Self:
        expected = transcription_cache_key_for_request(self.request, self.provider)
        if self.cache_key != expected:
            msg = "job cache_key does not match its request and provider"
            raise ValueError(msg)
        return self

    @classmethod
    def create(cls, request: TranscriptionRequest, provider: ProviderIdentity) -> Self:
        return cls(
            request=request,
            provider=provider,
            cache_key=transcription_cache_key_for_request(request, provider),
        )


def transcription_cache_key(
    *,
    content_sha256: str,
    identity: ProviderIdentity,
    language_code: str,
) -> str:
    normalized_hash = _normalize_sha256(content_sha256)
    normalized_language = _validate_language_code(language_code)
    material = json.dumps(
        [
            "transcription-cache-v1",
            normalized_hash,
            identity.provider,
            identity.model,
            identity.version,
            normalized_language,
        ],
        ensure_ascii=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"transcription:v1:{digest}"


def transcription_cache_key_for_request(
    request: TranscriptionRequest, identity: ProviderIdentity
) -> str:
    return transcription_cache_key(
        content_sha256=request.content_sha256,
        identity=identity,
        language_code=request.language_code,
    )


def _segment_id(
    *, request: TranscriptionRequest, cache_key: str, sequence: int
) -> TranscriptSegmentId:
    material = "\0".join(
        (str(request.meeting_id), str(request.recording_id), cache_key, str(sequence))
    )
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]
    return TranscriptSegmentId(f"transcript-segment-{digest}")


def build_transcription_result(
    *,
    request: TranscriptionRequest,
    identity: ProviderIdentity,
    normalized: NormalizedTranscription,
    created_at: datetime,
    cache_hit: bool = False,
) -> TranscriptionResult:
    if normalized.language != request.language_code:
        msg = "normalized transcript language does not match the request"
        raise ValueError(msg)
    cache_key = transcription_cache_key_for_request(request, identity)
    segments = tuple(
        TranscriptSegment(
            id=_segment_id(request=request, cache_key=cache_key, sequence=sequence),
            sequence=sequence,
            start_seconds=segment.start_seconds,
            end_seconds=segment.end_seconds,
            speaker=(
                SpeakerReference(label=segment.speaker_label, source=identity.provider)
                if segment.speaker_label is not None
                else None
            ),
            text=segment.text,
            confidence=segment.confidence,
        )
        for sequence, segment in enumerate(normalized.segments)
    )
    transcript = Transcript(
        meeting_id=request.meeting_id,
        recording_id=request.recording_id,
        language=normalized.language,
        duration_seconds=normalized.duration_seconds,
        segments=segments,
        provider=identity.provider,
        model=identity.model,
        transcription_version=identity.version,
        source_content_sha256=request.content_sha256,
        created_at=created_at,
    )
    return TranscriptionResult(
        cache_key=cache_key,
        recording_content_sha256=request.content_sha256,
        transcript=transcript,
        cache_hit=cache_hit,
    )


def rebind_cached_result(
    result: TranscriptionResult, request: TranscriptionRequest
) -> TranscriptionResult:
    if result.recording_content_sha256 != request.content_sha256:
        msg = "cached transcript content hash does not match the recording"
        raise ValueError(msg)
    if result.transcript.language != request.language_code:
        msg = "cached transcript language does not match the request"
        raise ValueError(msg)
    rebound_segments = tuple(
        segment.model_copy(
            update={
                "id": _segment_id(
                    request=request,
                    cache_key=result.cache_key,
                    sequence=segment.sequence,
                )
            }
        )
        for segment in result.transcript.segments
    )
    rebound_transcript = result.transcript.model_copy(
        update={
            "meeting_id": request.meeting_id,
            "recording_id": request.recording_id,
            "segments": rebound_segments,
        }
    )
    return result.model_copy(update={"transcript": rebound_transcript, "cache_hit": True})
