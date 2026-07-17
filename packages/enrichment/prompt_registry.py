from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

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

if TYPE_CHECKING:
    from collections.abc import Mapping


class PromptId(StrEnum):
    TOPIC_EXTRACTION = "topic_extraction"
    TOPIC_NORMALIZATION = "topic_normalization"
    RELEVANCE_CLASSIFICATION = "relevance_classification"
    RELEVANCE_CLASSIFICATION_BATCH = "relevance_classification_batch"
    NEUTRAL_DESCRIPTION = "neutral_description"
    NEUTRAL_DESCRIPTION_BATCH = "neutral_description_batch"


@dataclass(frozen=True, slots=True)
class PromptContract[InputT: EnrichmentModel, OutputT: EnrichmentModel]:
    identifier: PromptId
    version: str
    purpose: str
    input_model: type[InputT]
    output_model: type[OutputT]
    template: str

    @property
    def versioned_id(self) -> str:
        return f"{self.identifier.value}:{self.version}"

    def render(self, value: InputT) -> str:
        if not isinstance(value, self.input_model):
            msg = f"{self.versioned_id} received an invalid input model"
            raise TypeError(msg)
        return f"{self.template}\n\nStructured input:\n{value.model_dump_json(indent=2)}"


_PROMPT_ROOT = Path(__file__).resolve().parents[2] / "prompts"


def _read_prompt(relative_path: str) -> str:
    return (_PROMPT_ROOT / relative_path).read_text(encoding="utf-8").strip()


TOPIC_EXTRACTION_PROMPT = PromptContract(
    identifier=PromptId.TOPIC_EXTRACTION,
    version="v1",
    purpose="Extract evidence-linked civic topics from one transcript window.",
    input_model=TopicExtractionInput,
    output_model=TopicExtractionOutput,
    template=_read_prompt("topic_extraction/v1.txt"),
)

TOPIC_NORMALIZATION_PROMPT = PromptContract(
    identifier=PromptId.TOPIC_NORMALIZATION,
    version="v1",
    purpose="Canonicalize equivalent labels while preserving distinct civic concepts.",
    input_model=TopicNormalizationInput,
    output_model=TopicNormalizationOutput,
    template=_read_prompt("topic_normalization/v1.txt"),
)

RELEVANCE_CLASSIFICATION_PROMPT = PromptContract(
    identifier=PromptId.RELEVANCE_CLASSIFICATION,
    version="v1",
    purpose="Classify evidence as directly about or related to a canonical topic.",
    input_model=RelevanceClassificationInput,
    output_model=RelevanceClassificationOutput,
    template=_read_prompt("relevance_classification/v1.txt"),
)

RELEVANCE_CLASSIFICATION_BATCH_PROMPT = PromptContract(
    identifier=PromptId.RELEVANCE_CLASSIFICATION_BATCH,
    version="v1",
    purpose="Classify an ordered batch of evidence against canonical civic topics.",
    input_model=RelevanceClassificationBatchInput,
    output_model=RelevanceClassificationBatchOutput,
    template=_read_prompt("relevance_classification/batch-v1.txt"),
)

NEUTRAL_DESCRIPTION_PROMPT = PromptContract(
    identifier=PromptId.NEUTRAL_DESCRIPTION,
    version="v1",
    purpose="Describe a canonical civic topic without adding interpretation.",
    input_model=NeutralDescriptionInput,
    output_model=NeutralDescriptionOutput,
    template=_read_prompt("neutral_description/v1.txt"),
)

NEUTRAL_DESCRIPTION_BATCH_PROMPT = PromptContract(
    identifier=PromptId.NEUTRAL_DESCRIPTION_BATCH,
    version="v1",
    purpose="Describe an ordered batch of canonical civic topics neutrally.",
    input_model=NeutralDescriptionBatchInput,
    output_model=NeutralDescriptionBatchOutput,
    template=_read_prompt("neutral_description/batch-v1.txt"),
)

type RegisteredPrompt = (
    PromptContract[TopicExtractionInput, TopicExtractionOutput]
    | PromptContract[TopicNormalizationInput, TopicNormalizationOutput]
    | PromptContract[RelevanceClassificationInput, RelevanceClassificationOutput]
    | PromptContract[RelevanceClassificationBatchInput, RelevanceClassificationBatchOutput]
    | PromptContract[NeutralDescriptionInput, NeutralDescriptionOutput]
    | PromptContract[NeutralDescriptionBatchInput, NeutralDescriptionBatchOutput]
)

PROMPT_REGISTRY: Mapping[PromptId, RegisteredPrompt] = MappingProxyType(
    {
        PromptId.TOPIC_EXTRACTION: TOPIC_EXTRACTION_PROMPT,
        PromptId.TOPIC_NORMALIZATION: TOPIC_NORMALIZATION_PROMPT,
        PromptId.RELEVANCE_CLASSIFICATION: RELEVANCE_CLASSIFICATION_PROMPT,
        PromptId.RELEVANCE_CLASSIFICATION_BATCH: RELEVANCE_CLASSIFICATION_BATCH_PROMPT,
        PromptId.NEUTRAL_DESCRIPTION: NEUTRAL_DESCRIPTION_PROMPT,
        PromptId.NEUTRAL_DESCRIPTION_BATCH: NEUTRAL_DESCRIPTION_BATCH_PROMPT,
    }
)
