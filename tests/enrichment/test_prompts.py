from pathlib import Path

import pytest

from packages.enrichment.models import (
    EnrichmentModel,
    NeutralDescriptionOutput,
    RelevanceClassificationOutput,
    TopicExtractionOutput,
    TopicNormalizationOutput,
)
from packages.enrichment.prompt_registry import PROMPT_REGISTRY, PromptId


def test_prompt_registry_has_all_versioned_structured_contracts() -> None:
    assert set(PROMPT_REGISTRY) == set(PromptId)
    assert all(contract.version == "v1" for contract in PROMPT_REGISTRY.values())
    assert all(
        contract.input_model.__name__.endswith("Input") for contract in PROMPT_REGISTRY.values()
    )
    assert all(
        contract.output_model.__name__.endswith("Output") for contract in PROMPT_REGISTRY.values()
    )


@pytest.mark.parametrize(
    ("filename", "output_model"),
    [
        ("topic_extraction_v1.json", TopicExtractionOutput),
        ("topic_normalization_v1.json", TopicNormalizationOutput),
        ("relevance_classification_v1.json", RelevanceClassificationOutput),
        ("neutral_description_v1.json", NeutralDescriptionOutput),
    ],
)
def test_evaluation_expectations_conform_to_prompt_output_schemas(
    filename: str,
    output_model: type[EnrichmentModel],
) -> None:
    expected_path = Path(__file__).resolve().parents[2] / "evaluations" / "expected" / filename

    output_model.model_validate_json(expected_path.read_text(encoding="utf-8"))
