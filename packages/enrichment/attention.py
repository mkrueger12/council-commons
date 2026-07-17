from packages.enrichment.config import AttentionFormulaConfig


def score_attention(
    estimated_duration_seconds: float,
    distinct_span_count: int,
    config: AttentionFormulaConfig,
) -> float:
    """Score attention with duration dominant and occurrence contribution bounded."""
    if estimated_duration_seconds < 0:
        msg = "estimated duration must be non-negative"
        raise ValueError(msg)
    if distinct_span_count < 0:
        msg = "distinct span count must be non-negative"
        raise ValueError(msg)
    duration_component = estimated_duration_seconds * config.duration_weight
    occurrence_component = min(
        distinct_span_count * config.occurrence_weight,
        config.max_occurrence_component,
    )
    return duration_component + occurrence_component
