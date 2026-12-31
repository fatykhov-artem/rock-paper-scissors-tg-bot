from __future__ import annotations

import pytest
from aiogram import Bot, Dispatcher
from aiogram.methods import (
    AnswerCallbackQuery,
    EditMessageText,
    SendMessage,
    TelegramMethod,
)
from aiogram.types import Update

from rps_bot.domain.enums import GameStatus, PlayerStatus, RoundStatus
from rps_bot.domain.errors import DomainError
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.telegram.game_callbacks import (
    ACTION_CANCEL,
    ACTION_CREATE,
    ACTION_JOIN,
    ACTION_LEAVE,
    ACTION_MODE,
    ACTION_SCREEN,
    ACTION_START,
    ACTION_TIME,
    VALUE_LOSE,
    VALUE_TIMEOUT_30,
    VALUE_TIMEOUT_60,
    VALUE_TIMEOUT_UNLIMITED,
    VALUE_WIN,
    encode_game_callback,
    parse_game_callback,
)
from tests.support.game_flow import create_game_test_app, feed_update
from tests.support.telegram import (
    RecordingSession,
    make_callback_update,
    make_command_update,
)

CHAT_ID = -1001234567890
THREAD_ID = 77


class UpdateCounter:
    def __init__(self, start: int = 100) -> None:
        self.value = start

    def next(self) -> int:
        self.value += 1
        return self.value


async def _send_game_command(
    bot: Bot,
    dispatcher: Dispatcher,
    session: RecordingSession,
    counter: UpdateCounter,
    *,
    user_id: int = 1,
    name: str = "Alice",
    chat_id: int = CHAT_ID,
    thread_id: int | None = THREAD_ID,
    chat_type: str = "supergroup",
) -> list[TelegramMethod[object]]:
    before = len(session.requests)
    update = make_command_update(
        update_id=counter.next(),
        command="game",
        chat_type=chat_type,
        chat_id=chat_id,
        user_id=user_id,
        first_name=name,
        last_name=None,
        message_thread_id=thread_id,
    )
    await feed_update(bot, dispatcher, update)
    return session.requests[before:]


async def _click(
    bot: Bot,
    dispatcher: Dispatcher,
    session: RecordingSession,
    counter: UpdateCounter,
    *,
    data: str,
    record: GameRecord | None,
    user_id: int = 1,
    name: str = "User",
    message_id: int | None = None,
    chat_id: int | None = None,
    thread_id: int | None = ...,
) -> list[TelegramMethod[object]]:
    before = len(session.requests)
    update_id = counter.next()
    if record is None:
        target_chat = CHAT_ID if chat_id is None else chat_id
        target_message = 1 if message_id is None else message_id
        target_thread = THREAD_ID if thread_id is ... else thread_id
    else:
        target_chat = record.chat_id if chat_id is None else chat_id
        target_message = record.message_id if message_id is None else message_id
        target_thread = record.thread_id if thread_id is ... else thread_id
    assert target_message is not None
    update: Update = make_callback_update(
        update_id=update_id,
        data=data,
        user_id=user_id,
        first_name=name,
        last_name=None,
        chat_id=target_chat,
        chat_type="supergroup",
        message_id=target_message,
        message_thread_id=target_thread,
        callback_id=f"cb-{update_id}",
    )
    await feed_update(bot, dispatcher, update)
    return session.requests[before:]


def _answer(requests: list[TelegramMethod[object]]) -> AnswerCallbackQuery:
    answers = [item for item in requests if isinstance(item, AnswerCallbackQuery)]
    assert len(answers) == 1
    return answers[0]


def _edits(requests: list[TelegramMethod[object]]) -> list[EditMessageText]:
    edits = [item for item in requests if isinstance(item, EditMessageText)]
    assert len(edits) <= 2
    return edits


def _edit(requests: list[TelegramMethod[object]]) -> EditMessageText | None:
    edits = _edits(requests)
    return edits[-1] if edits else None


def _buttons(markup: object) -> dict[str, str]:
    assert markup is not None
    inline_keyboard = markup.inline_keyboard
    return {
        str(button.callback_data): str(button.text) for row in inline_keyboard for button in row
    }


@pytest.mark.integration
async def test_full_group_creation_lobby_capacity_and_start_flow(
    migrated_database: str,
) -> None:
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=("round-1",) * 4,
    )
    counter = UpdateCounter()
    try:
        requests = await _send_game_command(bot, dispatcher, session, counter)
        assert len(requests) == 1
        initial_send = requests[0]
        assert isinstance(initial_send, SendMessage)
        assert initial_send.chat_id == CHAT_ID
        assert initial_send.message_thread_id == THREAD_ID
        assert initial_send.parse_mode == "HTML"
        buttons = _buttons(initial_send.reply_markup)
        assert "🎮 <b>Новая игра</b>" in (initial_send.text or "")
        assert "<code>#A1B2</code>" in (initial_send.text or "")
        assert encode_game_callback(ACTION_SCREEN, "game-1", "mode") in buttons
        assert encode_game_callback(ACTION_SCREEN, "game-1", "time") in buttons
        assert encode_game_callback(ACTION_CREATE, "game-1") in buttons
        assert encode_game_callback(ACTION_CANCEL, "game-1") in buttons

        record = await repository.get("game-1")
        assert record is not None
        assert record.game.status is GameStatus.CONFIGURING
        assert record.version == 2
        assert record.message_id is not None
        assert record.chat_id == CHAT_ID
        assert record.thread_id == THREAD_ID
        assert record.public_code == "A1B2"
        assert record.game.get_player(1).status is PlayerStatus.JOINED
        assert record.display_names == {1: "Alice"}
        assert record.game.mode.value == "win"
        assert record.game.round_timeout_seconds == 30

        mode_screen = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_SCREEN, "game-1", "mode"),
            record=record,
        )
        assert _answer(mode_screen).text is None
        mode_screen_edit = _edit(mode_screen)
        assert mode_screen_edit is not None
        assert "🎯 <b>Кого ищем?</b>" in (mode_screen_edit.text or "")
        assert parse_button_marker(
            mode_screen_edit.reply_markup,
            ACTION_MODE,
            VALUE_WIN,
        )

        foreign_mode = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_MODE, "game-1", VALUE_LOSE),
            record=record,
            user_id=2,
            name="Bob",
        )
        assert _answer(foreign_mode).text == "Настройки меняет только создатель игры."
        assert _edit(foreign_mode) is None
        assert (await repository.get("game-1")).game.mode.value == "win"

        selected_mode = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_MODE, "game-1", VALUE_LOSE),
            record=record,
        )
        assert _answer(selected_mode).text is None
        mode_edit = _edit(selected_mode)
        assert mode_edit is not None
        assert "🎮 <b>Новая игра</b>" in (mode_edit.text or "")
        assert mode_edit.chat_id == CHAT_ID
        assert mode_edit.message_id == record.message_id
        assert "💀 Режим · Один проигравший ›" in (mode_edit.text or "") or any(
            text == "💀 Режим · Один проигравший ›"
            for text in _buttons(mode_edit.reply_markup).values()
        )

        time_screen = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_SCREEN, "game-1", "time"),
            record=record,
        )
        assert _answer(time_screen).text is None
        time_screen_edit = _edit(time_screen)
        assert time_screen_edit is not None
        assert "⏱ <b>Время на раунд</b>" in (time_screen_edit.text or "")
        assert parse_button_marker(
            time_screen_edit.reply_markup,
            ACTION_TIME,
            VALUE_TIMEOUT_30,
        )

        selected_time = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_TIME, "game-1", VALUE_TIMEOUT_60),
            record=record,
        )
        assert _answer(selected_time).text is None
        time_edit = _edit(selected_time)
        assert time_edit is not None
        assert any(
            text == "⏱ Время · 1 минута ›" for text in _buttons(time_edit.reply_markup).values()
        )

        created_lobby = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_CREATE, "game-1"),
            record=record,
        )
        assert _answer(created_lobby).text is None
        lobby_edit = _edit(created_lobby)
        assert lobby_edit is not None
        assert "🎮 <b>Камень, ножницы, бумага</b>" in (lobby_edit.text or "")
        assert "<code>#A1B2</code>" in (lobby_edit.text or "")
        assert "👥 <b>Игроки 1/3</b>" in (lobby_edit.text or "")
        assert "👑 <b>Alice</b>" in (lobby_edit.text or "")
        lobby_buttons = _buttons(lobby_edit.reply_markup)
        assert "➕ Участвовать" in lobby_buttons.values()
        assert "🚪 Выйти" in lobby_buttons.values()
        assert "▶️ Начать игру" in lobby_buttons.values()
        assert "❌ Отменить игру" in lobby_buttons.values()
        lobby_record = await repository.get("game-1")
        assert lobby_record is not None
        assert lobby_record.version == 5
        assert lobby_record.game.status is GameStatus.LOBBY
        assert lobby_record.game.mode.value == "lose"
        assert lobby_record.game.round_timeout_seconds == 60

        old_mode_callback = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_MODE, "game-1", VALUE_LOSE),
            record=record,
        )
        assert _answer(old_mode_callback).text == ("Настройка уже завершена. Открой карточку игры.")
        assert _edit(old_mode_callback) is None
        assert (await repository.get("game-1")).version == 5

        start_too_early = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_START, "game-1"),
            record=record,
        )
        assert _answer(start_too_early).text == "👥 Позови ещё хотя бы одного игрока"
        assert _edit(start_too_early) is None

        bob_join = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_JOIN, "game-1"),
            record=record,
            user_id=2,
            name="<Bob>",
        )
        assert _answer(bob_join).text == "🎮 Ты в игре!"
        bob_edit = _edit(bob_join)
        assert bob_edit is not None
        assert "👥 <b>Игроки 2/3</b>" in (bob_edit.text or "")
        assert "&lt;Bob&gt;" in (bob_edit.text or "")
        assert "<Bob>" not in (bob_edit.text or "")
        record = await repository.get("game-1")
        assert record is not None
        assert record.version == 6
        assert record.display_names[2] == "<Bob>"

        repeated_join = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_JOIN, "game-1"),
            record=record,
            user_id=2,
            name="<Bob2>",
        )
        assert _answer(repeated_join).text == "Ты уже в игре"
        assert _edit(repeated_join) is None
        repeated_record = await repository.get("game-1")
        assert repeated_record is not None
        assert repeated_record.version == 6
        assert repeated_record.display_names[2] == "<Bob>"

        await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_JOIN, "game-1"),
            record=record,
            user_id=3,
            name="Cara",
        )
        record = await repository.get("game-1")
        assert record is not None and record.version == 7

        full_join = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_JOIN, "game-1"),
            record=record,
            user_id=4,
            name="Dan",
        )
        assert _answer(full_join).text == "Все места заняты. Попробуй позже."
        assert _edit(full_join) is None
        assert (await repository.get("game-1")).version == 7

        bob_leave = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_LEAVE, "game-1"),
            record=record,
            user_id=2,
            name="<Bob>",
        )
        assert _answer(bob_leave).text == "Ты вышел из списка игроков"
        leave_edit = _edit(bob_leave)
        assert leave_edit is not None
        assert "👥 <b>Игроки 2/3</b>" in (leave_edit.text or "")
        assert "Bob" not in (leave_edit.text or "")
        record = await repository.get("game-1")
        assert record is not None and record.version == 8
        assert record.game.get_player(2) is None
        assert 2 not in record.display_names

        await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_JOIN, "game-1"),
            record=record,
            user_id=4,
            name="Dan",
        )
        record = await repository.get("game-1")
        assert record is not None and record.version == 9

        repeated_leave = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_LEAVE, "game-1"),
            record=record,
            user_id=2,
            name="<Bob>",
        )
        assert _answer(repeated_leave).text == "Тебя нет в списке игроков"
        assert _edit(repeated_leave) is None

        foreign_start = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_START, "game-1"),
            record=record,
            user_id=3,
            name="Cara",
        )
        assert _answer(foreign_start).text == "Начать игру может только её создатель."
        assert _edit(foreign_start) is None

        started = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_START, "game-1"),
            record=record,
        )
        assert _answer(started).text is None
        started_edits = _edits(started)
        assert len(started_edits) == 2
        assert "⏳ Готовим раунд 1" in (started_edits[0].text or "")
        started_edit = started_edits[-1]
        assert "🎮 <b>Раунд 1</b> · <code>#A1B2</code>" in (started_edit.text or "")
        assert "🎯 <b>Сделали выбор 0/3</b>" in (started_edit.text or "")
        assert "Камень" not in (started_edit.text or "")
        assert started_edit.reply_markup is not None
        record = await repository.get("game-1")
        assert record is not None
        assert record.version == 11
        assert record.game.status is GameStatus.IN_PROGRESS
        assert record.game.current_round is not None
        assert record.game.current_round.id == "round-1"
        assert record.game.current_round.status is RoundStatus.ACTIVE
        assert record.game.current_round.deadline_at is not None
        assert record.game.current_round.participant_ids == frozenset({1, 3, 4})

        repeated_start = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_START, "game-1"),
            record=record,
        )
        assert _answer(repeated_start).text == "Игра уже началась"
        assert _edit(repeated_start) is None
        record_after_repeat = await repository.get("game-1")
        assert record_after_repeat is not None
        assert record_after_repeat.version == 11
        assert len(record_after_repeat.game.rounds) == 1

        late_join = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_JOIN, "game-1"),
            record=record,
            user_id=2,
            name="<Bob>",
        )
        assert _answer(late_join).text == "Игра уже началась. Присоединяйся к следующей!"
        assert _edit(late_join) is None
        after_late_join = await repository.get("game-1")
        assert after_late_join is not None
        assert after_late_join.version == 11
        assert after_late_join.game.get_player(2) is None

        late_cancel = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_CANCEL, "game-1"),
            record=record,
        )
        assert _answer(late_cancel).text == "Сейчас отменить игру нельзя"
        assert _edit(late_cancel) is None
        assert (await repository.get("game-1")).game.status is GameStatus.IN_PROGRESS

        with pytest.raises(DomainError):
            await service.cancel_prestart_game("game-1", 1)
        final_record = await repository.get("game-1")
        assert final_record is not None
        assert final_record.game.status is GameStatus.IN_PROGRESS
        assert final_record.version == 11
        assert sum(isinstance(item, SendMessage) for item in session.requests) == 1
    finally:
        await database.close()


def parse_button_marker(
    markup: object,
    action: str,
    value: str | None = None,
) -> bool:
    if markup is None:
        return False
    buttons = _buttons(markup)
    for data, text in buttons.items():
        parsed = parse_game_callback(data)
        if parsed and parsed.action == action and parsed.value == value:
            return text.startswith("✅")
    return False


@pytest.mark.integration
async def test_cancel_in_configuration_and_lobby_preserves_other_games(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1", "game-2"),
        public_codes=("A1B2", "C3D4"),
    )
    counter = UpdateCounter()
    try:
        await _send_game_command(bot, dispatcher, session, counter)
        await _send_game_command(bot, dispatcher, session, counter)
        first = await repository.get("game-1")
        second = await repository.get("game-2")
        assert first is not None and second is not None
        assert first.message_id != second.message_id
        assert first.game.status is GameStatus.CONFIGURING
        assert second.game.status is GameStatus.CONFIGURING

        cross_game = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_CANCEL, "game-2"),
            record=first,
        )
        assert _answer(cross_game).text == "⌛ Кнопка устарела. Открой актуальную карточку игры."
        assert _edit(cross_game) is None
        assert (await repository.get("game-2")).game.status is GameStatus.CONFIGURING

        foreign_cancel = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_CANCEL, "game-1"),
            record=first,
            user_id=2,
            name="Bob",
        )
        assert _answer(foreign_cancel).text == "Отменить игру может только её создатель."
        assert _edit(foreign_cancel) is None
        assert (await repository.get("game-1")).game.status is GameStatus.CONFIGURING

        cancelled_config = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_CANCEL, "game-1"),
            record=first,
        )
        assert _answer(cancelled_config).text is None
        cancelled_edit = _edit(cancelled_config)
        assert cancelled_edit is not None
        assert "<b>❌ Игра отменена</b>" in (cancelled_edit.text or "")
        assert cancelled_edit.reply_markup is None
        first_after = await repository.get("game-1")
        assert first_after is not None
        assert first_after.game.status is GameStatus.CANCELLED
        assert first_after.version == 3

        duplicate_cancel = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_CANCEL, "game-1"),
            record=first,
        )
        assert _answer(duplicate_cancel).text == "Игра уже отменена"
        assert not _answer(duplicate_cancel).show_alert
        assert _edit(duplicate_cancel) is None
        assert (await repository.get("game-1")).version == 3

        second_now = await repository.get("game-2")
        assert second_now is not None
        assert second_now.game.status is GameStatus.CONFIGURING
        assert second_now.version == 2

        await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_MODE, "game-2", VALUE_WIN),
            record=second_now,
        )
        await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_TIME, "game-2", VALUE_TIMEOUT_UNLIMITED),
            record=second_now,
        )
        await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_CREATE, "game-2"),
            record=second_now,
        )
        lobby = await repository.get("game-2")
        assert lobby is not None
        assert lobby.game.status is GameStatus.LOBBY

        cancelled_lobby = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_CANCEL, "game-2"),
            record=lobby,
        )
        assert _answer(cancelled_lobby).text is None
        lobby_edit = _edit(cancelled_lobby)
        assert lobby_edit is not None
        assert lobby_edit.reply_markup is None
        assert (await repository.get("game-2")).game.status is GameStatus.CANCELLED
        assert (await repository.get("game-1")).game.status is GameStatus.CANCELLED
        assert sum(isinstance(item, SendMessage) for item in session.requests) == 2
    finally:
        await database.close()


@pytest.mark.integration
async def test_stale_foreign_and_malformed_callbacks_do_not_change_state(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    counter = UpdateCounter()
    try:
        await _send_game_command(bot, dispatcher, session, counter)
        record = await repository.get("game-1")
        assert record is not None
        assert record.message_id is not None

        wrong_message = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_MODE, "game-1", VALUE_WIN),
            record=record,
            message_id=record.message_id + 1,
        )
        stale_text = "⌛ Кнопка устарела. Открой актуальную карточку игры."
        assert _answer(wrong_message).text == stale_text
        assert _edit(wrong_message) is None

        wrong_thread = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_MODE, "game-1", VALUE_WIN),
            record=record,
            thread_id=THREAD_ID + 1,
        )
        assert _answer(wrong_thread).text == stale_text
        assert _edit(wrong_thread) is None

        missing_game = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_JOIN, "missing-game"),
            record=record,
        )
        assert _answer(missing_game).text == "Игра не найдена."
        assert _edit(missing_game) is None

        invalid_text = "Кнопка не работает. Открой карточку игры."
        malformed = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data="g:broken",
            record=record,
        )
        assert _answer(malformed).text == invalid_text
        assert _edit(malformed) is None

        forged_mode = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_MODE, "game-1", "bogus"),
            record=record,
        )
        assert _answer(forged_mode).text == invalid_text
        assert _edit(forged_mode) is None

        forged_time = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_TIME, "game-1", "bogus"),
            record=record,
        )
        assert _answer(forged_time).text == invalid_text
        assert _edit(forged_time) is None

        premature_start = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_START, "game-1"),
            record=record,
        )
        assert _answer(premature_start).text == "Сначала нажми «Создать игру» в настройках."
        assert _edit(premature_start) is None

        unchanged = await repository.get("game-1")
        assert unchanged is not None
        assert unchanged.version == record.version
        assert unchanged.game.status is GameStatus.CONFIGURING
        assert unchanged.game.mode.value == "win"
    finally:
        await database.close()


@pytest.mark.integration
async def test_game_command_in_private_chat_returns_instruction(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
    )
    counter = UpdateCounter()
    try:
        requests = await _send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            chat_id=1001,
            chat_type="private",
            thread_id=None,
        )

        assert len(requests) == 1
        request = requests[0]
        assert isinstance(request, SendMessage)
        assert request.text == "🎮 Добавь меня в группу и отправь там /game"
        assert request.reply_markup is None
        assert await repository.list_unfinished_game_ids() == []
    finally:
        await database.close()
