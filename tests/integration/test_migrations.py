from __future__ import annotations

import asyncio
from pathlib import Path

import asyncpg
import pytest

from rps_bot.infrastructure.migrations import MigrationError, apply_migrations


@pytest.mark.integration
async def test_apply_migrations_is_versioned_and_idempotent(
    temporary_database: str, tmp_path: Path
) -> None:
    (tmp_path / "README.md").write_text("documentation", encoding="utf-8")
    (tmp_path / "0001_create_probe.sql").write_text(
        "CREATE TABLE probe (id integer PRIMARY KEY);",
        encoding="utf-8",
    )
    (tmp_path / "0002_seed_probe.sql").write_text(
        "INSERT INTO probe (id) VALUES (1);",
        encoding="utf-8",
    )

    first_run = await apply_migrations(temporary_database, tmp_path)
    second_run = await apply_migrations(temporary_database, tmp_path)

    assert [migration.version for migration in first_run] == ["0001", "0002"]
    assert second_run == []

    connection = await asyncpg.connect(temporary_database)
    try:
        applied = await connection.fetch(
            "SELECT version, name, checksum FROM schema_migrations ORDER BY version"
        )
        assert [(row["version"], row["name"]) for row in applied] == [
            ("0001", "create_probe"),
            ("0002", "seed_probe"),
        ]
        assert all(len(row["checksum"]) == 64 for row in applied)
        assert await connection.fetchval("SELECT id FROM probe") == 1
    finally:
        await connection.close()


@pytest.mark.integration
async def test_legacy_migrations_table_gets_checksum_backfilled(
    temporary_database: str, tmp_path: Path
) -> None:
    connection = await asyncpg.connect(temporary_database)
    try:
        await connection.execute(
            "CREATE TABLE schema_migrations ("
            "version TEXT PRIMARY KEY, name TEXT NOT NULL, "
            "applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        await connection.execute(
            "INSERT INTO schema_migrations (version, name) VALUES ('0001', 'create_probe')"
        )
    finally:
        await connection.close()
    (tmp_path / "0001_create_probe.sql").write_text(
        "CREATE TABLE probe (id integer PRIMARY KEY);",
        encoding="utf-8",
    )

    applied = await apply_migrations(temporary_database, tmp_path)

    assert applied == []
    connection = await asyncpg.connect(temporary_database)
    try:
        rows = await connection.fetch(
            "SELECT checksum FROM schema_migrations WHERE version = '0001'"
        )
        assert len(rows[0]["checksum"]) == 64
        nullable = await connection.fetchval(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'schema_migrations' AND column_name = 'checksum'"
        )
        assert nullable == "NO"
    finally:
        await connection.close()


@pytest.mark.integration
async def test_modified_applied_migration_is_rejected(
    temporary_database: str, tmp_path: Path
) -> None:
    migration = tmp_path / "0001_create_probe.sql"
    migration.write_text("CREATE TABLE probe (id integer PRIMARY KEY);", encoding="utf-8")
    await apply_migrations(temporary_database, tmp_path)

    migration.write_text(
        "CREATE TABLE probe (id bigint PRIMARY KEY);",
        encoding="utf-8",
    )

    with pytest.raises(MigrationError, match="has been modified"):
        await apply_migrations(temporary_database, tmp_path)


@pytest.mark.integration
async def test_missing_applied_migration_is_rejected(
    temporary_database: str, tmp_path: Path
) -> None:
    migration = tmp_path / "0001_create_probe.sql"
    migration.write_text("CREATE TABLE probe (id integer PRIMARY KEY);", encoding="utf-8")
    await apply_migrations(temporary_database, tmp_path)

    migration.unlink()

    with pytest.raises(MigrationError, match="missing"):
        await apply_migrations(temporary_database, tmp_path)


@pytest.mark.integration
async def test_concurrent_migration_runs_are_serialized(
    temporary_database: str, tmp_path: Path
) -> None:
    (tmp_path / "0001_slow_probe.sql").write_text(
        "SELECT pg_sleep(0.3);\nCREATE TABLE probe (id integer PRIMARY KEY);",
        encoding="utf-8",
    )

    results = await asyncio.gather(
        apply_migrations(temporary_database, tmp_path),
        apply_migrations(temporary_database, tmp_path),
    )

    applied_versions = sorted(migration.version for run in results for migration in run)
    assert applied_versions == ["0001"]


@pytest.mark.integration
async def test_failed_migration_rolls_back(temporary_database: str, tmp_path: Path) -> None:
    (tmp_path / "0001_create_probe.sql").write_text(
        "CREATE TABLE probe (id integer PRIMARY KEY);",
        encoding="utf-8",
    )
    (tmp_path / "0002_broken.sql").write_text(
        "CREATE TABLE rolled_back (id integer PRIMARY KEY);\n"
        "SELECT * FROM table_that_does_not_exist;",
        encoding="utf-8",
    )

    with pytest.raises(MigrationError, match="0002_broken"):
        await apply_migrations(temporary_database, tmp_path)

    connection = await asyncpg.connect(temporary_database)
    try:
        assert await connection.fetchval("SELECT to_regclass('public.rolled_back')") is None
        versions = await connection.fetch("SELECT version FROM schema_migrations")
        assert [row["version"] for row in versions] == ["0001"]
    finally:
        await connection.close()
