from __future__ import annotations

import hashlib
import time
from typing import TYPE_CHECKING, Protocol

from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from packages.civic_domain.models import ProviderCallUsage
from packages.enrichment.models import (
    EnrichmentModel,
    NeutralDescriptionBatchInput,
    NeutralDescriptionBatchOutput,
    NeutralDescriptionInput,
    NeutralDescriptionOutput,
    RelevanceClassificationBatchInput,
    RelevanceClassificationBatchOutput,
    RelevanceClassificationInput,
    RelevanceClassificationOutput,
    TopicExtractionInput,
    TopicExtractionOutput,
    TopicNormalizationInput,
    TopicNormalizationOutput,
)
from packages.enrichment.normalization import repair_topic_normalization
from packages.enrichment.prompt_registry import (
    NEUTRAL_DESCRIPTION_BATCH_PROMPT,
    NEUTRAL_DESCRIPTION_PROMPT,
    RELEVANCE_CLASSIFICATION_BATCH_PROMPT,
    RELEVANCE_CLASSIFICATION_PROMPT,
    TOPIC_EXTRACTION_PROMPT,
    TOPIC_NORMALIZATION_PROMPT,
    PromptContract,
)
from packages.enrichment.validation import (
    ModelOutputContractError,
    repair_topic_extraction,
    validate_topic_extraction,
    validate_topic_normalization,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from packages.civic_domain.config import Settings
    from packages.enrichment.cache import StructuredOutputCache

_TRANSIENT_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
_TOO_MANY_REQUESTS_STATUS = 429
_QUOTA_BACKOFF_SECONDS = 60.0


class StructuredOutputValidationError(RuntimeError):
    def __init__(self, versioned_prompt_id: str, attempts: int, reason: str) -> None:
        super().__init__(
            f"{versioned_prompt_id} did not return valid structured output after "
            f"{attempts} attempts: {reason}"
        )
        self.versioned_prompt_id = versioned_prompt_id
        self.attempts = attempts


class GenerateContent(Protocol):
    def __call__(
        self,
        *,
        model: str,
        contents: str,
        config: types.GenerateContentConfig,
    ) -> types.GenerateContentResponse: ...


class _VertexGenerateContent:
    def __init__(self, project: str, location: str) -> None:
        self._client = genai.Client(
            vertexai=True,
            project=project,
            location=location,
            http_options=types.HttpOptions(
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    def __call__(
        self,
        *,
        model: str,
        contents: str,
        config: types.GenerateContentConfig,
    ) -> types.GenerateContentResponse:
        return self._client.models.generate_content(
            model=model,
            contents=contents,
            config=config,
        )


class GeminiVertexTopicExtractionEngine:
    """Gemini on Vertex AI adapter using only schema-constrained structured outputs."""

    def __init__(  # noqa: PLR0913 - provider controls are explicit and injectable
        self,
        *,
        model: str,
        project: str | None = None,
        location: str = "us-central1",
        max_validation_retries: int = 3,
        max_transient_retries: int = 3,
        retry_backoff_seconds: float = 5.0,
        generate_content: GenerateContent | None = None,
        structured_output_cache: StructuredOutputCache | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        if max_validation_retries < 0:
            msg = "max_validation_retries must be non-negative"
            raise ValueError(msg)
        if max_transient_retries < 0:
            msg = "max_transient_retries must be non-negative"
            raise ValueError(msg)
        if retry_backoff_seconds < 0:
            msg = "retry_backoff_seconds must be non-negative"
            raise ValueError(msg)
        if generate_content is None:
            if project is None or not project.strip():
                msg = "a GCP project is required for the Vertex AI adapter"
                raise ValueError(msg)
            generate_content = _VertexGenerateContent(project, location)
        self._model = model
        self._max_validation_retries = max_validation_retries
        self._max_transient_retries = max_transient_retries
        self._retry_backoff_seconds = retry_backoff_seconds
        self._generate_content = generate_content
        self._structured_output_cache = structured_output_cache
        self._sleep = sleep or time.sleep
        self._usage: list[ProviderCallUsage] = []

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        structured_output_cache: StructuredOutputCache | None = None,
    ) -> GeminiVertexTopicExtractionEngine:
        return cls(
            model=settings.gemini_model,
            project=settings.gcp_project,
            location=settings.gcp_location,
            max_validation_retries=settings.max_retries,
            max_transient_retries=settings.max_retries,
            retry_backoff_seconds=settings.gemini_retry_backoff_seconds,
            structured_output_cache=structured_output_cache,
        )

    @property
    def model_version(self) -> str:
        return self._model

    def drain_usage(self) -> tuple[ProviderCallUsage, ...]:
        usage = tuple(self._usage)
        self._usage.clear()
        return usage

    def extract_topics(self, value: TopicExtractionInput) -> TopicExtractionOutput:
        return self._generate(
            TOPIC_EXTRACTION_PROMPT,
            value,
            lambda output: validate_topic_extraction(output, value),
            repair_output=lambda output: repair_topic_extraction(output, value),
        )

    def normalize_topics(self, value: TopicNormalizationInput) -> TopicNormalizationOutput:
        return self._generate(
            TOPIC_NORMALIZATION_PROMPT,
            value,
            lambda output: validate_topic_normalization(output, value),
            repair_output=lambda output: repair_topic_normalization(output, value),
        )

    def classify_relevance(
        self, value: RelevanceClassificationInput
    ) -> RelevanceClassificationOutput:
        return self._generate(RELEVANCE_CLASSIFICATION_PROMPT, value, _accept_output)

    def classify_relevance_batch(
        self,
        value: RelevanceClassificationBatchInput,
    ) -> RelevanceClassificationBatchOutput:
        return self._generate(
            RELEVANCE_CLASSIFICATION_BATCH_PROMPT,
            value,
            lambda output: _validate_batch_size(len(value.inputs), len(output.outputs)),
        )

    def describe_topic(self, value: NeutralDescriptionInput) -> NeutralDescriptionOutput:
        return self._generate(NEUTRAL_DESCRIPTION_PROMPT, value, _accept_output)

    def describe_topics(
        self,
        value: NeutralDescriptionBatchInput,
    ) -> NeutralDescriptionBatchOutput:
        return self._generate(
            NEUTRAL_DESCRIPTION_BATCH_PROMPT,
            value,
            lambda output: _validate_batch_size(len(value.inputs), len(output.outputs)),
        )

    def _generate[InputT: EnrichmentModel, OutputT: EnrichmentModel](
        self,
        contract: PromptContract[InputT, OutputT],
        value: InputT,
        validate_output: Callable[[OutputT], None],
        repair_output: Callable[[OutputT], OutputT] | None = None,
    ) -> OutputT:
        attempts = self._max_validation_retries + 1
        prompt = contract.render(value)
        cache_key = _structured_output_cache_key(
            model=self._model,
            operation=contract.versioned_id,
            prompt=prompt,
        )
        cached = self._cached_output(cache_key, contract.output_model, validate_output)
        if cached is not None:
            return cached
        last_error: ValidationError | ModelOutputContractError | TypeError | None = None
        for _attempt in range(attempts):
            retry_instruction = _validation_retry_instruction(last_error)
            started_at = time.perf_counter()
            response = self._generate_with_transient_retries(
                model=self._model,
                contents=prompt + retry_instruction,
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    response_mime_type="application/json",
                    response_schema=contract.output_model,
                ),
            )
            self._usage.append(
                _provider_usage(
                    response,
                    model=self._model,
                    operation=contract.versioned_id,
                    duration_seconds=time.perf_counter() - started_at,
                )
            )
            output: OutputT | None = None
            try:
                output = _validated_parsed_response(response, contract.output_model)
                validate_output(output)
            except (ValidationError, ModelOutputContractError, TypeError) as error:
                last_error = error
                if (
                    repair_output is not None
                    and output is not None
                    and isinstance(error, ModelOutputContractError)
                ):
                    repaired = repair_output(output)
                    validate_output(repaired)
                    if self._structured_output_cache is not None:
                        self._structured_output_cache.put(
                            cache_key,
                            repaired.model_dump_json(),
                        )
                    return repaired
                continue
            if self._structured_output_cache is not None:
                self._structured_output_cache.put(cache_key, output.model_dump_json())
            return output

        reason = "unknown validation failure"
        if last_error is not None:
            reason = " ".join(str(last_error).split())[:500]
        error = StructuredOutputValidationError(contract.versioned_id, attempts, reason)
        raise error from last_error

    def _generate_with_transient_retries(
        self,
        *,
        model: str,
        contents: str,
        config: types.GenerateContentConfig,
    ) -> types.GenerateContentResponse:
        for retry_count in range(self._max_transient_retries + 1):
            try:
                return self._generate_content(model=model, contents=contents, config=config)
            except errors.APIError as error:
                if (
                    error.code not in _TRANSIENT_STATUS_CODES
                    or retry_count >= self._max_transient_retries
                ):
                    raise
                delay = self._retry_backoff_seconds * (2**retry_count)
                if error.code == _TOO_MANY_REQUESTS_STATUS:
                    delay = max(delay, _QUOTA_BACKOFF_SECONDS)
                self._sleep(delay)
        msg = "unreachable transient retry state"
        raise RuntimeError(msg)

    def _cached_output[OutputT: EnrichmentModel](
        self,
        cache_key: str,
        output_model: type[OutputT],
        validate_output: Callable[[OutputT], None],
    ) -> OutputT | None:
        if self._structured_output_cache is None:
            return None
        serialized = self._structured_output_cache.get(cache_key)
        if serialized is None:
            return None
        try:
            output = output_model.model_validate_json(serialized)
            validate_output(output)
        except (ValidationError, ModelOutputContractError, TypeError, ValueError):
            return None
        return output


def _validated_parsed_response[OutputT: EnrichmentModel](
    response: types.GenerateContentResponse,
    output_model: type[OutputT],
) -> OutputT:
    parsed = response.parsed
    if parsed is None:
        msg = "Gemini response did not contain schema-parsed output"
        raise TypeError(msg)
    if isinstance(parsed, output_model):
        return parsed
    return output_model.model_validate(parsed)


def _accept_output(value: EnrichmentModel) -> None:
    del value


def _validate_batch_size(expected: int, actual: int) -> None:
    if actual != expected:
        msg = f"batch output count must match input count; expected={expected}, actual={actual}"
        raise ModelOutputContractError(msg)


def _structured_output_cache_key(*, model: str, operation: str, prompt: str) -> str:
    identity = f"{model}\n{operation}\n{prompt}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _validation_retry_instruction(
    error: ValidationError | ModelOutputContractError | TypeError | None,
) -> str:
    if error is None:
        return ""
    reason = " ".join(str(error).split())[:500]
    return (
        "\n\nThe previous output failed schema or contract validation for this exact reason: "
        f"{reason}. Return corrected data and do not repeat the violation."
    )


def _provider_usage(
    response: types.GenerateContentResponse,
    *,
    model: str,
    operation: str,
    duration_seconds: float,
) -> ProviderCallUsage:
    metadata = response.usage_metadata
    return ProviderCallUsage(
        provider="google-vertex-ai",
        model=model,
        operation=operation,
        input_units=int(metadata.prompt_token_count or 0) if metadata is not None else 0,
        output_units=int(metadata.candidates_token_count or 0) if metadata is not None else 0,
        cached_input_units=(
            int(metadata.cached_content_token_count or 0) if metadata is not None else 0
        ),
        duration_seconds=duration_seconds,
    )
