from __future__ import annotations

import asyncio

import pytest
from aiogram.methods import EditMessageText

from rps_bot.application.game_service import GameService
from rps_bot.domain.enums import (
    FinishReason,
    ForfeitReason,
    GameMode,
    GameStatus,
    PlayerStatus,
    ResultKind,
    Sign,
)
from rps_bot.domain.errors import DomainError
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.repository_models import GameRecord, TransitionResult
from rps_bot.telegram.game_callbacks import (
    ACTION_VOTE,
    encode_game_callback,
)
from tests.support.game_flow import (
    CHAT_ID,
    UpdateCounter,
    click_game_callback,
    create_game_test_app,
)


async def _setup_active_game(
    service: GameService,
    repository: GameRepository,
    *,
    players: tuple[tuple[int, str], ...],
) -> GameRecord:
    record = await service.create_group_game(
        chat_id=CHAT_ID,
        thread_id=None,
        initiator_id=1,
        display_name="Alice",
    )
    game_id = record.game.id
    await service.confirm_card(game_id, 777)
    await service.select_mode(game_id, 1, GameMode.WIN)
    await service.select_round_timeout(game_id, 1, 30)
    await service.complete_configuration(game_id, 1)
    for user_id, name in players:
        await service.join_lobby(game_id, user_id, name)
    await service.start_group(game_id, 1)
    await service.ensure_round_active(game_id)
    loaded = await repository.get(game_id)
    assert loaded is not None
    return loaded


@pytest.mark.integration
async def test_final_vote_and_stop_race_has_one_serialized_terminal_step(
    migrated_database: str,
) -> None:
    database, repository, service, _, _, _ = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 30)),
    )
    try:
        active = await _setup_active_game(service, repository, players=((2, "Bob"),))
        round_id = active.game.current_round.id
        await service.vote("game-1", 1, round_id, Sign.ROCK)

        outcomes = await asyncio.gather(
            service.vote("game-1", 2, round_id, Sign.SCISSORS),
            service.stop_active_game("game-1", 1),
            return_exceptions=True,
        )
        successes = [item for item in outcomes if isinstance(item, TransitionResult)]
        errors = [item for item in outcomes if isinstance(item, DomainError)]
        final = await repository.get("game-1")

        assert len(successes) == 1
        assert len(errors) == 1
        assert final is not None
        assert final.version == 10
        assert final.game.status in {GameStatus.FINISHED, GameStatus.CANCELLED}
        assert len(final.game.rounds) == 1
        if final.game.status is GameStatus.FINISHED:
            assert final.game.result_user_id == 1
            assert final.game.result_kind is ResultKind.NORMAL
            assert final.game.finish_reason is FinishReason.NORMAL
        else:
            assert final.game.finish_reason is FinishReason.CANCELLED_BY_INITIATOR
            assert final.game.result_user_id is None
    finally:
        await database.close()


@pytest.mark.integration
async def test_vote_and_surrender_race_has_one_result_without_duplicates(
    migrated_database: str,
) -> None:
    database, repository, service, _, _, _ = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 30)),
    )
    try:
        active = await _setup_active_game(
            service,
            repository,
            players=((2, "Bob"), (3, "Cara")),
        )
        round_id = active.game.current_round.id
        await service.vote("game-1", 1, round_id, Sign.ROCK)

        outcomes = await asyncio.gather(
            service.vote("game-1", 2, round_id, Sign.SCISSORS),
            service.surrender("game-1", 3, round_id),
            return_exceptions=True,
        )
        final = await repository.get("game-1")

        assert all(isinstance(item, TransitionResult) and item.changed for item in outcomes)
        assert final is not None
        assert final.version == 12
        assert final.game.status is GameStatus.FINISHED
        assert final.game.result_user_id == 1
        assert final.game.result_kind is ResultKind.NORMAL
        assert final.game.finish_reason is FinishReason.NORMAL
        assert len(final.game.rounds) == 1
        assert final.game.get_player(1).status is PlayerStatus.WINNER
        assert final.game.get_player(2).status is PlayerStatus.ELIMINATED
        player_three = final.game.get_player(3)
        assert player_three is not None
        assert player_three.status is PlayerStatus.FORFEIT
        assert player_three.forfeit_reason is ForfeitReason.SURRENDER
        assert final.game.current_round is not None
        assert len(final.game.current_round.choices) == 2
    finally:
        await database.close()


@pytest.mark.integration
async def test_concurrent_card_delivery_cannot_overwrite_final_projection(
    migrated_database: str,
) -> None:
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 30)),
        block_edit=True,
    )
    counter = UpdateCounter()
    try:
        await service.create_group_game(
            chat_id=CHAT_ID,
            thread_id=None,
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
        active = await repository.get("game-1")
        assert active is not None
        assert active.message_id == 777
        assert active.game.current_round is not None

        first_vote = asyncio.create_task(
            click_game_callback(
                bot,
                dispatcher,
                session,
                counter,
                data=encode_game_callback(ACTION_VOTE, "game-1", "1.rock"),
                record=active,
                user_id=1,
                name="Alice",
            )
        )
        await asyncio.wait_for(session.edit_started.wait(), timeout=5)
        second_vote = asyncio.create_task(
            click_game_callback(
                bot,
                dispatcher,
                session,
                counter,
                data=encode_game_callback(ACTION_VOTE, "game-1", "1.scissors"),
                record=active,
                user_id=2,
                name="Bob",
            )
        )
        async with asyncio.timeout(3):
            while True:
                current = await repository.get("game-1")
                if current is not None and current.game.status is GameStatus.FINISHED:
                    break
                await asyncio.sleep(0.01)

        assert not second_vote.done()
        session.release_edit.set()
        await asyncio.gather(first_vote, second_vote)

        edits = [item for item in session.requests if isinstance(item, EditMessageText)]
        assert len(edits) >= 2
        final_card = edits[-1]
        assert "Игра #A1B2 завершена" in (final_card.text or "")
        assert "Победитель: Alice" in (final_card.text or "")
        assert final_card.reply_markup is not None
        buttons = [button.text for row in final_card.reply_markup.inline_keyboard for button in row]
        assert "Реванш" in buttons
    finally:
        session.release_edit.set()
        await database.close()
