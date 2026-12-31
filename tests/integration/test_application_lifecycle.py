from __future__ import annotations

import asyncio
import json
import logging
import socket
from contextlib import suppress

import pytest
from aiogram.exceptions import (
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramUnauthorizedError,
)
from aiogram.methods import (
    DeleteWebhook,
    EditMessageText,
    GetUpdates,
    GetWebhookInfo,
    SendMessage,
    SetWebhook,
)
from aiohttp import ClientSession

from rps_bot.application.game_service import GameService
from rps_bot.config import Settings
from rps_bot.domain.enums import GameMode, GameStatus
from rps_bot.infrastructure.database import Database
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.task_repository import InboxRepository
from rps_bot.main import run_application
from rps_bot.telegram.webhook import WEBHOOK_SECRET_HEADER
from tests.support.game_flow import SequenceFactory
from tests.support.language import seed_russian_language
from tests.support.telegram import (
    TEST_CHAT_ID,
    RecordingSession,
    make_command_update,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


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
    assert not any(isinstance(request, SetWebhook) for request in session.requests)
    assert not any(isinstance(request, DeleteWebhook) for request in session.requests)


@pytest.mark.integration
async def test_polling_removes_only_its_own_matching_webhook(
    migrated_database: str,
) -> None:
    settings = Settings(
        _env_file=None,
        bot_token="42:TEST_TOKEN",
        database_url=migrated_database,
        db_pool_min_size=1,
        db_pool_max_size=2,
        telegram_update_mode="polling",
        webhook_public_url="https://bot.example.test",
        webhook_path="/telegram/webhook",
        webhook_host="127.0.0.1",
        webhook_port=18080,
        webhook_secret_token="owned-webhook-secret",
    )
    database = await Database.connect(settings)
    session = RecordingSession()
    session.webhook_info_url = "https://bot.example.test/telegram/webhook"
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
        assert any(
            isinstance(request, DeleteWebhook) and request.drop_pending_updates is False
            for request in session.requests
        )
        delete_index = next(
            index
            for index, request in enumerate(session.requests)
            if isinstance(request, DeleteWebhook)
        )
        get_updates_index = next(
            index
            for index, request in enumerate(session.requests)
            if isinstance(request, GetUpdates)
        )
        assert delete_index < get_updates_index
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    assert database.is_closed is True


@pytest.mark.integration
async def test_polling_retries_transient_webhook_deletion_failure(
    migrated_database: str,
) -> None:
    settings = Settings(
        _env_file=None,
        bot_token="42:TEST_TOKEN",
        database_url=migrated_database,
        db_pool_min_size=1,
        db_pool_max_size=2,
        telegram_update_mode="polling",
        webhook_public_url="https://bot.example.test",
        webhook_path="/telegram/webhook",
        polling_error_backoff_seconds=0.01,
    )
    database = await Database.connect(settings)
    session = RecordingSession()
    session.webhook_info_url = "https://bot.example.test/telegram/webhook"
    session.delete_webhook_failures.extend(
        [
            TelegramRetryAfter(
                method=DeleteWebhook(),
                message="Too Many Requests",
                retry_after=0,
            ),
            TelegramNetworkError(
                method=DeleteWebhook(),
                message="Temporary network error",
            ),
        ]
    )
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
        deletes = [request for request in session.requests if isinstance(request, DeleteWebhook)]
        assert len(deletes) == 3
        assert any(isinstance(request, GetUpdates) for request in session.requests)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    assert database.is_closed is True


@pytest.mark.integration
async def test_polling_fails_on_permanent_webhook_check_error(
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
    session.get_webhook_info_failures.append(
        TelegramUnauthorizedError(
            method=GetWebhookInfo(),
            message="Unauthorized",
        )
    )
    task = asyncio.create_task(
        run_application(
            settings,
            session=session,
            database=database,
            handle_signals=False,
        )
    )
    try:
        with pytest.raises(RuntimeError, match="rejected webhook state check"):
            await task
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    checks = [request for request in session.requests if isinstance(request, GetWebhookInfo)]
    assert len(checks) == 1
    assert not any(isinstance(request, GetUpdates) for request in session.requests)
    assert session.closed is True
    assert database.is_closed is True


@pytest.mark.integration
async def test_polling_refuses_to_delete_foreign_webhook(
    migrated_database: str,
) -> None:
    settings = Settings(
        _env_file=None,
        bot_token="42:TEST_TOKEN",
        database_url=migrated_database,
        db_pool_min_size=1,
        db_pool_max_size=2,
        telegram_update_mode="polling",
        webhook_public_url="https://bot.example.test",
        webhook_path="/telegram/webhook",
    )
    database = await Database.connect(settings)
    session = RecordingSession()
    session.webhook_info_url = "https://other.example.test/telegram/webhook"
    task = asyncio.create_task(
        run_application(
            settings,
            session=session,
            database=database,
            handle_signals=False,
        )
    )
    try:
        with pytest.raises(RuntimeError, match="another environment"):
            await task
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    assert session.closed is True
    assert database.is_closed is True
    assert not any(isinstance(request, DeleteWebhook) for request in session.requests)
    assert not any(isinstance(request, GetUpdates) for request in session.requests)


@pytest.mark.integration
async def test_webhook_refuses_to_replace_foreign_webhook_without_approval(
    migrated_database: str,
) -> None:
    settings = Settings(
        _env_file=None,
        bot_token="42:TEST_TOKEN",
        database_url=migrated_database,
        db_pool_min_size=1,
        db_pool_max_size=2,
        telegram_update_mode="webhook",
        webhook_public_url="https://bot.example.test",
        webhook_path="/telegram/webhook",
        webhook_host="127.0.0.1",
        webhook_port=_free_port(),
        webhook_secret_token="our-webhook-secret",
    )
    database = await Database.connect(settings)
    session = RecordingSession()
    session.webhook_info_url = "https://other.example.test/telegram/webhook"
    task = asyncio.create_task(
        run_application(
            settings,
            session=session,
            database=database,
            handle_signals=False,
        )
    )
    try:
        with pytest.raises(RuntimeError, match="belongs to another environment"):
            await task
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    assert session.closed is True
    assert database.is_closed is True
    assert not any(isinstance(request, SetWebhook) for request in session.requests)


@pytest.mark.integration
async def test_polling_retries_transient_webhook_check_failure(
    migrated_database: str,
) -> None:
    settings = Settings(
        _env_file=None,
        bot_token="42:TEST_TOKEN",
        database_url=migrated_database,
        db_pool_min_size=1,
        db_pool_max_size=2,
        polling_error_backoff_seconds=0.01,
    )
    database = await Database.connect(settings)
    session = RecordingSession()
    session.get_webhook_info_failures.append(
        TelegramNetworkError(
            method=GetWebhookInfo(),
            message="Temporary network error",
        )
    )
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
        webhook_checks = [
            request for request in session.requests if isinstance(request, GetWebhookInfo)
        ]
        assert len(webhook_checks) == 2
        assert any(isinstance(request, GetUpdates) for request in session.requests)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    assert database.is_closed is True


@pytest.mark.integration
async def test_webhook_replaces_foreign_webhook_when_explicitly_approved(
    migrated_database: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="rps_bot.main")
    settings = Settings(
        _env_file=None,
        bot_token="42:TEST_TOKEN",
        database_url=migrated_database,
        db_pool_min_size=1,
        db_pool_max_size=2,
        telegram_update_mode="webhook",
        webhook_public_url="https://bot.example.test",
        webhook_path="/telegram/webhook",
        webhook_host="127.0.0.1",
        webhook_port=_free_port(),
        webhook_secret_token="approved-replacement-secret",
        webhook_replace_existing=True,
    )
    database = await Database.connect(settings)
    session = RecordingSession()
    session.webhook_info_url = "https://other.example.test/telegram/webhook"
    task = asyncio.create_task(
        run_application(
            settings,
            session=session,
            database=database,
            handle_signals=False,
        )
    )
    try:
        await asyncio.wait_for(session.set_webhook_called.wait(), timeout=5)
        assert any(isinstance(request, SetWebhook) for request in session.requests)
        assert any(
            getattr(record, "event_type", None) == "webhook_replacement_approved_by_config"
            for record in caplog.records
        )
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


@pytest.mark.integration
async def test_application_starts_webhook_mode_and_serves_updates(
    migrated_database: str,
) -> None:
    port = _free_port()
    settings = Settings(
        _env_file=None,
        bot_token="42:TEST_TOKEN",
        database_url=migrated_database,
        db_pool_min_size=1,
        db_pool_max_size=2,
        telegram_update_mode="webhook",
        webhook_public_url="https://bot.example.test",
        webhook_path="/telegram/webhook",
        webhook_host="127.0.0.1",
        webhook_port=port,
        webhook_secret_token="lifecycle-webhook-secret",
        game_worker_interval_seconds=0.05,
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
        await asyncio.wait_for(session.set_webhook_called.wait(), timeout=5)
        assert not any(isinstance(request, GetUpdates) for request in session.requests)
        webhooks = [request for request in session.requests if isinstance(request, SetWebhook)]
        assert len(webhooks) == 1
        webhook = webhooks[0]
        assert webhook.url == "https://bot.example.test/telegram/webhook"
        assert webhook.secret_token == "lifecycle-webhook-secret"
        assert webhook.drop_pending_updates is False
        assert webhook.allowed_updates == ["message", "callback_query", "my_chat_member"]

        update = make_command_update(
            update_id=777,
            command="ping",
            chat_type="private",
            chat_id=TEST_CHAT_ID,
        )
        async with ClientSession() as client:
            response = await client.post(
                f"http://127.0.0.1:{port}/telegram/webhook",
                json=update.model_dump(mode="json"),
                headers={WEBHOOK_SECRET_HEADER: "lifecycle-webhook-secret"},
            )
            assert response.status == 200
            unauthorized = await client.post(
                f"http://127.0.0.1:{port}/telegram/webhook",
                data=json.dumps(update.model_dump(mode="json")),
                headers={WEBHOOK_SECRET_HEADER: "wrong-secret"},
            )
            assert unauthorized.status == 401

        async with asyncio.timeout(5):
            while True:
                if any(
                    isinstance(request, SendMessage)
                    and request.chat_id == TEST_CHAT_ID
                    and request.text == "🏓 Bot is online"
                    for request in session.requests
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
    assert not any(isinstance(request, DeleteWebhook) for request in session.requests)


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
    await seed_russian_language(database.pool)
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
                        and "🏁 <b>Победителя нет</b>" in (item.text or "")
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
