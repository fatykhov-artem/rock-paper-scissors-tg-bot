from __future__ import annotations

import pytest
from aiogram.methods import SendMessage

from rps_bot.domain.enums import GameMode, GameStatus, RoundStatus, Sign
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.telegram.game_callbacks import (
    ACTION_ACCEPT,
    ACTION_CREATE,
    ACTION_JOIN,
    ACTION_MODE,
    ACTION_START,
    ACTION_TIME,
    ACTION_VOTE,
    VALUE_LOSE,
    VALUE_TIMEOUT_30,
    VALUE_TIMEOUT_60,
    VALUE_WIN,
    encode_game_callback,
)
from tests.support.game_flow import (
    UpdateCounter,
    answer_callback,
    click_game_callback,
    create_game_test_app,
    last_edit,
    send_game_command,
)


async def _get(repository: GameRepository, game_id: str) -> GameRecord:
    record = await repository.get(game_id)
    assert record is not None
    return record


@pytest.mark.integration
async def test_group_and_duel_in_same_topic_are_independent(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1", "game-2"),
        public_codes=("A1B2", "C3D4"),
        round_ids=tuple(f"round-{index}" for index in range(1, 15)),
    )
    counter = UpdateCounter()
    try:
        await send_game_command(bot, dispatcher, session, counter)
        group = await _get(repository, "game-1")
        for action, value in (
            (ACTION_MODE, VALUE_WIN),
            (ACTION_TIME, VALUE_TIMEOUT_30),
        ):
            await click_game_callback(
                bot,
                dispatcher,
                session,
                counter,
                data=encode_game_callback(action, "game-1", value),
                record=group,
                user_id=1,
                name="Alice",
            )
            group = await _get(repository, "game-1")
        await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_CREATE, "game-1"),
            record=group,
            user_id=1,
            name="Alice",
        )
        group = await _get(repository, "game-1")
        await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_JOIN, "game-1"),
            record=group,
            user_id=2,
            name="Bob",
        )
        group = await _get(repository, "game-1")
        await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_START, "game-1"),
            record=group,
            user_id=1,
            name="Alice",
        )
        group = await _get(repository, "game-1")
        assert group.game.status is GameStatus.IN_PROGRESS
        assert group.game.current_round is not None
        group_round_id = group.game.current_round.id

        duel_command = await send_game_command(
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
        assert any(isinstance(item, SendMessage) for item in duel_command)
        duel = await _get(repository, "game-2")
        for action, value in (
            (ACTION_MODE, VALUE_LOSE),
            (ACTION_TIME, VALUE_TIMEOUT_60),
        ):
            await click_game_callback(
                bot,
                dispatcher,
                session,
                counter,
                data=encode_game_callback(action, "game-2", value),
                record=duel,
                user_id=1,
                name="Alice",
            )
            duel = await _get(repository, "game-2")
        await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_CREATE, "game-2"),
            record=duel,
            user_id=1,
            name="Alice",
        )
        duel = await _get(repository, "game-2")
        assert duel.game.status is GameStatus.DUEL_PENDING
        await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_ACCEPT, "game-2"),
            record=duel,
            user_id=2,
            name="Bob",
        )
        duel = await _get(repository, "game-2")
        assert duel.game.status is GameStatus.IN_PROGRESS
        assert duel.game.current_round is not None
        duel_round_id = duel.game.current_round.id
        assert duel_round_id != group_round_id

        group_vote = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(
                ACTION_VOTE,
                "game-1",
                f"1.{Sign.ROCK.value}",
            ),
            record=group,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(group_vote).text == "🎯 Твой выбор принят · ✊ Камень"
        duel_vote = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(
                ACTION_VOTE,
                "game-2",
                f"1.{Sign.PAPER.value}",
            ),
            record=duel,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(duel_vote).text == "🎯 Твой выбор принят · ✋ Бумага"

        group_after_vote = await _get(repository, "game-1")
        duel_after_vote = await _get(repository, "game-2")
        assert group_after_vote.game.current_round is not None
        assert duel_after_vote.game.current_round is not None
        assert group_after_vote.game.current_round.choice_for(2).sign is Sign.ROCK
        assert duel_after_vote.game.current_round.choice_for(2).sign is Sign.PAPER
        assert group_after_vote.game.current_round.status is RoundStatus.ACTIVE
        assert duel_after_vote.game.current_round.status is RoundStatus.ACTIVE
        assert group_after_vote.game.mode is GameMode.WIN
        assert duel_after_vote.game.mode is GameMode.LOSE
        assert group_after_vote.message_id != duel_after_vote.message_id

        stop_requests = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="stop",
            text="/stop #A1B2",
        )
        stop_edit = last_edit(stop_requests)
        assert stop_edit is not None
        assert stop_edit.message_id == group_after_vote.message_id
        assert "<b>⛔ Игра остановлена</b>" in (stop_edit.text or "")

        stopped = await _get(repository, "game-1")
        assert stopped.game.status is GameStatus.CANCELLED
        surviving = await _get(repository, "game-2")
        assert surviving.game.status is GameStatus.IN_PROGRESS
        assert surviving.game.current_round is not None
        assert surviving.game.current_round.status is RoundStatus.ACTIVE
        assert surviving.game.current_round.choice_for(2).sign is Sign.PAPER
        assert surviving.version == duel_after_vote.version
    finally:
        await database.close()
