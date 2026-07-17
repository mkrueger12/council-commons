from typing import Protocol

from packages.civic_domain.models import ProviderCallUsage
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


class TopicExtractionEngine(Protocol):
    """Vendor-neutral contract for every structured enrichment transformation."""

    @property
    def model_version(self) -> str: ...

    def drain_usage(self) -> tuple[ProviderCallUsage, ...]: ...

    def extract_topics(self, value: TopicExtractionInput) -> TopicExtractionOutput: ...

    def normalize_topics(self, value: TopicNormalizationInput) -> TopicNormalizationOutput: ...

    def classify_relevance(
        self, value: RelevanceClassificationInput
    ) -> RelevanceClassificationOutput: ...

    def classify_relevance_batch(
        self, value: RelevanceClassificationBatchInput
    ) -> RelevanceClassificationBatchOutput: ...

    def describe_topic(self, value: NeutralDescriptionInput) -> NeutralDescriptionOutput: ...

    def describe_topics(
        self, value: NeutralDescriptionBatchInput
    ) -> NeutralDescriptionBatchOutput: ...
