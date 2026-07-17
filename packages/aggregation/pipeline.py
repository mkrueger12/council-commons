from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from math import fsum
from typing import TYPE_CHECKING

from packages.aggregation.models import MAX_RANKED_TOPICS, AggregationResult
from packages.civic_domain.models import DateBucket, TopicAggregate

if TYPE_CHECKING:
    from collections.abc import Sequence

    from packages.civic_domain.models import Meeting, MeetingId, MeetingTopic, TopicId
    from packages.persistence.contracts import Repository

AGGREGATION_VERSION = "aggregation-v1"
TOP_TOPIC_LIMIT = MAX_RANKED_TOPICS
_MONTHS_PER_YEAR = 12
_TARGET_CITY = "san diego"
_TARGET_STATE = "ca"
_TARGET_GOVERNING_BODY = "san diego city council"


class OrphanMeetingTopicError(ValueError):
    """Raised when a topic references a meeting absent from the source corpus."""


def _empty_text_set() -> set[str]:
    return set()


def _empty_float_list() -> list[float]:
    return []


def _empty_meeting_id_set() -> set[MeetingId]:
    return set()


def _empty_topic_id_set() -> set[TopicId]:
    return set()


@dataclass(slots=True)
class _TopicAccumulator:
    canonical_labels: set[str] = field(default_factory=_empty_text_set)
    descriptions: set[str] = field(default_factory=_empty_text_set)
    attention_values: list[float] = field(default_factory=_empty_float_list)
    duration_values: list[float] = field(default_factory=_empty_float_list)
    meeting_ids: set[MeetingId] = field(default_factory=_empty_meeting_id_set)
    topic_ids: set[TopicId] = field(default_factory=_empty_topic_id_set)

    def add(self, topic: MeetingTopic) -> None:
        self.canonical_labels.add(topic.canonical_topic)
        if topic.description is not None:
            self.descriptions.add(topic.description)
        self.attention_values.append(topic.attention_score)
        if topic.estimated_duration_seconds is not None:
            self.duration_values.append(topic.estimated_duration_seconds)
        self.meeting_ids.add(topic.meeting_id)
        self.topic_ids.add(topic.id)

    def to_aggregate(
        self,
        *,
        start_date: date,
        end_date: date,
        pipeline_version: str,
    ) -> TopicAggregate:
        return TopicAggregate(
            canonical_topic=_deterministic_text(self.canonical_labels),
            description=(_deterministic_text(self.descriptions) if self.descriptions else None),
            start_date=start_date,
            end_date=end_date,
            total_attention=_deterministic_sum(self.attention_values),
            total_duration_seconds=(
                _deterministic_sum(self.duration_values) if self.duration_values else None
            ),
            meeting_count=len(self.meeting_ids),
            meeting_topic_ids=tuple(sorted(self.topic_ids, key=str)),
            aggregation_version=pipeline_version,
        )


@dataclass(slots=True)
class _BucketAccumulator:
    attention_values: list[float] = field(default_factory=_empty_float_list)
    meeting_ids: set[MeetingId] = field(default_factory=_empty_meeting_id_set)

    def add(self, topic: MeetingTopic) -> None:
        self.attention_values.append(topic.attention_score)
        self.meeting_ids.add(topic.meeting_id)


def aggregate_topics(
    meetings: Sequence[Meeting],
    topics: Sequence[MeetingTopic],
    *,
    start_date: date,
    end_date: date,
    pipeline_version: str = AGGREGATION_VERSION,
) -> AggregationResult:
    """Build a deterministic top-five result from a complete meeting/topic corpus."""
    _validate_date_range(start_date, end_date)
    version = _validate_pipeline_version(pipeline_version)
    meetings_by_id = _index_meetings(meetings)
    _reject_orphan_topics(topics, meetings_by_id)

    selected_meeting_ids = {
        meeting.id
        for meeting in meetings_by_id.values()
        if _is_target_meeting(meeting) and start_date <= meeting.occurred_at.date() <= end_date
    }
    selected_topics = tuple(topic for topic in topics if topic.meeting_id in selected_meeting_ids)

    grouped: dict[str, _TopicAccumulator] = {}
    for topic in selected_topics:
        grouped.setdefault(topic.canonical_topic.casefold(), _TopicAccumulator()).add(topic)

    all_aggregates = tuple(
        accumulator.to_aggregate(
            start_date=start_date,
            end_date=end_date,
            pipeline_version=version,
        )
        for accumulator in grouped.values()
    )
    aggregates = tuple(sorted(all_aggregates, key=_aggregate_rank_key)[:TOP_TOPIC_LIMIT])
    ranked_labels = {
        aggregate.canonical_topic.casefold(): aggregate.canonical_topic for aggregate in aggregates
    }
    buckets = _build_monthly_buckets(
        selected_topics,
        meetings_by_id,
        ranked_labels,
        start_date=start_date,
        end_date=end_date,
    )
    return AggregationResult(
        aggregates=aggregates,
        buckets=buckets,
        pipeline_version=version,
    )


class AggregationPipeline:
    """Repository-backed aggregation that persists stable upsert records."""

    def __init__(
        self,
        repository: Repository,
        *,
        pipeline_version: str = AGGREGATION_VERSION,
    ) -> None:
        self._repository = repository
        self._pipeline_version = _validate_pipeline_version(pipeline_version)

    def run(self, *, start_date: date, end_date: date) -> AggregationResult:
        result = aggregate_topics(
            self._repository.list_meetings(),
            self._repository.list_meeting_topics(),
            start_date=start_date,
            end_date=end_date,
            pipeline_version=self._pipeline_version,
        )
        for aggregate in result.aggregates:
            self._repository.upsert_topic_aggregate(aggregate)
        for bucket in result.buckets:
            self._repository.upsert_date_bucket(bucket)
        return result


def _index_meetings(meetings: Sequence[Meeting]) -> dict[MeetingId, Meeting]:
    indexed: dict[MeetingId, Meeting] = {}
    for meeting in meetings:
        if meeting.id in indexed:
            msg = f"duplicate meeting identifier in aggregation corpus: {meeting.id}"
            raise ValueError(msg)
        indexed[meeting.id] = meeting
    return indexed


def _reject_orphan_topics(
    topics: Sequence[MeetingTopic],
    meetings_by_id: dict[MeetingId, Meeting],
) -> None:
    orphan_references = sorted(
        (
            (str(topic.id), str(topic.meeting_id))
            for topic in topics
            if topic.meeting_id not in meetings_by_id
        ),
    )
    if orphan_references:
        references = ", ".join(
            f"topic {topic_id} -> meeting {meeting_id}"
            for topic_id, meeting_id in orphan_references
        )
        msg = f"orphan meeting topics: {references}"
        raise OrphanMeetingTopicError(msg)


def _is_target_meeting(meeting: Meeting) -> bool:
    return (
        meeting.city.casefold() == _TARGET_CITY
        and meeting.state.casefold() == _TARGET_STATE
        and meeting.governing_body.casefold() == _TARGET_GOVERNING_BODY
    )


def _build_monthly_buckets(
    topics: Sequence[MeetingTopic],
    meetings_by_id: dict[MeetingId, Meeting],
    ranked_labels: dict[str, str],
    *,
    start_date: date,
    end_date: date,
) -> tuple[DateBucket, ...]:
    grouped: dict[tuple[str, int, int], _BucketAccumulator] = {}
    for topic in topics:
        canonical_key = topic.canonical_topic.casefold()
        if canonical_key not in ranked_labels:
            continue
        occurred_date = meetings_by_id[topic.meeting_id].occurred_at.date()
        bucket_key = (canonical_key, occurred_date.year, occurred_date.month)
        grouped.setdefault(bucket_key, _BucketAccumulator()).add(topic)

    buckets: list[DateBucket] = []
    for (canonical_key, year, month), accumulator in grouped.items():
        month_start, month_end = _month_bounds(year, month)
        buckets.append(
            DateBucket(
                canonical_topic=ranked_labels[canonical_key],
                bucket_start=max(start_date, month_start),
                bucket_end=min(end_date, month_end),
                total_attention=_deterministic_sum(accumulator.attention_values),
                meeting_count=len(accumulator.meeting_ids),
            )
        )
    return tuple(
        sorted(
            buckets,
            key=lambda bucket: (
                bucket.bucket_start,
                bucket.canonical_topic.casefold(),
                bucket.canonical_topic,
            ),
        )
    )


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    month_start = date(year, month, 1)
    next_month = date(year + 1, 1, 1) if month == _MONTHS_PER_YEAR else date(year, month + 1, 1)
    return month_start, next_month - timedelta(days=1)


def _aggregate_rank_key(aggregate: TopicAggregate) -> tuple[float, int, str, str]:
    return (
        -aggregate.total_attention,
        -aggregate.meeting_count,
        aggregate.canonical_topic.casefold(),
        aggregate.canonical_topic,
    )


def _deterministic_sum(values: Sequence[float]) -> float:
    return fsum(sorted(values))


def _deterministic_text(values: set[str]) -> str:
    return min(values, key=lambda value: (value.casefold(), value))


def _validate_date_range(start_date: date, end_date: date) -> None:
    if start_date > end_date:
        msg = "start_date must be on or before end_date"
        raise ValueError(msg)


def _validate_pipeline_version(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        msg = "pipeline_version must be non-empty"
        raise ValueError(msg)
    return normalized
