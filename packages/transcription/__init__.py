"""Typed transcription providers and canonical transcript construction."""

from packages.transcription.errors import (
    InvalidTranscriptionResultError,
    MalformedTranscriptionResponseError,
    TranscriptionError,
    TranscriptionProviderError,
)
from packages.transcription.fake import FakeTranscriptionProvider
from packages.transcription.google_v2 import GoogleSpeechV2Config, GoogleSpeechV2Provider
from packages.transcription.models import (
    NormalizedTranscription,
    NormalizedTranscriptSegment,
    ProviderIdentity,
    TranscriptionJobPayload,
    TranscriptionRequest,
    TranscriptionResult,
    build_transcription_result,
    transcription_cache_key,
    transcription_cache_key_for_request,
)
from packages.transcription.provider import (
    MemoryTranscriptionCache,
    TranscriptionCache,
    TranscriptionProvider,
    transcribe_with_cache,
)
from packages.transcription.vtt import (
    MAX_VTT_BYTES,
    OfficialVttTranscriptProvider,
    OfficialVttTranscriptRequest,
    ParsedVttCue,
    ParsedVttTranscript,
    parse_webvtt,
)

__all__ = [
    "MAX_VTT_BYTES",
    "FakeTranscriptionProvider",
    "GoogleSpeechV2Config",
    "GoogleSpeechV2Provider",
    "InvalidTranscriptionResultError",
    "MalformedTranscriptionResponseError",
    "MemoryTranscriptionCache",
    "NormalizedTranscriptSegment",
    "NormalizedTranscription",
    "OfficialVttTranscriptProvider",
    "OfficialVttTranscriptRequest",
    "ParsedVttCue",
    "ParsedVttTranscript",
    "ProviderIdentity",
    "TranscriptionCache",
    "TranscriptionError",
    "TranscriptionJobPayload",
    "TranscriptionProvider",
    "TranscriptionProviderError",
    "TranscriptionRequest",
    "TranscriptionResult",
    "build_transcription_result",
    "parse_webvtt",
    "transcribe_with_cache",
    "transcription_cache_key",
    "transcription_cache_key_for_request",
]
