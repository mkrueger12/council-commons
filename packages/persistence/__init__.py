"""Typed persistence and artifact-storage boundaries."""

from packages.persistence.bigquery import BigQueryRepository
from packages.persistence.contracts import (
    DateBucketId,
    FailureId,
    ModelUsageId,
    ObjectKey,
    ObjectStore,
    ObjectUri,
    PipelineRunId,
    Repository,
    StoredObject,
    TopicAggregateId,
)
from packages.persistence.factory import repository_from_settings
from packages.persistence.gcs import GCSObjectStore
from packages.persistence.local_json import LocalJsonRepository, PersistenceFormatError

__all__ = [
    "BigQueryRepository",
    "DateBucketId",
    "FailureId",
    "GCSObjectStore",
    "LocalJsonRepository",
    "ModelUsageId",
    "ObjectKey",
    "ObjectStore",
    "ObjectUri",
    "PersistenceFormatError",
    "PipelineRunId",
    "Repository",
    "StoredObject",
    "TopicAggregateId",
    "repository_from_settings",
]
