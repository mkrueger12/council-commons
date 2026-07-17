from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from packages.civic_domain.models import (  # noqa: TC001 - Pydantic resolves these at runtime.
    DateBucket,
    Meeting,
    MeetingTopic,
    ModelUsage,
    PipelineRunSummary,
    ProcessingFailure,
    TopicAggregate,
    Transcript,
)
from packages.persistence.contracts import DateBucketId, TopicAggregateId

LOCAL_REPOSITORY_SCHEMA_VERSION = 1
LOCAL_REPOSITORY_VERSION = "1"


class RepositoryMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    format: Literal["council-commons-local-repository"] = "council-commons-local-repository"
    schema_version: Literal[1] = LOCAL_REPOSITORY_SCHEMA_VERSION
    repository_version: Literal["1"] = LOCAL_REPOSITORY_VERSION


class RepositoryDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metadata: RepositoryMetadata = Field(default_factory=RepositoryMetadata)
    meetings: dict[str, Meeting] = Field(default_factory=dict)
    transcripts: dict[str, Transcript] = Field(default_factory=dict)
    meeting_topics: dict[str, MeetingTopic] = Field(default_factory=dict)
    topic_aggregates: dict[str, TopicAggregate] = Field(default_factory=dict)
    date_buckets: dict[str, DateBucket] = Field(default_factory=dict)
    processing_failures: dict[str, ProcessingFailure] = Field(default_factory=dict)
    model_usage: dict[str, ModelUsage] = Field(default_factory=dict)
    pipeline_run_summaries: dict[str, PipelineRunSummary] = Field(default_factory=dict)


def serialize_domain_model(model: BaseModel) -> str:
    """Serialize a validated model without introducing an untyped mapping boundary."""
    return model.model_dump_json()


def deserialize_domain_model[ModelT: BaseModel](
    serialized: str, model_type: type[ModelT]
) -> ModelT:
    return model_type.model_validate_json(serialized)


def serialize_document(document: RepositoryDocument) -> bytes:
    ordered = RepositoryDocument(
        metadata=document.metadata,
        meetings=dict(sorted(document.meetings.items())),
        transcripts=dict(sorted(document.transcripts.items())),
        meeting_topics=dict(sorted(document.meeting_topics.items())),
        topic_aggregates=dict(sorted(document.topic_aggregates.items())),
        date_buckets=dict(sorted(document.date_buckets.items())),
        processing_failures=dict(sorted(document.processing_failures.items())),
        model_usage=dict(sorted(document.model_usage.items())),
        pipeline_run_summaries=dict(sorted(document.pipeline_run_summaries.items())),
    )
    return f"{ordered.model_dump_json(indent=2)}\n".encode()


def deserialize_document(serialized: bytes) -> RepositoryDocument:
    return RepositoryDocument.model_validate_json(serialized)


def topic_aggregate_id(aggregate: TopicAggregate) -> TopicAggregateId:
    return TopicAggregateId(
        _stable_id(
            "aggregate",
            aggregate.canonical_topic,
            aggregate.start_date.isoformat(),
            aggregate.end_date.isoformat(),
            aggregate.aggregation_version,
        )
    )


def date_bucket_id(bucket: DateBucket) -> DateBucketId:
    return DateBucketId(
        _stable_id(
            "bucket",
            bucket.canonical_topic,
            bucket.bucket_start.isoformat(),
            bucket.bucket_end.isoformat(),
        )
    )


def _stable_id(prefix: str, *parts: str) -> str:
    encoded = json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(encoded).hexdigest()
    return f"{prefix}_{digest[:32]}"
