from __future__ import annotations

from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import Update

from tests.support.language import create_memory_language_service
from tests.support.telegram import (
    TEST_CHAT_ID,
    TEST_USER_ID,
    RecordingSession,
    create_test_bot_and_dispatcher,
    make_callback_update,
    make_command_update,
    make_my_chat_member_update,
)

GROUP_CHAT_ID = -1001


def _bind(bot, update: Update) -> Update:
    return Update.model_validate(update.model_dump(), context={"bot": bot})


def _sends(session: RecordingSession) -> list[SendMessage]:
    return [item for item in session.requests if isinstance(item, SendMessage)]


def _edits(session: RecordingSession) -> list[EditMessageText]:
    return [item for item in session.requests if isinstance(item, EditMessageText)]


def _answers(session: RecordingSession) -> list[AnswerCallbackQuery]:
    return [item for item in session.requests if isinstance(item, AnswerCallbackQuery)]


def _button_labels(markup) -> list[str]:
    return [button.text for row in markup.inline_keyboard for button in row]


def _button_data(markup) -> list[str]:
    return [str(button.callback_data) for row in markup.inline_keyboard for button in row]


async def test_first_private_start_asks_for_language() -> None:
    language_service, repository = create_memory_language_service()
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_command_update(
        update_id=1,
        command="start",
        chat_type="private",
        chat_id=TEST_CHAT_ID,
        language_code="ru",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    sends = _sends(session)
    assert len(sends) == 1
    assert sends[0].chat_id == TEST_CHAT_ID
    assert sends[0].text == (
        "🌍 <b>Welcome to Rock Paper Scissors!</b>\n\n<i>Choose your language to get started.</i>"
    )
    assert sends[0].reply_markup is not None
    assert _button_labels(sends[0].reply_markup) == ["🇬🇧 English", "🇷🇺 Русский"]
    assert _button_data(sends[0].reply_markup) == ["lang:onboard:en", "lang:onboard:ru"]
    assert repository.users == {}


async def test_onboarding_callback_saves_language_and_replaces_message() -> None:
    language_service, repository = create_memory_language_service()
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_callback_update(
        update_id=2,
        data="lang:onboard:ru",
        chat_type="private",
        chat_id=TEST_CHAT_ID,
        callback_id="cb-onboard",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    assert repository.users == {TEST_USER_ID: "ru"}
    edits = _edits(session)
    assert len(edits) == 1
    assert edits[0].text is not None
    assert "🎮 <b>Камень, ножницы, бумага!</b>" in edits[0].text
    assert "Выбери язык" not in edits[0].text
    assert edits[0].reply_markup is not None
    assert _button_labels(edits[0].reply_markup) == [
        "➕ Добавить в группу",
        "📖 Правила",
        "❓ Помощь",
    ]
    assert any(
        str(button.url or "").startswith("https://t.me/test_bot")
        for row in edits[0].reply_markup.inline_keyboard
        for button in row
    )
    answers = _answers(session)
    assert len(answers) == 1
    assert answers[0].text is None


async def test_repeated_private_start_skips_language_question() -> None:
    language_service, repository = create_memory_language_service()
    repository.users[TEST_USER_ID] = "ru"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_command_update(
        update_id=3,
        command="start",
        chat_type="private",
        chat_id=TEST_CHAT_ID,
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    sends = _sends(session)
    assert len(sends) == 1
    assert sends[0].text is not None
    assert "🎮 <b>Камень, ножницы, бумага!</b>" in sends[0].text
    assert "Выбери язык" not in sends[0].text
    assert "Привет" in sends[0].text


async def test_client_language_does_not_override_saved_preference() -> None:
    language_service, repository = create_memory_language_service()
    repository.users[TEST_USER_ID] = "en"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_command_update(
        update_id=4,
        command="start",
        chat_type="private",
        chat_id=TEST_CHAT_ID,
        language_code="ru",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    sends = _sends(session)
    assert len(sends) == 1
    assert sends[0].text is not None
    assert "🎮 <b>Rock, Paper, Scissors!</b>" in sends[0].text
    assert "Choose your language" not in sends[0].text


async def test_private_language_menu_marks_current_and_updates_immediately() -> None:
    language_service, repository = create_memory_language_service()
    repository.users[TEST_USER_ID] = "ru"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    command = make_command_update(
        update_id=5,
        command="language",
        chat_type="private",
        chat_id=TEST_CHAT_ID,
    )

    await dispatcher.feed_update(bot, _bind(bot, command))

    menu = _sends(session)[-1]
    assert menu.text == "🌍 <b>Язык</b>\n\n<i>Выбери язык.</i>"
    assert menu.reply_markup is not None
    assert _button_labels(menu.reply_markup) == ["🇬🇧 English", "✅ 🇷🇺 Русский"]

    callback = make_callback_update(
        update_id=6,
        data="lang:menu:en",
        chat_type="private",
        chat_id=TEST_CHAT_ID,
        callback_id="cb-menu",
    )
    before = len(session.requests)
    await dispatcher.feed_update(bot, _bind(bot, callback))

    new_requests = session.requests[before:]
    edits = [item for item in new_requests if isinstance(item, EditMessageText)]
    answers = [item for item in new_requests if isinstance(item, AnswerCallbackQuery)]
    assert repository.users == {TEST_USER_ID: "en"}
    assert len(edits) == 1
    assert edits[0].text == "🌍 <b>Language</b>\n\n<i>Choose your language.</i>"
    assert edits[0].reply_markup is not None
    assert _button_labels(edits[0].reply_markup) == ["✅ 🇬🇧 English", "🇷🇺 Русский"]
    assert len(answers) == 1
    assert answers[0].text == "Language updated."


async def test_group_message_uses_group_language_even_with_user_preference() -> None:
    language_service, repository = create_memory_language_service()
    repository.chats[GROUP_CHAT_ID] = "ru"
    repository.users[TEST_USER_ID] = "en"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_command_update(
        update_id=30,
        command="start",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    sends = _sends(session)
    assert len(sends) == 1
    assert sends[0].chat_id == GROUP_CHAT_ID
    assert "🎮 <b>Камень, ножницы, бумага!</b>" in (sends[0].text or "")
    assert sends[0].reply_markup is not None
    assert "🎮 Создать игру" in _button_labels(sends[0].reply_markup)


async def test_group_help_replies_privately_in_user_language() -> None:
    language_service, repository = create_memory_language_service()
    repository.chats[GROUP_CHAT_ID] = "ru"
    repository.users[TEST_USER_ID] = "en"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_command_update(
        update_id=31,
        command="help",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    sends = _sends(session)
    assert len(sends) == 1
    assert sends[0].chat_id == TEST_USER_ID
    assert "❓ <b>How to play in a group</b>" in (sends[0].text or "")
    assert sends[0].reply_markup is not None
    assert "🎮 Create game" in _button_labels(sends[0].reply_markup)


async def test_group_help_falls_back_to_group_language_when_dm_fails() -> None:
    language_service, repository = create_memory_language_service()
    repository.chats[GROUP_CHAT_ID] = "ru"
    repository.users[TEST_USER_ID] = "en"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    session.send_failures.append(
        TelegramForbiddenError(
            method=SendMessage(chat_id=TEST_USER_ID, text="blocked"),
            message="Forbidden: bot was blocked by the user",
        )
    )
    update = make_command_update(
        update_id=32,
        command="help",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    sends = _sends(session)
    assert [item.chat_id for item in sends] == [TEST_USER_ID, GROUP_CHAT_ID]
    assert sends[1].text == "📖 Открой личный чат со мной и отправь /help"


async def test_group_language_command_requires_admin_and_notifies_privately() -> None:
    language_service, repository = create_memory_language_service()
    repository.users[TEST_USER_ID] = "ru"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_command_update(
        update_id=7,
        command="language",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    sends = _sends(session)
    assert len(sends) == 1
    assert sends[0].chat_id == TEST_USER_ID
    assert sends[0].text == "Менять язык группы могут только администраторы группы."
    assert repository.chats == {}


async def test_group_language_command_for_admin_uses_group_language() -> None:
    language_service, repository = create_memory_language_service()
    repository.chats[GROUP_CHAT_ID] = "ru"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    session.admin_users.add((GROUP_CHAT_ID, TEST_USER_ID))
    update = make_command_update(
        update_id=8,
        command="language",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    sends = _sends(session)
    assert len(sends) == 1
    assert sends[0].chat_id == GROUP_CHAT_ID
    assert sends[0].text == (
        "🌍 <b>Язык группы</b>\n\n<i>Выбери язык для публичных игровых карточек и уведомлений.</i>"
    )
    assert sends[0].reply_markup is not None
    assert _button_labels(sends[0].reply_markup) == ["🇬🇧 English", "✅ 🇷🇺 Русский"]


async def test_group_language_confirmation_requires_admin_at_click_time() -> None:
    language_service, repository = create_memory_language_service()
    repository.chats[GROUP_CHAT_ID] = "ru"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    session.admin_users.add((GROUP_CHAT_ID, TEST_USER_ID))
    update = make_callback_update(
        update_id=9,
        data="lang:menu:en",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
        callback_id="cb-group",
    )
    session.admin_users.clear()

    before = len(session.requests)
    await dispatcher.feed_update(bot, _bind(bot, update))

    new_requests = session.requests[before:]
    answers = [item for item in new_requests if isinstance(item, AnswerCallbackQuery)]
    assert repository.chats == {GROUP_CHAT_ID: "ru"}
    assert not any(isinstance(item, EditMessageText) for item in new_requests)
    assert len(answers) == 1
    assert answers[0].text == "Менять язык группы могут только администраторы группы."


async def test_group_language_confirmation_saves_choice_for_admin() -> None:
    language_service, repository = create_memory_language_service()
    repository.chats[GROUP_CHAT_ID] = "ru"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    session.admin_users.add((GROUP_CHAT_ID, TEST_USER_ID))
    update = make_callback_update(
        update_id=10,
        data="lang:menu:en",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
        callback_id="cb-group-ok",
    )

    before = len(session.requests)
    await dispatcher.feed_update(bot, _bind(bot, update))

    new_requests = session.requests[before:]
    edits = [item for item in new_requests if isinstance(item, EditMessageText)]
    answers = [item for item in new_requests if isinstance(item, AnswerCallbackQuery)]
    assert repository.chats == {GROUP_CHAT_ID: "en"}
    assert len(edits) == 1
    assert edits[0].text == (
        "🌍 <b>Group language</b>\n\n"
        "<i>Choose the language for public game cards and notifications.</i>"
    )
    assert edits[0].reply_markup is not None
    assert _button_labels(edits[0].reply_markup) == ["✅ 🇬🇧 English", "🇷🇺 Русский"]
    assert len(answers) == 1
    assert answers[0].text == "Language updated."


async def test_group_callback_uses_user_language_with_group_fallback() -> None:
    language_service, repository = create_memory_language_service()
    repository.chats[GROUP_CHAT_ID] = "ru"
    repository.users[TEST_USER_ID] = "en"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_callback_update(
        update_id=11,
        data="lang:menu:ru",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
        callback_id="cb-user-lang",
    )

    before = len(session.requests)
    await dispatcher.feed_update(bot, _bind(bot, update))

    new_requests = session.requests[before:]
    answers = [item for item in new_requests if isinstance(item, AnswerCallbackQuery)]
    assert len(answers) == 1
    assert answers[0].text == "Only group administrators can change the group language."


async def test_group_language_callback_falls_back_to_group_language() -> None:
    language_service, repository = create_memory_language_service()
    repository.chats[GROUP_CHAT_ID] = "ru"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_callback_update(
        update_id=12,
        data="lang:menu:en",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
        callback_id="cb-group-fallback",
    )

    before = len(session.requests)
    await dispatcher.feed_update(bot, _bind(bot, update))

    new_requests = session.requests[before:]
    answers = [item for item in new_requests if isinstance(item, AnswerCallbackQuery)]
    assert len(answers) == 1
    assert answers[0].text == "Менять язык группы могут только администраторы группы."


async def test_invalid_language_callback_is_rejected() -> None:
    language_service, repository = create_memory_language_service()
    repository.users[TEST_USER_ID] = "ru"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_callback_update(
        update_id=13,
        data="lang:menu:de",
        chat_type="private",
        chat_id=TEST_CHAT_ID,
        callback_id="cb-invalid",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    answers = _answers(session)
    assert len(answers) == 1
    assert answers[0].text == "Кнопка не работает. Открой карточку игры."
    assert repository.users == {TEST_USER_ID: "ru"}


async def test_onboarding_callback_is_rejected_in_group() -> None:
    language_service, repository = create_memory_language_service()
    repository.chats[GROUP_CHAT_ID] = "ru"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_callback_update(
        update_id=14,
        data="lang:onboard:en",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
        callback_id="cb-group-onboard",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    answers = _answers(session)
    assert len(answers) == 1
    assert answers[0].text == "Сейчас это действие недоступно."
    assert repository.chats == {GROUP_CHAT_ID: "ru"}
    assert repository.users == {}


async def test_my_chat_member_uses_saved_adder_language_first() -> None:
    language_service, repository = create_memory_language_service()
    repository.users[TEST_USER_ID] = "ru"
    bot, dispatcher, _ = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_my_chat_member_update(
        update_id=20,
        chat_id=GROUP_CHAT_ID,
        actor_id=TEST_USER_ID,
        old_status="left",
        new_status="member",
        language_code="en",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    assert repository.chats == {GROUP_CHAT_ID: "ru"}


async def test_my_chat_member_uses_client_language_when_adder_has_no_preference() -> None:
    language_service, repository = create_memory_language_service()
    bot, dispatcher, _ = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_my_chat_member_update(
        update_id=21,
        chat_id=GROUP_CHAT_ID,
        actor_id=TEST_USER_ID,
        old_status="kicked",
        new_status="member",
        language_code="ru-RU",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    assert repository.chats == {GROUP_CHAT_ID: "ru"}


async def test_my_chat_member_falls_back_to_english() -> None:
    language_service, repository = create_memory_language_service()
    bot, dispatcher, _ = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_my_chat_member_update(
        update_id=22,
        chat_id=GROUP_CHAT_ID,
        actor_id=TEST_USER_ID,
        old_status="left",
        new_status="member",
        language_code="de",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    assert repository.chats == {GROUP_CHAT_ID: "en"}


async def test_my_chat_member_does_not_overwrite_existing_language() -> None:
    language_service, repository = create_memory_language_service()
    repository.users[TEST_USER_ID] = "ru"
    repository.chats[GROUP_CHAT_ID] = "en"
    bot, dispatcher, _ = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_my_chat_member_update(
        update_id=23,
        chat_id=GROUP_CHAT_ID,
        actor_id=TEST_USER_ID,
        old_status="left",
        new_status="member",
        language_code="ru",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    assert repository.chats == {GROUP_CHAT_ID: "en"}


async def test_group_rules_callback_uses_group_language() -> None:
    language_service, repository = create_memory_language_service()
    repository.chats[GROUP_CHAT_ID] = "ru"
    repository.users[TEST_USER_ID] = "en"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    dispatcher["game_service"] = object()
    update = make_callback_update(
        update_id=33,
        data="ui:rules",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
        callback_id="cb-rules",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    sends = _sends(session)
    assert len(sends) == 1
    assert sends[0].chat_id == GROUP_CHAT_ID
    assert "📖 <b>Как играть</b>" in (sends[0].text or "")
    assert sends[0].reply_markup is not None
    assert "🎮 Создать игру" in _button_labels(sends[0].reply_markup)


async def test_group_public_callback_falls_back_to_english_without_chat_language() -> None:
    language_service, repository = create_memory_language_service()
    repository.users[TEST_USER_ID] = "ru"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    dispatcher["game_service"] = object()
    update = make_callback_update(
        update_id=36,
        data="ui:rules",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
        callback_id="cb-rules-fallback",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    sends = _sends(session)
    assert len(sends) == 1
    assert sends[0].chat_id == GROUP_CHAT_ID
    assert "📖 <b>How to play</b>" in (sends[0].text or "")
    assert "Как играть" not in (sends[0].text or "")


async def test_group_ping_callback_falls_back_to_english_without_chat_language() -> None:
    language_service, repository = create_memory_language_service()
    repository.users[TEST_USER_ID] = "ru"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_callback_update(
        update_id=37,
        data="ping:check",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
        callback_id="cb-ping-fallback",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    edits = _edits(session)
    assert len(edits) == 1
    assert edits[0].text == "✅ Button works"


async def test_group_help_callback_replies_privately_in_user_language() -> None:
    language_service, repository = create_memory_language_service()
    repository.chats[GROUP_CHAT_ID] = "ru"
    repository.users[TEST_USER_ID] = "en"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    dispatcher["game_service"] = object()
    update = make_callback_update(
        update_id=34,
        data="ui:help",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
        callback_id="cb-help",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    sends = _sends(session)
    assert len(sends) == 1
    assert sends[0].chat_id == TEST_USER_ID
    assert "❓ <b>How to play in a group</b>" in (sends[0].text or "")


async def test_group_ping_callback_edits_public_message_in_group_language() -> None:
    language_service, repository = create_memory_language_service()
    repository.chats[GROUP_CHAT_ID] = "ru"
    repository.users[TEST_USER_ID] = "en"
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    update = make_callback_update(
        update_id=35,
        data="ping:check",
        chat_type="supergroup",
        chat_id=GROUP_CHAT_ID,
        callback_id="cb-ping",
    )

    await dispatcher.feed_update(bot, _bind(bot, update))

    edits = _edits(session)
    assert len(edits) == 1
    assert edits[0].text == "✅ Кнопка работает"


async def test_my_chat_member_ignores_permission_changes_and_private_chats() -> None:
    language_service, repository = create_memory_language_service()
    bot, dispatcher, _ = create_test_bot_and_dispatcher(
        language_service=language_service,
    )
    permission_change = make_my_chat_member_update(
        update_id=24,
        chat_id=GROUP_CHAT_ID,
        actor_id=TEST_USER_ID,
        old_status="member",
        new_status="left",
        language_code="ru",
    )
    private_chat = make_my_chat_member_update(
        update_id=25,
        chat_id=TEST_CHAT_ID,
        chat_type="private",
        actor_id=TEST_USER_ID,
        old_status="left",
        new_status="member",
        language_code="ru",
    )

    await dispatcher.feed_update(bot, _bind(bot, permission_change))
    await dispatcher.feed_update(bot, _bind(bot, private_chat))

    assert repository.chats == {}
