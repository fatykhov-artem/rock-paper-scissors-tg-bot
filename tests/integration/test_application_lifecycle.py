from __future__ import annotations

import asyncio
from contextlib import suppress

import pytest
from aiogram.methods import EditMessageText, SendMessage

from rps_bot.application.game_service import GameService
from rps_bot.config import Settings
from rps_bot.domain.enums import GameMode, GameStatus
from rps_bot.infrastructure.database import Database
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.task_repository import InboxRepository
from rps_bot.main import run_application
from tests.support.game_flow import SequenceFactory
from tests.support.telegram import (
    TEST_CHAT_ID,
    RecordingSession,
    make_command_update,
)


@pytest.mark.integration
async def test_application_starts_polling_and_closes_resources(
    migrated_database: str,
) -> None:
    settings = Settings(
        _env_file=None,
        bot_token="42:TEST_TOKEN",
        database_url=migrated_database,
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
    migrated_database: str,
) -> None:
    settings = Settings(
        _env_file=None,
        bot_token="42:TEST_TOKEN",
        database_url=migrated_database,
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


@pytest.mark.integration
async def test_restart_recovers_deadlines_outbox_and_pending_inbox(
    migrated_database: str,
) -> None:
    settings = Settings(
        _env_file=None,
        bot_token="42:TEST_TOKEN",
        database_url=migrated_database,
        db_pool_min_size=1,
        db_pool_max_size=2,
        game_worker_interval_seconds=0.01,
    )
    database = await Database.connect(settings)
    repository = GameRepository(database.pool)
    service = GameService(
        repository,
        max_players=3,
        inactivity_timeout_seconds=86400,
        game_id_factory=SequenceFactory(("game-1",)),
        public_code_factory=SequenceFactory(("A1B2",)),
        round_id_factory=SequenceFactory(("round-1", "round-2")),
    )
    await service.create_group_game(
        chat_id=-1001234567890,
        thread_id=None,
        initiator_id=1,
        display_name="Alice",
    )
    await service.confirm_card("game-1", 777)
    await service.select_mode("game-1", 1, GameMode.WIN)
    await service.select_round_timeout("game-1", 1, 30)
    await service.complete_configuration("game-1", 1)
    await service.join_lobby("game-1", 2, "Bob")
    await service.start_group("game-1", 1)
    await service.ensure_round_active("game-1")
    async with database.pool.acquire() as conn:
        await conn.execute(
            "UPDATE rounds SET deadline_at = clock_timestamp() - interval '1 second' "
            "WHERE game_id = 'game-1' AND id = 'round-1'"
        )
    pending_update = make_command_update(
        update_id=1000,
        command="help",
        chat_type="private",
        chat_id=TEST_CHAT_ID,
    )
    await InboxRepository(database.pool).enqueue(
        1000,
        pending_update.model_dump(mode="json"),
    )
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
        async with asyncio.timeout(5):
            while True:
                record = await repository.get("game-1")
                inbox_item = await InboxRepository(database.pool).get(1000)
                if (
                    record is not None
                    and record.game.status is GameStatus.FINISHED
                    and inbox_item is not None
                    and inbox_item.status == "processed"
                    and any(
                        isinstance(item, EditMessageText)
                        and "Игра #A1B2 завершена" in (item.text or "")
                        for item in session.requests
                    )
                    and any(
                        isinstance(item, SendMessage) and item.chat_id == TEST_CHAT_ID
                        for item in session.requests
                    )
                ):
                    break
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    assert session.closed is True
    assert database.is_closed is True
