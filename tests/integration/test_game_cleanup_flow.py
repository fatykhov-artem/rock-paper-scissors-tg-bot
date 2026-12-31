from __future__ import annotations

import pytest

from rps_bot.domain.enums import GameMode, GameStatus, PlayerStatus, RoundStatus, Sign
from rps_bot.i18n import use_language
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.infrastructure.task_repository import OutboxRepository
from rps_bot.telegram.game_callbacks import ACTION_VOTE, encode_game_callback
from rps_bot.telegram.game_views import render_game_card
from rps_bot.telegram.game_worker import GameDeadlineWorker
from tests.support.game_flow import (
    CHAT_ID,
    THREAD_ID,
    UpdateCounter,
    answer_callback,
    click_game_callback,
    create_game_test_app,
)


async def _get(repository: GameRepository, game_id: str) -> GameRecord:
    record = await repository.get(game_id)
    assert record is not None
    return record


async def _mark_outbox_sent(database, game_id: str) -> None:
    async with database.pool.acquire() as conn:
        await conn.execute(
            "UPDATE outbox SET status = 'sent' WHERE game_id = $1 AND status = 'pending'",
            game_id,
        )


@pytest.mark.integration
async def test_cleanup_waits_for_final_delivery_and_preserves_active_games(
    migrated_database: str,
) -> None:
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1", "game-2"),
        public_codes=("A1B2", "C3D4"),
        round_ids=tuple(f"round-{index}" for index in range(1, 20)),
    )
    counter = UpdateCounter()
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
        await _mark_outbox_sent(database, "game-1")
        active = await _get(repository, "game-1")
        assert active.game.current_round is not None
        old_round_id = active.game.current_round.id

        await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(
                ACTION_VOTE,
                "game-1",
                f"1.{Sign.ROCK.value}",
            ),
            record=active,
            user_id=1,
            name="Alice",
        )
        current = await _get(repository, "game-1")
        session.edit_failures.append(RuntimeError("telegram unavailable"))
        final_vote = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(
                ACTION_VOTE,
                "game-1",
                f"1.{Sign.SCISSORS.value}",
            ),
            record=current,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(final_vote).text == "🎯 Твой выбор принят · ✌️ Ножницы"
        finished = await _get(repository, "game-1")
        assert finished.game.status is GameStatus.FINISHED
        assert finished.game.current_round is not None
        assert len(finished.game.rounds) == 1
        before_cleanup = await repository.get_result("game-1")
        assert before_cleanup is not None

        await service.create_group_game(
            chat_id=CHAT_ID,
            thread_id=THREAD_ID,
            initiator_id=1,
            display_name="Alice",
        )
        await service.confirm_card("game-2", 888)
        await service.select_mode("game-2", 1, GameMode.WIN)
        await service.select_round_timeout("game-2", 1, 60)
        await service.complete_configuration("game-2", 1)
        await service.join_lobby("game-2", 2, "Bob")
        await service.start_group("game-2", 1)
        await service.ensure_round_active("game-2")
        active_two = await _get(repository, "game-2")
        assert active_two.game.current_round is not None
        await service.vote("game-2", 1, active_two.game.current_round.id, Sign.ROCK)
        await _mark_outbox_sent(database, "game-2")

        outbox = OutboxRepository(database.pool)
        pending = [
            item for item in await outbox.list_for_game("game-1") if item.status == "pending"
        ]
        assert len(pending) == 1
        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        assert await worker.run_once() == 0

        async with database.pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM rounds WHERE game_id = $1",
                    "game-1",
                )
                == 1
            )
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM round_players WHERE game_id = $1",
                    "game-1",
                )
                == 2
            )
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM votes WHERE round_id = $1",
                    old_round_id,
                )
                == 2
            )
        for blocked_status in ("processing", "failed"):
            async with database.pool.acquire() as conn:
                await conn.execute(
                    "UPDATE outbox SET status = $2 "
                    "WHERE game_id = $1 AND status IN ('pending', 'processing', 'failed')",
                    "game-1",
                    blocked_status,
                )
            assert await worker.run_once() == 0
            async with database.pool.acquire() as conn:
                assert (
                    await conn.fetchval(
                        "SELECT count(*) FROM rounds WHERE game_id = $1",
                        "game-1",
                    )
                    == 1
                )
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE outbox SET status = 'pending', next_attempt_at = clock_timestamp() "
                "WHERE game_id = $1 AND status = 'failed'",
                "game-1",
            )
        assert await worker.run_once() >= 1

        cleaned = await _get(repository, "game-1")
        assert cleaned.game.status is GameStatus.FINISHED
        assert cleaned.game.rounds == ()
        assert cleaned.game.current_round is None
        assert cleaned.rounds_count == 1
        assert cleaned.game.result_user_id == 1
        assert cleaned.game.get_player(1).status is PlayerStatus.WINNER
        assert cleaned.game.get_player(2).status is PlayerStatus.ELIMINATED
        assert cleaned.display_names[1] == "Alice"
        assert cleaned.display_names[2] == "Bob"
        assert cleaned.version == finished.version
        assert await repository.get_result("game-1") == before_cleanup
        assert all(item.status == "sent" for item in await outbox.list_for_game("game-1"))
        async with database.pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM rounds WHERE game_id = $1",
                    "game-1",
                )
                == 0
            )
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM round_players WHERE game_id = $1",
                    "game-1",
                )
                == 0
            )
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM votes WHERE round_id = $1",
                    old_round_id,
                )
                == 0
            )
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM game_players WHERE game_id = $1",
                    "game-1",
                )
                == 2
            )
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM rounds WHERE game_id = $1",
                    "game-2",
                )
                == 1
            )
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM round_players WHERE game_id = $1",
                    "game-2",
                )
                == 2
            )
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM votes WHERE round_id = $1",
                    active_two.game.current_round.id,
                )
                == 1
            )

        active_after = await _get(repository, "game-2")
        assert active_after.game.status is GameStatus.IN_PROGRESS
        assert active_after.game.current_round is not None
        assert active_after.game.current_round.status is RoundStatus.ACTIVE

        with use_language("ru"):
            card = render_game_card(cleaned)
        assert "Раундов · <b>1</b>" in card.text
        assert "🏆 <b>Победитель · Alice</b>" in card.text
        assert card.reply_markup is not None
        assert any(
            button.text == "🔄 Реванш"
            for row in card.reply_markup.inline_keyboard
            for button in row
        )
    finally:
        await database.close()


@pytest.mark.integration
async def test_cleanup_preserves_technical_outcome_and_forfeit_reason(
    migrated_database: str,
) -> None:
    database, repository, service, _, dispatcher, _ = await create_game_test_app(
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
        await service.surrender("game-1", 2, active.game.current_round.id)
        before = await repository.get_result("game-1")
        assert before is not None

        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        assert await worker.run_once() >= 1
        cleaned = await _get(repository, "game-1")
        assert cleaned.game.status is GameStatus.FINISHED
        assert cleaned.game.rounds == ()
        assert cleaned.rounds_count == 1
        after = await repository.get_result("game-1")
        assert after == before
        assert after is not None
        assert after.finish_reason.value == "technical"
        assert after.result_kind is not None
        assert after.result_kind.value == "technical"
        bob = next(player for player in after.players if player.user_id == 2)
        assert bob.status is PlayerStatus.FORFEIT
        assert bob.forfeit_reason is not None
        assert bob.forfeit_reason.value == "surrender"
        assert cleaned.game.get_player(2).forfeit_reason is not None
        async with database.pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM rounds WHERE game_id = $1",
                    "game-1",
                )
                == 0
            )
    finally:
        await database.close()


@pytest.mark.integration
async def test_cleanup_removes_cancelled_game_after_card_delivery(
    migrated_database: str,
) -> None:
    database, repository, service, _, dispatcher, _ = await create_game_test_app(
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
        await service.stop_active_game("game-1", 1, round_number=1)

        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        assert await worker.run_once() >= 1
        cancelled = await _get(repository, "game-1")
        assert cancelled.game.status is GameStatus.CANCELLED
        assert cancelled.game.rounds == ()
        assert cancelled.rounds_count == 1
        assert (await repository.get_result("game-1")) is not None
        async with database.pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM rounds WHERE game_id = $1",
                    "game-1",
                )
                == 0
            )
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM round_players WHERE game_id = $1",
                    "game-1",
                )
                == 0
            )
            assert await conn.fetchval("SELECT count(*) FROM votes WHERE round_id = 'round-1'") == 0
    finally:
        await database.close()
