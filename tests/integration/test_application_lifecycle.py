from __future__ import annotations

import asyncio
from contextlib import suppress

import pytest
from aiogram.methods import SendMessage

from rps_bot.config import Settings
from rps_bot.infrastructure.database import Database
from rps_bot.main import run_application
from tests.support.telegram import (
    TEST_CHAT_ID,
    RecordingSession,
    make_command_update,
)


@pytest.mark.integration
async def test_application_starts_polling_and_closes_resources(
    temporary_database: str,
) -> None:
    settings = Settings(
        _env_file=None,
        bot_token="42:TEST_TOKEN",
        database_url=temporary_database,
        db_pool_min_size=1,
        db_pool_max_size=2,
    )
    database = await Database.connect(settings)
    session = RecordingSession()

    task = asyncio.create_task(
        run_application(
            settings,
            session=session,
            database=database,
            handle_signals=False,
        )
    )
    try:
        await asyncio.wait_for(session.get_updates_started.wait(), timeout=5)
        with pytest.raises(asyncio.CancelledError):
            task.cancel()
            await task
    finally:
        if not task.done():
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    assert session.closed is True
    assert database.is_closed is True


@pytest.mark.integration
async def test_shutdown_waits_for_inflight_handler_before_closing_resources(
    temporary_database: str,
) -> None:
    settings = Settings(
        _env_file=None,
        bot_token="42:TEST_TOKEN",
        database_url=temporary_database,
        db_pool_min_size=1,
        db_pool_max_size=2,
    )
    database = await Database.connect(settings)
    update = make_command_update(
        update_id=1,
        command="start",
        chat_type="private",
        chat_id=TEST_CHAT_ID,
    )
    session = RecordingSession(pending_updates=[update], block_send=True)

    task = asyncio.create_task(
        run_application(
            settings,
            session=session,
            database=database,
            handle_signals=False,
        )
    )
    try:
        await asyncio.wait_for(session.send_started.wait(), timeout=5)
        task.cancel()
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.sleep(0.05)

        assert task.done() is False
        assert session.closed is False
        assert database.is_closed is False

        session.release_send.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        session.release_send.set()
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    assert session.closed is True
    assert database.is_closed is True
    assert sum(isinstance(request, SendMessage) for request in session.requests) == 1
    current_task = asyncio.current_task()
    pending_tasks = [
        pending
        for pending in asyncio.all_tasks()
        if pending is not current_task and not pending.done()
    ]
    assert pending_tasks == []
