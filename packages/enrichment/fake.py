from collections.abc import Mapping

from packages.civic_domain.models import ProviderCallUsage, RelevanceType
from packages.enrichment.models import (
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
from packages.enrichment.normalization import deterministic_normalization
from packages.enrichment.validation import (
    validate_topic_extraction,
    validate_topic_normalization,
)


class DeterministicTopicExtractionEngine:
    """Network-free engine whose output is entirely determined by its inputs."""

    def __init__(
        self,
        extractions_by_window: Mapping[str, TopicExtractionOutput] | None = None,
        *,
        model_version: str = "deterministic-fake-v1",
    ) -> None:
        self._extractions_by_window = dict(extractions_by_window or {})
        self._model_version = model_version
        self.batch_relevance_call_count = 0
        self.batch_description_call_count = 0
        self.normalization_call_count = 0

    @property
    def model_version(self) -> str:
        return self._model_version

    def drain_usage(self) -> tuple[ProviderCallUsage, ...]:
        return ()

    def extract_topics(self, value: TopicExtractionInput) -> TopicExtractionOutput:
        output = self._extractions_by_window.get(value.window.id, TopicExtractionOutput())
        validate_topic_extraction(output, value)
        return output

    def normalize_topics(self, value: TopicNormalizationInput) -> TopicNormalizationOutput:
        self.normalization_call_count += 1
        output = deterministic_normalization(value.extracted_labels)
        validate_topic_normalization(output, value)
        return output

    def classify_relevance(
        self, value: RelevanceClassificationInput
    ) -> RelevanceClassificationOutput:
        del value
        return RelevanceClassificationOutput(relevance=RelevanceType.DIRECT, confidence=1.0)

    def classify_relevance_batch(
        self,
        value: RelevanceClassificationBatchInput,
    ) -> RelevanceClassificationBatchOutput:
        self.batch_relevance_call_count += 1
        return RelevanceClassificationBatchOutput(
            outputs=tuple(self.classify_relevance(item) for item in value.inputs)
        )

    def describe_topic(self, value: NeutralDescriptionInput) -> NeutralDescriptionOutput:
        return NeutralDescriptionOutput(
            description=f"Council discussion concerning {value.canonical_topic.lower()}.",
        )

    def describe_topics(
        self,
        value: NeutralDescriptionBatchInput,
    ) -> NeutralDescriptionBatchOutput:
        self.batch_description_call_count += 1
        return NeutralDescriptionBatchOutput(
            outputs=tuple(self.describe_topic(item) for item in value.inputs)
        )
