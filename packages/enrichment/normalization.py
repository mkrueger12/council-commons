import re
from collections.abc import Iterable

from packages.enrichment.models import (
    NormalizedTopic,
    TopicNormalizationInput,
    TopicNormalizationOutput,
)
from packages.enrichment.validation import (
    ModelOutputContractError,
    validate_topic_normalization,
)

_ALIASES = {
    "affordable housing": "Housing affordability",
    "cost of housing": "Housing affordability",
    "housing affordability": "Housing affordability",
    "housing costs": "Housing affordability",
    "rent affordability": "Housing affordability",
    "homeless services": "Homelessness",
    "homelessness": "Homelessness",
    "homelessness services": "Homelessness",
    "unsheltered homelessness": "Homelessness",
    "land use zoning": "Residential zoning",
    "residential zoning": "Residential zoning",
    "rezoning": "Residential zoning",
    "zoning": "Residential zoning",
}


def deterministic_normalization(labels: Iterable[str]) -> TopicNormalizationOutput:
    """Provide conservative canonicalization for tests and offline development."""
    grouped: dict[str, list[str]] = {}
    for label in labels:
        canonical = _ALIASES.get(_normalization_key(label), _default_canonical(label))
        grouped.setdefault(canonical, []).append(label)
    return TopicNormalizationOutput(
        topics=tuple(
            NormalizedTopic(canonical_topic=canonical, extracted_labels=tuple(group_labels))
            for canonical, group_labels in grouped.items()
        )
    )


def repair_topic_normalization(
    value: TopicNormalizationOutput,
    prompt_input: TopicNormalizationInput,
) -> TopicNormalizationOutput:
    """Conservatively repair assignment errors without inventing source labels."""
    allowed = set(prompt_input.extracted_labels)
    assigned: set[str] = set()
    candidates: list[NormalizedTopic] = []
    for topic in value.topics:
        labels = tuple(
            label for label in topic.extracted_labels if label in allowed and label not in assigned
        )
        if not labels:
            continue
        assigned.update(labels)
        candidate = topic.model_copy(update={"extracted_labels": labels})
        if _is_valid_group(candidate):
            candidates.append(candidate)
        else:
            candidates.extend(_standalone_topics(labels, topic.related_concepts))

    missing = tuple(label for label in prompt_input.extracted_labels if label not in assigned)
    candidates.extend(_standalone_topics(missing))

    merged: list[NormalizedTopic] = []
    for candidate in candidates:
        _merge_candidate(merged, candidate)
    repaired = TopicNormalizationOutput(topics=tuple(merged))
    try:
        validate_topic_normalization(repaired, prompt_input)
    except ModelOutputContractError:
        repaired = deterministic_normalization(prompt_input.extracted_labels)
        validate_topic_normalization(repaired, prompt_input)
    return repaired


def merge_topic_normalizations(
    values: Iterable[TopicNormalizationOutput],
    prompt_input: TopicNormalizationInput,
) -> TopicNormalizationOutput:
    topics: list[NormalizedTopic] = []
    for value in values:
        for topic in value.topics:
            _merge_candidate(topics, topic)
    return repair_topic_normalization(
        TopicNormalizationOutput(topics=tuple(topics)),
        prompt_input,
    )


def _merge_candidate(topics: list[NormalizedTopic], candidate: NormalizedTopic) -> None:
    matching_index = next(
        (
            index
            for index, topic in enumerate(topics)
            if topic.canonical_topic.casefold() == candidate.canonical_topic.casefold()
        ),
        None,
    )
    if matching_index is None:
        topics.append(candidate)
        return

    existing = topics[matching_index]
    merged = existing.model_copy(
        update={
            "extracted_labels": existing.extracted_labels + candidate.extracted_labels,
            "related_concepts": tuple(
                dict.fromkeys(existing.related_concepts + candidate.related_concepts)
            ),
        }
    )
    if _is_valid_group(merged):
        topics[matching_index] = merged
        return

    for fallback in _standalone_topics(
        candidate.extracted_labels,
        candidate.related_concepts,
    ):
        _merge_candidate(topics, fallback)


def _standalone_topics(
    labels: Iterable[str],
    related_concepts: tuple[str, ...] = (),
) -> tuple[NormalizedTopic, ...]:
    return tuple(
        deterministic_normalization((label,))
        .topics[0]
        .model_copy(update={"related_concepts": related_concepts})
        for label in labels
    )


def _is_valid_group(topic: NormalizedTopic) -> bool:
    try:
        validate_topic_normalization(
            TopicNormalizationOutput(topics=(topic,)),
            TopicNormalizationInput(extracted_labels=topic.extracted_labels),
        )
    except ModelOutputContractError:
        return False
    return True


def _normalization_key(label: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", label.casefold()).split())


def _default_canonical(label: str) -> str:
    return " ".join(label.split()).capitalize()
