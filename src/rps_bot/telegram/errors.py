from __future__ import annotations

import logging

from aiogram.exceptions import TelegramNetworkError, TelegramServerError
from aiogram.types import ErrorEvent, Update
from pydantic import ValidationError

from rps_bot.application.update_context import current_update_context
from rps_bot.telegram.error_reporting import create_incident, log_incident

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
    extra_fields: dict[str, object] = {
        "update_id": event.update.update_id,
        "update_type": update_type,
        "status": "failed",
    }
    if isinstance(exception, ValidationError):
        errors = exception.errors(
            include_url=False,
            include_context=False,
            include_input=False,
        )
        extra_fields["validation_errors"] = len(errors)
        if errors:
            extra_fields["first_validation_error"] = str(errors[0]["type"])
            location = errors[0]["loc"]
            if location:
                extra_fields["first_validation_location"] = ".".join(str(part) for part in location)
    incident = create_incident(
        "UNEXPECTED",
        action="update",
        update_id=event.update.update_id,
        status="failed",
        exception=exception,
    )
    log_incident(
        logger,
        incident,
        event_type="update_error",
        extra_fields=extra_fields,
    )
