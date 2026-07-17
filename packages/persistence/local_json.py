from __future__ import annotations

import os
import tempfile
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING

from pydantic import ValidationError

from packages.persistence.serialization import (
    RepositoryDocument,
    date_bucket_id,
    deserialize_document,
    serialize_document,
    topic_aggregate_id,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import date

    from packages.civic_domain.models import (
        DateBucket,
        Meeting,
        MeetingId,
        MeetingTopic,
        ModelUsage,
        PipelineRunSummary,
        PipelineStage,
        ProcessingFailure,
        TopicAggregate,
        TopicId,
        Transcript,
    )
    from packages.persistence.contracts import (
        DateBucketId,
        FailureId,
        ModelUsageId,
        PipelineRunId,
        TopicAggregateId,
    )


class PersistenceFormatError(ValueError):
    """Raised when a local repository file is not a supported typed document."""


class LocalJsonRepository:
    """Deterministic, atomic local repository for tests and the local UI."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = RLock()

    def upsert_meeting(self, meeting: Meeting) -> None:
        self._update(lambda document: document.meetings.__setitem__(str(meeting.id), meeting))

    def get_meeting(self, meeting_id: MeetingId) -> Meeting | None:
        with self._lock:
            return self._load().meetings.get(str(meeting_id))

    def list_meetings(
        self, *, start_date: date | None = None, end_date: date | None = None
    ) -> tuple[Meeting, ...]:
        with self._lock:
            meetings = self._load().meetings.values()
            selected = (
                meeting
                for meeting in meetings
                if (start_date is None or meeting.occurred_at.date() >= start_date)
                and (end_date is None or meeting.occurred_at.date() <= end_date)
            )
            return tuple(sorted(selected, key=lambda item: (item.occurred_at, str(item.id))))

    def upsert_transcript(self, transcript: Transcript) -> None:
        self._update(
            lambda document: document.transcripts.__setitem__(
                str(transcript.meeting_id), transcript
            )
        )

    def get_transcript(self, meeting_id: MeetingId) -> Transcript | None:
        with self._lock:
            return self._load().transcripts.get(str(meeting_id))

    def list_transcripts(self) -> tuple[Transcript, ...]:
        with self._lock:
            return tuple(
                sorted(self._load().transcripts.values(), key=lambda item: str(item.meeting_id))
            )

    def upsert_meeting_topic(self, topic: MeetingTopic) -> None:
        self._update(lambda document: document.meeting_topics.__setitem__(str(topic.id), topic))

    def replace_meeting_topics(
        self,
        meeting_id: MeetingId,
        classification_version: str,
        topics: tuple[MeetingTopic, ...],
    ) -> None:
        _validate_topic_replacement(meeting_id, classification_version, topics)

        def replace(document: RepositoryDocument) -> None:
            stale_ids = tuple(
                topic_id
                for topic_id, topic in document.meeting_topics.items()
                if topic.meeting_id == meeting_id
                and topic.classification_version == classification_version
            )
            for topic_id in stale_ids:
                del document.meeting_topics[topic_id]
            document.meeting_topics.update({str(topic.id): topic for topic in topics})

        self._update(replace)

    def get_meeting_topic(self, topic_id: TopicId) -> MeetingTopic | None:
        with self._lock:
            return self._load().meeting_topics.get(topic_id)

    def list_meeting_topics(
        self, *, meeting_id: MeetingId | None = None
    ) -> tuple[MeetingTopic, ...]:
        with self._lock:
            topics = self._load().meeting_topics.values()
            selected = (
                topic for topic in topics if meeting_id is None or topic.meeting_id == meeting_id
            )
            return tuple(sorted(selected, key=lambda item: (item.canonical_topic, str(item.id))))

    def upsert_topic_aggregate(self, aggregate: TopicAggregate) -> TopicAggregateId:
        aggregate_id = topic_aggregate_id(aggregate)
        self._update(
            lambda document: document.topic_aggregates.__setitem__(str(aggregate_id), aggregate)
        )
        return aggregate_id

    def get_topic_aggregate(self, aggregate_id: TopicAggregateId) -> TopicAggregate | None:
        with self._lock:
            return self._load().topic_aggregates.get(str(aggregate_id))

    def list_topic_aggregates(
        self, *, start_date: date | None = None, end_date: date | None = None
    ) -> tuple[TopicAggregate, ...]:
        with self._lock:
            aggregates = self._load().topic_aggregates.values()
            selected = (
                aggregate
                for aggregate in aggregates
                if (start_date is None or aggregate.end_date >= start_date)
                and (end_date is None or aggregate.start_date <= end_date)
            )
            return tuple(
                sorted(
                    selected,
                    key=lambda item: (item.start_date, item.end_date, item.canonical_topic),
                )
            )

    def upsert_date_bucket(self, bucket: DateBucket) -> DateBucketId:
        bucket_id = date_bucket_id(bucket)
        self._update(lambda document: document.date_buckets.__setitem__(str(bucket_id), bucket))
        return bucket_id

    def get_date_bucket(self, bucket_id: DateBucketId) -> DateBucket | None:
        with self._lock:
            return self._load().date_buckets.get(str(bucket_id))

    def list_date_buckets(
        self,
        *,
        canonical_topic: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> tuple[DateBucket, ...]:
        with self._lock:
            buckets = self._load().date_buckets.values()
            selected = (
                bucket
                for bucket in buckets
                if (canonical_topic is None or bucket.canonical_topic == canonical_topic)
                and (start_date is None or bucket.bucket_end >= start_date)
                and (end_date is None or bucket.bucket_start <= end_date)
            )
            return tuple(
                sorted(selected, key=lambda item: (item.bucket_start, item.canonical_topic))
            )

    def upsert_processing_failure(self, failure_id: FailureId, failure: ProcessingFailure) -> None:
        key = _validate_explicit_id(str(failure_id), "failure_id")
        self._update(lambda document: document.processing_failures.__setitem__(key, failure))

    def get_processing_failure(self, failure_id: FailureId) -> ProcessingFailure | None:
        with self._lock:
            return self._load().processing_failures.get(str(failure_id))

    def list_processing_failures(
        self, *, meeting_id: MeetingId | None = None
    ) -> tuple[ProcessingFailure, ...]:
        with self._lock:
            failures = self._load().processing_failures.values()
            selected = (
                failure
                for failure in failures
                if meeting_id is None or failure.meeting_id == meeting_id
            )
            return tuple(sorted(selected, key=lambda item: item.occurred_at))

    def upsert_model_usage(self, usage_id: ModelUsageId, usage: ModelUsage) -> None:
        key = _validate_explicit_id(str(usage_id), "usage_id")
        self._update(lambda document: document.model_usage.__setitem__(key, usage))

    def get_model_usage(self, usage_id: ModelUsageId) -> ModelUsage | None:
        with self._lock:
            return self._load().model_usage.get(str(usage_id))

    def list_model_usage(self, *, meeting_id: MeetingId | None = None) -> tuple[ModelUsage, ...]:
        with self._lock:
            usages = self._load().model_usage.values()
            selected = (
                usage for usage in usages if meeting_id is None or usage.meeting_id == meeting_id
            )
            return tuple(sorted(selected, key=lambda item: item.occurred_at))

    def upsert_pipeline_run_summary(
        self, run_id: PipelineRunId, summary: PipelineRunSummary
    ) -> None:
        key = _validate_explicit_id(str(run_id), "run_id")
        self._update(lambda document: document.pipeline_run_summaries.__setitem__(key, summary))

    def get_pipeline_run_summary(self, run_id: PipelineRunId) -> PipelineRunSummary | None:
        with self._lock:
            return self._load().pipeline_run_summaries.get(str(run_id))

    def list_pipeline_run_summaries(
        self, *, stage: PipelineStage | None = None
    ) -> tuple[PipelineRunSummary, ...]:
        with self._lock:
            summaries = self._load().pipeline_run_summaries.values()
            selected = (summary for summary in summaries if stage is None or summary.stage is stage)
            return tuple(sorted(selected, key=lambda item: item.started_at))

    def _update(self, mutate: Callable[[RepositoryDocument], None]) -> None:
        with self._lock:
            document = self._load()
            mutate(document)
            self._write(document)

    def _load(self) -> RepositoryDocument:
        if not self._path.exists():
            return RepositoryDocument()
        try:
            return deserialize_document(self._path.read_bytes())
        except ValidationError as error:
            msg = f"invalid local repository document: {self._path}"
            raise PersistenceFormatError(msg) from error

    def _write(self, document: RepositoryDocument) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=self._path.parent,
                prefix=f".{self._path.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                temporary_file.write(serialize_document(document))
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            temporary_path.replace(self._path)
            directory_fd = os.open(self._path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)


def _validate_explicit_id(value: str, field: str) -> str:
    if not value or value != value.strip():
        msg = f"{field} must be non-empty and have no surrounding whitespace"
        raise ValueError(msg)
    return value


def _validate_topic_replacement(
    meeting_id: MeetingId,
    classification_version: str,
    topics: tuple[MeetingTopic, ...],
) -> None:
    if not classification_version:
        msg = "classification_version must be non-empty"
        raise ValueError(msg)
    if len({topic.id for topic in topics}) != len(topics):
        msg = "replacement topics must have unique identifiers"
        raise ValueError(msg)
    if any(
        topic.meeting_id != meeting_id or topic.classification_version != classification_version
        for topic in topics
    ):
        msg = "replacement topics must match the meeting and classification version"
        raise ValueError(msg)
