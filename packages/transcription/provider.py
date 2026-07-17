from __future__ import annotations

from typing import Protocol, runtime_checkable

from packages.transcription.errors import InvalidTranscriptionResultError
from packages.transcription.models import (
    ProviderIdentity,
    TranscriptionRequest,
    TranscriptionResult,
    rebind_cached_result,
    transcription_cache_key_for_request,
)


@runtime_checkable
class TranscriptionProvider(Protocol):
    @property
    def identity(self) -> ProviderIdentity: ...

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult: ...


class TranscriptionCache(Protocol):
    def get(self, cache_key: str) -> TranscriptionResult | None: ...

    def put(self, cache_key: str, result: TranscriptionResult) -> None: ...


class MemoryTranscriptionCache:
    def __init__(self) -> None:
        self._results: dict[str, TranscriptionResult] = {}

    def get(self, cache_key: str) -> TranscriptionResult | None:
        return self._results.get(cache_key)

    def put(self, cache_key: str, result: TranscriptionResult) -> None:
        self._results[cache_key] = result


def transcribe_with_cache(
    *,
    provider: TranscriptionProvider,
    request: TranscriptionRequest,
    cache: TranscriptionCache,
) -> TranscriptionResult:
    expected_key = transcription_cache_key_for_request(request, provider.identity)
    cached = cache.get(expected_key)
    if cached is not None:
        cached_transcript = cached.transcript
        if (
            cached.cache_key != expected_key
            or cached_transcript.provider != provider.identity.provider
            or cached_transcript.model != provider.identity.model
            or cached_transcript.transcription_version != provider.identity.version
        ):
            msg = "cache returned a result from a different processing identity"
            raise InvalidTranscriptionResultError(msg)
        try:
            return rebind_cached_result(cached, request)
        except ValueError as exc:
            msg = "cache returned a result that does not match the transcription request"
            raise InvalidTranscriptionResultError(msg) from exc

    result = provider.transcribe(request)
    transcript = result.transcript
    if (
        result.cache_key != expected_key
        or result.recording_content_sha256 != request.content_sha256
        or transcript.meeting_id != request.meeting_id
        or transcript.recording_id != request.recording_id
        or transcript.language != request.language_code
        or transcript.provider != provider.identity.provider
        or transcript.model != provider.identity.model
        or transcript.transcription_version != provider.identity.version
    ):
        msg = "provider returned a result that does not match its request or identity"
        raise InvalidTranscriptionResultError(msg)
    cache.put(expected_key, result)
    return result
