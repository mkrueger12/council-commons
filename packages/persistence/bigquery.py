from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Protocol, cast

from google.cloud import bigquery
from pydantic import BaseModel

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
from packages.persistence.serialization import (
    date_bucket_id,
    deserialize_domain_model,
    serialize_domain_model,
    topic_aggregate_id,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from packages.persistence.contracts import (
        DateBucketId,
        FailureId,
        ModelUsageId,
        PipelineRunId,
        TopicAggregateId,
    )

_PROJECT_PATTERN = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
_DATASET_PATTERN = re.compile(r"[A-Za-z0-9_]{1,1024}")
_COLUMN_PATTERN = re.compile(r"[a-z][a-z0-9_]*")
_SCHEMA_VERSION = 1

ScalarValue = str | int | float | bool | date | datetime | None


class _Row(Protocol):
    def __getitem__(self, key: str) -> object: ...


class _QueryRows(Protocol):
    def __iter__(self) -> Iterator[object]: ...


@dataclass(frozen=True, slots=True)
class _ColumnValue:
    name: str
    type_name: str
    value: ScalarValue


class _BigQueryGateway:
    """Narrow dynamic SDK boundary; callers receive only validated strings."""

    def __init__(self, *, project: str, location: str) -> None:
        self._project = project
        self._location = location
        self._client_instance: bigquery.Client | None = None

    def execute(self, statement: str, parameters: tuple[_ColumnValue, ...]) -> None:
        self._client().query(
            statement,
            job_config=self._job_config(parameters),
            location=self._location,
        ).result()

    def payloads(self, statement: str, parameters: tuple[_ColumnValue, ...]) -> tuple[str, ...]:
        rows = cast(
            "_QueryRows",
            self._client()
            .query(
                statement,
                job_config=self._job_config(parameters),
                location=self._location,
            )
            .result(),
        )
        payloads: list[str] = []
        for row in rows:
            raw_payload = cast("_Row", row)["payload"]
            if not isinstance(raw_payload, str):
                msg = "BigQuery returned a non-string persistence payload"
                raise TypeError(msg)
            payloads.append(raw_payload)
        return tuple(payloads)

    def _client(self) -> bigquery.Client:
        if self._client_instance is None:
            self._client_instance = bigquery.Client(project=self._project)
        return self._client_instance

    @staticmethod
    def _job_config(parameters: tuple[_ColumnValue, ...]) -> bigquery.QueryJobConfig:
        return bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter(parameter.name, parameter.type_name, parameter.value)
                for parameter in parameters
            ]
        )


class BigQueryRepository:
    """BigQuery implementation of the repository contract using typed JSON payloads."""

    def __init__(self, *, project: str, dataset: str, location: str = "US") -> None:
        if _PROJECT_PATTERN.fullmatch(project) is None:
            msg = "invalid GCP project identifier"
            raise ValueError(msg)
        if _DATASET_PATTERN.fullmatch(dataset) is None:
            msg = "invalid BigQuery dataset identifier"
            raise ValueError(msg)
        self._qualified_dataset = f"{project}.{dataset}"
        self._gateway = _BigQueryGateway(project=project, location=location)

    def upsert_meeting(self, meeting: Meeting) -> None:
        self._upsert(
            "canonical_meetings",
            _ColumnValue("record_id", "STRING", str(meeting.id)),
            meeting,
            (
                _ColumnValue("city_id", "STRING", str(meeting.city_id)),
                _ColumnValue("occurred_at", "TIMESTAMP", meeting.occurred_at),
                _ColumnValue("processing_status", "STRING", meeting.processing_status.value),
                _ColumnValue("updated_at", "TIMESTAMP", meeting.updated_at),
            ),
        )

    def get_meeting(self, meeting_id: MeetingId) -> Meeting | None:
        return self._get("canonical_meetings", "record_id", str(meeting_id), Meeting)

    def list_meetings(
        self, *, start_date: date | None = None, end_date: date | None = None
    ) -> tuple[Meeting, ...]:
        meetings = self._all("canonical_meetings", Meeting)
        return tuple(
            sorted(
                (
                    meeting
                    for meeting in meetings
                    if (start_date is None or meeting.occurred_at.date() >= start_date)
                    and (end_date is None or meeting.occurred_at.date() <= end_date)
                ),
                key=lambda item: (item.occurred_at, str(item.id)),
            )
        )

    def upsert_transcript(self, transcript: Transcript) -> None:
        self._upsert(
            "canonical_transcripts",
            _ColumnValue("meeting_id", "STRING", str(transcript.meeting_id)),
            transcript,
            (
                _ColumnValue("recording_id", "STRING", str(transcript.recording_id)),
                _ColumnValue("created_at", "TIMESTAMP", transcript.created_at),
            ),
        )

    def get_transcript(self, meeting_id: MeetingId) -> Transcript | None:
        return self._get("canonical_transcripts", "meeting_id", str(meeting_id), Transcript)

    def list_transcripts(self) -> tuple[Transcript, ...]:
        return tuple(
            sorted(
                self._all("canonical_transcripts", Transcript),
                key=lambda item: str(item.meeting_id),
            )
        )

    def upsert_meeting_topic(self, topic: MeetingTopic) -> None:
        self._upsert(
            "canonical_meeting_topics",
            _ColumnValue("topic_id", "STRING", str(topic.id)),
            topic,
            (
                _ColumnValue("meeting_id", "STRING", str(topic.meeting_id)),
                _ColumnValue("canonical_topic", "STRING", topic.canonical_topic),
                _ColumnValue("attention_score", "FLOAT64", topic.attention_score),
                _ColumnValue("classification_version", "STRING", topic.classification_version),
            ),
        )

    def replace_meeting_topics(
        self,
        meeting_id: MeetingId,
        classification_version: str,
        topics: tuple[MeetingTopic, ...],
    ) -> None:
        _validate_topic_replacement(meeting_id, classification_version, topics)
        topics_json = json.dumps(
            [
                {
                    "topic_id": str(topic.id),
                    "meeting_id": str(topic.meeting_id),
                    "canonical_topic": topic.canonical_topic,
                    "attention_score": topic.attention_score,
                    "classification_version": topic.classification_version,
                    "payload": serialize_domain_model(topic),
                }
                for topic in topics
            ],
            ensure_ascii=True,
            separators=(",", ":"),
        )
        statement = f"""
            MERGE {self._table("canonical_meeting_topics")} AS target
            USING (
              SELECT
                JSON_VALUE(item, '$.topic_id') AS topic_id,
                JSON_VALUE(item, '$.meeting_id') AS meeting_id,
                JSON_VALUE(item, '$.canonical_topic') AS canonical_topic,
                CAST(JSON_VALUE(item, '$.attention_score') AS FLOAT64) AS attention_score,
                JSON_VALUE(item, '$.classification_version') AS classification_version,
                JSON_VALUE(item, '$.payload') AS payload
              FROM UNNEST(JSON_QUERY_ARRAY(@topics_json)) AS item
            ) AS source
            ON target.topic_id = source.topic_id
            WHEN MATCHED THEN UPDATE SET
              meeting_id = source.meeting_id,
              canonical_topic = source.canonical_topic,
              attention_score = source.attention_score,
              classification_version = source.classification_version,
              payload = source.payload,
              schema_version = @schema_version,
              stored_at = @stored_at
            WHEN NOT MATCHED THEN INSERT (
              topic_id, meeting_id, canonical_topic, attention_score,
              classification_version, payload, schema_version, stored_at
            ) VALUES (
              source.topic_id, source.meeting_id, source.canonical_topic, source.attention_score,
              source.classification_version, source.payload, @schema_version, @stored_at
            )
            WHEN NOT MATCHED BY SOURCE
              AND target.meeting_id = @meeting_id
              AND target.classification_version = @classification_version
              THEN DELETE
        """  # noqa: S608
        self._gateway.execute(
            statement,
            (
                _ColumnValue("topics_json", "STRING", topics_json),
                _ColumnValue("schema_version", "INT64", _SCHEMA_VERSION),
                _ColumnValue("stored_at", "TIMESTAMP", datetime.now(tz=UTC)),
                _ColumnValue("meeting_id", "STRING", str(meeting_id)),
                _ColumnValue("classification_version", "STRING", classification_version),
            ),
        )

    def get_meeting_topic(self, topic_id: TopicId) -> MeetingTopic | None:
        return self._get("canonical_meeting_topics", "topic_id", str(topic_id), MeetingTopic)

    def list_meeting_topics(
        self, *, meeting_id: MeetingId | None = None
    ) -> tuple[MeetingTopic, ...]:
        topics = self._all("canonical_meeting_topics", MeetingTopic)
        return tuple(
            sorted(
                (topic for topic in topics if meeting_id is None or topic.meeting_id == meeting_id),
                key=lambda item: (item.canonical_topic, str(item.id)),
            )
        )

    def upsert_topic_aggregate(self, aggregate: TopicAggregate) -> TopicAggregateId:
        aggregate_id = topic_aggregate_id(aggregate)
        self._upsert(
            "serving_topic_aggregates",
            _ColumnValue("aggregate_id", "STRING", str(aggregate_id)),
            aggregate,
            (
                _ColumnValue("canonical_topic", "STRING", aggregate.canonical_topic),
                _ColumnValue("start_date", "DATE", aggregate.start_date),
                _ColumnValue("end_date", "DATE", aggregate.end_date),
                _ColumnValue("total_attention", "FLOAT64", aggregate.total_attention),
                _ColumnValue("meeting_count", "INT64", aggregate.meeting_count),
                _ColumnValue("aggregation_version", "STRING", aggregate.aggregation_version),
            ),
        )
        return aggregate_id

    def get_topic_aggregate(self, aggregate_id: TopicAggregateId) -> TopicAggregate | None:
        return self._get(
            "serving_topic_aggregates",
            "aggregate_id",
            str(aggregate_id),
            TopicAggregate,
        )

    def list_topic_aggregates(
        self, *, start_date: date | None = None, end_date: date | None = None
    ) -> tuple[TopicAggregate, ...]:
        aggregates = self._all("serving_topic_aggregates", TopicAggregate)
        return tuple(
            sorted(
                (
                    aggregate
                    for aggregate in aggregates
                    if (start_date is None or aggregate.end_date >= start_date)
                    and (end_date is None or aggregate.start_date <= end_date)
                ),
                key=lambda item: (item.start_date, item.end_date, item.canonical_topic),
            )
        )

    def upsert_date_bucket(self, bucket: DateBucket) -> DateBucketId:
        bucket_id = date_bucket_id(bucket)
        self._upsert(
            "serving_date_buckets",
            _ColumnValue("bucket_id", "STRING", str(bucket_id)),
            bucket,
            (
                _ColumnValue("canonical_topic", "STRING", bucket.canonical_topic),
                _ColumnValue("bucket_start", "DATE", bucket.bucket_start),
                _ColumnValue("bucket_end", "DATE", bucket.bucket_end),
                _ColumnValue("total_attention", "FLOAT64", bucket.total_attention),
                _ColumnValue("meeting_count", "INT64", bucket.meeting_count),
            ),
        )
        return bucket_id

    def get_date_bucket(self, bucket_id: DateBucketId) -> DateBucket | None:
        return self._get("serving_date_buckets", "bucket_id", str(bucket_id), DateBucket)

    def list_date_buckets(
        self,
        *,
        canonical_topic: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> tuple[DateBucket, ...]:
        buckets = self._all("serving_date_buckets", DateBucket)
        return tuple(
            sorted(
                (
                    bucket
                    for bucket in buckets
                    if (canonical_topic is None or bucket.canonical_topic == canonical_topic)
                    and (start_date is None or bucket.bucket_end >= start_date)
                    and (end_date is None or bucket.bucket_start <= end_date)
                ),
                key=lambda item: (item.bucket_start, item.canonical_topic),
            )
        )

    def upsert_processing_failure(self, failure_id: FailureId, failure: ProcessingFailure) -> None:
        self._upsert(
            "operational_processing_failures",
            _explicit_id("failure_id", failure_id),
            failure,
            (
                _ColumnValue(
                    "meeting_id",
                    "STRING",
                    None if failure.meeting_id is None else str(failure.meeting_id),
                ),
                _ColumnValue("stage", "STRING", failure.stage.value),
                _ColumnValue("occurred_at", "TIMESTAMP", failure.occurred_at),
                _ColumnValue("retryable", "BOOL", failure.retryable),
                _ColumnValue("retry_count", "INT64", failure.retry_count),
                _ColumnValue("pipeline_version", "STRING", failure.pipeline_version),
            ),
        )

    def get_processing_failure(self, failure_id: FailureId) -> ProcessingFailure | None:
        return self._get(
            "operational_processing_failures",
            "failure_id",
            str(failure_id),
            ProcessingFailure,
        )

    def list_processing_failures(
        self, *, meeting_id: MeetingId | None = None
    ) -> tuple[ProcessingFailure, ...]:
        failures = self._all("operational_processing_failures", ProcessingFailure)
        return tuple(
            sorted(
                (
                    failure
                    for failure in failures
                    if meeting_id is None or failure.meeting_id == meeting_id
                ),
                key=lambda item: item.occurred_at,
            )
        )

    def upsert_model_usage(self, usage_id: ModelUsageId, usage: ModelUsage) -> None:
        self._upsert(
            "operational_model_usage",
            _explicit_id("usage_id", usage_id),
            usage,
            (
                _ColumnValue(
                    "meeting_id",
                    "STRING",
                    None if usage.meeting_id is None else str(usage.meeting_id),
                ),
                _ColumnValue("stage", "STRING", usage.stage.value),
                _ColumnValue("provider", "STRING", usage.provider),
                _ColumnValue("model_name", "STRING", usage.model),
                _ColumnValue("input_units", "INT64", usage.input_units),
                _ColumnValue("output_units", "INT64", usage.output_units),
                _ColumnValue("estimated_cost_usd", "FLOAT64", usage.estimated_cost_usd),
                _ColumnValue("duration_seconds", "FLOAT64", usage.duration_seconds),
                _ColumnValue("occurred_at", "TIMESTAMP", usage.occurred_at),
            ),
        )

    def get_model_usage(self, usage_id: ModelUsageId) -> ModelUsage | None:
        return self._get("operational_model_usage", "usage_id", str(usage_id), ModelUsage)

    def list_model_usage(self, *, meeting_id: MeetingId | None = None) -> tuple[ModelUsage, ...]:
        usages = self._all("operational_model_usage", ModelUsage)
        return tuple(
            sorted(
                (usage for usage in usages if meeting_id is None or usage.meeting_id == meeting_id),
                key=lambda item: item.occurred_at,
            )
        )

    def upsert_pipeline_run_summary(
        self, run_id: PipelineRunId, summary: PipelineRunSummary
    ) -> None:
        self._upsert(
            "operational_pipeline_run_summaries",
            _explicit_id("run_id", run_id),
            summary,
            (
                _ColumnValue("stage", "STRING", summary.stage.value),
                _ColumnValue("started_at", "TIMESTAMP", summary.started_at),
                _ColumnValue("completed_at", "TIMESTAMP", summary.completed_at),
                _ColumnValue("attempted", "INT64", summary.attempted),
                _ColumnValue("succeeded", "INT64", summary.succeeded),
                _ColumnValue("failed", "INT64", summary.failed),
                _ColumnValue("skipped", "INT64", summary.skipped),
                _ColumnValue("pipeline_version", "STRING", summary.pipeline_version),
            ),
        )

    def get_pipeline_run_summary(self, run_id: PipelineRunId) -> PipelineRunSummary | None:
        return self._get(
            "operational_pipeline_run_summaries",
            "run_id",
            str(run_id),
            PipelineRunSummary,
        )

    def list_pipeline_run_summaries(
        self, *, stage: PipelineStage | None = None
    ) -> tuple[PipelineRunSummary, ...]:
        summaries = self._all("operational_pipeline_run_summaries", PipelineRunSummary)
        return tuple(
            sorted(
                (summary for summary in summaries if stage is None or summary.stage is stage),
                key=lambda item: item.started_at,
            )
        )

    def _upsert(
        self,
        table: str,
        identifier: _ColumnValue,
        model: BaseModel,
        indexed_values: tuple[_ColumnValue, ...],
    ) -> None:
        values = (
            identifier,
            *indexed_values,
            _ColumnValue("payload", "STRING", serialize_domain_model(model)),
            _ColumnValue("schema_version", "INT64", _SCHEMA_VERSION),
            _ColumnValue("stored_at", "TIMESTAMP", datetime.now(tz=UTC)),
        )
        for value in values:
            _validate_column(value.name)
        projections = ", ".join(f"@{value.name} AS {value.name}" for value in values)
        updates = ", ".join(
            f"{value.name} = source.{value.name}" for value in values if value is not identifier
        )
        columns = ", ".join(value.name for value in values)
        source_columns = ", ".join(f"source.{value.name}" for value in values)
        # Every interpolated identifier is validated; all record values are query parameters.
        statement = f"""
            MERGE {self._table(table)} AS target
            USING (SELECT {projections}) AS source
            ON target.{identifier.name} = source.{identifier.name}
            WHEN MATCHED THEN UPDATE SET {updates}
            WHEN NOT MATCHED THEN
              INSERT ({columns}) VALUES ({source_columns})
        """  # noqa: S608
        self._gateway.execute(statement, values)

    def _get[ModelT: BaseModel](
        self,
        table: str,
        id_column: str,
        identifier: str,
        model_type: type[ModelT],
    ) -> ModelT | None:
        _validate_column(id_column)
        payloads = self._gateway.payloads(
            # Identifiers are validated above and values remain parameterized.
            f"SELECT payload FROM {self._table(table)} WHERE {id_column} = @identifier",  # noqa: S608
            (_ColumnValue("identifier", "STRING", identifier),),
        )
        if not payloads:
            return None
        if len(payloads) != 1:
            msg = f"duplicate stable identifier in {table}: {identifier}"
            raise RuntimeError(msg)
        return deserialize_domain_model(payloads[0], model_type)

    def _all[ModelT: BaseModel](self, table: str, model_type: type[ModelT]) -> tuple[ModelT, ...]:
        payloads = self._gateway.payloads(
            # The table identifier is validated by _table.
            f"SELECT payload FROM {self._table(table)}",  # noqa: S608
            (),
        )
        return tuple(deserialize_domain_model(payload, model_type) for payload in payloads)

    def _table(self, table: str) -> str:
        _validate_column(table)
        return f"`{self._qualified_dataset}.{table}`"


def _validate_column(value: str) -> None:
    if _COLUMN_PATTERN.fullmatch(value) is None:
        msg = f"invalid internal BigQuery identifier: {value}"
        raise ValueError(msg)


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


def _explicit_id(field: str, value: str) -> _ColumnValue:
    if not value or value != value.strip():
        msg = f"{field} must be non-empty and have no surrounding whitespace"
        raise ValueError(msg)
    return _ColumnValue(field, "STRING", value)
