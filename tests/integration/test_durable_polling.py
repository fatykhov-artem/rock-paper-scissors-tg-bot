from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError, TelegramRetryAfter
from aiogram.methods import GetUpdates, SendMessage

from rps_bot.application.game_service import GameService
from rps_bot.domain.enums import GameMode, Sign
from rps_bot.infrastructure.database import Database
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.repository_models import (
    InboxUpdateAlreadyProcessed,
    InboxUpdateNotFound,
)
from rps_bot.infrastructure.task_repository import InboxRepository, OutboxRepository
from rps_bot.observability import MetricsRegistry
from rps_bot.telegram.game_callbacks import ACTION_VOTE, encode_game_callback
from rps_bot.telegram.game_delivery import GameCardPublisher
from rps_bot.telegram.polling import DurablePollingLoop
from rps_bot.telegram.rate_limits import RateLimiter
from tests.support.game_flow import CHAT_ID, THREAD_ID, SequenceFactory
from tests.support.storage import connect_repository, make_lobby_record
from tests.support.telegram import (
    RecordingSession,
    create_test_bot_and_dispatcher,
    make_callback_update,
    make_command_update,
)


async def _wait_for(
    predicate: Callable[[], Awaitable[bool]],
    wait_seconds: float = 5.0,
) -> None:
    async with asyncio.timeout(wait_seconds):
        while True:
            if await predicate():
                return
            await asyncio.sleep(0.01)


def _rate_limiter() -> RateLimiter:
    return RateLimiter(
        game_create_limit=5,
        game_create_window_seconds=60,
        invalid_request_limit=10,
        invalid_request_window_seconds=60,
    )


async def _build_loop(
    database_url: str,
    *,
    session: RecordingSession,
    inbox_max_attempts: int = 3,
    error_backoff: float = 0.01,
    shutdown_handler_timeout: float = 20.0,
) -> tuple[
    Database,
    GameRepository,
    GameService,
    RecordingSession,
    InboxRepository,
    MetricsRegistry,
    DurablePollingLoop,
]:
    database, repository = await connect_repository(database_url)
    service = GameService(
        repository,
        max_players=3,
        inactivity_timeout_seconds=86400,
        creating_timeout_seconds=60,
        game_id_factory=SequenceFactory(("game-1", "game-2", "game-3")),
        public_code_factory=SequenceFactory(("A1B2", "C3D4", "E5F6")),
        round_id_factory=SequenceFactory(("round-1", "round-2", "round-3")),
    )
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        session=session,
        game_service=service,
    )
    metrics = MetricsRegistry()
    publisher = GameCardPublisher(
        bot,
        service,
        OutboxRepository(database.pool),
        metrics=metrics,
    )
    dispatcher["game_publisher"] = publisher
    dispatcher["metrics"] = metrics
    dispatcher["rate_limiter"] = _rate_limiter()
    inbox = InboxRepository(database.pool)
    loop = DurablePollingLoop(
        bot,
        dispatcher,
        inbox,
        metrics,
        polling_timeout_seconds=1,
        error_backoff_seconds=error_backoff,
        inbox_retry_delay_seconds=error_backoff,
        inbox_max_attempts=inbox_max_attempts,
        shutdown_handler_timeout_seconds=shutdown_handler_timeout,
    )
    return database, repository, service, session, inbox, metrics, loop


@pytest.mark.integration
async def test_polling_persists_batch_before_offset_and_deduplicates(
    migrated_database: str,
) -> None:
    update = make_command_update(
        update_id=500,
        command="game",
        chat_type="supergroup",
        chat_id=CHAT_ID,
        user_id=1,
        first_name="Alice",
        message_thread_id=THREAD_ID,
    )
    duplicate = make_command_update(
        update_id=500,
        command="game",
        chat_type="supergroup",
        chat_id=CHAT_ID,
        user_id=1,
        first_name="Alice",
        message_thread_id=THREAD_ID,
    )
    session = RecordingSession(pending_updates=[update, duplicate])
    (
        database,
        repository,
        _,
        session,
        inbox,
        metrics,
        loop,
    ) = await _build_loop(migrated_database, session=session)
    task = asyncio.create_task(loop.run())
    try:
        await _wait_for(
            lambda: _inbox_processed(inbox, 500),
        )
        await _wait_for(
            lambda: _get_updates_count(session, minimum=2),
        )
        gets = [item for item in session.requests if isinstance(item, GetUpdates)]
        assert gets[0].offset is None
        assert gets[1].offset == 501
        assert await repository.get("game-1") is not None
        assert await repository.get("game-2") is None
        group_sends = [
            item
            for item in session.requests
            if isinstance(item, SendMessage) and item.chat_id == CHAT_ID
        ]
        assert len(group_sends) == 1
        item = await inbox.get(500)
        assert item is not None
        assert item.status == "processed"
        counters = metrics.snapshot()["counters"]
        assert counters["updates_received_total"] == 2
        assert counters["updates_duplicate_total"] == 1
        assert counters["updates_processed_total"] == 1
    finally:
        loop.request_stop()
        await asyncio.wait_for(task, timeout=5)
        await database.close()


async def _inbox_processed(inbox: InboxRepository, update_id: int) -> bool:
    item = await inbox.get(update_id)
    return item is not None and item.status == "processed"


async def _get_updates_count(session: RecordingSession, *, minimum: int) -> bool:
    return sum(isinstance(item, GetUpdates) for item in session.requests) >= minimum


@pytest.mark.integration
async def test_polling_retries_transient_handler_failure(
    migrated_database: str,
) -> None:
    update = make_command_update(
        update_id=600,
        command="start",
        chat_type="private",
        chat_id=1,
        user_id=1,
    )
    session = RecordingSession(pending_updates=[update])
    session.send_failures.append(
        TelegramBadRequest(
            method=SendMessage(chat_id=1, text="fail"),
            message="Bad Request: temporary",
        )
    )
    database, _, _, session, inbox, metrics, loop = await _build_loop(
        migrated_database,
        session=session,
        inbox_max_attempts=3,
    )
    task = asyncio.create_task(loop.run())
    try:
        await _wait_for(lambda: _inbox_processed(inbox, 600))
        item = await inbox.get(600)
        assert item is not None
        assert item.attempts == 2
        sends = [item for item in session.requests if isinstance(item, SendMessage)]
        assert len(sends) == 2
        counters = metrics.snapshot()["counters"]
        assert counters["updates_failed_total"] == 1
        assert counters["updates_processed_total"] == 1
    finally:
        loop.request_stop()
        await asyncio.wait_for(task, timeout=5)
        await database.close()


@pytest.mark.integration
async def test_polling_honors_handler_retry_after_for_429(
    migrated_database: str,
) -> None:
    update = make_command_update(
        update_id=650,
        command="start",
        chat_type="private",
        chat_id=1,
        user_id=1,
    )
    session = RecordingSession(pending_updates=[update])
    session.send_failures.append(
        TelegramRetryAfter(
            method=SendMessage(chat_id=1, text="retry"),
            message="Too Many Requests",
            retry_after=1,
        )
    )
    database, _, _, session, inbox, metrics, loop = await _build_loop(
        migrated_database,
        session=session,
        inbox_max_attempts=3,
    )
    started = time.monotonic()
    task = asyncio.create_task(loop.run())
    try:
        await _wait_for(lambda: _inbox_processed(inbox, 650))
        elapsed = time.monotonic() - started
        assert elapsed >= 0.8
        item = await inbox.get(650)
        assert item is not None
        assert item.attempts == 2
        sends = [item for item in session.requests if isinstance(item, SendMessage)]
        assert len(sends) == 2
        counters = metrics.snapshot()["counters"]
        assert counters["telegram_429_total"] == 1
        assert counters["updates_failed_total"] == 1
    finally:
        loop.request_stop()
        await asyncio.wait_for(task, timeout=5)
        await database.close()


@pytest.mark.integration
async def test_polling_dead_letters_after_max_attempts(migrated_database: str) -> None:
    update = make_command_update(
        update_id=675,
        command="start",
        chat_type="private",
        chat_id=1,
        user_id=1,
    )
    session = RecordingSession(pending_updates=[update])
    session.send_failures.extend(
        [
            TelegramBadRequest(
                method=SendMessage(chat_id=1, text="fail-1"),
                message="Bad Request: one",
            ),
            TelegramBadRequest(
                method=SendMessage(chat_id=1, text="fail-2"),
                message="Bad Request: two",
            ),
        ]
    )
    database, _, _, session, inbox, metrics, loop = await _build_loop(
        migrated_database,
        session=session,
        inbox_max_attempts=2,
    )
    task = asyncio.create_task(loop.run())
    try:
        await _wait_for(lambda: _inbox_failed(inbox, 675))
        item = await inbox.get(675)
        assert item is not None
        assert item.status == "failed"
        assert item.attempts == 2
        sends = [item for item in session.requests if isinstance(item, SendMessage)]
        assert len(sends) == 2
        counters = metrics.snapshot()["counters"]
        assert counters["updates_dead_lettered_total"] == 1
        assert counters["updates_failed_total"] == 2
    finally:
        loop.request_stop()
        await asyncio.wait_for(task, timeout=5)
        await database.close()


async def _inbox_failed(inbox: InboxRepository, update_id: int) -> bool:
    item = await inbox.get(update_id)
    return item is not None and item.status == "failed"


@pytest.mark.integration
async def test_polling_dead_letters_invalid_payload_without_raw_data(
    migrated_database: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    caplog.set_level(logging.ERROR, logger="rps_bot.telegram.polling")
    session = RecordingSession()
    database, _, _, _, inbox, metrics, loop = await _build_loop(
        migrated_database,
        session=session,
    )
    await inbox.enqueue(990, {"unexpected": "SECRET_RAW_PAYLOAD"})
    task = asyncio.create_task(loop.run())
    try:
        await _wait_for(lambda: _inbox_failed(inbox, 990))
        item = await inbox.get(990)
        assert item is not None
        assert item.attempts == 1
        assert "SECRET_RAW_PAYLOAD" not in caplog.text
        counters = metrics.snapshot()["counters"]
        assert counters["updates_dead_lettered_total"] == 1
    finally:
        loop.request_stop()
        await asyncio.wait_for(task, timeout=5)
        await database.close()


@pytest.mark.integration
async def test_requested_stop_bounds_stuck_handler(migrated_database: str) -> None:
    update = make_command_update(
        update_id=680,
        command="start",
        chat_type="private",
        chat_id=1,
        user_id=1,
    )
    session = RecordingSession(pending_updates=[update], block_send=True)
    database, _, _, session, inbox, metrics, loop = await _build_loop(
        migrated_database,
        session=session,
        shutdown_handler_timeout=0.2,
    )
    task = asyncio.create_task(loop.run())
    try:
        await asyncio.wait_for(session.send_started.wait(), timeout=3)
        loop.request_stop()
        await asyncio.wait_for(task, timeout=3)
        assert task.done()
        counters = metrics.snapshot()["counters"]
        assert counters["shutdown_handler_timeouts_total"] == 1
        item = await inbox.get(680)
        assert item is not None
        assert item.status == "pending"
        assert item.attempts == 1
    finally:
        session.release_send.set()
        if not task.done():
            loop.request_stop()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        await database.close()


@pytest.mark.integration
async def test_requested_stop_records_handler_timeout_error(
    migrated_database: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    update = make_command_update(
        update_id=685,
        command="start",
        chat_type="private",
        chat_id=1,
        user_id=1,
    )
    session = RecordingSession(pending_updates=[update])
    database, _, _, _, inbox, _, loop = await _build_loop(
        migrated_database,
        session=session,
        shutdown_handler_timeout=2.0,
    )
    started = asyncio.Event()
    release = asyncio.Event()

    async def failing_feed_update(bot, fed_update):
        del bot, fed_update
        started.set()
        await release.wait()
        raise TimeoutError("handler timeout")

    monkeypatch.setattr(loop._dispatcher, "feed_update", failing_feed_update)
    task = asyncio.create_task(loop.run())
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        loop.request_stop()
        release.set()
        await asyncio.wait_for(task, timeout=3)
        item = await inbox.get(685)
        assert item is not None
        assert item.status == "pending"
        assert item.attempts == 1
    finally:
        release.set()
        if not task.done():
            loop.request_stop()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        await database.close()


@pytest.mark.integration
async def test_polling_recovers_pending_inbox_after_restart(
    migrated_database: str,
) -> None:
    update = make_command_update(
        update_id=700,
        command="game",
        chat_type="supergroup",
        chat_id=CHAT_ID,
        user_id=1,
        first_name="Alice",
        message_thread_id=THREAD_ID,
    )
    session = RecordingSession()
    database, repository, _, session, inbox, _, loop = await _build_loop(
        migrated_database,
        session=session,
    )
    await inbox.enqueue(700, update.model_dump(mode="json"))
    task = asyncio.create_task(loop.run())
    try:
        await _wait_for(lambda: _inbox_processed(inbox, 700))
        await _wait_for(lambda: _get_updates_count(session, minimum=1))
        gets = [item for item in session.requests if isinstance(item, GetUpdates)]
        assert gets[0].offset is None
        assert await repository.get("game-1") is not None
    finally:
        loop.request_stop()
        await asyncio.wait_for(task, timeout=5)
        await database.close()


@pytest.mark.integration
@pytest.mark.integration
async def test_polling_preserves_pending_telegram_updates_below_persisted_inbox(
    migrated_database: str,
) -> None:
    lower = make_command_update(
        update_id=710,
        command="ping",
        chat_type="private",
        chat_id=1,
        user_id=1,
    )
    higher = make_command_update(
        update_id=711,
        command="start",
        chat_type="private",
        chat_id=1,
        user_id=1,
    )
    session = RecordingSession(pending_updates=[lower])
    database, _, _, _, inbox, _, loop = await _build_loop(
        migrated_database,
        session=session,
    )
    await inbox.enqueue(711, higher.model_dump(mode="json"))
    task = asyncio.create_task(loop.run())
    try:
        await _wait_for(lambda: _inbox_processed(inbox, 710))
        await _wait_for(lambda: _inbox_processed(inbox, 711))
        gets = [item for item in session.requests if isinstance(item, GetUpdates)]
        assert gets
        assert gets[0].offset is None
    finally:
        loop.request_stop()
        await asyncio.wait_for(task, timeout=5)
        await database.close()


async def test_polling_handles_get_updates_rate_limit(
    migrated_database: str,
) -> None:
    update = make_command_update(
        update_id=800,
        command="start",
        chat_type="private",
        chat_id=1,
        user_id=1,
    )
    session = RecordingSession(pending_updates=[update])
    session.get_updates_failures.extend(
        [
            TelegramNetworkError(
                method=SendMessage(chat_id=1, text="timeout"),
                message="Timeout while polling",
            ),
            TelegramRetryAfter(
                method=SendMessage(chat_id=1, text="retry"),
                message="Too Many Requests",
                retry_after=0,
            ),
        ]
    )
    database, _, _, _, inbox, metrics, loop = await _build_loop(
        migrated_database,
        session=session,
    )
    task = asyncio.create_task(loop.run())
    try:
        await _wait_for(lambda: _inbox_processed(inbox, 800))
        counters = metrics.snapshot()["counters"]
        assert counters["telegram_429_total"] == 1
        assert counters["telegram_api_errors_total"] == 1
    finally:
        loop.request_stop()
        await asyncio.wait_for(task, timeout=5)
        await database.close()


@pytest.mark.integration
async def test_polling_handles_database_error_and_recovers(
    migrated_database: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    update = make_command_update(
        update_id=900,
        command="start",
        chat_type="private",
        chat_id=1,
        user_id=1,
    )
    session = RecordingSession(pending_updates=[update])
    database, _, _, _, inbox, metrics, loop = await _build_loop(
        migrated_database,
        session=session,
    )

    original = inbox.list_pending
    calls = 0

    async def flaky_list_pending(limit: int = 100) -> list:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("database temporarily unavailable")
        return await original(limit)

    monkeypatch.setattr(inbox, "list_pending", flaky_list_pending)
    task = asyncio.create_task(loop.run())
    try:
        await _wait_for(lambda: _inbox_processed(inbox, 900))
        counters = metrics.snapshot()["counters"]
        assert counters["database_errors_total"] == 1
        assert counters["database_reconnected_total"] == 1
    finally:
        loop.request_stop()
        await asyncio.wait_for(task, timeout=5)
        await database.close()


@pytest.mark.integration
async def test_polling_records_vote_acceptance_latency_metric(
    migrated_database: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    caplog.set_level(logging.INFO, logger="rps_bot.telegram.handlers.game")
    session = RecordingSession()
    database, repository, service, session, inbox, metrics, loop = await _build_loop(
        migrated_database,
        session=session,
    )
    await service.create_group_game(
        chat_id=CHAT_ID,
        thread_id=THREAD_ID,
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
    update = make_callback_update(
        update_id=950,
        data=encode_game_callback(ACTION_VOTE, "game-1", f"1.{Sign.ROCK.value}"),
        first_name="Alice",
        user_id=1,
        chat_id=CHAT_ID,
        chat_type="supergroup",
        message_id=777,
        message_thread_id=THREAD_ID,
    )
    await inbox.enqueue(950, update.model_dump(mode="json"))
    task = asyncio.create_task(loop.run())
    try:
        await _wait_for(lambda: _inbox_processed(inbox, 950))
        histogram = metrics.snapshot()["histograms"]["vote_acceptance_latency_seconds"]
        assert histogram["count"] == 1
        record = await repository.get("game-1")
        assert record is not None
        assert record.game.current_round is not None
        choice = record.game.current_round.choice_for(1)
        assert choice is not None
        assert choice.sign is Sign.ROCK
        action_records = [
            item
            for item in caplog.records
            if getattr(item, "event_type", None) == "game_action_accepted"
        ]
        assert action_records
        action_record = action_records[-1]
        assert action_record.action == "v"  # type: ignore[attr-defined]
        assert action_record.update_id == 950  # type: ignore[attr-defined]
        assert "rock" not in caplog.text.lower()
    finally:
        loop.request_stop()
        await asyncio.wait_for(task, timeout=5)
        await database.close()


@pytest.mark.integration
async def test_repository_create_marks_inbox_processed_atomically(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        inbox = InboxRepository(database.pool)
        await inbox.enqueue(700, {"action": "create"})
        first = make_lobby_record(
            game_id="game-1",
            players=(1,),
            public_code="A1B2",
        )
        created = await repository.create(first, inbox_update_id=700)
        assert created == first
        item = await inbox.get(700)
        assert item is not None
        assert item.status == "processed"

        with pytest.raises(InboxUpdateAlreadyProcessed):
            await repository.create(
                make_lobby_record(
                    game_id="game-2",
                    players=(1,),
                    public_code="C3D4",
                ),
                inbox_update_id=700,
            )
        assert await repository.get("game-2") is None

        with pytest.raises(InboxUpdateNotFound):
            await repository.create(
                make_lobby_record(
                    game_id="game-3",
                    players=(1,),
                    public_code="E5F6",
                ),
                inbox_update_id=999,
            )
        assert await repository.get("game-3") is None
    finally:
        await database.close()


@pytest.mark.integration
async def test_inbox_batch_failure_and_retention_cleanup(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        del repository
        inbox = InboxRepository(database.pool)
        inserted = await inbox.enqueue_batch([(1, {"x": 1}), (1, {"x": 2}), (2, {"x": 3})])
        assert inserted == 2
        assert await inbox.record_failure(1, max_attempts=2) == ("pending", 1)
        assert await inbox.record_failure(1, max_attempts=2) == ("failed", 2)
        assert await inbox.record_failure(1, max_attempts=2) == ("failed", 2)
        await inbox.enqueue(3, {"x": 4})
        await inbox.mark_processed(3)
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE inbox SET received_at = clock_timestamp() - interval '2 hours', "
                "processed_at = clock_timestamp() - interval '2 hours' "
                "WHERE update_id = 3"
            )
            await conn.execute(
                "UPDATE inbox SET received_at = clock_timestamp() - interval '2 hours' "
                "WHERE update_id = 2"
            )
        removed = await inbox.cleanup_finished(3600)
        assert removed == 1
        assert await inbox.get(1) is not None
        assert await inbox.get(2) is not None
        assert await inbox.get(3) is None
    finally:
        await database.close()
