from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode

from rps_bot.config import ConfigurationError, Settings, load_settings
from rps_bot.infrastructure.database import Database
from rps_bot.logging_config import configure_logging
from rps_bot.telegram.router import create_dispatcher

logger = logging.getLogger(__name__)

SHUTDOWN_HANDLER_TIMEOUT_SECONDS = 20.0


async def _stop_polling_gracefully(
    dispatcher: Dispatcher,
    polling_task: asyncio.Task[None],
) -> None:
    if not polling_task.done():
        with suppress(RuntimeError):
            await dispatcher.stop_polling()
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

    try:
        if database is None:
            database = await Database.connect(settings)

        logger.info(
            "Starting Telegram long polling (timeout=%d seconds)",
            settings.polling_timeout_seconds,
        )
        polling_task = asyncio.create_task(
            dispatcher.start_polling(
                bot,
                polling_timeout=settings.polling_timeout_seconds,
                handle_signals=handle_signals,
                close_bot_session=False,
                tasks_shutdown_timeout=SHUTDOWN_HANDLER_TIMEOUT_SECONDS,
            )
        )
        try:
            await asyncio.shield(polling_task)
        except asyncio.CancelledError:
            logger.info("Shutdown requested; stopping Telegram polling")
            stop_task = asyncio.create_task(_stop_polling_gracefully(dispatcher, polling_task))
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
