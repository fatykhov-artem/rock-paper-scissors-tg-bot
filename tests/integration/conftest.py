from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest
import pytest_asyncio

from rps_bot.infrastructure.migrations import apply_migrations

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def _with_database(url: str, database: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{database}", parts.query, parts.fragment))


@pytest.fixture
def test_database_url() -> str:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    return url


@pytest_asyncio.fixture
async def temporary_database(test_database_url: str) -> AsyncIterator[str]:
    database_name = f"rps_test_{uuid.uuid4().hex[:12]}"
    admin_url = _with_database(test_database_url, "postgres")
    admin = await asyncpg.connect(admin_url)
    await admin.execute(f'CREATE DATABASE "{database_name}"')
    try:
        yield _with_database(test_database_url, database_name)
    finally:
        await admin.execute(f'DROP DATABASE "{database_name}" WITH (FORCE)')
        await admin.close()


@pytest_asyncio.fixture
async def migrated_database(temporary_database: str) -> str:
    await apply_migrations(temporary_database, MIGRATIONS_DIR)
    return temporary_database
