import pytest

from packages.enrichment.models import (
    NormalizedTopic,
    TopicNormalizationInput,
    TopicNormalizationOutput,
)
from packages.enrichment.normalization import (
    deterministic_normalization,
    merge_topic_normalizations,
    repair_topic_normalization,
)
from packages.enrichment.validation import (
    ModelOutputContractError,
    validate_topic_normalization,
)


def test_canonicalization_preserves_labels_without_collapsing_related_topics() -> None:
    labels = (
        "Affordable housing",
        "Cost of housing",
        "Homelessness services",
        "Residential zoning",
    )

    output = deterministic_normalization(labels)

    by_canonical = {topic.canonical_topic: topic for topic in output.topics}
    assert by_canonical["Housing affordability"].extracted_labels == (
        "Affordable housing",
        "Cost of housing",
    )
    assert by_canonical["Homelessness"].extracted_labels == ("Homelessness services",)
    assert by_canonical["Residential zoning"].extracted_labels == ("Residential zoning",)
    assert {label for topic in output.topics for label in topic.extracted_labels} == set(labels)


def test_normalization_contract_rejects_protected_concept_collapse() -> None:
    prompt_input = TopicNormalizationInput(
        extracted_labels=("Affordable housing", "Homelessness", "Residential zoning")
    )
    collapsed = TopicNormalizationOutput(
        topics=(
            NormalizedTopic(
                canonical_topic="Housing, homelessness, and zoning",
                extracted_labels=prompt_input.extracted_labels,
            ),
        )
    )

    with pytest.raises(ModelOutputContractError, match="distinct topics"):
        validate_topic_normalization(collapsed, prompt_input)


def test_normalization_allows_one_explicitly_composite_source_label() -> None:
    prompt_input = TopicNormalizationInput(extracted_labels=("Housing and homelessness services",))
    composite = TopicNormalizationOutput(
        topics=(
            NormalizedTopic(
                canonical_topic="Housing and homelessness services",
                extracted_labels=prompt_input.extracted_labels,
            ),
        )
    )

    validate_topic_normalization(composite, prompt_input)


def test_repair_preserves_valid_groups_and_restores_exact_label_assignment() -> None:
    prompt_input = TopicNormalizationInput(
        extracted_labels=(
            "Street paving",
            "Road maintenance",
            "Affordable housing",
            "Homelessness",
        )
    )
    invalid = TopicNormalizationOutput(
        topics=(
            NormalizedTopic(
                canonical_topic="Street maintenance",
                extracted_labels=("Street paving", "Road maintenance"),
            ),
            NormalizedTopic(
                canonical_topic="Community services",
                extracted_labels=("Affordable housing", "Homelessness"),
            ),
            NormalizedTopic(
                canonical_topic="Duplicate assignment",
                extracted_labels=("Street paving", "Unexpected label"),
            ),
        )
    )

    repaired = repair_topic_normalization(invalid, prompt_input)

    validate_topic_normalization(repaired, prompt_input)
    by_canonical = {topic.canonical_topic: topic for topic in repaired.topics}
    assert by_canonical["Street maintenance"].extracted_labels == (
        "Street paving",
        "Road maintenance",
    )
    assert by_canonical["Housing affordability"].extracted_labels == ("Affordable housing",)
    assert by_canonical["Homelessness"].extracted_labels == ("Homelessness",)


def test_merge_normalization_batches_preserves_every_label() -> None:
    prompt_input = TopicNormalizationInput(
        extracted_labels=("Affordable housing", "Housing costs", "Street paving")
    )
    values = (
        deterministic_normalization(prompt_input.extracted_labels[:2]),
        deterministic_normalization(prompt_input.extracted_labels[2:]),
    )

    merged = merge_topic_normalizations(values, prompt_input)

    validate_topic_normalization(merged, prompt_input)
    assert merged.topics[0].extracted_labels == ("Affordable housing", "Housing costs")
