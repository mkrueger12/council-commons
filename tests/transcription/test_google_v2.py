from __future__ import annotations

import math
from datetime import UTC, datetime

import pytest
from google.cloud.speech_v2.types import cloud_speech
from google.protobuf.duration_pb2 import Duration
from google.rpc.status_pb2 import Status

from packages.civic_domain.models import MeetingId, RecordingId, Transcript
from packages.transcription.errors import (
    MalformedTranscriptionResponseError,
    TranscriptionProviderError,
)
from packages.transcription.google_v2 import (
    GoogleSpeechV2Config,
    GoogleSpeechV2Provider,
    normalize_google_batch_results,
)
from packages.transcription.models import TranscriptionRequest

_RECORDING_URI = "gs://council-recordings/meeting.mp4"
_OUTPUT_URI = "gs://transcription-results/jobs/meeting.json"
_CONTENT_HASH = "a" * 64
_CREATED_AT = datetime(2026, 7, 16, 12, 0, tzinfo=UTC)


class _FakeOperation:
    def __init__(self, response: object) -> None:
        self._response = response
        self.timeout: float | None = None

    def result(self, timeout: float | None = None) -> object:
        self.timeout = timeout
        return self._response


class _FakeSpeechClient:
    def __init__(self, response: object) -> None:
        self.operation = _FakeOperation(response)
        self.request: cloud_speech.BatchRecognizeRequest | None = None
        self.timeout: float | None = None

    def batch_recognize(
        self, *, request: cloud_speech.BatchRecognizeRequest, timeout: float
    ) -> _FakeOperation:
        self.request = request
        self.timeout = timeout
        return self.operation


class _FakeResultsLoader:
    def __init__(self, results: cloud_speech.BatchRecognizeResults) -> None:
        self._results = results
        self.loaded_uri: str | None = None

    def load(self, uri: str) -> cloud_speech.BatchRecognizeResults:
        self.loaded_uri = uri
        return self._results


def _request() -> TranscriptionRequest:
    return TranscriptionRequest(
        meeting_id=MeetingId("meeting-1"),
        recording_id=RecordingId("recording-1"),
        gcs_uri=_RECORDING_URI,
        content_sha256=_CONTENT_HASH,
        language_code="en-US",
    )


def _word(
    text: str,
    *,
    start_seconds: int,
    end_seconds: int,
    speaker_label: str,
    confidence: float,
) -> cloud_speech.WordInfo:
    return cloud_speech.WordInfo(
        word=text,
        start_offset=Duration(seconds=start_seconds),
        end_offset=Duration(seconds=end_seconds),
        speaker_label=speaker_label,
        confidence=confidence,
    )


def _batch_results() -> cloud_speech.BatchRecognizeResults:
    return cloud_speech.BatchRecognizeResults(
        results=[
            cloud_speech.SpeechRecognitionResult(
                alternatives=[
                    cloud_speech.SpeechRecognitionAlternative(
                        transcript="Good morning. Thank you",
                        confidence=0.85,
                        words=[
                            _word(
                                "Good",
                                start_seconds=0,
                                end_seconds=1,
                                speaker_label="speaker-alpha",
                                confidence=0.9,
                            ),
                            _word(
                                "morning.",
                                start_seconds=1,
                                end_seconds=2,
                                speaker_label="speaker-alpha",
                                confidence=0.8,
                            ),
                            _word(
                                "Thank",
                                start_seconds=2,
                                end_seconds=3,
                                speaker_label="speaker-beta",
                                confidence=0.7,
                            ),
                            _word(
                                "you",
                                start_seconds=3,
                                end_seconds=4,
                                speaker_label="speaker-beta",
                                confidence=0.6,
                            ),
                        ],
                    )
                ],
                result_end_offset=Duration(seconds=4),
                language_code="en-US",
            )
        ]
    )


def _inline_response(
    results: cloud_speech.BatchRecognizeResults | None = None,
) -> cloud_speech.BatchRecognizeResponse:
    return cloud_speech.BatchRecognizeResponse(
        results={
            _RECORDING_URI: cloud_speech.BatchRecognizeFileResult(
                inline_result=cloud_speech.InlineResult(transcript=results or _batch_results())
            )
        }
    )


def test_build_batch_request_configures_v2_recognizer_language_and_features() -> None:
    client = _FakeSpeechClient(_inline_response())
    provider = GoogleSpeechV2Provider(
        GoogleSpeechV2Config(
            project_id="council-commons",
            location="us-central1",
            recognizer="council",
            model="long",
        ),
        client=client,
    )

    request = provider.build_batch_request(_request())

    assert request.recognizer == (
        "projects/council-commons/locations/us-central1/recognizers/council"
    )
    assert request.files[0].uri == _RECORDING_URI
    assert list(request.config.language_codes) == ["en-US"]
    assert request.config.model == "long"
    assert request.config.features.enable_word_time_offsets is True
    assert request.config.features.enable_word_confidence is True
    assert request.config.features.enable_automatic_punctuation is True
    assert request.config.features.diarization_config.max_speaker_count == 10
    assert request.processing_strategy == (
        cloud_speech.BatchRecognizeRequest.ProcessingStrategy.DYNAMIC_BATCHING
    )


def test_provider_returns_canonical_diarized_transcript_without_vendor_objects() -> None:
    client = _FakeSpeechClient(_inline_response())
    provider = GoogleSpeechV2Provider(
        GoogleSpeechV2Config(project_id="council-commons"),
        client=client,
        clock=lambda: _CREATED_AT,
    )

    result = provider.transcribe(_request())

    assert isinstance(result.transcript, Transcript)
    assert result.transcript.meeting_id == MeetingId("meeting-1")
    assert result.transcript.recording_id == RecordingId("recording-1")
    assert [segment.text for segment in result.transcript.segments] == [
        "Good morning.",
        "Thank you",
    ]
    assert [
        segment.speaker.label if segment.speaker is not None else None
        for segment in result.transcript.segments
    ] == ["Speaker 1", "Speaker 2"]
    assert result.transcript.segments[0].confidence is not None
    assert result.transcript.segments[1].confidence is not None
    assert math.isclose(result.transcript.segments[0].confidence, 0.85, rel_tol=1e-6)
    assert math.isclose(result.transcript.segments[1].confidence, 0.65, rel_tol=1e-6)
    assert client.timeout == 60.0
    assert client.operation.timeout == 14_400.0


def test_provider_loads_native_batch_results_from_gcs_output() -> None:
    response = cloud_speech.BatchRecognizeResponse(
        results={
            _RECORDING_URI: cloud_speech.BatchRecognizeFileResult(
                cloud_storage_result=cloud_speech.CloudStorageResult(uri=_OUTPUT_URI)
            )
        }
    )
    client = _FakeSpeechClient(response)
    loader = _FakeResultsLoader(_batch_results())
    provider = GoogleSpeechV2Provider(
        GoogleSpeechV2Config(
            project_id="council-commons",
            output_gcs_uri="gs://transcription-results/jobs/",
        ),
        client=client,
        results_loader=loader,
        clock=lambda: _CREATED_AT,
    )

    result = provider.transcribe(_request())

    assert loader.loaded_uri == _OUTPUT_URI
    assert result.transcript.segments[0].text == "Good morning."
    assert client.request is not None
    assert (
        client.request.recognition_output_config.gcs_output_config.uri
        == "gs://transcription-results/jobs/"
    )


def test_normalizer_uses_result_offsets_when_word_offsets_are_unavailable() -> None:
    results = cloud_speech.BatchRecognizeResults(
        results=[
            cloud_speech.SpeechRecognitionResult(
                alternatives=[
                    cloud_speech.SpeechRecognitionAlternative(
                        transcript="Call to order.",
                        confidence=0.75,
                    )
                ],
                result_end_offset=Duration(seconds=3),
            )
        ]
    )

    normalized = normalize_google_batch_results(results, language_code="en-US")

    assert normalized.segments[0].start_seconds == 0.0
    assert normalized.segments[0].end_seconds == 3.0
    assert normalized.segments[0].text == "Call to order."


def test_normalizer_deduplicates_cumulative_diarization_words() -> None:
    first_word = _word(
        "First",
        start_seconds=0,
        end_seconds=1,
        speaker_label="one",
        confidence=0.8,
    )
    second_word = _word(
        "second",
        start_seconds=1,
        end_seconds=2,
        speaker_label="one",
        confidence=0.8,
    )
    results = cloud_speech.BatchRecognizeResults(
        results=[
            cloud_speech.SpeechRecognitionResult(
                alternatives=[cloud_speech.SpeechRecognitionAlternative(words=[first_word])]
            ),
            cloud_speech.SpeechRecognitionResult(
                alternatives=[
                    cloud_speech.SpeechRecognitionAlternative(words=[first_word, second_word])
                ]
            ),
        ]
    )

    normalized = normalize_google_batch_results(results, language_code="en-US")

    assert [segment.text for segment in normalized.segments] == ["First", "second"]


def test_normalizer_rejects_reversed_word_timestamps() -> None:
    results = cloud_speech.BatchRecognizeResults(
        results=[
            cloud_speech.SpeechRecognitionResult(
                alternatives=[
                    cloud_speech.SpeechRecognitionAlternative(
                        words=[
                            _word(
                                "Invalid",
                                start_seconds=2,
                                end_seconds=1,
                                speaker_label="one",
                                confidence=0.8,
                            )
                        ]
                    )
                ]
            )
        ]
    )

    with pytest.raises(MalformedTranscriptionResponseError, match="invalid timestamps"):
        normalize_google_batch_results(results, language_code="en-US")


def test_provider_rejects_response_for_a_different_recording() -> None:
    response = cloud_speech.BatchRecognizeResponse(
        results={
            "gs://council-recordings/other.mp4": cloud_speech.BatchRecognizeFileResult(
                inline_result=cloud_speech.InlineResult(transcript=_batch_results())
            )
        }
    )
    provider = GoogleSpeechV2Provider(
        GoogleSpeechV2Config(project_id="council-commons"),
        client=_FakeSpeechClient(response),
    )

    with pytest.raises(MalformedTranscriptionResponseError, match="requested recording URI"):
        provider.transcribe(_request())


def test_provider_surfaces_per_file_google_error() -> None:
    response = cloud_speech.BatchRecognizeResponse(
        results={
            _RECORDING_URI: cloud_speech.BatchRecognizeFileResult(
                error=Status(code=3, message="unsupported media")
            )
        }
    )
    provider = GoogleSpeechV2Provider(
        GoogleSpeechV2Config(project_id="council-commons"),
        client=_FakeSpeechClient(response),
    )

    with pytest.raises(TranscriptionProviderError, match="unsupported media"):
        provider.transcribe(_request())
