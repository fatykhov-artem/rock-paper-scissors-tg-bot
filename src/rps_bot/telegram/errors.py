from __future__ import annotations

import logging

from aiogram.exceptions import TelegramNetworkError, TelegramServerError
from aiogram.types import ErrorEvent, Update
from pydantic import ValidationError

from rps_bot.application.update_context import current_update_context
from rps_bot.observability import error_code

logger = logging.getLogger(__name__)


def is_ambiguous_telegram_error(exc: BaseException) -> bool:
    return isinstance(exc, (TelegramNetworkError, TelegramServerError))


def _update_type(update: Update) -> str:
    try:
        return update.event_type
    except LookupError:
        return "unknown"


async def handle_telegram_error(event: ErrorEvent) -> None:
    exception = event.exception
    update_type = _update_type(event.update)
    context = current_update_context()
    if context is not None and context.update_id == event.update.update_id:
        context.failure = exception
    fields = {
        "event_type": "update_error",
        "update_id": event.update.update_id,
        "update_type": update_type,
        "status": "failed",
        "error_code": error_code(exception),
    }

    if isinstance(exception, ValidationError):
        errors = exception.errors(
            include_url=False,
            include_context=False,
            include_input=False,
        )
        first_type = errors[0]["type"] if errors else "unknown"
        first_location = errors[0]["loc"] if errors else ()
        logger.error(
            "Update id=%s type=%s failed: ValidationError (%d validation errors; first=%s at %s)",
            event.update.update_id,
            update_type,
            len(errors),
            first_type,
            first_location,
            extra=fields,
        )
        return

    logger.error(
        "Update id=%s type=%s failed: %s: %s",
        event.update.update_id,
        update_type,
        type(exception).__name__,
        exception,
        exc_info=(type(exception), exception, exception.__traceback__),
        extra=fields,
    )
