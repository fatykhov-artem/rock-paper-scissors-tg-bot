from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import datetime

import asyncpg
import pytest

from rps_bot.domain.enums import FinishReason, GameStatus, Sign
from rps_bot.domain.errors import CapacityExceeded, DomainError
from rps_bot.domain.models import Game
from rps_bot.infrastructure.repository_models import OutboxMessage, TransitionResult
from rps_bot.infrastructure.task_repository import InboxRepository, OutboxRepository
from tests.support.domain import group_active
from tests.support.storage import (
    connect_repository,
    make_lobby_record,
    make_record,
)


async def _wait_for_lock_waiter(pool: asyncpg.Pool, budget_seconds: float = 3.0) -> None:
    async with asyncio.timeout(budget_seconds):
        while True:
            async with pool.acquire() as conn:
                waiting = await conn.fetchval(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock'"
                )
            if waiting:
                return
            await asyncio.sleep(0.01)


@pytest.mark.integration
async def test_parallel_joins_do_not_exceed_snapshot_capacity(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        await repository.create(make_lobby_record(game_id="game-1", players=(1, 2), max_players=3))

        outcomes = await asyncio.gather(
            repository.apply_transition(
                "game-1",
                lambda game, now: game.join_lobby(3, now),
            ),
            repository.apply_transition(
                "game-1",
                lambda game, now: game.join_lobby(4, now),
            ),
            return_exceptions=True,
        )

        successes = [item for item in outcomes if isinstance(item, TransitionResult)]
        errors = [item for item in outcomes if isinstance(item, CapacityExceeded)]
        loaded = await repository.get("game-1")

        assert len(successes) == 1
        assert len(errors) == 1
        assert loaded is not None
        assert loaded.version == 2
        assert len(loaded.game.players) == 3
        assert {player.user_id for player in loaded.game.players} == {
            1,
            2,
            successes[0].record.game.players[-1].user_id,
        }
    finally:
        await database.close()


@pytest.mark.integration
async def test_parallel_duplicate_inbox_event_changes_game_once(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        await repository.create(make_lobby_record(game_id="game-1", players=(1,)))
        inbox = InboxRepository(database.pool)
        outbox = OutboxRepository(database.pool)
        await inbox.enqueue(700, {"game_id": "game-1", "action": "join"})

        outcomes = await asyncio.gather(
            repository.apply_transition(
                "game-1",
                lambda game, now: game.join_lobby(2, now),
                inbox_update_id=700,
                outbox=OutboxMessage("card.update", {"stage": "lobby"}),
            ),
            repository.apply_transition(
                "game-1",
                lambda game, now: game.join_lobby(2, now),
                inbox_update_id=700,
                outbox=OutboxMessage("card.update", {"stage": "lobby"}),
            ),
        )
        loaded = await repository.get("game-1")
        inbox_item = await inbox.get(700)
        outbox_items = await outbox.list_for_game("game-1")

        assert sum(item.changed for item in outcomes) == 1
        assert sum(item.duplicate for item in outcomes) == 1
        assert all(item.record.version == 2 for item in outcomes)
        assert loaded is not None
        assert loaded.version == 2
        assert {player.user_id for player in loaded.game.players} == {1, 2}
        assert inbox_item is not None
        assert inbox_item.attempts == 1
        assert inbox_item.status == "processed"
        assert len(outbox_items) == 1
    finally:
        await database.close()


@pytest.mark.integration
async def test_parallel_duplicate_join_changes_game_once(migrated_database: str) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        await repository.create(make_lobby_record(game_id="game-1", players=(1, 2), max_players=3))

        outcomes = await asyncio.gather(
            repository.apply_transition(
                "game-1",
                lambda game, now: game.join_lobby(3, now),
            ),
            repository.apply_transition(
                "game-1",
                lambda game, now: game.join_lobby(3, now),
            ),
        )
        loaded = await repository.get("game-1")

        assert all(isinstance(item, TransitionResult) for item in outcomes)
        assert sum(item.changed for item in outcomes) == 1
        assert [item.record.version for item in outcomes] == [2, 2]
        assert loaded is not None
        assert loaded.version == 2
        assert len(loaded.game.players) == 3
    finally:
        await database.close()


@pytest.mark.integration
async def test_parallel_start_produces_one_active_round(migrated_database: str) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        await repository.create(make_lobby_record(game_id="game-1", players=(1, 2)))

        outcomes = await asyncio.gather(
            repository.apply_transition(
                "game-1",
                lambda game, now: game.start_group(1, "round-a", now),
            ),
            repository.apply_transition(
                "game-1",
                lambda game, now: game.start_group(1, "round-b", now),
            ),
            return_exceptions=True,
        )
        successes = [item for item in outcomes if isinstance(item, TransitionResult)]
        errors = [item for item in outcomes if isinstance(item, DomainError)]
        loaded = await repository.get("game-1")

        assert len(successes) == 1
        assert len(errors) == 1
        assert loaded is not None
        assert loaded.version == 2
        assert loaded.game.status is GameStatus.IN_PROGRESS
        assert len(loaded.game.rounds) == 1
        assert loaded.game.current_round is not None
        assert loaded.game.current_round.id in {"round-a", "round-b"}
    finally:
        await database.close()


@pytest.mark.integration
async def test_parallel_final_votes_create_one_result(migrated_database: str) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        recent = await database.pool.fetchval("SELECT clock_timestamp()")
        game = group_active(players=(1, 2), game_id="game-1", now=recent)
        await repository.create(make_record(game, public_code="VOTES-1"))

        def cast_vote(
            game: Game,
            now: datetime,
            user_id: int,
            sign: Sign,
        ) -> Game:
            return game.vote(user_id, "r1", sign, now)

        outcomes = await asyncio.gather(
            repository.apply_transition(
                "game-1",
                lambda game, now: cast_vote(game, now, 1, Sign.ROCK),
            ),
            repository.apply_transition(
                "game-1",
                lambda game, now: cast_vote(game, now, 2, Sign.SCISSORS),
            ),
        )
        loaded = await repository.get("game-1")

        assert all(item.changed for item in outcomes)
        assert sorted(item.record.version for item in outcomes) == [2, 3]
        assert loaded is not None
        assert loaded.version == 3
        assert loaded.game.status is GameStatus.FINISHED
        assert loaded.game.finish_reason is FinishReason.NORMAL
        assert loaded.game.result_user_id == 1
        assert loaded.game.current_round is not None
        assert len(loaded.game.current_round.choices) == 2
    finally:
        await database.close()


@pytest.mark.integration
async def test_deadline_race_between_vote_and_timer_has_one_serialized_outcome(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        recent = await database.pool.fetchval("SELECT clock_timestamp()")
        game = group_active(players=(1, 2), timeout=30, game_id="game-1", now=recent)
        await repository.create(make_record(game, public_code="RACE-1"))
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE rounds SET deadline_at = clock_timestamp() - interval '1 second' "
                "WHERE game_id = $1 AND id = 'r1'",
                "game-1",
            )

        outcomes = await asyncio.gather(
            repository.apply_transition(
                "game-1",
                lambda game, now: game.vote(1, "r1", Sign.ROCK, now),
            ),
            repository.apply_transition(
                "game-1",
                lambda game, now: game.expire_round(now),
            ),
            return_exceptions=True,
        )
        successes = [item for item in outcomes if isinstance(item, TransitionResult)]
        errors = [item for item in outcomes if isinstance(item, DomainError)]
        loaded = await repository.get("game-1")

        assert len(successes) == 1
        assert len(errors) == 1
        assert loaded is not None
        assert loaded.version == 2
        assert loaded.game.status is GameStatus.FINISHED
        assert loaded.game.finish_reason is FinishReason.NO_ELIGIBLE_PLAYERS
        assert len(loaded.game.current_round.choices) == 0
    finally:
        await database.close()


@pytest.mark.integration
async def test_locking_one_game_does_not_block_another_game_in_same_topic(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    lock_conn = await database.pool.acquire()
    transaction = lock_conn.transaction()
    try:
        await repository.create(
            make_lobby_record(
                game_id="game-a",
                public_code="CODE-A",
                chat_id=-1001,
                thread_id=9,
                players=(1, 2),
            )
        )
        await repository.create(
            make_lobby_record(
                game_id="game-b",
                public_code="CODE-B",
                chat_id=-1001,
                thread_id=9,
                players=(1, 3),
            )
        )

        await transaction.start()
        await lock_conn.fetchrow("SELECT id FROM games WHERE id = 'game-a' FOR UPDATE")

        result = await asyncio.wait_for(
            repository.apply_transition(
                "game-b",
                lambda game, now: game.join_lobby(4, now),
            ),
            timeout=2,
        )
        assert result.changed is True

        game_a = await repository.get("game-a")
        assert game_a is not None
        assert game_a.version == 1
        assert len(game_a.game.players) == 2
    finally:
        await transaction.rollback()
        await database.pool.release(lock_conn)
        await database.close()


@pytest.mark.integration
async def test_transition_time_is_evaluated_after_waiting_for_game_lock(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    await repository.create(make_lobby_record(game_id="game-1", players=(1,)))
    lock_conn = await database.pool.acquire()
    transaction = lock_conn.transaction()
    captured: list[datetime] = []
    task: asyncio.Task[TransitionResult] | None = None
    transaction_finished = False
    try:
        await transaction.start()
        await lock_conn.fetchrow("SELECT id FROM games WHERE id = 'game-1' FOR UPDATE")

        def transition(game: Game, now: datetime) -> Game:
            captured.append(now)
            return game.join_lobby(2, now)

        task = asyncio.create_task(repository.apply_transition("game-1", transition))
        await _wait_for_lock_waiter(database.pool)
        release_time = await lock_conn.fetchval("SELECT clock_timestamp()")
        await transaction.commit()
        transaction_finished = True

        result = await asyncio.wait_for(task, timeout=3)
        assert result.changed is True
        assert len(captured) == 1
        assert captured[0] >= release_time
    finally:
        if task is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task
        if not transaction_finished:
            with suppress(Exception):
                await transaction.rollback()
        await database.pool.release(lock_conn)
        await database.close()
