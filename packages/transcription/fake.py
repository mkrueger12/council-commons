from __future__ import annotations

from datetime import UTC, datetime

from packages.transcription.models import (
    NormalizedTranscription,
    ProviderIdentity,
    TranscriptionRequest,
    TranscriptionResult,
    build_transcription_result,
)

_DEFAULT_CREATED_AT = datetime(2000, 1, 1, tzinfo=UTC)


class FakeTranscriptionProvider:
    def __init__(
        self,
        normalized: NormalizedTranscription,
        *,
        identity: ProviderIdentity | None = None,
        created_at: datetime = _DEFAULT_CREATED_AT,
    ) -> None:
        self._normalized = normalized
        self._identity = identity or ProviderIdentity(
            provider="fake",
            model="deterministic",
            version="fake-v1",
        )
        self._created_at = created_at
        self._requests: list[TranscriptionRequest] = []

    @property
    def identity(self) -> ProviderIdentity:
        return self._identity

    @property
    def requests(self) -> tuple[TranscriptionRequest, ...]:
        return tuple(self._requests)

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        self._requests.append(request)
        return build_transcription_result(
            request=request,
            identity=self.identity,
            normalized=self._normalized,
            created_at=self._created_at,
        )
