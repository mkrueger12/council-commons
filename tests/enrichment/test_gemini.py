from google.genai import errors, types

from packages.civic_domain.models import ContentKind, TopicImportance
from packages.enrichment.cache import InMemoryStructuredOutputCache
from packages.enrichment.gemini import GeminiVertexTopicExtractionEngine
from packages.enrichment.models import (
    TopicExtractionInput,
    TopicExtractionOutput,
)
from packages.enrichment.windows import create_transcript_windows
from tests.enrichment.factories import make_transcript


class StubGenerateContent:
    def __init__(
        self,
        responses: tuple[types.GenerateContentResponse | Exception, ...],
    ) -> None:
        self._responses = list(responses)
        self.configs: list[types.GenerateContentConfig] = []
        self.contents: list[str] = []

    def __call__(
        self,
        *,
        model: str,
        contents: str,
        config: types.GenerateContentConfig,
    ) -> types.GenerateContentResponse:
        assert model == "gemini-test"
        assert "Structured input" in contents
        self.configs.append(config)
        self.contents.append(contents)
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def test_malformed_structured_output_is_retried_within_bound() -> None:
    malformed = types.GenerateContentResponse.model_construct(
        parsed={
            "topics": [
                {
                    "label": "Housing affordability",
                    "importance": "primary",
                    "content_kind": "substantive",
                    "segment_ids": [],
                    "confidence": 0.9,
                    "related_concepts": [],
                }
            ]
        },
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=10,
            candidates_token_count=3,
        ),
    )
    valid = types.GenerateContentResponse.model_construct(
        parsed={
            "topics": [
                {
                    "label": "Housing affordability",
                    "importance": "primary",
                    "content_kind": "substantive",
                    "segment_ids": ["segment-0"],
                    "confidence": 0.9,
                    "related_concepts": ["rent burden"],
                }
            ]
        },
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=12,
            candidates_token_count=4,
            cached_content_token_count=2,
        ),
    )
    generator = StubGenerateContent((malformed, valid))
    engine = GeminiVertexTopicExtractionEngine(
        model="gemini-test",
        max_validation_retries=1,
        generate_content=generator,
    )
    transcript = make_transcript((0.0, 30.0, "Affordable rents were discussed."))
    window = create_transcript_windows(transcript, window_segments=1, overlap=0)[0]

    output = engine.extract_topics(TopicExtractionInput(window=window))

    assert output == TopicExtractionOutput.model_validate(valid.parsed)
    assert output.topics[0].importance is TopicImportance.PRIMARY
    assert output.topics[0].content_kind is ContentKind.SUBSTANTIVE
    assert len(generator.configs) == 2
    assert all(config.response_mime_type == "application/json" for config in generator.configs)
    assert all("response_schema" in config.model_fields_set for config in generator.configs)
    assert "requires at least one supporting segment" in generator.contents[1]
    usage = engine.drain_usage()
    assert [(item.input_units, item.output_units) for item in usage] == [(10, 3), (12, 4)]
    assert usage[1].cached_input_units == 2
    assert engine.drain_usage() == ()


def test_transient_api_error_is_retried_with_quota_aware_backoff() -> None:
    valid = types.GenerateContentResponse.model_construct(
        parsed={"topics": []},
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=12,
            candidates_token_count=2,
        ),
    )
    generator = StubGenerateContent(
        (
            errors.ClientError(429, {"error": {"message": "quota exhausted"}}),
            valid,
        )
    )
    sleeps: list[float] = []
    engine = GeminiVertexTopicExtractionEngine(
        model="gemini-test",
        max_transient_retries=1,
        retry_backoff_seconds=2.0,
        generate_content=generator,
        sleep=sleeps.append,
    )
    transcript = make_transcript((0.0, 30.0, "Affordable rents were discussed."))
    window = create_transcript_windows(transcript, window_segments=1, overlap=0)[0]

    output = engine.extract_topics(TopicExtractionInput(window=window))

    assert output == TopicExtractionOutput(topics=())
    assert sleeps == [60.0]
    assert len(generator.configs) == 2
    assert [(item.input_units, item.output_units) for item in engine.drain_usage()] == [(12, 2)]


def test_validated_structured_output_is_reused_across_engine_instances() -> None:
    valid = types.GenerateContentResponse.model_construct(
        parsed={"topics": []},
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=12,
            candidates_token_count=2,
        ),
    )
    cache = InMemoryStructuredOutputCache()
    first_generator = StubGenerateContent((valid,))
    first_engine = GeminiVertexTopicExtractionEngine(
        model="gemini-test",
        generate_content=first_generator,
        structured_output_cache=cache,
    )
    transcript = make_transcript((0.0, 30.0, "Affordable rents were discussed."))
    value = TopicExtractionInput(
        window=create_transcript_windows(transcript, window_segments=1, overlap=0)[0]
    )

    expected = first_engine.extract_topics(value)
    second_generator = StubGenerateContent(())
    second_engine = GeminiVertexTopicExtractionEngine(
        model="gemini-test",
        generate_content=second_generator,
        structured_output_cache=cache,
    )

    assert second_engine.extract_topics(value) == expected
    assert len(first_generator.configs) == 1
    assert second_generator.configs == []
    assert second_engine.drain_usage() == ()
