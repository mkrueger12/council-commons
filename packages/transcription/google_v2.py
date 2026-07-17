from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Annotated, Protocol, Self, cast

from google.cloud import speech_v2, storage
from google.cloud.speech_v2.types import cloud_speech
from google.protobuf.duration_pb2 import Duration
from pydantic import Field, ValidationError, model_validator

from packages.civic_domain.models import utc_now
from packages.transcription.errors import (
    MalformedTranscriptionResponseError,
    TranscriptionProviderError,
)
from packages.transcription.models import (
    GcsPrefixUri,
    NonEmptyText,
    NormalizedTranscription,
    NormalizedTranscriptSegment,
    ProviderIdentity,
    TranscriptionBoundaryModel,
    TranscriptionRequest,
    TranscriptionResult,
    build_transcription_result,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime

_RESOURCE_ID_PATTERN = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
_CONTRACTION_PATTERN = re.compile(r"\s+(n't|'(?:s|re|ve|ll|d|m))\b", re.IGNORECASE)
_PUNCTUATION_PATTERN = re.compile(r"\s+([,.;:!?%])")
_GCS_URI_PART_COUNT = 2


class BatchOperation(Protocol):
    def result(self, timeout: float | None = None) -> object: ...


class SpeechBatchClient(Protocol):
    def batch_recognize(
        self, *, request: cloud_speech.BatchRecognizeRequest, timeout: float
    ) -> BatchOperation: ...


class BatchResultsLoader(Protocol):
    def load(self, uri: str) -> cloud_speech.BatchRecognizeResults: ...


class _BatchResultsMessageType(Protocol):
    def from_json(self, payload: str, *, ignore_unknown_fields: bool = False) -> object: ...


class _StorageBlob(Protocol):
    def download_as_text(self, *, timeout: float) -> object: ...


class _StorageBucket(Protocol):
    def blob(self, blob_name: str) -> _StorageBlob: ...


class _StorageClient(Protocol):
    def bucket(self, bucket_name: str) -> _StorageBucket: ...


PositiveFloat = Annotated[float, Field(gt=0.0, allow_inf_nan=False)]
PositiveInt = Annotated[int, Field(ge=1)]


class GoogleSpeechV2Config(TranscriptionBoundaryModel):
    project_id: NonEmptyText
    location: NonEmptyText = "us-central1"
    recognizer: NonEmptyText = "_"
    model: NonEmptyText = "long"
    transcription_version: NonEmptyText = "google-speech-v2-v1"
    output_gcs_uri: GcsPrefixUri | None = None
    enable_automatic_punctuation: bool = True
    enable_diarization: bool = True
    min_speaker_count: PositiveInt = 1
    max_speaker_count: PositiveInt = 10
    request_timeout_seconds: PositiveFloat = 60.0
    operation_timeout_seconds: PositiveFloat = 14_400.0

    @model_validator(mode="after")
    def validate_resource_configuration(self) -> Self:
        for field_name, value in (
            ("project_id", self.project_id),
            ("location", self.location),
        ):
            if _RESOURCE_ID_PATTERN.fullmatch(value) is None:
                msg = f"{field_name} is not a valid Google Cloud resource identifier"
                raise ValueError(msg)
        if self.recognizer != "_" and _RESOURCE_ID_PATTERN.fullmatch(self.recognizer) is None:
            msg = "recognizer must be '_' or a Google Cloud resource identifier"
            raise ValueError(msg)
        if self.max_speaker_count < self.min_speaker_count:
            msg = "max_speaker_count must not be less than min_speaker_count"
            raise ValueError(msg)
        return self

    @property
    def recognizer_path(self) -> str:
        return f"projects/{self.project_id}/locations/{self.location}/recognizers/{self.recognizer}"


class GoogleCloudStorageBatchResultsLoader:
    def __init__(
        self,
        *,
        project_id: str,
        timeout_seconds: float = 60.0,
        client: _StorageClient | None = None,
    ) -> None:
        self._client = client or cast("_StorageClient", storage.Client(project=project_id))
        self._timeout_seconds = timeout_seconds

    def load(self, uri: str) -> cloud_speech.BatchRecognizeResults:
        bucket_name, object_name = _split_gcs_object_uri(uri)
        raw = (
            self._client.bucket(bucket_name)
            .blob(object_name)
            .download_as_text(timeout=self._timeout_seconds)
        )
        if not isinstance(raw, str):
            msg = "Google Speech batch output was not UTF-8 text"
            raise MalformedTranscriptionResponseError(msg)
        try:
            message_type = cast("_BatchResultsMessageType", cloud_speech.BatchRecognizeResults)
            parsed = message_type.from_json(raw)
        except (TypeError, ValueError) as exc:
            msg = "Google Speech batch output was not a valid native JSON transcript"
            raise MalformedTranscriptionResponseError(msg) from exc
        if not isinstance(parsed, cloud_speech.BatchRecognizeResults):
            msg = "Google Speech batch output had an unexpected message type"
            raise MalformedTranscriptionResponseError(msg)
        return parsed


class GoogleSpeechV2Provider:
    def __init__(
        self,
        config: GoogleSpeechV2Config,
        *,
        client: SpeechBatchClient | None = None,
        results_loader: BatchResultsLoader | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._config = config
        self._client = client or cast("SpeechBatchClient", speech_v2.SpeechClient())
        self._results_loader = results_loader
        self._clock = clock
        self._identity = ProviderIdentity(
            provider="google-cloud-speech-v2",
            model=config.model,
            version=config.transcription_version,
        )

    @property
    def identity(self) -> ProviderIdentity:
        return self._identity

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        vendor_request = self.build_batch_request(request)
        operation = self._client.batch_recognize(
            request=vendor_request,
            timeout=self._config.request_timeout_seconds,
        )
        response = operation.result(timeout=self._config.operation_timeout_seconds)
        if not isinstance(response, cloud_speech.BatchRecognizeResponse):
            msg = "Google Speech operation returned an unexpected response type"
            raise MalformedTranscriptionResponseError(msg)
        results = self._extract_batch_results(response, request.gcs_uri)
        normalized = normalize_google_batch_results(
            results,
            language_code=request.language_code,
        )
        return build_transcription_result(
            request=request,
            identity=self.identity,
            normalized=normalized,
            created_at=self._clock(),
        )

    def build_batch_request(
        self, request: TranscriptionRequest
    ) -> cloud_speech.BatchRecognizeRequest:
        features = cloud_speech.RecognitionFeatures(
            enable_word_time_offsets=True,
            enable_word_confidence=True,
            enable_automatic_punctuation=self._config.enable_automatic_punctuation,
        )
        if self._config.enable_diarization:
            features.diarization_config = cloud_speech.SpeakerDiarizationConfig(
                min_speaker_count=self._config.min_speaker_count,
                max_speaker_count=self._config.max_speaker_count,
            )
        recognition_config = cloud_speech.RecognitionConfig(
            auto_decoding_config=cloud_speech.AutoDetectDecodingConfig(),
            language_codes=[request.language_code],
            model=self._config.model,
            features=features,
        )
        if self._config.output_gcs_uri is None:
            output_config = cloud_speech.RecognitionOutputConfig(
                inline_response_config=cloud_speech.InlineOutputConfig()
            )
        else:
            output_config = cloud_speech.RecognitionOutputConfig(
                gcs_output_config=cloud_speech.GcsOutputConfig(uri=self._config.output_gcs_uri),
                output_format_config=cloud_speech.OutputFormatConfig(
                    native=cloud_speech.NativeOutputFileFormatConfig()
                ),
            )
        return cloud_speech.BatchRecognizeRequest(
            recognizer=self._config.recognizer_path,
            config=recognition_config,
            files=[cloud_speech.BatchRecognizeFileMetadata(uri=request.gcs_uri)],
            recognition_output_config=output_config,
            processing_strategy=(
                cloud_speech.BatchRecognizeRequest.ProcessingStrategy.DYNAMIC_BATCHING
            ),
        )

    def _extract_batch_results(
        self,
        response: cloud_speech.BatchRecognizeResponse,
        recording_uri: str,
    ) -> cloud_speech.BatchRecognizeResults:
        file_result = response.results.get(recording_uri)
        if file_result is None:
            msg = "Google Speech response did not contain the requested recording URI"
            raise MalformedTranscriptionResponseError(msg)
        if file_result.error.code != 0:
            detail = file_result.error.message or f"status code {file_result.error.code}"
            msg = f"Google Speech failed to transcribe the recording: {detail}"
            raise TranscriptionProviderError(msg)
        output_uri = file_result.cloud_storage_result.uri
        if output_uri:
            loader = self._results_loader or GoogleCloudStorageBatchResultsLoader(
                project_id=self._config.project_id,
                timeout_seconds=self._config.request_timeout_seconds,
            )
            return loader.load(output_uri)
        if file_result.inline_result.transcript.results:
            return file_result.inline_result.transcript
        if file_result.transcript.results:
            return file_result.transcript
        msg = "Google Speech response contained no inline or Cloud Storage transcript"
        raise MalformedTranscriptionResponseError(msg)


@dataclass(frozen=True, slots=True)
class _NormalizedWord:
    text: str
    start_seconds: float
    end_seconds: float
    speaker_label: str | None
    confidence: float | None
    source_speaker_label: str

    @property
    def deduplication_key(self) -> tuple[str, float, float, str]:
        return (
            self.text,
            self.start_seconds,
            self.end_seconds,
            self.source_speaker_label,
        )


@dataclass(slots=True)
class _NormalizationState:
    speaker_labels: dict[str, str]
    seen_words: set[tuple[str, float, float, str]]
    previous_end: float = 0.0
    previous_word_start: float = 0.0


def normalize_google_batch_results(
    results: cloud_speech.BatchRecognizeResults,
    *,
    language_code: str,
) -> NormalizedTranscription:
    segments: list[NormalizedTranscriptSegment] = []
    state = _NormalizationState(speaker_labels={}, seen_words=set())

    for result_index, recognition_result in enumerate(results.results):
        segments.extend(
            _normalize_recognition_result(
                recognition_result,
                result_index=result_index,
                state=state,
            )
        )

    if not segments:
        msg = "Google Speech returned no timestamped transcript segments"
        raise MalformedTranscriptionResponseError(msg)
    duration = max(segment.end_seconds for segment in segments)
    try:
        return NormalizedTranscription(
            language=language_code,
            duration_seconds=duration,
            segments=tuple(segments),
        )
    except ValidationError as exc:
        msg = "Google Speech response did not satisfy the normalized transcript contract"
        raise MalformedTranscriptionResponseError(msg) from exc


def _normalize_recognition_result(
    recognition_result: cloud_speech.SpeechRecognitionResult,
    *,
    result_index: int,
    state: _NormalizationState,
) -> tuple[NormalizedTranscriptSegment, ...]:
    if not recognition_result.alternatives:
        msg = f"Google Speech result {result_index} contained no alternatives"
        raise MalformedTranscriptionResponseError(msg)
    alternative = recognition_result.alternatives[0]
    alternative_confidence = _normalize_confidence(
        alternative.confidence,
        context=f"result {result_index} alternative",
    )
    words = _new_normalized_words(
        alternative.words,
        result_index=result_index,
        state=state,
    )
    if words:
        state.previous_end = max(
            state.previous_end,
            *(word.end_seconds for word in words),
        )
        return _segments_from_words(words, alternative_confidence)

    transcript_text = alternative.transcript.strip()
    if not transcript_text or alternative.words:
        return ()
    result_end = _offset_seconds(
        recognition_result.result_end_offset,
        context=f"result {result_index} end offset",
    )
    if result_end <= state.previous_end:
        msg = "Google Speech result had a missing or non-increasing timestamp"
        raise MalformedTranscriptionResponseError(msg)
    segment = _make_normalized_segment(
        start_seconds=state.previous_end,
        end_seconds=result_end,
        text=transcript_text,
        speaker_label=None,
        confidence=alternative_confidence,
    )
    state.previous_end = result_end
    return (segment,)


def _new_normalized_words(
    words: Sequence[cloud_speech.WordInfo],
    *,
    result_index: int,
    state: _NormalizationState,
) -> tuple[_NormalizedWord, ...]:
    normalized_words: list[_NormalizedWord] = []
    for word_index, word in enumerate(words):
        normalized_word = _normalize_word(
            word,
            result_index=result_index,
            word_index=word_index,
            speaker_labels=state.speaker_labels,
        )
        key = normalized_word.deduplication_key
        if key in state.seen_words:
            continue
        if normalized_word.start_seconds < state.previous_word_start:
            msg = "Google Speech word timestamps were not ordered"
            raise MalformedTranscriptionResponseError(msg)
        state.previous_word_start = normalized_word.start_seconds
        state.seen_words.add(key)
        normalized_words.append(normalized_word)
    return tuple(normalized_words)


def _normalize_word(
    word: cloud_speech.WordInfo,
    *,
    result_index: int,
    word_index: int,
    speaker_labels: dict[str, str],
) -> _NormalizedWord:
    context = f"result {result_index} word {word_index}"
    text = word.word.strip()
    if not text:
        msg = f"Google Speech {context} contained empty text"
        raise MalformedTranscriptionResponseError(msg)
    start_seconds = _offset_seconds(word.start_offset, context=f"{context} start offset")
    end_seconds = _offset_seconds(word.end_offset, context=f"{context} end offset")
    if start_seconds < 0.0 or end_seconds <= start_seconds:
        msg = f"Google Speech {context} contained invalid timestamps"
        raise MalformedTranscriptionResponseError(msg)
    raw_speaker = word.speaker_label.strip()
    generic_speaker: str | None = None
    if raw_speaker:
        generic_speaker = speaker_labels.setdefault(
            raw_speaker,
            f"Speaker {len(speaker_labels) + 1}",
        )
    return _NormalizedWord(
        text=text,
        start_seconds=start_seconds,
        end_seconds=end_seconds,
        speaker_label=generic_speaker,
        confidence=_normalize_confidence(word.confidence, context=context),
        source_speaker_label=raw_speaker,
    )


def _segments_from_words(
    words: Sequence[_NormalizedWord], alternative_confidence: float | None
) -> tuple[NormalizedTranscriptSegment, ...]:
    grouped: list[list[_NormalizedWord]] = []
    for word in words:
        if not grouped or grouped[-1][-1].speaker_label != word.speaker_label:
            grouped.append([word])
        else:
            grouped[-1].append(word)
    return tuple(
        _make_normalized_segment(
            start_seconds=group[0].start_seconds,
            end_seconds=group[-1].end_seconds,
            text=_join_words(group),
            speaker_label=group[0].speaker_label,
            confidence=_group_confidence(group, alternative_confidence),
        )
        for group in grouped
    )


def _make_normalized_segment(
    *,
    start_seconds: float,
    end_seconds: float,
    text: str,
    speaker_label: str | None,
    confidence: float | None,
) -> NormalizedTranscriptSegment:
    try:
        return NormalizedTranscriptSegment(
            start_seconds=start_seconds,
            end_seconds=end_seconds,
            text=text,
            speaker_label=speaker_label,
            confidence=confidence,
        )
    except ValidationError as exc:
        msg = "Google Speech segment failed normalized response validation"
        raise MalformedTranscriptionResponseError(msg) from exc


def _join_words(words: Sequence[_NormalizedWord]) -> str:
    text = " ".join(word.text for word in words)
    text = _PUNCTUATION_PATTERN.sub(r"\1", text)
    return _CONTRACTION_PATTERN.sub(r"\1", text)


def _group_confidence(
    words: Sequence[_NormalizedWord], alternative_confidence: float | None
) -> float | None:
    word_confidences = [word.confidence for word in words if word.confidence is not None]
    if not word_confidences:
        return alternative_confidence
    return sum(word_confidences) / len(word_confidences)


def _normalize_confidence(value: float, *, context: str) -> float | None:
    if not math.isfinite(value) or value < 0.0 or value > 1.0:
        msg = f"Google Speech {context} contained invalid confidence"
        raise MalformedTranscriptionResponseError(msg)
    return value if value > 0.0 else None


def _offset_seconds(value: object, *, context: str) -> float:
    if isinstance(value, timedelta):
        seconds = value.total_seconds()
    elif isinstance(value, Duration):
        seconds = float(value.seconds) + (float(value.nanos) / 1_000_000_000.0)
    else:
        msg = f"Google Speech {context} had an unexpected duration type"
        raise MalformedTranscriptionResponseError(msg)
    if not math.isfinite(seconds):
        msg = f"Google Speech {context} was not finite"
        raise MalformedTranscriptionResponseError(msg)
    return seconds


def _split_gcs_object_uri(uri: str) -> tuple[str, str]:
    prefix = "gs://"
    if not uri.startswith(prefix):
        msg = "Google Speech output URI must use the gs:// scheme"
        raise MalformedTranscriptionResponseError(msg)
    bucket_and_object = uri.removeprefix(prefix).split("/", maxsplit=1)
    if len(bucket_and_object) != _GCS_URI_PART_COUNT or not all(bucket_and_object):
        msg = "Google Speech output URI must include a bucket and object"
        raise MalformedTranscriptionResponseError(msg)
    return bucket_and_object[0], bucket_and_object[1]
