"""Evidence-backed transcript enrichment capability."""

from packages.enrichment.attention import score_attention
from packages.enrichment.cache import (
    EnrichmentCache,
    InMemoryEnrichmentCache,
    InMemoryStructuredOutputCache,
    ObjectStoreStructuredOutputCache,
    StructuredOutputCache,
    enrichment_cache_key,
    transcript_fingerprint,
)
from packages.enrichment.config import AttentionFormulaConfig, EnrichmentConfig
from packages.enrichment.engine import TopicExtractionEngine
from packages.enrichment.fake import DeterministicTopicExtractionEngine
from packages.enrichment.gemini import (
    GeminiVertexTopicExtractionEngine,
    StructuredOutputValidationError,
)
from packages.enrichment.models import (
    EnrichedTopic,
    EnrichmentResult,
    NeutralDescriptionBatchInput,
    NeutralDescriptionBatchOutput,
    NeutralDescriptionInput,
    NeutralDescriptionOutput,
    NormalizedTopic,
    RelevanceClassificationBatchInput,
    RelevanceClassificationBatchOutput,
    RelevanceClassificationInput,
    RelevanceClassificationOutput,
    TopicEvidence,
    TopicExtraction,
    TopicExtractionInput,
    TopicExtractionOutput,
    TopicNormalizationInput,
    TopicNormalizationOutput,
    TranscriptWindow,
    WindowSegment,
)
from packages.enrichment.pipeline import EnrichmentPipeline
from packages.enrichment.prompt_registry import PROMPT_REGISTRY, PromptContract, PromptId
from packages.enrichment.windows import create_transcript_windows

__all__ = [
    "PROMPT_REGISTRY",
    "AttentionFormulaConfig",
    "DeterministicTopicExtractionEngine",
    "EnrichedTopic",
    "EnrichmentCache",
    "EnrichmentConfig",
    "EnrichmentPipeline",
    "EnrichmentResult",
    "GeminiVertexTopicExtractionEngine",
    "InMemoryEnrichmentCache",
    "InMemoryStructuredOutputCache",
    "NeutralDescriptionBatchInput",
    "NeutralDescriptionBatchOutput",
    "NeutralDescriptionInput",
    "NeutralDescriptionOutput",
    "NormalizedTopic",
    "ObjectStoreStructuredOutputCache",
    "PromptContract",
    "PromptId",
    "RelevanceClassificationBatchInput",
    "RelevanceClassificationBatchOutput",
    "RelevanceClassificationInput",
    "RelevanceClassificationOutput",
    "StructuredOutputCache",
    "StructuredOutputValidationError",
    "TopicEvidence",
    "TopicExtraction",
    "TopicExtractionEngine",
    "TopicExtractionInput",
    "TopicExtractionOutput",
    "TopicNormalizationInput",
    "TopicNormalizationOutput",
    "TranscriptWindow",
    "WindowSegment",
    "create_transcript_windows",
    "enrichment_cache_key",
    "score_attention",
    "transcript_fingerprint",
]
