from enum import StrEnum

from packages.enrichment.models import (
    TopicExtraction,
    TopicExtractionInput,
    TopicExtractionOutput,
    TopicNormalizationInput,
    TopicNormalizationOutput,
)


class ModelOutputContractError(ValueError):
    pass


class _ConceptFamily(StrEnum):
    HOUSING = "housing"
    HOMELESSNESS = "homelessness"
    ZONING = "zoning"


def validate_topic_extraction(
    value: TopicExtractionOutput,
    prompt_input: TopicExtractionInput,
) -> None:
    allowed_segment_ids = {segment.id for segment in prompt_input.window.segments}
    for topic in value.topics:
        unknown_ids = set(topic.segment_ids) - allowed_segment_ids
        if unknown_ids:
            unknown = ", ".join(sorted(unknown_ids))
            msg = f"topic extraction cited segments outside its window: {unknown}"
            raise ModelOutputContractError(msg)


def repair_topic_extraction(
    value: TopicExtractionOutput,
    prompt_input: TopicExtractionInput,
) -> TopicExtractionOutput:
    """Remove unsupported citations while retaining topics with valid evidence."""
    allowed_segment_ids = {segment.id for segment in prompt_input.window.segments}
    topics: list[TopicExtraction] = []
    for topic in value.topics:
        segment_ids = tuple(
            segment_id for segment_id in topic.segment_ids if segment_id in allowed_segment_ids
        )
        if segment_ids:
            topics.append(topic.model_copy(update={"segment_ids": segment_ids}))
    repaired = TopicExtractionOutput(topics=tuple(topics))
    validate_topic_extraction(repaired, prompt_input)
    return repaired


def validate_topic_normalization(
    value: TopicNormalizationOutput,
    prompt_input: TopicNormalizationInput,
) -> None:
    expected = set(prompt_input.extracted_labels)
    assigned = [label for topic in value.topics for label in topic.extracted_labels]
    if len(assigned) != len(set(assigned)):
        msg = "normalization assigned an extracted label more than once"
        raise ModelOutputContractError(msg)
    if set(assigned) != expected:
        missing = expected - set(assigned)
        unexpected = set(assigned) - expected
        msg = (
            "normalization must preserve every extracted label exactly; "
            f"missing={sorted(missing)}, unexpected={sorted(unexpected)}"
        )
        raise ModelOutputContractError(msg)

    for topic in value.topics:
        label_families: set[_ConceptFamily] = set()
        for label in topic.extracted_labels:
            label_families.update(_label_families(label))
        canonical_families = _canonical_families(topic.canonical_topic)
        if len(topic.extracted_labels) > 1 and (
            len(label_families) > 1 or len(canonical_families) > 1
        ):
            msg = (
                "normalization must keep housing affordability, homelessness, "
                "and zoning as distinct topics"
            )
            raise ModelOutputContractError(msg)
        if label_families and canonical_families and label_families != canonical_families:
            msg = "canonical topic changed the protected civic concept of its labels"
            raise ModelOutputContractError(msg)


def _label_families(label: str) -> set[_ConceptFamily]:
    normalized = label.casefold()
    families: set[_ConceptFamily] = set()
    if "homeless" in normalized or "unsheltered" in normalized:
        families.add(_ConceptFamily.HOMELESSNESS)
    if "zon" in normalized or "land use" in normalized or "land-use" in normalized:
        families.add(_ConceptFamily.ZONING)
    if "housing" in normalized or "rent" in normalized:
        families.add(_ConceptFamily.HOUSING)
    return families


def _canonical_families(label: str) -> set[_ConceptFamily]:
    normalized = label.casefold()
    families: set[_ConceptFamily] = set()
    if "homeless" in normalized or "unsheltered" in normalized:
        families.add(_ConceptFamily.HOMELESSNESS)
    if "zon" in normalized or "land use" in normalized or "land-use" in normalized:
        families.add(_ConceptFamily.ZONING)
    if "housing" in normalized or "rent" in normalized:
        families.add(_ConceptFamily.HOUSING)
    return families
