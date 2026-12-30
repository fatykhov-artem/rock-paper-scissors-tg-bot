from __future__ import annotations

import asyncio

import asyncpg
import pytest

from rps_bot.config import Settings
from rps_bot.infrastructure.database import Database


class FakePool:
    def __init__(self) -> None:
        self.closed = False

    def is_closing(self) -> bool:
        return self.closed

    async def close(self) -> None:
        self.closed = True


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        bot_token="123456:TEST_TOKEN",
        database_url="postgresql://rps:secret@localhost:5432/rps",
    )


def _install_fake_pool(monkeypatch: pytest.MonkeyPatch) -> FakePool:
    pool = FakePool()

    async def create_pool(**kwargs: object) -> FakePool:
        del kwargs
        return pool

    monkeypatch.setattr(asyncpg, "create_pool", create_pool)
    return pool


async def test_connect_closes_pool_if_startup_ping_is_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = _install_fake_pool(monkeypatch)
    ping_started = asyncio.Event()

    async def blocked_ping(self: Database) -> bool:
        del self
        ping_started.set()
        await asyncio.Event().wait()
        return True

    monkeypatch.setattr(Database, "ping", blocked_ping)
    task = asyncio.create_task(Database.connect(_settings()))

    await ping_started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert pool.closed is True


async def test_connect_closes_pool_if_startup_ping_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = _install_fake_pool(monkeypatch)

    async def failing_ping(self: Database) -> bool:
        del self
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(Database, "ping", failing_ping)

    with pytest.raises(RuntimeError, match="database unavailable"):
        await Database.connect(_settings())

    assert pool.closed is True
