from __future__ import annotations

import asyncio
import logging
import signal
import sys
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode

from rps_bot.application.game_service import GameService
from rps_bot.config import ConfigurationError, Settings, load_settings
from rps_bot.infrastructure.database import Database
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.task_repository import InboxRepository, OutboxRepository
from rps_bot.logging_config import configure_logging
from rps_bot.observability import MetricsRegistry, log_event
from rps_bot.telegram.game_delivery import GameCardPublisher
from rps_bot.telegram.game_worker import GameDeadlineWorker
from rps_bot.telegram.polling import DurablePollingLoop
from rps_bot.telegram.rate_limits import RateLimiter
from rps_bot.telegram.router import create_dispatcher

logger = logging.getLogger(__name__)

SHUTDOWN_HANDLER_TIMEOUT_SECONDS = 20.0


async def _stop_polling_gracefully(
    polling_loop: DurablePollingLoop,
    polling_task: asyncio.Task[None],
) -> None:
    polling_loop.request_stop()
    if not polling_task.done():
        polling_task.cancel()
    with suppress(Exception, asyncio.CancelledError):
        await polling_task


async def run_application(
    settings: Settings,
    *,
    session: BaseSession | None = None,
    database: Database | None = None,
    handle_signals: bool = True,
) -> None:
    bot = Bot(
        token=settings.bot_token.get_secret_value(),
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dispatcher: Dispatcher = create_dispatcher()
    worker_task: asyncio.Task[None] | None = None

    try:
        if database is None:
            database = await Database.connect(settings)

        metrics = MetricsRegistry()
        game_service = GameService(
            GameRepository(database.pool),
            max_players=settings.max_game_players,
            inactivity_timeout_seconds=settings.unlimited_game_idle_timeout_seconds,
            creating_timeout_seconds=settings.creating_card_timeout_seconds,
        )
        inbox_repository = InboxRepository(database.pool)
        outbox_repository = OutboxRepository(database.pool)
        publisher = GameCardPublisher(
            bot,
            game_service,
            outbox_repository,
            metrics=metrics,
            max_backoff_seconds=settings.outbox_max_backoff_seconds,
        )
        rate_limiter = RateLimiter(
            game_create_limit=settings.game_create_rate_limit_count,
            game_create_window_seconds=settings.game_create_rate_limit_window_seconds,
            invalid_request_limit=settings.invalid_request_rate_limit_count,
            invalid_request_window_seconds=settings.invalid_request_rate_limit_window_seconds,
        )
        dispatcher["game_service"] = game_service
        dispatcher["game_publisher"] = publisher
        dispatcher["metrics"] = metrics
        dispatcher["rate_limiter"] = rate_limiter
        worker = GameDeadlineWorker(
            game_service,
            publisher,
            interval_seconds=settings.game_worker_interval_seconds,
            metrics=metrics,
            inbox_retention_seconds=settings.inbox_retention_seconds,
        )
        worker_task = asyncio.create_task(worker.run())
        polling_loop = DurablePollingLoop(
            bot,
            dispatcher,
            inbox_repository,
            metrics,
            polling_timeout_seconds=settings.polling_timeout_seconds,
            error_backoff_seconds=settings.polling_error_backoff_seconds,
            inbox_retry_delay_seconds=settings.inbox_retry_delay_seconds,
            inbox_max_attempts=settings.inbox_max_attempts,
            shutdown_handler_timeout_seconds=SHUTDOWN_HANDLER_TIMEOUT_SECONDS,
        )
        if handle_signals:
            event_loop = asyncio.get_running_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                with suppress(NotImplementedError, RuntimeError):
                    event_loop.add_signal_handler(sig, polling_loop.request_stop)

        log_event(
            logger,
            logging.INFO,
            "application_starting",
            f"Starting Telegram long polling (timeout={settings.polling_timeout_seconds} seconds)",
            status="starting",
            polling_timeout_seconds=settings.polling_timeout_seconds,
        )
        polling_task = asyncio.create_task(polling_loop.run())
        try:
            await asyncio.shield(polling_task)
        except asyncio.CancelledError:
            log_event(
                logger,
                logging.INFO,
                "shutdown_requested",
                "Shutdown requested; stopping Telegram polling",
                status="stopping",
            )
            stop_task = asyncio.create_task(_stop_polling_gracefully(polling_loop, polling_task))
            while True:
                try:
                    await asyncio.shield(stop_task)
                    break
                except asyncio.CancelledError:
                    continue
            raise
    finally:
        logger.info("Stopping application")
        try:
            if worker_task is not None:
                worker_task.cancel()
                with suppress(asyncio.CancelledError):
                    await worker_task
            if database is not None:
                await database.close()
        finally:
            await bot.session.close()
            logger.info("Application stopped")


def main() -> None:
    try:
        settings = load_settings()
    except ConfigurationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        raise SystemExit(1) from None

    configure_logging(settings.log_level, settings.secret_values)

    try:
        asyncio.run(run_application(settings))
    except KeyboardInterrupt:
        logger.info("Application interrupted by user")
    except Exception:
        logger.exception("Application failed")
        raise SystemExit(1) from None
