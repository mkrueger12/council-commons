from __future__ import annotations

import argparse
import os
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import HttpUrl

from packages.aggregation import aggregate_topics
from packages.civic_domain.config import (
    Environment,
    PersistenceBackend,
    load_settings,
)
from packages.civic_domain.models import (
    CityId,
    ExternalIdentity,
    Meeting,
    MeetingId,
    MeetingTopic,
    PipelineVersions,
    ProcessingStatus,
    RecordingAsset,
    RecordingId,
    RelevanceType,
    SourceAttribute,
    SourceProvenance,
    SpeakerReference,
    TopicEvidence,
    TopicId,
    Transcript,
    TranscriptSegment,
    TranscriptSegmentId,
)
from packages.enrichment.attention import score_attention
from packages.enrichment.config import AttentionFormulaConfig
from packages.persistence.serialization import (
    RepositoryDocument,
    date_bucket_id,
    serialize_document,
    topic_aggregate_id,
)
from packages.search import (
    DeterministicEmbeddingProvider,
    LocalJsonSearchIndexStore,
    SearchIndex,
    build_search_index,
    embed_search_index,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

DEMO_MEETING_COUNT = 30
DEMO_START_DATE = date(2026, 5, 1)
DEMO_AGGREGATION_VERSION = "synthetic-demo-aggregation-v1"
DEMO_INDEX_VERSION = "synthetic-demo-search-v1"
_DEMO_INGESTION_VERSION = "synthetic-demo-ingestion-v1"
_DEMO_TRANSCRIPTION_VERSION = "synthetic-demo-transcription-v1"
_DEMO_ENRICHMENT_VERSION = "synthetic-demo-enrichment-v1"
_DEMO_PROMPT_VERSION = "synthetic-demo-prompt-v1"
_DEMO_MODEL_VERSION = "synthetic-deterministic-model-v1"
_DEMO_ATTENTION_CONFIG = AttentionFormulaConfig(version="synthetic-demo-attention-v1")


class DemoSeedError(RuntimeError):
    """Raised when synthetic demo data cannot be seeded safely."""


@dataclass(frozen=True, slots=True)
class _TopicSpec:
    canonical_topic: str
    extracted_label: str
    related_concepts: tuple[str, ...]
    discussion: str


@dataclass(frozen=True, slots=True)
class DemoCorpus:
    meetings: tuple[Meeting, ...]
    transcripts: tuple[Transcript, ...]
    topics: tuple[MeetingTopic, ...]


@dataclass(frozen=True, slots=True)
class DemoSeedSummary:
    meeting_count: int
    transcript_count: int
    topic_count: int
    start_date: date
    end_date: date
    data_path: Path
    search_index_path: Path


_TOPICS = (
    _TopicSpec(
        canonical_topic="Housing affordability",
        extracted_label="Affordable housing",
        related_concepts=("Tenant protections", "Rent burden"),
        discussion=(
            "a fictional housing fund, rent burdens, and preservation of income-restricted homes"
        ),
    ),
    _TopicSpec(
        canonical_topic="Homelessness services",
        extracted_label="Shelter capacity",
        related_concepts=("Behavioral health outreach", "Supportive housing"),
        discussion=(
            "fictional shelter capacity, outreach staffing, and supportive-service contracts"
        ),
    ),
    _TopicSpec(
        canonical_topic="Public transit",
        extracted_label="Bus reliability",
        related_concepts=("Complete streets", "Transit frequency"),
        discussion="fictional bus reliability targets, route frequency, and transit access",
    ),
    _TopicSpec(
        canonical_topic="Data center development",
        extracted_label="Data centers",
        related_concepts=("Energy demand", "Electric grid capacity"),
        discussion="a fictional data-center proposal, electricity demand, and site requirements",
    ),
    _TopicSpec(
        canonical_topic="Stormwater infrastructure",
        extracted_label="Flood control",
        related_concepts=("Storm drains", "Water quality"),
        discussion="fictional storm-drain repairs, flood reduction, and runoff water quality",
    ),
    _TopicSpec(
        canonical_topic="Public safety staffing",
        extracted_label="Emergency response staffing",
        related_concepts=("Response times", "Workforce retention"),
        discussion="fictional emergency staffing levels, response times, and workforce retention",
    ),
    _TopicSpec(
        canonical_topic="Parks maintenance",
        extracted_label="Neighborhood parks",
        related_concepts=("Recreation access", "Park facilities"),
        discussion="fictional park repairs, recreation access, and maintenance schedules",
    ),
    _TopicSpec(
        canonical_topic="Small business support",
        extracted_label="Commercial corridor support",
        related_concepts=("Permit assistance", "Storefront grants"),
        discussion="fictional storefront grants, permit assistance, and commercial corridors",
    ),
)


class _Arguments(argparse.Namespace):
    data_path: Path | None
    search_index_path: Path | None


def build_demo_corpus() -> DemoCorpus:
    meetings: list[Meeting] = []
    transcripts: list[Transcript] = []
    topics: list[MeetingTopic] = []
    for index in range(DEMO_MEETING_COUNT):
        occurred_on = DEMO_START_DATE + timedelta(days=index * 2)
        meeting, transcript, meeting_topics = _build_meeting_records(index, occurred_on)
        meetings.append(meeting)
        transcripts.append(transcript)
        topics.extend(meeting_topics)
    return DemoCorpus(
        meetings=tuple(meetings),
        transcripts=tuple(transcripts),
        topics=tuple(topics),
    )


def seed_demo(
    data_path: Path,
    search_index_path: Path,
    *,
    environment: Environment = Environment.LOCAL,
    persistence_backend: PersistenceBackend = PersistenceBackend.LOCAL,
) -> DemoSeedSummary:
    if environment is Environment.PRODUCTION:
        msg = "synthetic demo seeding is disabled in production"
        raise DemoSeedError(msg)
    if persistence_backend is not PersistenceBackend.LOCAL:
        msg = "synthetic demo seeding only supports the local persistence backend"
        raise DemoSeedError(msg)
    if data_path.resolve() == search_index_path.resolve():
        msg = "local data and search index paths must be distinct"
        raise DemoSeedError(msg)

    corpus = build_demo_corpus()
    start_date = min(meeting.occurred_at.date() for meeting in corpus.meetings)
    end_date = max(meeting.occurred_at.date() for meeting in corpus.meetings)
    aggregation = aggregate_topics(
        corpus.meetings,
        corpus.topics,
        start_date=start_date,
        end_date=end_date,
        pipeline_version=DEMO_AGGREGATION_VERSION,
    )
    search_index = _build_embedded_search_index(corpus)
    document = RepositoryDocument(
        meetings={str(meeting.id): meeting for meeting in corpus.meetings},
        transcripts={str(transcript.meeting_id): transcript for transcript in corpus.transcripts},
        meeting_topics={str(topic.id): topic for topic in corpus.topics},
        topic_aggregates={
            str(topic_aggregate_id(aggregate)): aggregate for aggregate in aggregation.aggregates
        },
        date_buckets={str(date_bucket_id(bucket)): bucket for bucket in aggregation.buckets},
    )

    _atomic_write(data_path, serialize_document(document))
    LocalJsonSearchIndexStore(search_index_path).save(search_index)
    return DemoSeedSummary(
        meeting_count=len(corpus.meetings),
        transcript_count=len(corpus.transcripts),
        topic_count=len(corpus.topics),
        start_date=start_date,
        end_date=end_date,
        data_path=data_path,
        search_index_path=search_index_path,
    )


def _build_meeting_records(
    index: int,
    occurred_on: date,
) -> tuple[Meeting, Transcript, tuple[MeetingTopic, ...]]:
    ordinal = index + 1
    meeting_id = MeetingId(f"synthetic-demo-meeting-{ordinal:02d}")
    recording_id = RecordingId(f"synthetic-demo-recording-{ordinal:02d}")
    occurred_at = datetime.combine(occurred_on, time(hour=17, minute=30), tzinfo=UTC)
    source_url = HttpUrl(f"https://meetings.synthetic.demo.test/{ordinal:02d}")
    recording_url = HttpUrl(f"https://recordings.synthetic.demo.test/{ordinal:02d}.mp4")
    external_identity = ExternalIdentity(
        source="synthetic-demo",
        kind="meeting",
        value=f"synthetic-demo-{ordinal:02d}",
    )
    versions = PipelineVersions(
        ingestion=_DEMO_INGESTION_VERSION,
        transcription=_DEMO_TRANSCRIPTION_VERSION,
        enrichment=_DEMO_ENRICHMENT_VERSION,
        aggregation=DEMO_AGGREGATION_VERSION,
        attention=_DEMO_ATTENTION_CONFIG.version,
        embedding="deterministic-hash-v1",
    )
    meeting = Meeting(
        id=meeting_id,
        city_id=CityId("san-diego-ca"),
        city="San Diego",
        state="CA",
        governing_body="San Diego City Council",
        title=f"[SYNTHETIC DEMO] City Council Meeting {ordinal:02d}",
        occurred_at=occurred_at,
        source_url=source_url,
        recording_url=recording_url,
        processing_status=ProcessingStatus.AGGREGATED,
        versions=versions,
        external_identities=(external_identity,),
        recordings=(
            RecordingAsset(
                id=recording_id,
                source_url=recording_url,
                media_type="video/mp4",
                duration_seconds=510.0,
            ),
        ),
        provenance=(
            SourceProvenance(
                adapter="synthetic-demo-v1",
                source_identity=external_identity,
                fetched_at=occurred_at + timedelta(days=1),
                attributes=(
                    SourceAttribute(
                        name="fixture_notice",
                        value=(
                            "Synthetic local demonstration only; not a real meeting or release "
                            "corpus record."
                        ),
                    ),
                ),
            ),
        ),
        first_seen_at=occurred_at + timedelta(days=1),
        updated_at=occurred_at + timedelta(days=1),
    )

    selected_topics = (
        _TOPICS[index % len(_TOPICS)],
        _TOPICS[(index + 3) % len(_TOPICS)],
        _TOPICS[(index + 5) % len(_TOPICS)],
    )
    transcript = _build_transcript(meeting_id, recording_id, occurred_at, selected_topics)
    meeting_topics = tuple(
        _build_topic(meeting_id, ordinal, topic_index, topic_spec, transcript)
        for topic_index, topic_spec in enumerate(selected_topics)
    )
    return meeting, transcript, meeting_topics


def _build_transcript(
    meeting_id: MeetingId,
    recording_id: RecordingId,
    occurred_at: datetime,
    topics: tuple[_TopicSpec, _TopicSpec, _TopicSpec],
) -> Transcript:
    segment_specs = (
        (0.0, 30.0, "Clerk", "This synthetic demonstration meeting is called to order."),
        (
            30.0,
            120.0,
            "Council member",
            f"The synthetic council begins sustained discussion of {topics[0].discussion}.",
        ),
        (
            120.0,
            210.0,
            "City staff",
            f"Staff answer detailed questions about {topics[0].discussion}.",
        ),
        (
            210.0,
            300.0,
            "Council member",
            f"The synthetic council next considers {topics[1].discussion}.",
        ),
        (
            300.0,
            390.0,
            "City staff",
            f"Staff provide costs and implementation details for {topics[1].discussion}.",
        ),
        (
            390.0,
            480.0,
            "Public commenter",
            f"A synthetic public commenter gives evidence about {topics[2].discussion}.",
        ),
        (480.0, 510.0, "Chair", "The synthetic demonstration meeting is adjourned."),
    )
    segments = tuple(
        TranscriptSegment(
            id=TranscriptSegmentId(f"{meeting_id}-segment-{sequence}"),
            sequence=sequence,
            start_seconds=start_seconds,
            end_seconds=end_seconds,
            speaker=SpeakerReference(label=speaker),
            text=text,
            confidence=0.99,
        )
        for sequence, (start_seconds, end_seconds, speaker, text) in enumerate(segment_specs)
    )
    return Transcript(
        meeting_id=meeting_id,
        recording_id=recording_id,
        language="en-US",
        duration_seconds=510.0,
        segments=segments,
        provider="synthetic-demo",
        model="canonical-synthetic-transcript-v1",
        transcription_version=_DEMO_TRANSCRIPTION_VERSION,
        created_at=occurred_at + timedelta(days=1),
    )


def _build_topic(
    meeting_id: MeetingId,
    meeting_ordinal: int,
    topic_index: int,
    spec: _TopicSpec,
    transcript: Transcript,
) -> MeetingTopic:
    segment_sequences = ((1, 2), (3, 4), (5,))[topic_index]
    selected_segments = tuple(transcript.segments[sequence] for sequence in segment_sequences)
    evidence = tuple(
        TopicEvidence(
            transcript_segment_ids=(segment.id,),
            start_seconds=segment.start_seconds,
            end_seconds=segment.end_seconds,
            excerpt=segment.text,
            relevance=RelevanceType.DIRECT,
            confidence=0.99,
        )
        for segment in selected_segments
    )
    duration = sum(
        (segment.end_seconds or 0.0) - (segment.start_seconds or 0.0)
        for segment in selected_segments
    )
    topic_slug = spec.canonical_topic.casefold().replace(" ", "-")
    return MeetingTopic(
        id=TopicId(f"synthetic-demo-topic-{meeting_ordinal:02d}-{topic_slug}"),
        meeting_id=meeting_id,
        canonical_topic=spec.canonical_topic,
        description=(
            f"Synthetic local demonstration discussion of {spec.canonical_topic.casefold()}."
        ),
        extracted_labels=(spec.extracted_label,),
        related_concepts=spec.related_concepts,
        attention_score=score_attention(duration, len(evidence), _DEMO_ATTENTION_CONFIG),
        estimated_duration_seconds=duration,
        occurrence_count=len(evidence),
        evidence=evidence,
        classification_version=_DEMO_ENRICHMENT_VERSION,
        prompt_version=_DEMO_PROMPT_VERSION,
        model_version=_DEMO_MODEL_VERSION,
        attention_version=_DEMO_ATTENTION_CONFIG.version,
    )


def _build_embedded_search_index(corpus: DemoCorpus) -> SearchIndex:
    index = build_search_index(
        corpus.meetings,
        corpus.topics,
        corpus.transcripts,
        index_version=DEMO_INDEX_VERSION,
    )
    return embed_search_index(index, DeterministicEmbeddingProvider())


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(content)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _parse_arguments(arguments: Sequence[str] | None) -> _Arguments:
    parser = argparse.ArgumentParser(
        description="Create exactly 30 synthetic meetings for the local Council Commons UI"
    )
    parser.add_argument("--data-path", type=Path)
    parser.add_argument("--search-index-path", type=Path)
    namespace = _Arguments()
    parser.parse_args(arguments, namespace=namespace)
    return namespace


def main(arguments: Sequence[str] | None = None) -> int:
    parsed = _parse_arguments(arguments)
    settings = load_settings()
    data_path = parsed.data_path or settings.local_data_path
    search_index_path = parsed.search_index_path or settings.local_search_index_path
    try:
        summary = seed_demo(
            data_path,
            search_index_path,
            environment=settings.environment,
            persistence_backend=settings.persistence_backend,
        )
    except DemoSeedError as error:
        sys.stderr.write(f"Demo seed refused: {error}\n")
        return 2

    sys.stdout.write(
        f"Created exactly {summary.meeting_count} SYNTHETIC local demo meetings "
        f"from {summary.start_date.isoformat()} through {summary.end_date.isoformat()}.\n"
        "This synthetic data does NOT satisfy the required real 30-meeting release corpus.\n"
        f"Repository: {summary.data_path}\nSearch index: {summary.search_index_path}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
