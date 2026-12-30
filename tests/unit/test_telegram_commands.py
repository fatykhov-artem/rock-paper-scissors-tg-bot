from __future__ import annotations

import pytest
from aiogram.methods import AnswerCallbackQuery, EditMessageText, GetMe, SendMessage
from aiogram.types import Update

from rps_bot.telegram.router import create_dispatcher
from tests.support.telegram import (
    TEST_CHAT_ID,
    create_test_bot_and_dispatcher,
    make_callback_update,
    make_command_update,
)

COMMAND_EXPECTATIONS = {
    "start": ("Камень, ножницы, бумага", True),
    "help": ("Справка", False),
    "ping": ("Pong", True),
}


@pytest.mark.parametrize("command", ["start", "help", "ping"])
@pytest.mark.parametrize(
    ("chat_type", "chat_id"),
    [
        ("private", TEST_CHAT_ID),
        ("group", -1001),
        ("supergroup", -1001234567890),
    ],
)
async def test_command_works_in_all_supported_chats(
    command: str, chat_type: str, chat_id: int
) -> None:
    bot, dispatcher, session = create_test_bot_and_dispatcher()
    update = make_command_update(
        update_id=1,
        command=command,
        chat_type=chat_type,
        chat_id=chat_id,
    )
    bound_update = Update.model_validate(update.model_dump(), context={"bot": bot})

    await dispatcher.feed_update(bot, bound_update)

    assert len(session.requests) == 1
    request = session.requests[0]
    assert isinstance(request, SendMessage)
    assert request.chat_id == chat_id
    assert request.parse_mode == "HTML"
    expected_title, expects_keyboard = COMMAND_EXPECTATIONS[command]
    assert expected_title in (request.text or "")
    if expects_keyboard:
        assert request.reply_markup is not None
        button = request.reply_markup.inline_keyboard[0][0]
        assert button.callback_data == "ping:check"
        assert button.text == "Проверить связь"
    else:
        assert request.reply_markup is None


async def test_start_escapes_user_name_and_welcomes_user() -> None:
    bot, dispatcher, session = create_test_bot_and_dispatcher()
    update = make_command_update(
        update_id=2,
        command="start",
        chat_type="private",
        chat_id=TEST_CHAT_ID,
        first_name="<script>alert(1)</script>",
        last_name=None,
    )

    await dispatcher.feed_update(
        bot, Update.model_validate(update.model_dump(), context={"bot": bot})
    )

    request = session.requests[0]
    assert isinstance(request, SendMessage)
    assert "<script>" not in (request.text or "")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in (request.text or "")


async def test_ping_callback_edits_message_and_answers_personally() -> None:
    bot, dispatcher, session = create_test_bot_and_dispatcher()
    update = make_callback_update(
        first_name="<Alice>",
        last_name=None,
    )

    await dispatcher.feed_update(
        bot, Update.model_validate(update.model_dump(), context={"bot": bot})
    )

    assert len(session.requests) == 2
    edit_request, answer_request = session.requests
    assert isinstance(edit_request, EditMessageText)
    assert edit_request.message_id == 777
    assert edit_request.parse_mode == "HTML"
    assert edit_request.reply_markup is None
    assert "&lt;Alice&gt;" in (edit_request.text or "")
    assert "<Alice>" not in (edit_request.text or "")

    assert isinstance(answer_request, AnswerCallbackQuery)
    assert answer_request.callback_query_id == "callback-1"
    assert answer_request.text == "Проверка пройдена"


async def test_non_command_group_message_gets_no_response() -> None:
    bot, dispatcher, session = create_test_bot_and_dispatcher()
    update = make_command_update(
        update_id=3,
        command="",
        chat_type="group",
        chat_id=-1001,
        text="ordinary group chatter",
        with_command_entity=False,
    )

    await dispatcher.feed_update(
        bot, Update.model_validate(update.model_dump(), context={"bot": bot})
    )

    assert session.requests == []


async def test_group_command_mention_is_handled() -> None:
    bot, dispatcher, session = create_test_bot_and_dispatcher()
    update = make_command_update(
        update_id=4,
        command="start",
        chat_type="group",
        chat_id=-1001,
        text="/start@test_bot",
    )

    await dispatcher.feed_update(
        bot, Update.model_validate(update.model_dump(), context={"bot": bot})
    )

    assert any(isinstance(request, GetMe) for request in session.requests)
    assert any(isinstance(request, SendMessage) for request in session.requests)


async def test_group_command_secondary_bot_username_is_handled() -> None:
    bot, dispatcher, session = create_test_bot_and_dispatcher()
    update = make_command_update(
        update_id=5,
        command="start",
        chat_type="supergroup",
        chat_id=-1001234567890,
        text="/start@alt_test_bot",
    )

    await dispatcher.feed_update(
        bot, Update.model_validate(update.model_dump(), context={"bot": bot})
    )

    assert any(isinstance(request, SendMessage) for request in session.requests)


async def test_group_command_for_another_bot_is_ignored() -> None:
    bot, dispatcher, session = create_test_bot_and_dispatcher()
    update = make_command_update(
        update_id=6,
        command="start",
        chat_type="group",
        chat_id=-1001,
        text="/start@other_bot",
    )

    await dispatcher.feed_update(
        bot, Update.model_validate(update.model_dump(), context={"bot": bot})
    )

    assert any(isinstance(request, GetMe) for request in session.requests)
    assert not any(isinstance(request, SendMessage) for request in session.requests)


async def test_callback_without_message_gets_private_unavailable_answer() -> None:
    bot, dispatcher, session = create_test_bot_and_dispatcher()
    update = make_callback_update(include_message=False)

    await dispatcher.feed_update(
        bot, Update.model_validate(update.model_dump(), context={"bot": bot})
    )

    assert len(session.requests) == 1
    answer_request = session.requests[0]
    assert isinstance(answer_request, AnswerCallbackQuery)
    assert answer_request.text == "Сообщение недоступно"
    assert answer_request.show_alert is True


async def test_unknown_callback_is_not_answered_or_edited() -> None:
    bot, dispatcher, session = create_test_bot_and_dispatcher()
    update = make_callback_update(data="unknown:action", update_id=101)

    await dispatcher.feed_update(
        bot, Update.model_validate(update.model_dump(), context={"bot": bot})
    )

    assert session.requests == []


def test_dispatcher_is_configured_with_router_and_error_handler() -> None:
    dispatcher = create_dispatcher()

    assert dispatcher.errors.handlers
    assert any(child.name == "root" for child in dispatcher.sub_routers)
