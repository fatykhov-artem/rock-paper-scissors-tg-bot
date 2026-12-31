from __future__ import annotations

from pathlib import Path

import asyncpg
import pytest

from rps_bot.infrastructure.migrations import apply_migrations

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


@pytest.mark.integration
async def test_initial_storage_migration_applies_and_is_idempotent(
    temporary_database: str,
) -> None:
    first = await apply_migrations(temporary_database, MIGRATIONS_DIR)
    second = await apply_migrations(temporary_database, MIGRATIONS_DIR)

    assert [migration.version for migration in first] == [
        "0001",
        "0002",
        "0003",
        "0004",
        "0005",
    ]
    assert second == []

    connection = await asyncpg.connect(temporary_database)
    try:
        rows = await connection.fetch(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' ORDER BY table_name"
        )
        tables = {str(row["table_name"]) for row in rows}
        assert {
            "games",
            "game_players",
            "rounds",
            "round_players",
            "votes",
            "inbox",
            "outbox",
            "schema_migrations",
            "language_preferences",
        }.issubset(tables)
        versions = await connection.fetch("SELECT version FROM schema_migrations ORDER BY version")
        assert [str(row["version"]) for row in versions] == [
            "0001",
            "0002",
            "0003",
            "0004",
            "0005",
        ]
    finally:
        await connection.close()
