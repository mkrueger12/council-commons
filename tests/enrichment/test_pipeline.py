from packages.civic_domain.models import ContentKind, TopicImportance
from packages.enrichment.cache import InMemoryEnrichmentCache, enrichment_cache_key
from packages.enrichment.config import AttentionFormulaConfig, EnrichmentConfig
from packages.enrichment.fake import DeterministicTopicExtractionEngine
from packages.enrichment.models import TopicExtraction, TopicExtractionOutput
from packages.enrichment.pipeline import EnrichmentPipeline
from tests.enrichment.factories import make_transcript


def _extraction(
    label: str,
    *segment_ids: str,
    content_kind: ContentKind = ContentKind.SUBSTANTIVE,
    importance: TopicImportance = TopicImportance.PRIMARY,
) -> TopicExtraction:
    return TopicExtraction(
        label=label,
        importance=importance,
        content_kind=content_kind,
        segment_ids=segment_ids,
        confidence=0.9,
    )


def test_procedural_topics_are_excluded_from_results() -> None:
    transcript = make_transcript((0.0, 10.0, "The clerk called the roll."))
    engine = DeterministicTopicExtractionEngine(
        {
            "meeting-1:window:0-0": TopicExtractionOutput(
                topics=(
                    _extraction(
                        "Roll call",
                        "segment-0",
                        content_kind=ContentKind.PROCEDURAL,
                    ),
                )
            )
        }
    )
    pipeline = EnrichmentPipeline(
        engine,
        config=EnrichmentConfig(window_segments=1, window_overlap=0),
    )

    assert pipeline.enrich(transcript).topics == ()


def test_evidence_links_to_ordered_segments_and_deduplicates_window_overlap() -> None:
    transcript = make_transcript(
        (0.0, 10.0, "Opening context."),
        (10.0, 20.0, "Affordable housing funding was introduced."),
        (20.0, 30.0, "Council debated rent-restricted units."),
        (30.0, 40.0, "The housing proposal received amendments."),
    )
    engine = DeterministicTopicExtractionEngine(
        {
            "meeting-1:window:0-2": TopicExtractionOutput(
                topics=(_extraction("Affordable housing", "segment-1", "segment-2"),)
            ),
            "meeting-1:window:2-3": TopicExtractionOutput(
                topics=(_extraction("Affordable housing", "segment-2", "segment-3"),)
            ),
        }
    )
    pipeline = EnrichmentPipeline(
        engine,
        config=EnrichmentConfig(window_segments=3, window_overlap=1),
    )

    topic = pipeline.enrich(transcript).topics[0]

    assert topic.occurrence_count == 1
    assert topic.extracted_labels == ("Affordable housing",)
    assert topic.evidence[0].transcript_segment_ids == (
        "segment-1",
        "segment-2",
        "segment-3",
    )
    assert topic.evidence[0].start_seconds == 10.0
    assert topic.evidence[0].end_seconds == 40.0
    assert topic.evidence[0].excerpt == (
        "Affordable housing funding was introduced. "
        "Council debated rent-restricted units. "
        "The housing proposal received amendments."
    )


def test_missing_timestamps_use_configured_segment_duration_fallback() -> None:
    transcript = make_transcript((None, None, "Housing costs burden renters."))
    engine = DeterministicTopicExtractionEngine(
        {
            "meeting-1:window:0-0": TopicExtractionOutput(
                topics=(_extraction("Housing costs", "segment-0"),)
            )
        }
    )
    config = EnrichmentConfig(
        window_segments=1,
        window_overlap=0,
        attention=AttentionFormulaConfig(fallback_seconds_per_segment=17.0),
    )

    topic = EnrichmentPipeline(engine, config=config).enrich(transcript).topics[0]

    assert topic.estimated_duration_seconds == 17.0
    assert topic.evidence[0].start_seconds is None
    assert topic.evidence[0].end_seconds is None
    assert topic.attention_score == 17.25


def test_sustained_discussion_outranks_multiple_passing_mentions() -> None:
    transcript = make_transcript(
        (0.0, 120.0, "Council held a sustained debate on park improvements."),
        (120.0, 122.0, "A speaker briefly mentioned housing."),
        (122.0, 124.0, "Housing appeared in a list of concerns."),
        (124.0, 126.0, "A final passing housing reference was made."),
    )
    engine = DeterministicTopicExtractionEngine(
        {
            "meeting-1:window:0-3": TopicExtractionOutput(
                topics=(
                    _extraction("Park improvements", "segment-0"),
                    _extraction(
                        "Housing",
                        "segment-1",
                        importance=TopicImportance.SECONDARY,
                    ),
                    _extraction(
                        "Housing",
                        "segment-2",
                        importance=TopicImportance.SECONDARY,
                    ),
                    _extraction(
                        "Housing",
                        "segment-3",
                        importance=TopicImportance.SECONDARY,
                    ),
                )
            )
        }
    )
    result = EnrichmentPipeline(
        engine,
        config=EnrichmentConfig(window_segments=4, window_overlap=0),
    ).enrich(transcript)

    scores = {topic.canonical_topic: topic.attention_score for topic in result.topics}
    assert scores["Park improvements"] > scores["Housing"]
    assert result.topics[0].canonical_topic == "Park improvements"
    assert engine.batch_relevance_call_count == 1
    assert engine.batch_description_call_count == 1


def test_cache_key_is_versioned_and_cached_enrichment_is_idempotent() -> None:
    transcript = make_transcript((0.0, 20.0, "Council discussed zoning."))
    engine = DeterministicTopicExtractionEngine(
        {
            "meeting-1:window:0-0": TopicExtractionOutput(
                topics=(_extraction("Zoning", "segment-0"),)
            )
        }
    )
    cache = InMemoryEnrichmentCache()
    config = EnrichmentConfig(window_segments=1, window_overlap=0)
    pipeline = EnrichmentPipeline(engine, config=config, cache=cache)

    first = pipeline.enrich(transcript)
    second = pipeline.enrich(transcript)

    assert second is first
    assert first.cache_key == enrichment_cache_key(transcript, config.version)
    assert enrichment_cache_key(transcript, "enrichment-v2") != first.cache_key
