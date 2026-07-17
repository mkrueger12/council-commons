from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from scripts.migrate import (
    AppliedMigration,
    Migration,
    MigrationBackend,
    MigrationError,
    discover_migrations,
    run_migrations,
)


class MemoryMigrationBackend:
    def __init__(self, applied: tuple[AppliedMigration, ...] = ()) -> None:
        self.applied = list(applied)
        self.executed_sql: list[str] = []
        self.bookkeeping_calls = 0

    def ensure_bookkeeping(self) -> None:
        self.bookkeeping_calls += 1

    def applied_migrations(self) -> tuple[AppliedMigration, ...]:
        return tuple(self.applied)

    def apply_migration(self, migration: Migration, rendered_sql: str) -> None:
        self.executed_sql.append(rendered_sql)
        self.applied.append(
            AppliedMigration(
                version=migration.version,
                name=migration.name,
                checksum=migration.checksum,
            )
        )


def test_migration_bookkeeping_is_idempotent() -> None:
    with TemporaryDirectory() as directory:
        migration_path = Path(directory) / "001_create_table.sql"
        migration_path.write_text(
            "CREATE TABLE IF NOT EXISTS `{{dataset}}.example` (id STRING);\n",
            encoding="utf-8",
        )
        migrations = discover_migrations(Path(directory))
        backend = MemoryMigrationBackend()
        backend_boundary: MigrationBackend = backend

        first = run_migrations(
            backend_boundary, migrations, project="test-project", dataset="test_dataset"
        )
        second = run_migrations(
            backend_boundary, migrations, project="test-project", dataset="test_dataset"
        )

        assert first == (1,)
        assert second == ()
        assert backend.bookkeeping_calls == 2
        assert backend.executed_sql == [
            "CREATE TABLE IF NOT EXISTS `test-project.test_dataset.example` (id STRING);\n"
        ]


def test_changed_applied_migration_fails_closed() -> None:
    with TemporaryDirectory() as directory:
        path = Path(directory) / "001_create_table.sql"
        path.write_text("SELECT '{{dataset}}';\n", encoding="utf-8")
        migrations = discover_migrations(Path(directory))
        backend = MemoryMigrationBackend(
            (AppliedMigration(version=1, name="create_table", checksum="old"),)
        )

        with pytest.raises(MigrationError, match="no longer matches"):
            run_migrations(
                backend,
                migrations,
                project="test-project",
                dataset="test_dataset",
            )
