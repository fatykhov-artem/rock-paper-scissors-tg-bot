from __future__ import annotations

import logging

from aiogram.dispatcher.event.bases import UNHANDLED
from aiogram.types import ErrorEvent, Update, User
from pydantic import ValidationError

from rps_bot.telegram.errors import handle_telegram_error
from rps_bot.telegram.messages import build_ping_callback_text, build_start_text
from tests.support.telegram import create_test_bot_and_dispatcher


def test_user_text_is_html_escaped() -> None:
    user = User(
        id=1,
        is_bot=False,
        first_name='<b>"Alice" & O\'Brien</b>',
        last_name="<Admin>",
    )

    text = build_start_text(user)
    callback_text = build_ping_callback_text(user)

    assert "<b>" not in text
    assert '&lt;b&gt;"Alice" &amp; O\'Brien&lt;/b&gt;' in text
    assert "&quot;" not in text
    assert "&#x27;" not in text
    assert "<Admin>" not in callback_text
    assert "&lt;Admin&gt;" in callback_text


async def test_error_handler_logs_exception_without_raw_update(caplog) -> None:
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

    assert "Update id=900" in caplog.text
    assert "Telegram failed" in caplog.text
    assert "raw user text" not in caplog.text
    record = caplog.records[-1]
    assert record.event_type == "update_error"  # type: ignore[attr-defined]
    assert record.update_id == 900  # type: ignore[attr-defined]
    assert record.error_code == "RuntimeError"  # type: ignore[attr-defined]


async def test_error_handler_accepts_update_without_event_type(caplog) -> None:
    caplog.set_level(logging.ERROR, logger="rps_bot.telegram.errors")
    event = ErrorEvent(update=Update(update_id=901), exception=RuntimeError("boom"))

    await handle_telegram_error(event)

    assert "Update id=901" in caplog.text
    assert "type=unknown" in caplog.text
    assert "boom" in caplog.text


async def test_invalid_raw_update_is_logged_without_raw_payload(caplog) -> None:
    caplog.set_level(logging.ERROR, logger="rps_bot.telegram.errors")
    bot, dispatcher, session = create_test_bot_and_dispatcher()

    result = await dispatcher.feed_raw_update(
        bot,
        {"update_id": 902, "message": "raw user text"},
    )

    assert result is UNHANDLED
    assert "Update id=902" in caplog.text
    assert "type=unknown" in caplog.text
    assert "ValidationError" in caplog.text
    assert "raw user text" not in caplog.text
    assert session.requests == []


def test_error_event_requires_update_and_exception() -> None:
    try:
        ErrorEvent.model_validate({})
    except ValidationError:
        pass
    else:
        raise AssertionError("ErrorEvent should require update and exception")
