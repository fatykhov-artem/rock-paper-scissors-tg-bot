from __future__ import annotations

import logging
from datetime import UTC, datetime

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.methods import EditMessageReplyMarkup, SendMessage

from rps_bot.domain.enums import GameMode, GameStatus, Sign
from rps_bot.domain.models import create_group_game
from rps_bot.infrastructure.repository_models import StorageError
from rps_bot.telegram.game_callbacks import (
    ACTION_CREATE,
    ACTION_DETAILS,
    ACTION_DETAILS_CLOSE,
    ACTION_MODE,
    ACTION_SCREEN,
    VALUE_WIN,
    encode_game_callback,
)
from rps_bot.telegram.texts import (
    DETAILS_DM_UNAVAILABLE,
    DETAILS_SNAPSHOT_UNAVAILABLE,
)
from rps_bot.telegram.ui_callbacks import (
    UI_ACTION_HELP,
    UI_ACTION_RULES,
    encode_ui_callback,
)
from tests.support.domain import T0, cast_votes, group_active
from tests.support.game_flow import (
    CHAT_ID,
    THREAD_ID,
    UpdateCounter,
    answer_callback,
    click_game_callback,
    create_game_test_app,
    edit_messages,
    send_game_command,
)
from tests.support.language import russian_text
from tests.support.storage import make_record


def _send_messages(requests: list[object]) -> list[SendMessage]:
    return [item for item in requests if isinstance(item, SendMessage)]


@pytest.mark.integration
async def test_start_rules_help_buttons_open_setup_and_help(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    counter = UpdateCounter()
    try:
        start_requests = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="start",
            text="/start",
        )
        group_start = _send_messages(start_requests)[0]
        assert group_start.reply_markup is not None
        create_data = group_start.reply_markup.inline_keyboard[0][0].callback_data
        assert create_data is not None
        assert create_data.startswith("ui:new:")
        rules_data = group_start.reply_markup.inline_keyboard[0][1].callback_data
        assert rules_data == encode_ui_callback(UI_ACTION_RULES)

        created = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=create_data,
            record=None,
            user_id=2,
            name="Bob",
            chat_id=CHAT_ID,
            message_id=session.message_ids[-1],
            thread_id=THREAD_ID,
        )
        assert answer_callback(created).text is None
        record = await repository.get("game-1")
        assert record is not None
        assert record.game.status is GameStatus.CONFIGURING
        assert record.chat_id == CHAT_ID
        assert record.thread_id == THREAD_ID
        assert record.game.initiator_id == 2
        assert record.game.mode is GameMode.WIN
        assert record.game.round_timeout_seconds == 30
        cards = _send_messages(created)
        assert len(cards) == 1
        assert cards[0].chat_id == CHAT_ID
        assert cards[0].message_thread_id == THREAD_ID
        assert "🎮 <b>Новая игра</b>" in (cards[0].text or "")

        rules = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_ui_callback(UI_ACTION_RULES),
            record=None,
            user_id=1,
            name="Alice",
            chat_id=1,
            chat_type="private",
            message_id=501,
            thread_id=None,
        )
        assert answer_callback(rules).text is None
        rules_sends = _send_messages(rules)
        assert len(rules_sends) == 1
        assert rules_sends[0].chat_id == 1
        assert "📖 <b>Как играть</b>" in (rules_sends[0].text or "")
        assert rules_sends[0].reply_markup is not None
        rules_labels = [
            button.text for row in rules_sends[0].reply_markup.inline_keyboard for button in row
        ]
        assert rules_labels == ["➕ Добавить в группу", "❓ Помощь"]

        help_private = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_ui_callback(UI_ACTION_HELP),
            record=None,
            user_id=1,
            name="Alice",
            chat_id=1,
            chat_type="private",
            message_id=502,
            thread_id=None,
        )
        help_sends = _send_messages(help_private)
        assert len(help_sends) == 1
        assert "❓ <b>Как играть в группе</b>" in (help_sends[0].text or "")

        help_group = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_ui_callback(UI_ACTION_HELP),
            record=None,
            user_id=2,
            name="Bob",
            chat_id=CHAT_ID,
            chat_type="supergroup",
            message_id=503,
            thread_id=THREAD_ID,
        )
        assert answer_callback(help_group).text is None
        assert edit_messages(help_group) == []
        group_dm = [
            item for item in help_group if isinstance(item, SendMessage) and item.chat_id == 2
        ]
        assert len(group_dm) == 1
        assert "❓ <b>Как играть в группе</b>" in (group_dm[0].text or "")
        assert group_dm[0].reply_markup is not None
        group_keyboard = [
            button for row in group_dm[0].reply_markup.inline_keyboard for button in row
        ]
        assert group_keyboard[0].text == "🎮 Создать игру"
        assert (group_keyboard[0].callback_data or "").startswith("ui:new:")
        assert group_keyboard[1].text == "📖 Правила"

        rules_group = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_ui_callback(UI_ACTION_RULES),
            record=None,
            user_id=2,
            name="Bob",
            chat_id=CHAT_ID,
            chat_type="supergroup",
            message_id=504,
            thread_id=THREAD_ID,
        )
        assert answer_callback(rules_group).text is None
        group_rules = [
            item
            for item in rules_group
            if isinstance(item, SendMessage) and item.chat_id == CHAT_ID
        ]
        assert len(group_rules) == 1
        assert "📖 <b>Как играть</b>" in (group_rules[0].text or "")
        assert group_rules[0].reply_markup is not None
        group_rules_labels = [
            button.text for row in group_rules[0].reply_markup.inline_keyboard for button in row
        ]
        assert group_rules_labels == ["🎮 Создать игру", "❓ Помощь"]

        session.send_failures.append(
            TelegramForbiddenError(
                method=SendMessage(chat_id=1, text="blocked"),
                message="Forbidden: bot was blocked by the user",
            )
        )
        fallback = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="help",
            text="/help",
            user_id=3,
            name="Cara",
        )
        fallback_sends = _send_messages(fallback)
        public = next(
            item
            for item in fallback_sends
            if item.chat_id == CHAT_ID
            and item.text == "📖 Открой личный чат со мной и отправь /help"
        )
        assert public.reply_markup is not None
        button = public.reply_markup.inline_keyboard[0][0]
        assert button.text == "❓ Открыть бота"
        assert button.url == "https://t.me/test_bot"
    finally:
        await database.close()


@pytest.mark.integration
async def test_repeated_config_selection_returns_to_main_screen(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    counter = UpdateCounter()
    try:
        await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="game",
            text="/game",
        )
        record = await repository.get("game-1")
        assert record is not None
        screen = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_SCREEN, "game-1", "mode"),
            record=record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(screen).text is None
        screen_edit = edit_messages(screen)[-1]
        assert "🎯 <b>Кого ищем?</b>" in (screen_edit.text or "")

        repeated = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_MODE, "game-1", VALUE_WIN),
            record=record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(repeated).text is None
        repeated_edit = edit_messages(repeated)[-1]
        assert "🎮 <b>Новая игра</b>" in (repeated_edit.text or "")
        assert "🏆 Режим · Один победитель ›" in (
            repeated_edit.reply_markup.inline_keyboard[0][0].text or ""
        )
        unchanged = await repository.get("game-1")
        assert unchanged is not None
        assert unchanged.version == record.version

        foreign_screen = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_SCREEN, "game-1", "time"),
            record=record,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(foreign_screen).text == "Настройки меняет только создатель игры."
        assert answer_callback(foreign_screen).show_alert is True
        assert edit_messages(foreign_screen) == []
        after_foreign = await repository.get("game-1")
        assert after_foreign is not None
        assert after_foreign.version == record.version
    finally:
        await database.close()


@pytest.mark.integration
async def test_preparing_round_rejects_surrender_and_allows_creator_stop(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    counter = UpdateCounter()
    try:
        preparing = group_active(players=(1, 2), game_id="game-1", activate=False)
        record = await repository.create(
            make_record(
                preparing,
                public_code="A1B2",
                chat_id=CHAT_ID,
                thread_id=THREAD_ID,
                message_id=777,
                display_names={1: "Alice", 2: "Bob"},
            )
        )
        surrender = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback("s", "game-1", "1"),
            record=record,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(surrender).text == "⏳ Раунд ещё не начался"
        stopped = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback("x", "game-1", "1"),
            record=record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(stopped).text is None
        after = await repository.get("game-1")
        assert after is not None
        assert after.game.status is GameStatus.CANCELLED
    finally:
        await database.close()


@pytest.mark.integration
async def test_legacy_configuration_draft_fills_missing_defaults_on_create(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    counter = UpdateCounter()
    try:
        now = datetime.now(UTC)
        legacy = create_group_game(
            game_id="game-1",
            initiator_id=1,
            max_players=3,
            inactivity_timeout_seconds=86400,
            now=now,
        ).confirm_card(now)
        await repository.create(
            make_record(
                legacy,
                public_code="A1B2",
                chat_id=CHAT_ID,
                thread_id=THREAD_ID,
                message_id=777,
                display_names={1: "Alice"},
            )
        )
        record = await repository.get("game-1")
        assert record is not None
        clicked = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_CREATE, "game-1"),
            record=record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(clicked).text is None
        lobby = await repository.get("game-1")
        assert lobby is not None
        assert lobby.game.status is GameStatus.LOBBY
        assert lobby.game.mode is GameMode.WIN
        assert lobby.game.round_timeout_seconds == 30
    finally:
        await database.close()


@pytest.mark.integration
async def test_personal_details_navigation_does_not_change_game_state(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=20,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=("round-1",),
    )
    counter = UpdateCounter()
    try:
        active = group_active(players=tuple(range(1, 12)), max_players=20, game_id="game-1")
        record = await repository.create(
            make_record(
                active,
                public_code="A1B2",
                chat_id=CHAT_ID,
                thread_id=THREAD_ID,
                message_id=777,
                display_names={i: f"P{i}" for i in range(1, 12)},
            )
        )
        before = await repository.get("game-1")
        assert before is not None
        deadline = before.game.current_round.deadline_at  # type: ignore[union-attr]

        opened = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_DETAILS, "game-1", "current.1.1"),
            record=record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(opened).text is None
        assert edit_messages(opened) == []
        dm_sends = [item for item in opened if isinstance(item, SendMessage) and item.chat_id == 1]
        assert len(dm_sends) == 1
        assert "👥 <b>Раунд 1 · 0/11</b>" in (dm_sends[0].text or "")
        dm_message_id = session.message_ids[-1]
        after_open = await repository.get("game-1")
        assert after_open is not None
        assert after_open.version == before.version
        assert after_open.game.current_round is not None
        assert after_open.game.current_round.deadline_at == deadline

        next_page = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_DETAILS, "game-1", "current.1.2"),
            record=None,
            user_id=1,
            name="Alice",
            chat_id=1,
            chat_type="private",
            message_id=dm_message_id,
            thread_id=None,
        )
        assert answer_callback(next_page).text is None
        edits = edit_messages(next_page)
        assert len(edits) == 1
        assert edits[0].chat_id == 1
        assert "P11" in (edits[0].text or "")
        assert not any(item.message_id == record.message_id for item in edits)
        after_nav = await repository.get("game-1")
        assert after_nav is not None
        assert after_nav.version == before.version
        assert after_nav.game.current_round is not None
        assert after_nav.game.current_round.deadline_at == deadline

        closed = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_DETAILS_CLOSE, "game-1"),
            record=None,
            user_id=1,
            name="Alice",
            chat_id=1,
            chat_type="private",
            message_id=dm_message_id,
            thread_id=None,
        )
        assert answer_callback(closed).text is None
        assert any(isinstance(item, EditMessageReplyMarkup) for item in closed)
        after_close = await repository.get("game-1")
        assert after_close is not None
        assert after_close.version == before.version

        stale_snapshot = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_DETAILS, "game-1", "round.2.1"),
            record=record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(stale_snapshot).text == russian_text(DETAILS_SNAPSHOT_UNAVAILABLE())

        session.send_failures.append(
            TelegramForbiddenError(
                method=SendMessage(chat_id=1, text="blocked"),
                message="Forbidden: bot was blocked by the user",
            )
        )
        blocked = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_DETAILS, "game-1", "current.1.1"),
            record=record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(blocked).text == russian_text(DETAILS_DM_UNAVAILABLE())
    finally:
        await database.close()


@pytest.mark.integration
async def test_round_and_final_personal_details_pages(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=20,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=("round-1",),
    )
    counter = UpdateCounter()
    try:
        active = group_active(players=tuple(range(1, 12)), max_players=20, game_id="game-1")
        finished = cast_votes(
            active,
            {1: Sign.ROCK} | {i: Sign.SCISSORS for i in range(2, 12)},
            now=T0,
        )
        record = await repository.create(
            make_record(
                finished,
                public_code="A1B2",
                chat_id=CHAT_ID,
                thread_id=THREAD_ID,
                message_id=777,
                display_names={i: f"P{i}" for i in range(1, 12)},
            )
        )
        page = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_DETAILS, "game-1", "round.1.1"),
            record=record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(page).text is None
        dm = [item for item in page if isinstance(item, SendMessage) and item.chat_id == 1]
        assert len(dm) == 1
        text = dm[0].text or ""
        assert "📋 <b>Итоги раунда 1</b>" in text
        assert "<code>#A1B2 · 1/" in text
        assert "<i>Камень бьёт ножницы!</i>" in text
        assert "✊ <b>Камень · победитель</b>" in text
        assert "P1" in text

        final = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_DETAILS, "game-1", "final.0.1"),
            record=record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(final).text is None
        dm_final = [item for item in final if isinstance(item, SendMessage) and item.chat_id == 1]
        assert len(dm_final) == 1
        final_text = dm_final[0].text or ""
        assert "🏁 <b>Итоги игры</b>" in final_text
        assert "📋 <b>Последний раунд · 1</b>" in final_text
    finally:
        await database.close()


@pytest.mark.integration
async def test_definitive_initial_card_failure_uses_one_error_id_and_notifies_user(
    migrated_database: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR, logger="rps_bot.telegram.handlers.game")
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    counter = UpdateCounter()
    try:
        session.send_failures.append(
            TelegramBadRequest(
                method=SendMessage(chat_id=CHAT_ID, text="fail"),
                message="Bad Request: chat not found",
            )
        )
        requests = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="game",
            text="/game",
        )
        assert await repository.get("game-1") is None
        notices = [item for item in requests if isinstance(item, SendMessage) and item.chat_id == 1]
        assert len(notices) == 1
        notice_text = notices[0].text or ""
        assert "⚠️ <b>Игра не создана</b>" in notice_text
        assert "Не удалось подтвердить отправку карточки. Начни новую игру командой /game." in (
            notice_text
        )
        assert "🔎 Код ошибки · <code>RPS-" in notice_text
        error_id = notice_text.split("🔎 Код ошибки · <code>", 1)[1].split("</code>", 1)[0]
        incidents = [
            record
            for record in caplog.records
            if getattr(record, "event_type", None) in {"card.creation_failed", "update_error"}
        ]
        assert len(incidents) == 1
        assert incidents[0].event_type == "card.creation_failed"  # type: ignore[attr-defined]
        assert incidents[0].error_code == "CARD_RENDER"  # type: ignore[attr-defined]
        assert incidents[0].error_id == error_id  # type: ignore[attr-defined]
        assert "chat not found" not in caplog.text
    finally:
        await database.close()


@pytest.mark.integration
async def test_state_save_error_id_links_popup_and_structured_log(
    migrated_database: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR, logger="rps_bot.telegram.handlers.game")
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    counter = UpdateCounter()
    try:
        await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="game",
            text="/game",
        )
        record = await repository.get("game-1")
        assert record is not None

        async def failing_select(*args, **kwargs):
            del args, kwargs
            raise StorageError("database secret detail")

        monkeypatch.setattr(service, "select_mode", failing_select)
        failed = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_MODE, "game-1", VALUE_WIN),
            record=record,
            user_id=1,
            name="Alice",
        )
        answer = answer_callback(failed)
        assert "⚠️ Не удалось подтвердить изменение" in (answer.text or "")
        assert "🔎 RPS-" in (answer.text or "")
        error_id = (answer.text or "").rsplit("🔎 ", 1)[1]
        record_log = caplog.records[-1]
        assert record_log.event_type == "game.action_failed"  # type: ignore[attr-defined]
        assert record_log.error_code == "STATE_SAVE"  # type: ignore[attr-defined]
        assert record_log.error_id == error_id  # type: ignore[attr-defined]
        assert record_log.status == "unknown"  # type: ignore[attr-defined]
        assert record_log.game_code == "A1B2"  # type: ignore[attr-defined]
        assert "database secret detail" not in caplog.text
    finally:
        await database.close()


@pytest.mark.integration
async def test_stop_save_failure_uses_state_save_notice_with_error_id(
    migrated_database: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR, logger="rps_bot.telegram.handlers.game")
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    counter = UpdateCounter()
    try:
        await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="game",
            text="/game",
        )

        async def failing_stop(*args, **kwargs):
            del args, kwargs
            raise StorageError("secret stop error")

        monkeypatch.setattr(service, "stop_game", failing_stop)
        requests = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="stop",
            text="/stop #A1B2",
        )
        notices = [item for item in requests if isinstance(item, SendMessage) and item.chat_id == 1]
        assert len(notices) == 1
        notice = notices[0]
        assert "⚠️ <b>Не удалось подтвердить остановку</b>" in (notice.text or "")
        assert "Проверь, продолжается ли игра." in (notice.text or "")
        assert "🔎 Код ошибки · <code>RPS-" in (notice.text or "")
        error_id = (notice.text or "").split("🔎 Код ошибки · <code>", 1)[1].split("</code>", 1)[0]
        record_log = caplog.records[-1]
        assert record_log.error_id == error_id  # type: ignore[attr-defined]
        assert record_log.error_code == "STATE_SAVE"  # type: ignore[attr-defined]
        assert "secret stop error" not in caplog.text
        unchanged = await repository.get("game-1")
        assert unchanged is not None
        assert unchanged.game.status is GameStatus.CONFIGURING
    finally:
        await database.close()
