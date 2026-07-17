from __future__ import annotations

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.civic_domain.models import (  # noqa: TC001 - Pydantic resolves these at runtime.
    DateBucket,
    TopicAggregate,
)

NonEmptyText = Annotated[str, Field(min_length=1)]
MAX_RANKED_TOPICS = 5


class AggregationResult(BaseModel):
    """Validated output of one date-scoped aggregation pipeline run."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    aggregates: tuple[TopicAggregate, ...]
    buckets: tuple[DateBucket, ...]
    pipeline_version: NonEmptyText

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        if len(self.aggregates) > MAX_RANKED_TOPICS:
            msg = "an aggregation result may contain at most five ranked topics"
            raise ValueError(msg)

        aggregate_keys = tuple(
            aggregate.canonical_topic.casefold() for aggregate in self.aggregates
        )
        if len(aggregate_keys) != len(set(aggregate_keys)):
            msg = "ranked aggregate topics must be unique ignoring case"
            raise ValueError(msg)
        if any(
            aggregate.aggregation_version != self.pipeline_version for aggregate in self.aggregates
        ):
            msg = "aggregate versions must match the result pipeline version"
            raise ValueError(msg)

        aggregate_key_set = set(aggregate_keys)
        if any(
            bucket.canonical_topic.casefold() not in aggregate_key_set for bucket in self.buckets
        ):
            msg = "date buckets must belong to a ranked aggregate topic"
            raise ValueError(msg)
        bucket_keys = tuple(
            (bucket.canonical_topic.casefold(), bucket.bucket_start, bucket.bucket_end)
            for bucket in self.buckets
        )
        if len(bucket_keys) != len(set(bucket_keys)):
            msg = "date buckets must be unique per topic and date interval"
            raise ValueError(msg)
        return self
