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
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiohttp import web

from rps_bot.application.game_service import GameService
from rps_bot.application.language_service import LanguageService
from rps_bot.config import ConfigurationError, Settings, load_settings
from rps_bot.infrastructure.database import Database
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.language_repository import LanguageRepository
from rps_bot.infrastructure.task_repository import InboxRepository, OutboxRepository
from rps_bot.logging_config import configure_logging
from rps_bot.observability import MetricsRegistry, error_code, log_event
from rps_bot.telegram.command_menu import setup_bot_commands
from rps_bot.telegram.game_delivery import GameCardPublisher
from rps_bot.telegram.game_worker import GameDeadlineWorker
from rps_bot.telegram.polling import DurablePollingLoop, DurableWebhookInboxLoop
from rps_bot.telegram.rate_limits import RateLimiter
from rps_bot.telegram.router import create_dispatcher
from rps_bot.telegram.webhook import (
    WEBHOOK_ALLOWED_UPDATES,
    build_webhook_app,
    start_webhook_server,
)

logger = logging.getLogger(__name__)

SHUTDOWN_HANDLER_TIMEOUT_SECONDS = 20.0


async def _stop_update_loop_gracefully(
    update_loop: DurablePollingLoop,
    update_task: asyncio.Task[None],
) -> None:
    update_loop.request_stop()
    if not update_task.done():
        update_task.cancel()
    with suppress(Exception, asyncio.CancelledError):
        await update_task


_TRANSIENT_TELEGRAM_ERRORS = (
    TelegramNetworkError,
    TelegramServerError,
)


async def _current_webhook_url(
    bot: Bot,
    *,
    update_mode: str,
    metrics: MetricsRegistry,
    error_backoff_seconds: float,
) -> str:
    while True:
        try:
            info = await bot.get_webhook_info()
        except TelegramRetryAfter as exc:
            metrics.increment("telegram_429_total")
            log_event(
                logger,
                logging.WARNING,
                "webhook_check_rate_limited",
                "Telegram rate limited webhook state check; retrying",
                status="retry",
                update_mode=update_mode,
                retry_after=exc.retry_after,
                error_code=error_code(exc),
            )
            await asyncio.sleep(exc.retry_after)
        except _TRANSIENT_TELEGRAM_ERRORS as exc:
            metrics.increment("telegram_api_errors_total")
            log_event(
                logger,
                logging.ERROR,
                "webhook_check_failed",
                "Failed to inspect Telegram webhook state; retrying",
                status="retry",
                update_mode=update_mode,
                error_code=error_code(exc),
            )
            await asyncio.sleep(error_backoff_seconds)
        except TelegramAPIError as exc:
            log_event(
                logger,
                logging.ERROR,
                "webhook_check_failed",
                "Telegram rejected webhook state check",
                status="error",
                update_mode=update_mode,
                error_code=error_code(exc),
            )
            raise RuntimeError("Telegram rejected webhook state check") from exc
        except Exception as exc:
            log_event(
                logger,
                logging.ERROR,
                "webhook_check_failed",
                "Failed to inspect Telegram webhook state",
                status="error",
                update_mode=update_mode,
                error_code=error_code(exc),
            )
            raise RuntimeError("Unable to inspect Telegram webhook state") from exc
        else:
            return (info.url or "").strip()


async def _ensure_polling_webhook_available(
    settings: Settings,
    bot: Bot,
    metrics: MetricsRegistry,
) -> None:
    current_url = await _current_webhook_url(
        bot,
        update_mode="polling",
        metrics=metrics,
        error_backoff_seconds=settings.polling_error_backoff_seconds,
    )
    if not current_url:
        return
    if settings.webhook_public_url is not None and current_url == settings.webhook_url:
        deleted = False
        while True:
            try:
                deleted = await bot.delete_webhook(drop_pending_updates=False)
            except TelegramRetryAfter as exc:
                metrics.increment("telegram_429_total")
                log_event(
                    logger,
                    logging.WARNING,
                    "webhook_delete_rate_limited",
                    "Telegram rate limited webhook removal; retrying",
                    status="retry",
                    update_mode="polling",
                    retry_after=exc.retry_after,
                    error_code=error_code(exc),
                )
                await asyncio.sleep(exc.retry_after)
            except _TRANSIENT_TELEGRAM_ERRORS as exc:
                metrics.increment("telegram_api_errors_total")
                log_event(
                    logger,
                    logging.ERROR,
                    "webhook_delete_failed",
                    "Failed to remove owned Telegram webhook; retrying",
                    status="retry",
                    update_mode="polling",
                    error_code=error_code(exc),
                )
                await asyncio.sleep(settings.polling_error_backoff_seconds)
            except TelegramAPIError as exc:
                log_event(
                    logger,
                    logging.ERROR,
                    "webhook_delete_failed",
                    "Telegram rejected webhook removal for polling",
                    status="error",
                    update_mode="polling",
                    error_code=error_code(exc),
                )
                raise RuntimeError("Telegram rejected webhook removal for polling") from exc
            except Exception as exc:
                log_event(
                    logger,
                    logging.ERROR,
                    "webhook_delete_failed",
                    "Failed to remove webhook for polling",
                    status="error",
                    update_mode="polling",
                    error_code=error_code(exc),
                )
                raise RuntimeError("Unable to remove webhook for polling") from exc
            else:
                break
        if not deleted:
            raise RuntimeError("Telegram rejected webhook removal for polling")
        log_event(
            logger,
            logging.INFO,
            "webhook_removed_for_polling",
            "Removed webhook owned by this environment before enabling polling",
            status="ok",
            update_mode="polling",
            webhook_path=settings.webhook_path,
        )
        return
    log_event(
        logger,
        logging.ERROR,
        "polling_webhook_conflict",
        "A different Telegram webhook is configured; polling was not started",
        status="blocked",
        update_mode="polling",
    )
    raise RuntimeError(
        "Telegram webhook is configured for another environment; refusing to delete it"
    )


async def _ensure_webhook_registration_allowed(
    settings: Settings,
    bot: Bot,
    metrics: MetricsRegistry,
) -> None:
    current_url = await _current_webhook_url(
        bot,
        update_mode="webhook",
        metrics=metrics,
        error_backoff_seconds=settings.polling_error_backoff_seconds,
    )
    if not current_url or current_url == settings.webhook_url:
        return
    if not settings.webhook_replace_existing:
        log_event(
            logger,
            logging.ERROR,
            "webhook_conflict",
            "A different Telegram webhook is configured; refusing to replace it",
            status="blocked",
            update_mode="webhook",
        )
        raise RuntimeError(
            "Telegram webhook belongs to another environment; refusing to replace it"
        )
    log_event(
        logger,
        logging.WARNING,
        "webhook_replacement_approved_by_config",
        "Replacing Telegram webhook because WEBHOOK_REPLACE_EXISTING is enabled",
        status="replace",
        update_mode="webhook",
    )


async def _run_polling_mode(
    settings: Settings,
    bot: Bot,
    dispatcher: Dispatcher,
    inbox_repository: InboxRepository,
    metrics: MetricsRegistry,
    *,
    handle_signals: bool,
) -> None:
    await _ensure_polling_webhook_available(settings, bot, metrics)
    polling_loop = DurablePollingLoop(
        bot,
        dispatcher,
        inbox_repository,
        metrics,
        polling_timeout_seconds=settings.polling_timeout_seconds,
        error_backoff_seconds=settings.polling_error_backoff_seconds,
        inbox_retry_delay_seconds=settings.inbox_retry_delay_seconds,
        inbox_max_attempts=settings.inbox_max_attempts,
        limit=settings.polling_limit,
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
        update_mode="polling",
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
            update_mode="polling",
        )
        stop_task = asyncio.create_task(_stop_update_loop_gracefully(polling_loop, polling_task))
        while True:
            try:
                await asyncio.shield(stop_task)
                break
            except asyncio.CancelledError:
                continue
        raise


async def _run_webhook_mode(
    settings: Settings,
    bot: Bot,
    dispatcher: Dispatcher,
    inbox_repository: InboxRepository,
    metrics: MetricsRegistry,
    *,
    handle_signals: bool,
) -> None:
    if settings.webhook_secret_token is None:
        raise ConfigurationError("Invalid or missing settings: webhook_secret_token")
    await _ensure_webhook_registration_allowed(settings, bot, metrics)
    secret_token = settings.webhook_secret_token.get_secret_value()
    webhook_processor = DurableWebhookInboxLoop(
        bot,
        dispatcher,
        inbox_repository,
        metrics,
        error_backoff_seconds=settings.polling_error_backoff_seconds,
        inbox_retry_delay_seconds=settings.inbox_retry_delay_seconds,
        inbox_max_attempts=settings.inbox_max_attempts,
        limit=settings.polling_limit,
        shutdown_handler_timeout_seconds=SHUTDOWN_HANDLER_TIMEOUT_SECONDS,
    )
    webhook_app = build_webhook_app(
        bot=bot,
        inbox=inbox_repository,
        metrics=metrics,
        processor=webhook_processor,
        secret_token=secret_token,
        webhook_path=settings.webhook_path,
    )
    runner: web.AppRunner | None = None
    processor_task: asyncio.Task[None] | None = None
    try:
        runner = await start_webhook_server(
            webhook_app,
            host=settings.webhook_host,
            port=settings.webhook_port,
        )
        if handle_signals:
            event_loop = asyncio.get_running_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                with suppress(NotImplementedError, RuntimeError):
                    event_loop.add_signal_handler(sig, webhook_processor.request_stop)

        processor_task = asyncio.create_task(webhook_processor.run())
        log_event(
            logger,
            logging.INFO,
            "application_starting",
            "Starting Telegram webhook receiver",
            status="starting",
            update_mode="webhook",
            webhook_path=settings.webhook_path,
            webhook_port=settings.webhook_port,
        )
        try:
            configured = await bot.set_webhook(
                url=settings.webhook_url,
                secret_token=secret_token,
                allowed_updates=list(WEBHOOK_ALLOWED_UPDATES),
                drop_pending_updates=False,
            )
        except Exception as exc:
            log_event(
                logger,
                logging.ERROR,
                "webhook_setup_failed",
                "Failed to configure Telegram webhook",
                status="error",
                update_mode="webhook",
                error_code=error_code(exc),
            )
            raise
        if not configured:
            raise RuntimeError("Telegram rejected webhook configuration")
        log_event(
            logger,
            logging.INFO,
            "webhook_configured",
            "Telegram webhook configured",
            status="ok",
            update_mode="webhook",
            webhook_path=settings.webhook_path,
            webhook_port=settings.webhook_port,
        )
        try:
            await asyncio.shield(processor_task)
        except asyncio.CancelledError:
            log_event(
                logger,
                logging.INFO,
                "shutdown_requested",
                "Shutdown requested; stopping Telegram webhook receiver",
                status="stopping",
                update_mode="webhook",
            )
            stop_task = asyncio.create_task(
                _stop_update_loop_gracefully(webhook_processor, processor_task)
            )
            while True:
                try:
                    await asyncio.shield(stop_task)
                    break
                except asyncio.CancelledError:
                    continue
            raise
    finally:
        if processor_task is not None:
            if not processor_task.done():
                webhook_processor.request_stop()
                processor_task.cancel()
            with suppress(Exception, asyncio.CancelledError):
                await processor_task
        if runner is not None:
            await runner.cleanup()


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
        language_service = LanguageService(LanguageRepository(database.pool))
        dispatcher: Dispatcher = create_dispatcher(language_service=language_service)
        inbox_repository = InboxRepository(database.pool)
        outbox_repository = OutboxRepository(database.pool)
        publisher = GameCardPublisher(
            bot,
            game_service,
            outbox_repository,
            metrics=metrics,
            max_backoff_seconds=settings.outbox_max_backoff_seconds,
            language_service=language_service,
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
        dispatcher["max_game_players"] = settings.max_game_players
        await setup_bot_commands(bot)
        worker = GameDeadlineWorker(
            game_service,
            publisher,
            interval_seconds=settings.game_worker_interval_seconds,
            metrics=metrics,
            inbox_retention_seconds=settings.inbox_retention_seconds,
        )
        worker_task = asyncio.create_task(worker.run())
        if settings.telegram_update_mode == "webhook":
            await _run_webhook_mode(
                settings,
                bot,
                dispatcher,
                inbox_repository,
                metrics,
                handle_signals=handle_signals,
            )
        else:
            await _run_polling_mode(
                settings,
                bot,
                dispatcher,
                inbox_repository,
                metrics,
                handle_signals=handle_signals,
            )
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
