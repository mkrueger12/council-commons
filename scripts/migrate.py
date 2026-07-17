from __future__ import annotations

import argparse
import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from google.cloud import bigquery

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

_MIGRATION_PATTERN = re.compile(r"(?P<version>[0-9]+)_(?P<name>[a-z0-9_]+)\.sql")
_PROJECT_PATTERN = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
_DATASET_PATTERN = re.compile(r"[A-Za-z0-9_]{1,1024}")
_DATASET_PLACEHOLDER = "{{dataset}}"


class MigrationError(RuntimeError):
    """Raised for invalid migration files or incompatible bookkeeping state."""


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    checksum: str
    sql: str
    path: Path


@dataclass(frozen=True, slots=True)
class AppliedMigration:
    version: int
    name: str
    checksum: str


class MigrationBackend(Protocol):
    def ensure_bookkeeping(self) -> None: ...

    def applied_migrations(self) -> tuple[AppliedMigration, ...]: ...

    def apply_migration(self, migration: Migration, rendered_sql: str) -> None: ...


class _Row(Protocol):
    def __getitem__(self, key: str) -> object: ...


class _Rows(Protocol):
    def __iter__(self) -> Iterator[object]: ...


class _QueryJob(Protocol):
    def result(self) -> _Rows: ...


class _BigQueryApi(Protocol):
    def query(
        self,
        query: str,
        *,
        job_config: object | None = None,
        location: str | None = None,
    ) -> _QueryJob: ...


class BigQueryMigrationBackend:
    """Minimal BigQuery migration backend with checksum bookkeeping."""

    def __init__(self, *, project: str, dataset: str, location: str) -> None:
        qualified_dataset = validate_qualified_dataset(project, dataset)
        self._migrations_table = f"`{qualified_dataset}.schema_migrations`"
        vendor_client = bigquery.Client(project=project)
        self._client = cast("_BigQueryApi", vendor_client)
        self._location = location

    def ensure_bookkeeping(self) -> None:
        statement = f"""
            CREATE TABLE IF NOT EXISTS {self._migrations_table} (
              version INT64 NOT NULL,
              name STRING NOT NULL,
              checksum STRING NOT NULL,
              applied_at TIMESTAMP NOT NULL
            )
        """
        self._client.query(statement, location=self._location).result()

    def applied_migrations(self) -> tuple[AppliedMigration, ...]:
        statement = f"""
            SELECT version, name, checksum
            FROM {self._migrations_table}
            ORDER BY version
        """  # noqa: S608 - The table identifier is validated at construction.
        rows = self._client.query(statement, location=self._location).result()
        applied: list[AppliedMigration] = []
        for raw_row in rows:
            row = cast("_Row", raw_row)
            applied.append(
                AppliedMigration(
                    version=_require_int(row["version"], "version"),
                    name=_require_str(row["name"], "name"),
                    checksum=_require_str(row["checksum"], "checksum"),
                )
            )
        return tuple(applied)

    def apply_migration(self, migration: Migration, rendered_sql: str) -> None:
        self._client.query(rendered_sql, location=self._location).result()
        statement = f"""
            MERGE {self._migrations_table} AS target
            USING (
              SELECT @version AS version, @name AS name, @checksum AS checksum
            ) AS source
            ON target.version = source.version
            WHEN NOT MATCHED THEN
              INSERT (version, name, checksum, applied_at)
              VALUES (source.version, source.name, source.checksum, CURRENT_TIMESTAMP())
        """  # noqa: S608 - The table identifier is validated; values are parameters.
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("version", "INT64", migration.version),
                bigquery.ScalarQueryParameter("name", "STRING", migration.name),
                bigquery.ScalarQueryParameter("checksum", "STRING", migration.checksum),
            ]
        )
        self._client.query(statement, job_config=job_config, location=self._location).result()


def discover_migrations(directory: Path) -> tuple[Migration, ...]:
    migrations: list[Migration] = []
    seen_versions: set[int] = set()
    for path in sorted(directory.glob("*.sql")):
        match = _MIGRATION_PATTERN.fullmatch(path.name)
        if match is None:
            msg = f"invalid migration filename: {path.name}"
            raise MigrationError(msg)
        version = int(match.group("version"))
        if version in seen_versions:
            msg = f"duplicate migration version: {version}"
            raise MigrationError(msg)
        seen_versions.add(version)
        try:
            sql = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as error:
            msg = f"migration is not valid UTF-8: {path}"
            raise MigrationError(msg) from error
        migrations.append(
            Migration(
                version=version,
                name=match.group("name"),
                checksum=hashlib.sha256(sql.encode()).hexdigest(),
                sql=sql,
                path=path,
            )
        )
    if not migrations:
        msg = f"no migrations found in {directory}"
        raise MigrationError(msg)
    return tuple(sorted(migrations, key=lambda migration: migration.version))


def validate_qualified_dataset(project: str, dataset: str) -> str:
    if _PROJECT_PATTERN.fullmatch(project) is None:
        msg = "invalid GCP project identifier"
        raise MigrationError(msg)
    if _DATASET_PATTERN.fullmatch(dataset) is None:
        msg = "invalid BigQuery dataset identifier"
        raise MigrationError(msg)
    return f"{project}.{dataset}"


def render_migration(migration: Migration, *, project: str, dataset: str) -> str:
    qualified_dataset = validate_qualified_dataset(project, dataset)
    if _DATASET_PLACEHOLDER not in migration.sql:
        msg = f"migration does not contain {_DATASET_PLACEHOLDER}: {migration.path.name}"
        raise MigrationError(msg)
    return migration.sql.replace(_DATASET_PLACEHOLDER, qualified_dataset)


def run_migrations(
    backend: MigrationBackend,
    migrations: tuple[Migration, ...],
    *,
    project: str,
    dataset: str,
) -> tuple[int, ...]:
    backend.ensure_bookkeeping()
    applied_by_version = {item.version: item for item in backend.applied_migrations()}
    newly_applied: list[int] = []
    for migration in migrations:
        applied = applied_by_version.get(migration.version)
        if applied is not None:
            if applied.name != migration.name or applied.checksum != migration.checksum:
                msg = f"applied migration {migration.version} no longer matches its file"
                raise MigrationError(msg)
            continue
        backend.apply_migration(
            migration,
            render_migration(migration, project=project, dataset=dataset),
        )
        newly_applied.append(migration.version)
    return tuple(newly_applied)


class _Arguments(argparse.Namespace):
    project: str
    dataset: str
    location: str
    migrations_dir: Path


def _parse_arguments(arguments: Sequence[str] | None) -> _Arguments:
    parser = argparse.ArgumentParser(description="Apply Council Commons BigQuery migrations")
    parser.add_argument("--project", required=True)
    parser.add_argument("--dataset", default="council_commons")
    parser.add_argument("--location", default="US")
    parser.add_argument("--migrations-dir", type=Path, default=Path("migrations"))
    namespace = _Arguments()
    parser.parse_args(arguments, namespace=namespace)
    return namespace


def main(arguments: Sequence[str] | None = None) -> int:
    parsed = _parse_arguments(arguments)
    migrations = discover_migrations(parsed.migrations_dir)
    backend = BigQueryMigrationBackend(
        project=parsed.project,
        dataset=parsed.dataset,
        location=parsed.location,
    )
    applied = run_migrations(
        backend,
        migrations,
        project=parsed.project,
        dataset=parsed.dataset,
    )
    result = "No pending migrations" if not applied else f"Applied migrations: {applied}"
    sys.stdout.write(f"{result}\n")
    return 0


def _require_str(value: object, field: str) -> str:
    if not isinstance(value, str):
        msg = f"BigQuery returned a non-string {field}"
        raise MigrationError(msg)
    return value


def _require_int(value: object, field: str) -> int:
    if not isinstance(value, int):
        msg = f"BigQuery returned a non-integer {field}"
        raise MigrationError(msg)
    return value


if __name__ == "__main__":
    raise SystemExit(main())
