from __future__ import annotations

import pytest
from aiogram.methods import AnswerCallbackQuery, EditMessageText, GetMe, SendMessage
from aiogram.types import Update

from rps_bot.telegram.router import create_dispatcher
from tests.support.language import create_memory_language_service
from tests.support.telegram import (
    TEST_CHAT_ID,
    TEST_USER_ID,
    create_test_bot_and_dispatcher,
    make_callback_update,
    make_command_update,
)


def _send_messages(session) -> list[SendMessage]:
    return [item for item in session.requests if isinstance(item, SendMessage)]


def _button_labels(markup) -> list[str]:
    return [button.text for row in markup.inline_keyboard for button in row]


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

    sends = _send_messages(session)
    assert len(sends) == 1
    request = sends[0]
    if command == "help" and chat_type != "private":
        assert request.chat_id == TEST_USER_ID
    else:
        assert request.chat_id == chat_id
    assert request.parse_mode == "HTML"
    assert request.reply_markup is not None
    if command == "ping":
        assert request.text == "🏓 Bot is online"
        button = request.reply_markup.inline_keyboard[0][0]
        assert button.callback_data == "ping:check"
        assert button.text == "Check button"
    elif command == "help":
        assert "❓ <b>How to play in a group</b>" in (request.text or "")
        if chat_type == "private":
            assert _button_labels(request.reply_markup) == [
                "➕ Add to group",
                "📖 Rules",
            ]
        else:
            assert _button_labels(request.reply_markup) == [
                "🎮 Create game",
                "📖 Rules",
            ]
    elif command == "start" and chat_type == "private":
        assert request.text == (
            "🌍 <b>Welcome to Rock Paper Scissors!</b>\n\n"
            "<i>Choose your language to get started.</i>"
        )
        assert _button_labels(request.reply_markup) == [
            "🇬🇧 English",
            "🇷🇺 Русский",
        ]
    else:
        assert "🎮 <b>Rock, Paper, Scissors!</b>" in (request.text or "")
        assert _button_labels(request.reply_markup) == [
            "🎮 Create game",
            "📖 Rules",
        ]


async def test_rules_command_shows_rules_in_both_contexts() -> None:
    for chat_type, chat_id in (("private", TEST_CHAT_ID), ("group", -1001)):
        bot, dispatcher, session = create_test_bot_and_dispatcher()
        update = make_command_update(
            update_id=11,
            command="rules",
            chat_type=chat_type,
            chat_id=chat_id,
        )
        await dispatcher.feed_update(
            bot, Update.model_validate(update.model_dump(), context={"bot": bot})
        )
        sends = _send_messages(session)
        assert len(sends) == 1
        assert "📖 <b>How to play</b>" in (sends[0].text or "")
        assert sends[0].reply_markup is not None
        labels = _button_labels(sends[0].reply_markup)
        if chat_type == "private":
            assert labels == ["➕ Add to group", "❓ Help"]
        else:
            assert labels == ["🎮 Create game", "❓ Help"]


async def test_start_escapes_user_name_and_welcomes_user() -> None:
    language_service, repository = create_memory_language_service()
    repository.users[TEST_USER_ID] = "en"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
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

    sends = _send_messages(session)
    request = sends[0]
    assert isinstance(request, SendMessage)
    assert "<script>" not in (request.text or "")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in (request.text or "")
    assert "Hi, <b>&lt;script&gt;alert(1)&lt;/script&gt;</b> 👋" in (request.text or "")


async def test_ping_callback_edits_message_and_answers_silently() -> None:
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
    assert edit_request.text == "✅ Button works"

    assert isinstance(answer_request, AnswerCallbackQuery)
    assert answer_request.callback_query_id == "callback-1"
    assert answer_request.text is None


async def test_unknown_command_in_private_gets_help_hint() -> None:
    bot, dispatcher, session = create_test_bot_and_dispatcher()
    update = make_command_update(
        update_id=21,
        command="unknown",
        chat_type="private",
        chat_id=TEST_CHAT_ID,
    )

    await dispatcher.feed_update(
        bot, Update.model_validate(update.model_dump(), context={"bot": bot})
    )

    sends = _send_messages(session)
    assert len(sends) == 1
    assert sends[0].text == "I don't know that command. See /help for the command list."


async def test_unknown_command_in_group_requires_explicit_mention() -> None:
    bot, dispatcher, session = create_test_bot_and_dispatcher()
    update = make_command_update(
        update_id=22,
        command="unknown",
        chat_type="group",
        chat_id=-1001,
        text="/unknown@test_bot",
    )

    await dispatcher.feed_update(
        bot, Update.model_validate(update.model_dump(), context={"bot": bot})
    )

    sends = _send_messages(session)
    assert len(sends) == 1
    assert sends[0].chat_id == -1001
    assert sends[0].text == ("I don't know that command. See /help for the command list.")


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
    assert answer_request.text == "The message is no longer available."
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
