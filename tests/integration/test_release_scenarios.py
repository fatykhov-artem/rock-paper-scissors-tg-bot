from __future__ import annotations

import asyncio

import pytest
from aiogram import Bot, Dispatcher
from aiogram.methods import EditMessageText, SendMessage

from rps_bot.domain.enums import (
    FinishReason,
    GameMode,
    GameStatus,
    PlayerStatus,
    ResultKind,
    RoundStatus,
    Sign,
)
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.telegram.game_callbacks import (
    ACTION_CREATE,
    ACTION_JOIN,
    ACTION_MODE,
    ACTION_START,
    ACTION_TIME,
    ACTION_VOTE,
    VALUE_TIMEOUT_30,
    VALUE_WIN,
    encode_game_callback,
)
from rps_bot.telegram.game_worker import GameDeadlineWorker
from tests.support.game_flow import (
    CHAT_ID,
    THREAD_ID,
    UpdateCounter,
    answer_callback,
    click_game_callback,
    create_game_test_app,
    group_send_messages,
    send_game_command,
)
from tests.support.telegram import RecordingSession


async def _get(repository: GameRepository, game_id: str) -> GameRecord:
    record = await repository.get(game_id)
    assert record is not None
    return record


@pytest.mark.integration
async def test_lobby_survives_inactivity(
    migrated_database: str,
) -> None:
    database, repository, service, _, dispatcher, _ = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    try:
        await service.create_group_game(
            chat_id=CHAT_ID,
            thread_id=THREAD_ID,
            initiator_id=1,
            display_name="Alice",
        )
        await service.confirm_card("game-1", 777)
        await service.select_mode("game-1", 1, GameMode.WIN)
        await service.select_round_timeout("game-1", 1, 30)
        await service.complete_configuration("game-1", 1)
        await service.join_lobby("game-1", 2, "Bob")
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE games SET created_at = clock_timestamp() - interval '25 hours', "
                "last_activity_at = clock_timestamp() - interval '25 hours' "
                "WHERE id = 'game-1'"
            )
        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            metrics=dispatcher["metrics"],
        )
        await worker.run_once()
        lobby = await _get(repository, "game-1")
        assert lobby.game.status is GameStatus.LOBBY
        assert {player.user_id for player in lobby.game.players} == {1, 2}
    finally:
        await database.close()


@pytest.mark.integration
async def test_parallel_leave_and_join_keep_unique_consistent_lobby(
    migrated_database: str,
) -> None:
    database, repository, service, _, _, _ = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    try:
        await service.create_group_game(
            chat_id=CHAT_ID,
            thread_id=THREAD_ID,
            initiator_id=1,
            display_name="Alice",
        )
        await service.confirm_card("game-1", 777)
        await service.select_mode("game-1", 1, GameMode.WIN)
        await service.select_round_timeout("game-1", 1, 30)
        await service.complete_configuration("game-1", 1)
        await service.join_lobby("game-1", 2, "Bob")
        await asyncio.gather(
            service.join_lobby("game-1", 3, "Cara"),
            service.leave_lobby("game-1", 2),
        )
        record = await _get(repository, "game-1")
        assert record.game.status is GameStatus.LOBBY
        assert [player.user_id for player in record.game.players] == [1, 3]
        assert record.version == 6
        async with database.pool.acquire() as conn:
            count = await conn.fetchval(
                "SELECT count(*) FROM game_players WHERE game_id = 'game-1'"
            )
            assert count == 2
    finally:
        await database.close()


@pytest.mark.integration
async def test_worker_partial_timeout_resolves_remaining_player(
    migrated_database: str,
) -> None:
    database, repository, service, _, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=("round-1", "round-2", "round-3"),
    )
    try:
        await service.create_group_game(
            chat_id=CHAT_ID,
            thread_id=THREAD_ID,
            initiator_id=1,
            display_name="Alice",
        )
        await service.confirm_card("game-1", 777)
        await service.select_mode("game-1", 1, GameMode.WIN)
        await service.select_round_timeout("game-1", 1, 30)
        await service.complete_configuration("game-1", 1)
        await service.join_lobby("game-1", 2, "Bob")
        await service.start_group("game-1", 1)
        await service.ensure_round_active("game-1")
        active = await _get(repository, "game-1")
        assert active.game.current_round is not None
        await service.vote("game-1", 1, active.game.current_round.id, Sign.ROCK)
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE rounds SET deadline_at = clock_timestamp() - interval '1 second' "
                "WHERE game_id = 'game-1' AND id = $1",
                active.game.current_round.id,
            )
        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            metrics=dispatcher["metrics"],
        )
        assert await worker.run_once() >= 1
        finished = await _get(repository, "game-1")
        assert finished.game.status is GameStatus.FINISHED
        assert finished.game.finish_reason is FinishReason.TECHNICAL
        assert finished.game.result_user_id == 1
        assert finished.game.result_kind is ResultKind.TECHNICAL
        assert finished.game.get_player(1).status is PlayerStatus.WINNER
        bob = finished.game.get_player(2)
        assert bob.status is PlayerStatus.FORFEIT
        assert bob.forfeit_reason is not None
        assert bob.forfeit_reason.value == "timeout"
        final_edit = next(
            item for item in reversed(session.requests) if isinstance(item, EditMessageText)
        )
        assert "🏆 <b>Техническая победа · Alice</b>" in (final_edit.text or "")
    finally:
        await database.close()


@pytest.mark.integration
async def test_stop_by_creator_of_another_game_is_rejected(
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
        await send_game_command(bot, dispatcher, session, counter)
        await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            user_id=2,
            name="Bob",
        )
        blocked = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            user_id=2,
            name="Bob",
            command="stop",
            text="/stop #A1B2",
        )
        assert any(
            isinstance(item, SendMessage)
            and item.chat_id == 2
            and item.text == "Остановить игру может только её создатель."
            for item in blocked
        )
        assert (await _get(repository, "game-1")).game.status is GameStatus.CONFIGURING
        assert (await _get(repository, "game-2")).game.status is GameStatus.CONFIGURING
    finally:
        await database.close()


async def _configure_group(
    bot: Bot,
    dispatcher: Dispatcher,
    session: RecordingSession,
    counter: UpdateCounter,
    repository: GameRepository,
) -> GameRecord:
    await send_game_command(bot, dispatcher, session, counter)
    record = await _get(repository, "game-1")
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_MODE, "game-1", VALUE_WIN),
        record=record,
        user_id=1,
        name="Alice",
    )
    record = await _get(repository, "game-1")
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_TIME, "game-1", VALUE_TIMEOUT_30),
        record=record,
        user_id=1,
        name="Alice",
    )
    record = await _get(repository, "game-1")
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_CREATE, "game-1"),
        record=record,
        user_id=1,
        name="Alice",
    )
    record = await _get(repository, "game-1")
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_JOIN, "game-1"),
        record=record,
        user_id=2,
        name="Bob",
    )
    record = await _get(repository, "game-1")
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_START, "game-1"),
        record=record,
        user_id=1,
        name="Alice",
    )
    return await _get(repository, "game-1")


@pytest.mark.integration
async def test_five_round_game_uses_single_public_message(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 40)),
    )
    counter = UpdateCounter()
    try:
        record = await _configure_group(bot, dispatcher, session, counter, repository)
        for round_number in range(1, 5):
            for user_id, name in ((1, "Alice"), (2, "Bob")):
                await click_game_callback(
                    bot,
                    dispatcher,
                    session,
                    counter,
                    data=encode_game_callback(
                        ACTION_VOTE,
                        "game-1",
                        f"{round_number}.{Sign.ROCK.value}",
                    ),
                    record=record,
                    user_id=user_id,
                    name=name,
                )
                record = await _get(repository, "game-1")
            assert record.game.current_round is not None
            assert record.game.current_round.number == round_number + 1
            assert record.game.current_round.status is RoundStatus.ACTIVE
        await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(
                ACTION_VOTE,
                "game-1",
                f"5.{Sign.ROCK.value}",
            ),
            record=record,
            user_id=1,
            name="Alice",
        )
        record = await _get(repository, "game-1")
        final_vote = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(
                ACTION_VOTE,
                "game-1",
                f"5.{Sign.SCISSORS.value}",
            ),
            record=record,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(final_vote).text == "🎯 Твой выбор принят · ✌️ Ножницы"
        finished = await _get(repository, "game-1")
        assert finished.game.status is GameStatus.FINISHED
        assert len(finished.game.rounds) == 5
        assert finished.game.result_user_id == 1
        public_messages = group_send_messages(session.requests)
        assert len(public_messages) == 1
        assert public_messages[0].chat_id == CHAT_ID
        assert public_messages[0].message_thread_id == THREAD_ID
    finally:
        await database.close()
