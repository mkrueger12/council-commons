from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from packages.civic_domain.models import MeetingId, RecordingId
from packages.transcription.fake import FakeTranscriptionProvider
from packages.transcription.models import (
    NormalizedTranscription,
    NormalizedTranscriptSegment,
    ProviderIdentity,
    TranscriptionJobPayload,
    TranscriptionRequest,
    transcription_cache_key_for_request,
)
from packages.transcription.provider import (
    MemoryTranscriptionCache,
    TranscriptionProvider,
    transcribe_with_cache,
)

_CONTENT_HASH = "a" * 64
_CREATED_AT = datetime(2026, 7, 16, 12, 0, tzinfo=UTC)


def _request(
    *,
    meeting_id: str = "meeting-1",
    recording_id: str = "recording-1",
    content_hash: str = _CONTENT_HASH,
    language_code: str = "en-US",
) -> TranscriptionRequest:
    return TranscriptionRequest(
        meeting_id=MeetingId(meeting_id),
        recording_id=RecordingId(recording_id),
        gcs_uri=f"gs://council-recordings/{recording_id}.mp4",
        content_sha256=content_hash,
        language_code=language_code,
    )


def _normalized() -> NormalizedTranscription:
    return NormalizedTranscription(
        language="en-US",
        duration_seconds=3.0,
        segments=(
            NormalizedTranscriptSegment(
                start_seconds=0.0,
                end_seconds=1.5,
                text="Call to order.",
                speaker_label="Speaker 1",
                confidence=0.95,
            ),
            NormalizedTranscriptSegment(
                start_seconds=1.5,
                end_seconds=3.0,
                text="Thank you.",
                speaker_label="Speaker 2",
                confidence=0.9,
            ),
        ),
    )


@pytest.mark.parametrize(
    "uri",
    [
        "https://council-recordings/meeting.mp4",
        "gs://council-recordings",
        "gs://INVALID_BUCKET/meeting.mp4",
        "gs://council-recordings/meeting.mp4?generation=1",
    ],
)
def test_request_rejects_invalid_recording_gcs_uri(uri: str) -> None:
    with pytest.raises(ValidationError, match=r"GCS URI|recording GCS URI"):
        TranscriptionRequest(
            meeting_id=MeetingId("meeting-1"),
            recording_id=RecordingId("recording-1"),
            gcs_uri=uri,
            content_sha256=_CONTENT_HASH,
        )


def test_request_normalizes_sha256_to_lowercase() -> None:
    request = _request(content_hash="A" * 64)

    assert request.content_sha256 == _CONTENT_HASH


def test_job_payload_has_a_valid_deterministic_cache_key() -> None:
    request = _request()
    identity = ProviderIdentity(provider="provider", model="model", version="v1")

    first = TranscriptionJobPayload.create(request, identity)
    second = TranscriptionJobPayload.create(request, identity)

    assert first == second
    assert first.cache_key == transcription_cache_key_for_request(request, identity)


def test_cache_key_tracks_content_provider_model_version_and_language() -> None:
    request = _request()
    identity = ProviderIdentity(provider="provider", model="model", version="v1")
    baseline = transcription_cache_key_for_request(request, identity)

    changed_values = (
        transcription_cache_key_for_request(_request(content_hash="b" * 64), identity),
        transcription_cache_key_for_request(
            request,
            ProviderIdentity(provider="other", model="model", version="v1"),
        ),
        transcription_cache_key_for_request(
            request,
            ProviderIdentity(provider="provider", model="other", version="v1"),
        ),
        transcription_cache_key_for_request(
            request,
            ProviderIdentity(provider="provider", model="model", version="v2"),
        ),
        transcription_cache_key_for_request(_request(language_code="es-US"), identity),
    )

    assert all(value != baseline for value in changed_values)


def test_fake_provider_is_deterministic_and_conforms_to_protocol() -> None:
    provider = FakeTranscriptionProvider(_normalized(), created_at=_CREATED_AT)
    request = _request()

    first = provider.transcribe(request)
    second = provider.transcribe(request)

    assert isinstance(provider, TranscriptionProvider)
    assert first == second
    assert first.transcript.meeting_id == request.meeting_id
    assert first.transcript.recording_id == request.recording_id
    assert [segment.sequence for segment in first.transcript.segments] == [0, 1]
    assert first.transcript.segments[0].speaker is not None
    assert first.transcript.segments[0].speaker.label == "Speaker 1"


def test_unchanged_content_uses_cache_and_rebinds_original_identity() -> None:
    provider = FakeTranscriptionProvider(_normalized(), created_at=_CREATED_AT)
    cache = MemoryTranscriptionCache()
    first_request = _request()
    second_request = _request(meeting_id="meeting-2", recording_id="recording-2")

    first = transcribe_with_cache(provider=provider, request=first_request, cache=cache)
    second = transcribe_with_cache(provider=provider, request=second_request, cache=cache)

    assert len(provider.requests) == 1
    assert first.cache_key == second.cache_key
    assert first.cache_hit is False
    assert second.cache_hit is True
    assert second.transcript.meeting_id == MeetingId("meeting-2")
    assert second.transcript.recording_id == RecordingId("recording-2")
    assert second.transcript.segments[0].id != first.transcript.segments[0].id
    assert second.transcript.segments[0].text == first.transcript.segments[0].text


def test_normalized_transcript_rejects_unordered_timestamps() -> None:
    with pytest.raises(ValidationError, match="ordered by start time"):
        NormalizedTranscription(
            language="en-US",
            segments=(
                NormalizedTranscriptSegment(
                    start_seconds=2.0,
                    end_seconds=3.0,
                    text="Second",
                ),
                NormalizedTranscriptSegment(
                    start_seconds=0.0,
                    end_seconds=1.0,
                    text="First",
                ),
            ),
        )
