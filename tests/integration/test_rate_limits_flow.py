from __future__ import annotations

import pytest
from aiogram.methods import SendMessage

from rps_bot.domain.enums import GameStatus, Sign
from rps_bot.telegram.game_callbacks import (
    ACTION_MODE,
    ACTION_REMATCH,
    VALUE_WIN,
    encode_game_callback,
)
from rps_bot.telegram.rate_limits import RateLimiter
from rps_bot.telegram.texts import RATE_LIMIT_CREATE_TEXT, RATE_LIMIT_INVALID_TEXT
from tests.support.domain import T0, cast_votes, group_active
from tests.support.game_flow import (
    CHAT_ID,
    THREAD_ID,
    UpdateCounter,
    answer_callback,
    click_game_callback,
    create_game_test_app,
    send_game_command,
)
from tests.support.language import russian_text
from tests.support.storage import make_record


def _limiter(*, create: int = 5, invalid: int = 10) -> RateLimiter:
    return RateLimiter(
        game_create_limit=create,
        game_create_window_seconds=60,
        invalid_request_limit=invalid,
        invalid_request_window_seconds=60,
        clock=lambda: 0.0,
    )


@pytest.mark.integration
async def test_game_creation_rate_limit_is_per_chat_and_user(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1", "game-2", "game-3", "game-4"),
        public_codes=("A1B2", "C3D4", "E5F6", "G7H8"),
        rate_limiter=_limiter(create=2),
    )
    counter = UpdateCounter()
    try:
        await send_game_command(bot, dispatcher, session, counter)
        await send_game_command(bot, dispatcher, session, counter)
        blocked = await send_game_command(bot, dispatcher, session, counter)
        assert any(
            isinstance(item, SendMessage)
            and item.chat_id == 1
            and item.text == russian_text(RATE_LIMIT_CREATE_TEXT())
            for item in blocked
        )
        assert await repository.get("game-3") is None
        group_cards = [
            item
            for item in session.requests
            if isinstance(item, SendMessage) and item.chat_id == CHAT_ID
        ]
        assert len(group_cards) == 2

        await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            user_id=2,
            name="Bob",
        )
        assert await repository.get("game-3") is not None

        await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            chat_id=-100999,
        )
        assert await repository.get("game-4") is not None
    finally:
        await database.close()


@pytest.mark.integration
async def test_duel_and_rematch_share_creation_limit(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1", "game-2", "game-3"),
        public_codes=("A1B2", "C3D4", "E5F6"),
        rate_limiter=_limiter(create=1),
    )
    counter = UpdateCounter()
    try:
        await send_game_command(bot, dispatcher, session, counter)
        assert await repository.get("game-1") is not None
        duel_blocked = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="duel",
            text="/duel",
            reply_to_message_id=500,
            reply_to_user_id=2,
            reply_to_first_name="Bob",
            reply_to_is_bot=False,
        )
        assert any(
            isinstance(item, SendMessage)
            and item.chat_id == 1
            and item.text == russian_text(RATE_LIMIT_CREATE_TEXT())
            for item in duel_blocked
        )
        assert await repository.get("game-2") is None

        old_finished = cast_votes(
            group_active(
                players=(1, 2),
                game_id="old-group",
                round_id="old-round",
                now=T0,
            ),
            {1: Sign.ROCK, 2: Sign.SCISSORS},
            now=T0,
        )
        old_record = await repository.create(
            make_record(
                old_finished,
                public_code="OLD1",
                chat_id=CHAT_ID,
                thread_id=THREAD_ID,
                message_id=777,
                display_names={1: "Alice", 2: "Bob"},
            )
        )
        rematch_blocked = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_REMATCH, "old-group"),
            record=old_record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(rematch_blocked).text == russian_text(RATE_LIMIT_CREATE_TEXT())
        assert await repository.get("game-2") is None
        old_after = await repository.get("old-group")
        assert old_after is not None
        assert old_after.game.status is GameStatus.FINISHED
    finally:
        await database.close()


@pytest.mark.integration
async def test_invalid_callback_rate_limit_and_permission_denials_not_counted(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        rate_limiter=_limiter(create=5, invalid=1),
    )
    counter = UpdateCounter()
    try:
        await send_game_command(bot, dispatcher, session, counter)
        game = await repository.get("game-1")
        assert game is not None
        for _ in range(2):
            denied = await click_game_callback(
                bot,
                dispatcher,
                session,
                counter,
                data=encode_game_callback(ACTION_MODE, "game-1", VALUE_WIN),
                record=game,
                user_id=2,
                name="Bob",
            )
            assert answer_callback(denied).text == "Настройки меняет только создатель игры."
        first_invalid = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data="g:bad:game-1",
            record=game,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(first_invalid).text == "Кнопка не работает. Открой карточку игры."
        second_invalid = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data="g:bad:game-1",
            record=game,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(second_invalid).text == russian_text(RATE_LIMIT_INVALID_TEXT())
        current = await repository.get("game-1")
        assert current is not None
        assert current.version == game.version
    finally:
        await database.close()


@pytest.mark.integration
async def test_invalid_duel_and_stop_commands_are_rate_limited(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        rate_limiter=_limiter(create=5, invalid=1),
    )
    counter = UpdateCounter()
    try:
        first_duel = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="duel",
            text="/duel",
            reply_to_message_id=500,
            reply_to_user_id=1,
            reply_to_first_name="Alice",
            reply_to_is_bot=False,
        )
        assert any(
            isinstance(item, SendMessage)
            and item.chat_id == 1
            and item.text == "С собой сыграть не получится. Ответь /duel на сообщение друга."
            for item in first_duel
        )
        second_duel = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="duel",
            text="/duel",
            reply_to_message_id=500,
            reply_to_user_id=1,
            reply_to_first_name="Alice",
            reply_to_is_bot=False,
        )
        assert any(
            isinstance(item, SendMessage)
            and item.chat_id == 1
            and item.text == russian_text(RATE_LIMIT_INVALID_TEXT())
            for item in second_duel
        )

        first_stop = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            user_id=2,
            name="Bob",
            command="stop",
            text="/stop #ZZZZ",
        )
        assert any(
            isinstance(item, SendMessage)
            and item.chat_id == 2
            and item.text == "Игра не найдена. Проверь код и тему чата."
            for item in first_stop
        )
        second_stop = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            user_id=2,
            name="Bob",
            command="stop",
            text="/stop #ZZZZ",
        )
        assert any(
            isinstance(item, SendMessage)
            and item.chat_id == 2
            and item.text == russian_text(RATE_LIMIT_INVALID_TEXT())
            for item in second_stop
        )
        assert await repository.get("game-1") is None
    finally:
        await database.close()
