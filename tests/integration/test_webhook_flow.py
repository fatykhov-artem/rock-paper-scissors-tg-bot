from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable

import pytest
from aiohttp.test_utils import TestClient, TestServer

from rps_bot.application.game_service import GameService
from rps_bot.infrastructure.database import Database
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.task_repository import InboxRepository, OutboxRepository
from rps_bot.observability import MetricsRegistry
from rps_bot.telegram.game_delivery import GameCardPublisher
from rps_bot.telegram.polling import DurableWebhookInboxLoop
from rps_bot.telegram.rate_limits import RateLimiter
from rps_bot.telegram.webhook import WEBHOOK_SECRET_HEADER, build_webhook_app
from tests.support.game_flow import CHAT_ID, THREAD_ID, SequenceFactory
from tests.support.storage import connect_repository
from tests.support.telegram import (
    RecordingSession,
    create_test_bot_and_dispatcher,
    make_command_update,
)

WEBHOOK_PATH = "/telegram/webhook"
SECRET = "integration-webhook-secret"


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


async def _build_webhook_app(
    database_url: str,
) -> tuple[
    Database,
    GameRepository,
    InboxRepository,
    MetricsRegistry,
    RecordingSession,
    TestClient,
    DurableWebhookInboxLoop,
]:
    database, repository = await connect_repository(database_url)
    service = GameService(
        repository,
        max_players=3,
        inactivity_timeout_seconds=86400,
        creating_timeout_seconds=60,
        game_id_factory=SequenceFactory(("game-1", "game-2")),
        public_code_factory=SequenceFactory(("A1B2", "C3D4")),
        round_id_factory=SequenceFactory(("round-1", "round-2", "round-3")),
    )
    session = RecordingSession()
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
    processor = DurableWebhookInboxLoop(
        bot,
        dispatcher,
        inbox,
        metrics,
        error_backoff_seconds=0.01,
        inbox_retry_delay_seconds=0.01,
        inbox_max_attempts=3,
        shutdown_handler_timeout_seconds=5,
        idle_poll_interval_seconds=0.01,
    )
    app = build_webhook_app(
        bot=bot,
        inbox=inbox,
        metrics=metrics,
        processor=processor,
        secret_token=SECRET,
        webhook_path=WEBHOOK_PATH,
    )
    client = TestClient(TestServer(app))
    await client.start_server()
    return database, repository, inbox, metrics, session, client, processor


def _game_update(update_id: int = 500) -> dict[str, object]:
    update = make_command_update(
        update_id=update_id,
        command="game",
        chat_type="supergroup",
        chat_id=CHAT_ID,
        user_id=1,
        first_name="Alice",
        message_thread_id=THREAD_ID,
    )
    return update.model_dump(mode="json")


@pytest.mark.integration
async def test_webhook_persists_update_then_processor_reuses_game_flow(
    migrated_database: str,
) -> None:
    database, repository, inbox, metrics, _, client, processor = await _build_webhook_app(
        migrated_database
    )
    processor_task = asyncio.create_task(processor.run())
    try:
        payload = json.dumps(_game_update(500))
        response = await client.post(
            WEBHOOK_PATH,
            data=payload,
            headers={WEBHOOK_SECRET_HEADER: SECRET},
        )
        assert response.status == 200
        assert await inbox.get(500) is not None

        await _wait_for(
            lambda: _ready(
                inbox,
                repository,
                metrics,
                update_id=500,
                game_id="game-1",
            )
        )
        assert (await repository.get("game-1")) is not None
        assert metrics.snapshot()["counters"]["updates_received_total"] == 1
        assert metrics.snapshot()["counters"]["updates_processed_total"] == 1

        duplicate = await client.post(
            WEBHOOK_PATH,
            data=payload,
            headers={WEBHOOK_SECRET_HEADER: SECRET},
        )
        assert duplicate.status == 200
        assert await inbox.get(500) is not None
        await asyncio.sleep(0.05)
        assert (await repository.get("game-1")) is not None
        assert (await repository.get("game-2")) is None
        assert metrics.snapshot()["counters"]["updates_duplicate_total"] == 1
        assert metrics.snapshot()["counters"]["updates_processed_total"] == 1
    finally:
        processor.request_stop()
        await _stop_processor(processor_task)
        await client.close()
        await database.close()


async def _processed(inbox: InboxRepository, update_id: int) -> bool:
    item = await inbox.get(update_id)
    return item is not None and item.status == "processed"


async def _game_exists(repository: GameRepository, game_id: str) -> bool:
    return await repository.get(game_id) is not None


async def _ready(
    inbox: InboxRepository,
    repository: GameRepository,
    metrics: MetricsRegistry,
    *,
    update_id: int,
    game_id: str,
) -> bool:
    return (
        await _processed(inbox, update_id)
        and await _game_exists(repository, game_id)
        and metrics.snapshot()["counters"].get("updates_processed_total", 0) >= 1
    )


async def _stop_processor(task: asyncio.Task[None]) -> None:
    try:
        await asyncio.wait_for(task, timeout=5)
    except TimeoutError:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.integration
async def test_pending_inbox_update_is_processed_after_switching_to_webhook(
    migrated_database: str,
) -> None:
    database, repository, inbox, metrics, _, client, processor = await _build_webhook_app(
        migrated_database
    )
    processor_task: asyncio.Task[None] | None = None
    try:
        await inbox.enqueue(600, _game_update(600))
        processor_task = asyncio.create_task(processor.run())
        await _wait_for(
            lambda: _ready(
                inbox,
                repository,
                metrics,
                update_id=600,
                game_id="game-1",
            )
        )
        assert (await repository.get("game-1")) is not None
        assert await inbox.get(600) is not None
    finally:
        processor.request_stop()
        if processor_task is not None:
            await _stop_processor(processor_task)
        await client.close()
        await database.close()
