from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, NewType, Protocol, runtime_checkable

if TYPE_CHECKING:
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

FailureId = NewType("FailureId", str)
ModelUsageId = NewType("ModelUsageId", str)
PipelineRunId = NewType("PipelineRunId", str)
TopicAggregateId = NewType("TopicAggregateId", str)
DateBucketId = NewType("DateBucketId", str)
ObjectKey = NewType("ObjectKey", str)
ObjectUri = NewType("ObjectUri", str)


@runtime_checkable
class Repository(Protocol):
    """Vendor-neutral persistence boundary for canonical and derived civic data."""

    def upsert_meeting(self, meeting: Meeting) -> None: ...

    def get_meeting(self, meeting_id: MeetingId) -> Meeting | None: ...

    def list_meetings(
        self, *, start_date: date | None = None, end_date: date | None = None
    ) -> tuple[Meeting, ...]: ...

    def upsert_transcript(self, transcript: Transcript) -> None: ...

    def get_transcript(self, meeting_id: MeetingId) -> Transcript | None: ...

    def list_transcripts(self) -> tuple[Transcript, ...]: ...

    def upsert_meeting_topic(self, topic: MeetingTopic) -> None: ...

    def replace_meeting_topics(
        self,
        meeting_id: MeetingId,
        classification_version: str,
        topics: tuple[MeetingTopic, ...],
    ) -> None: ...

    def get_meeting_topic(self, topic_id: TopicId) -> MeetingTopic | None: ...

    def list_meeting_topics(
        self, *, meeting_id: MeetingId | None = None
    ) -> tuple[MeetingTopic, ...]: ...

    def upsert_topic_aggregate(self, aggregate: TopicAggregate) -> TopicAggregateId: ...

    def get_topic_aggregate(self, aggregate_id: TopicAggregateId) -> TopicAggregate | None: ...

    def list_topic_aggregates(
        self, *, start_date: date | None = None, end_date: date | None = None
    ) -> tuple[TopicAggregate, ...]: ...

    def upsert_date_bucket(self, bucket: DateBucket) -> DateBucketId: ...

    def get_date_bucket(self, bucket_id: DateBucketId) -> DateBucket | None: ...

    def list_date_buckets(
        self,
        *,
        canonical_topic: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> tuple[DateBucket, ...]: ...

    def upsert_processing_failure(
        self, failure_id: FailureId, failure: ProcessingFailure
    ) -> None: ...

    def get_processing_failure(self, failure_id: FailureId) -> ProcessingFailure | None: ...

    def list_processing_failures(
        self, *, meeting_id: MeetingId | None = None
    ) -> tuple[ProcessingFailure, ...]: ...

    def upsert_model_usage(self, usage_id: ModelUsageId, usage: ModelUsage) -> None: ...

    def get_model_usage(self, usage_id: ModelUsageId) -> ModelUsage | None: ...

    def list_model_usage(
        self, *, meeting_id: MeetingId | None = None
    ) -> tuple[ModelUsage, ...]: ...

    def upsert_pipeline_run_summary(
        self, run_id: PipelineRunId, summary: PipelineRunSummary
    ) -> None: ...

    def get_pipeline_run_summary(self, run_id: PipelineRunId) -> PipelineRunSummary | None: ...

    def list_pipeline_run_summaries(
        self, *, stage: PipelineStage | None = None
    ) -> tuple[PipelineRunSummary, ...]: ...


@dataclass(frozen=True, slots=True)
class StoredObject:
    uri: ObjectUri
    key: ObjectKey
    size_bytes: int
    content_sha256: str
    content_type: str | None


@runtime_checkable
class ObjectStore(Protocol):
    """Artifact storage boundary; implementations return no vendor SDK objects."""

    def put(
        self, key: ObjectKey, content: bytes, *, content_type: str | None = None
    ) -> StoredObject: ...

    def get(self, uri: ObjectUri) -> bytes: ...

    def exists(self, uri: ObjectUri) -> bool: ...

    def uri_for(self, key: ObjectKey) -> ObjectUri: ...
