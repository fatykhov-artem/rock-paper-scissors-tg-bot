from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import sys
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import asyncpg

from rps_bot.config import (
    ConfigurationError,
    load_database_settings,
)
from rps_bot.logging_config import configure_logging

logger = logging.getLogger(__name__)

MIGRATION_FILENAME = re.compile(r"^(?P<version>\d{4})_(?P<name>[a-z0-9_]+)\.sql$")
MIGRATION_LOCK_KEY = 0x52505332
CREATE_MIGRATIONS_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    checksum TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


class MigrationError(RuntimeError):
    """Raised when migration discovery or execution fails."""


@dataclass(frozen=True, slots=True)
class Migration:
    version: str
    name: str
    path: Path


def discover_migrations(directory: Path) -> list[Migration]:
    if not directory.is_dir():
        raise MigrationError(f"Migrations directory not found: {directory}")

    migrations: list[Migration] = []
    versions: dict[str, str] = {}
    for path in sorted(directory.glob("*.sql")):
        match = MIGRATION_FILENAME.fullmatch(path.name)
        if match is None:
            raise MigrationError(f"Invalid migration filename: {path.name}")

        version = match.group("version")
        name = match.group("name")
        if version in versions:
            raise MigrationError(
                f"Duplicate migration version {version}: {versions[version]}, {name}"
            )
        versions[version] = name
        migrations.append(Migration(version=version, name=name, path=path))

    return sorted(migrations, key=lambda migration: migration.version)


async def apply_migrations(database_url: str, migrations_dir: Path) -> list[Migration]:
    migrations = discover_migrations(migrations_dir)
    connection = await asyncpg.connect(database_url)
    try:
        await connection.execute("SELECT pg_advisory_lock($1)", MIGRATION_LOCK_KEY)
        try:
            await connection.execute(CREATE_MIGRATIONS_TABLE)
            await connection.execute(
                "ALTER TABLE schema_migrations ADD COLUMN IF NOT EXISTS checksum TEXT"
            )
            applied_rows = await connection.fetch(
                "SELECT version, name, checksum FROM schema_migrations"
            )
            applied: dict[str, tuple[str, str | None]] = {
                str(row["version"]): (
                    str(row["name"]),
                    None if row["checksum"] is None else str(row["checksum"]),
                )
                for row in applied_rows
            }
            missing_versions = sorted(set(applied) - {m.version for m in migrations})
            if missing_versions:
                raise MigrationError(
                    "Applied migration files are missing: " + ", ".join(missing_versions)
                )

            newly_applied: list[Migration] = []
            for migration in migrations:
                sql = migration.path.read_text(encoding="utf-8")
                checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
                applied_migration = applied.get(migration.version)

                if applied_migration is not None:
                    previous_name, previous_checksum = applied_migration
                    if previous_name != migration.name:
                        raise MigrationError(
                            f"Migration version {migration.version} already applied "
                            f"with a different name: {previous_name}"
                        )
                    if previous_checksum is None:
                        await connection.execute(
                            "UPDATE schema_migrations SET checksum = $1 WHERE version = $2",
                            checksum,
                            migration.version,
                        )
                        logger.info(
                            "Backfilled checksum for migration %s_%s",
                            migration.version,
                            migration.name,
                        )
                    elif previous_checksum != checksum:
                        raise MigrationError(
                            f"Applied migration {migration.version}_{migration.name} "
                            "has been modified"
                        )
                    continue

                try:
                    async with connection.transaction():
                        await connection.execute(sql)
                        await connection.execute(
                            "INSERT INTO schema_migrations (version, name, checksum) "
                            "VALUES ($1, $2, $3)",
                            migration.version,
                            migration.name,
                            checksum,
                        )
                except Exception as exc:
                    raise MigrationError(
                        f"Migration {migration.version}_{migration.name} failed: {exc}"
                    ) from exc

                newly_applied.append(migration)
                logger.info("Applied migration %s_%s", migration.version, migration.name)

            checksum_nullable = await connection.fetchval(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_schema = current_schema() "
                "AND table_name = 'schema_migrations' AND column_name = 'checksum'"
            )
            if checksum_nullable == "YES":
                await connection.execute(
                    "ALTER TABLE schema_migrations ALTER COLUMN checksum SET NOT NULL"
                )

            return newly_applied
        finally:
            with suppress(Exception):
                await connection.execute("SELECT pg_advisory_unlock($1)", MIGRATION_LOCK_KEY)
    finally:
        await connection.close()


def main() -> None:
    try:
        settings = load_database_settings()
    except ConfigurationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        raise SystemExit(1) from None

    configure_logging(settings.log_level, settings.secret_values)

    try:
        applied = asyncio.run(
            apply_migrations(
                settings.database_url.get_secret_value(),
                Path("migrations"),
            )
        )
    except Exception:
        logger.exception("Database migration failed")
        raise SystemExit(1) from None

    if applied:
        names = ", ".join(f"{item.version}_{item.name}" for item in applied)
        logger.info("Database migrations complete: %s", names)
    else:
        logger.info("Database schema is up to date")
