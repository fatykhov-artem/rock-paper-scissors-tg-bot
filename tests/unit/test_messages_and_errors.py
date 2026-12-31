from __future__ import annotations

import logging

from aiogram.dispatcher.event.bases import UNHANDLED
from aiogram.types import ErrorEvent, Update, User
from pydantic import ValidationError

from rps_bot.telegram.errors import handle_telegram_error
from rps_bot.telegram.messages import build_ping_callback_text, build_start_private_text
from tests.support.telegram import create_test_bot_and_dispatcher


def test_user_text_is_html_escaped() -> None:
    user = User(
        id=1,
        is_bot=False,
        first_name='<b>"Alice" & O\'Brien</b>',
        last_name="<Admin>",
    )

    text = build_start_private_text(user, 20)
    callback_text = build_ping_callback_text()

    assert '<b>"Alice"' not in text
    assert '&lt;b&gt;"Alice" &amp; O\'Brien&lt;/b&gt;' in text
    assert "&quot;" not in text
    assert "&#x27;" not in text
    assert callback_text == "✅ Button works"
    assert "<Admin>" not in callback_text


async def test_error_handler_logs_structured_incident_without_raw_update(caplog) -> None:
    caplog.set_level(logging.ERROR, logger="rps_bot.telegram.errors")
    update = Update.model_validate(
        {
            "update_id": 900,
            "message": {
                "message_id": 1,
                "date": 1,
                "chat": {"id": 1, "type": "private"},
                "from": {"id": 1, "is_bot": False, "first_name": "Name"},
                "text": "raw user text",
            },
        }
    )
    event = ErrorEvent(update=update, exception=RuntimeError("Telegram failed"))

    await handle_telegram_error(event)

    assert "raw user text" not in caplog.text
    assert "Telegram failed" not in caplog.text
    record = caplog.records[-1]
    assert record.event_type == "update_error"  # type: ignore[attr-defined]
    assert record.update_id == 900  # type: ignore[attr-defined]
    assert record.error_code == "UNEXPECTED"  # type: ignore[attr-defined]
    assert record.exception_type == "RuntimeError"  # type: ignore[attr-defined]
    assert str(record.error_id).startswith("RPS-")  # type: ignore[attr-defined]


async def test_error_handler_accepts_update_without_event_type(caplog) -> None:
    caplog.set_level(logging.ERROR, logger="rps_bot.telegram.errors")
    event = ErrorEvent(update=Update(update_id=901), exception=RuntimeError("boom"))

    await handle_telegram_error(event)

    assert "boom" not in caplog.text
    record = caplog.records[-1]
    assert record.update_id == 901  # type: ignore[attr-defined]
    assert record.update_type == "unknown"  # type: ignore[attr-defined]
    assert record.exception_type == "RuntimeError"  # type: ignore[attr-defined]


async def test_invalid_raw_update_is_logged_without_raw_payload(caplog) -> None:
    caplog.set_level(logging.ERROR, logger="rps_bot.telegram.errors")
    bot, dispatcher, session = create_test_bot_and_dispatcher()

    result = await dispatcher.feed_raw_update(
        bot,
        {"update_id": 902, "message": "raw user text"},
    )

    assert result is UNHANDLED
    assert "raw user text" not in caplog.text
    assert session.requests == []
    record = caplog.records[-1]
    assert record.error_code == "UNEXPECTED"  # type: ignore[attr-defined]
    assert record.exception_type == "ValidationError"  # type: ignore[attr-defined]


def test_error_event_requires_update_and_exception() -> None:
    try:
        ErrorEvent.model_validate({})
    except ValidationError:
        pass
    else:
        raise AssertionError("ErrorEvent should require update and exception")
