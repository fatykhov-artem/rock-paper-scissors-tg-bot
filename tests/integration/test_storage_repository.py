from __future__ import annotations

import asyncpg
import pytest

from rps_bot.domain.enums import GameMode, GameStatus, PlayerStatus, Sign
from rps_bot.domain.models import Game, create_group_game
from rps_bot.infrastructure.repository_models import (
    GameAlreadyExists,
    OutboxMessage,
    StorageError,
)
from rps_bot.infrastructure.task_repository import InboxRepository, OutboxRepository
from tests.support.domain import at, group_active
from tests.support.storage import connect_repository, make_lobby_record, make_record


@pytest.mark.integration
async def test_active_game_roundtrip_preserves_rounds_choices_and_metadata(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        game = group_active(players=(1, 2, 3), timeout=30, game_id="game-1")
        game = game.vote(1, "r1", Sign.ROCK, at(seconds=5))
        record = make_record(
            game,
            public_code="CODE-1",
            chat_id=-100,
            thread_id=7,
            message_id=55,
            display_names={1: "Alice", 2: "Bob", 3: "Cara"},
        )

        created = await repository.create(record)
        loaded = await repository.get("game-1")

        assert created == record
        assert loaded == record
    finally:
        await database.close()

    reopened, reopened_repository = await connect_repository(migrated_database)
    try:
        restored = await reopened_repository.get("game-1")
        assert restored == record
    finally:
        await reopened.close()


@pytest.mark.integration
async def test_repository_persists_multi_round_flow_and_next_round_ids(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        recent = await database.pool.fetchval("SELECT clock_timestamp()")
        game = create_group_game(
            game_id="game-1",
            initiator_id=1,
            max_players=20,
            inactivity_timeout_seconds=86400,
            now=recent,
        )
        await repository.create(make_record(game, public_code="FLOW-1"))

        game = (
            await repository.apply_transition(
                "game-1",
                lambda current, now: current.confirm_card(now),
            )
        ).record.game
        game = (
            await repository.apply_transition(
                "game-1",
                lambda current, now: current.configure_game(1, GameMode.WIN, 30, now),
            )
        ).record.game
        game = (
            await repository.apply_transition(
                "game-1",
                lambda current, now: current.join_lobby(2, now),
            )
        ).record.game
        game = (
            await repository.apply_transition(
                "game-1",
                lambda current, now: current.start_group(1, "round-1", now),
            )
        ).record.game
        game = (
            await repository.apply_transition(
                "game-1",
                lambda current, now: current.activate_round("round-1", now),
            )
        ).record.game
        game = (
            await repository.apply_transition(
                "game-1",
                lambda current, now: current.vote(1, "round-1", Sign.ROCK, now),
            )
        ).record.game
        game = (
            await repository.apply_transition(
                "game-1",
                lambda current, now: current.vote(
                    2,
                    "round-1",
                    Sign.ROCK,
                    now,
                    next_round_id="round-2",
                ),
            )
        ).record.game

        after_draw = await repository.get("game-1")
        assert after_draw is not None
        assert after_draw.game == game
        assert len(after_draw.game.rounds) == 2
        assert after_draw.game.rounds[0].outcome is not None
        assert after_draw.game.current_round is not None
        assert after_draw.game.current_round.id == "round-2"
        assert after_draw.game.current_round.status.value == "preparing"

        await repository.apply_transition(
            "game-1",
            lambda current, now: current.activate_round("round-2", now),
        )
        await repository.apply_transition(
            "game-1",
            lambda current, now: current.vote(1, "round-2", Sign.ROCK, now),
        )
        finished = await repository.apply_transition(
            "game-1",
            lambda current, now: current.vote(2, "round-2", Sign.SCISSORS, now),
        )

        assert finished.changed is True
        assert finished.record.game.status is GameStatus.FINISHED
        assert finished.record.game.result_user_id == 1
        assert len(finished.record.game.rounds) == 2
        assert finished.record.game.current_round is not None
        assert len(finished.record.game.current_round.choices) == 2
    finally:
        await database.close()


@pytest.mark.integration
async def test_duplicate_game_id_or_public_code_is_rejected(migrated_database: str) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        first = make_lobby_record(game_id="game-1", public_code="SHARED")
        await repository.create(first)

        with pytest.raises(GameAlreadyExists):
            await repository.create(first)
        with pytest.raises(GameAlreadyExists):
            await repository.create(
                make_lobby_record(
                    game_id="game-2",
                    public_code="SHARED",
                    chat_id=-1002,
                )
            )

        await repository.create(
            make_lobby_record(
                game_id="game-3",
                public_code="CARD-1",
                chat_id=-1003,
                message_id=777,
            )
        )
        with pytest.raises(GameAlreadyExists):
            await repository.create(
                make_lobby_record(
                    game_id="game-4",
                    public_code="CARD-2",
                    chat_id=-1003,
                    message_id=777,
                )
            )
    finally:
        await database.close()


@pytest.mark.integration
async def test_leave_lobby_removes_player_and_frees_capacity(migrated_database: str) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        await repository.create(
            make_lobby_record(
                game_id="game-1",
                players=(1, 2),
                max_players=3,
                display_names={1: "Alice", 2: "Bob"},
            )
        )

        left = await repository.apply_transition(
            "game-1",
            lambda game, now: game.leave_lobby(2),
        )
        after_leave = await repository.get("game-1")
        joined = await repository.apply_transition(
            "game-1",
            lambda game, now: game.join_lobby(3, now),
            display_names={3: "Cara"},
        )
        after_join = await repository.get("game-1")

        assert left.changed is True
        assert left.record.display_names == {1: "Alice"}
        assert after_leave is not None
        assert after_leave.version == 2
        assert after_leave.game.get_player(2) is None
        assert after_leave.game.get_player(3) is None
        assert after_leave.display_names == {1: "Alice"}
        assert joined.changed is True
        assert after_join is not None
        assert after_join.version == 3
        assert {player.user_id for player in after_join.game.players} == {1, 3}
        assert after_join.display_names == {1: "Alice", 3: "Cara"}
    finally:
        await database.close()


@pytest.mark.integration
async def test_round_id_collision_with_another_game_rolls_back(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        await repository.create(make_lobby_record(game_id="game-a", public_code="CODE-A"))
        await repository.apply_transition(
            "game-a",
            lambda game, now: game.start_group(1, "shared-round", now),
        )
        await repository.create(make_lobby_record(game_id="game-b", public_code="CODE-B"))

        with pytest.raises(StorageError):
            await repository.apply_transition(
                "game-b",
                lambda game, now: game.start_group(1, "shared-round", now),
            )

        loaded = await repository.get("game-b")
        assert loaded is not None
        assert loaded.version == 1
        assert loaded.game.status is GameStatus.LOBBY
        assert loaded.game.current_round is None
    finally:
        await database.close()


@pytest.mark.integration
async def test_apply_transition_increments_version_and_creates_outbox_atomically(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        await repository.create(make_lobby_record(game_id="game-1", players=(1,)))
        outboxes = OutboxRepository(database.pool)

        result = await repository.apply_transition(
            "game-1",
            lambda game, now: game.join_lobby(2, now),
            outbox=OutboxMessage("card.update", {"stage": "lobby"}),
            display_names={2: "Bob"},
        )
        loaded = await repository.get("game-1")
        outbox_items = await outboxes.list_for_game("game-1")

        assert result.changed is True
        assert result.record.version == 2
        assert result.outbox_id is not None
        assert loaded is not None
        assert loaded.version == 2
        assert loaded.game.get_player(2) is not None
        assert loaded.display_names[2] == "Bob"
        assert len(outbox_items) == 1
        item = outbox_items[0]
        assert item.id == result.outbox_id
        assert item.kind == "card.update"
        assert item.expected_version == 2
        assert item.payload == {"stage": "lobby"}
        assert item.status == "pending"
        assert item.attempts == 0
    finally:
        await database.close()


@pytest.mark.integration
async def test_noop_transition_does_not_increment_version_or_enqueue_outbox(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        await repository.create(make_lobby_record(game_id="game-1", players=(1, 2)))
        outboxes = OutboxRepository(database.pool)

        result = await repository.apply_transition(
            "game-1",
            lambda game, now: game.join_lobby(2, now),
            outbox=OutboxMessage("card.update", {"should": "not exist"}),
            display_names={2: "Bob"},
        )
        loaded = await repository.get("game-1")
        outbox_items = await outboxes.list_for_game("game-1")

        assert result.changed is False
        assert result.duplicate is False
        assert result.record.version == 1
        assert result.record.display_names == {}
        assert result.outbox_id is None
        assert loaded is not None
        assert loaded.display_names == {}
        assert outbox_items == []
    finally:
        await database.close()


@pytest.mark.integration
async def test_for_update_requires_a_caller_owned_transaction(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        await repository.create(make_lobby_record(game_id="game-1", players=(1, 2)))

        with pytest.raises(StorageError):
            await repository.get("game-1", for_update=True)

        async with database.pool.acquire() as conn:
            with pytest.raises(StorageError):
                await repository.get("game-1", for_update=True, connection=conn)
            async with conn.transaction():
                locked = await repository.get(
                    "game-1",
                    for_update=True,
                    connection=conn,
                )
                assert locked is not None
                assert locked.version == 1
    finally:
        await database.close()


@pytest.mark.integration
async def test_failed_outbox_insert_rolls_back_game_and_round_changes(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        await repository.create(make_lobby_record(game_id="game-1", players=(1, 2)))
        outboxes = OutboxRepository(database.pool)

        with pytest.raises(asyncpg.PostgresError):
            await repository.apply_transition(
                "game-1",
                lambda game, now: game.start_group(1, "r1", now),
                outbox=OutboxMessage("card.update", {"invalid": "\x00"}),
            )

        loaded = await repository.get("game-1")
        outbox_items = await outboxes.list_for_game("game-1")

        assert loaded is not None
        assert loaded.game.status is GameStatus.LOBBY
        assert loaded.version == 1
        assert loaded.game.current_round is None
        assert outbox_items == []
    finally:
        await database.close()


@pytest.mark.integration
async def test_inbox_replay_does_not_repeat_game_transition_or_outbox(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        await repository.create(make_lobby_record(game_id="game-1", players=(1,)))
        inboxes = InboxRepository(database.pool)
        outboxes = OutboxRepository(database.pool)
        assert await inboxes.enqueue(500, {"game_id": "game-1", "action": "join"}) is True

        first = await repository.apply_transition(
            "game-1",
            lambda game, now: game.join_lobby(2, now),
            inbox_update_id=500,
            outbox=OutboxMessage("card.update", {"stage": "lobby"}),
        )

        def forbidden_transition(game: Game, now: object) -> Game:
            del game, now
            raise AssertionError("duplicate inbox update must not run transition")

        second = await repository.apply_transition(
            "game-1",
            forbidden_transition,
            inbox_update_id=500,
            outbox=OutboxMessage("card.update", {"stage": "duplicate"}),
        )

        inbox_item = await inboxes.get(500)
        outbox_items = await outboxes.list_for_game("game-1")

        assert first.changed is True
        assert second.duplicate is True
        assert second.changed is False
        assert second.record.version == first.record.version == 2
        assert second.outbox_id is None
        assert inbox_item is not None
        assert inbox_item.status == "processed"
        assert inbox_item.attempts == 1
        assert inbox_item.processed_at is not None
        assert len(outbox_items) == 1

        assert await inboxes.enqueue(501, {"game_id": "game-1", "action": "retry"})
        assert await inboxes.mark_failed(501) is True
        retried = await repository.apply_transition(
            "game-1",
            lambda game, now: game.join_lobby(3, now),
            inbox_update_id=501,
        )
        retried_item = await inboxes.get(501)
        assert retried.changed is True
        assert retried.record.version == first.record.version + 1
        assert retried_item is not None
        assert retried_item.status == "processed"
        assert retried_item.attempts == 2
    finally:
        await database.close()


@pytest.mark.integration
async def test_terminal_result_survives_operational_round_cleanup(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        recent = await database.pool.fetchval("SELECT clock_timestamp()")
        game = group_active(players=(1, 2), game_id="game-1", now=recent)
        await repository.create(make_record(game, public_code="FINAL-1"))

        def finish(game: Game, now: object) -> Game:
            game = game.vote(1, "r1", Sign.ROCK, now)
            return game.vote(2, "r1", Sign.SCISSORS, now)

        result = await repository.apply_transition(
            "game-1",
            finish,
            outbox=OutboxMessage("card.final", {"result_user_id": 1}),
        )
        before = await repository.get_result("game-1")

        async with database.pool.acquire() as conn:
            await conn.execute("DELETE FROM rounds WHERE game_id = $1", "game-1")
            remaining_rounds = await conn.fetchval(
                "SELECT count(*) FROM rounds WHERE game_id = $1",
                "game-1",
            )
            remaining_votes = await conn.fetchval("SELECT count(*) FROM votes")
            snapshot = await conn.fetchrow(
                "SELECT status, current_round_id, rounds_count FROM games WHERE id = $1",
                "game-1",
            )

        after = await repository.get_result("game-1")

        assert result.changed is True
        assert before is not None
        assert before.result_user_id == 1
        assert before.rounds_count == 1
        assert before.players[0].status is PlayerStatus.WINNER
        assert before.players[1].status is PlayerStatus.ELIMINATED
        assert remaining_rounds == 0
        assert remaining_votes == 0
        assert snapshot["status"] == "finished"
        assert snapshot["current_round_id"] is None
        assert snapshot["rounds_count"] == 1
        assert after == before
    finally:
        await database.close()


@pytest.mark.integration
async def test_unfinished_game_ids_support_restart_recovery(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        await repository.create(make_lobby_record(game_id="game-a", players=(1, 2)))
        active = group_active(players=(1, 2), game_id="game-b", round_id="round-b")
        await repository.create(make_record(active, public_code="CODE-B"))
        finished = group_active(players=(1, 2), game_id="game-c", round_id="round-c")
        await repository.create(make_record(finished, public_code="CODE-C"))
        await repository.apply_transition(
            "game-c",
            lambda game, now: game.cancel(1, now),
        )

        unfinished = await repository.list_unfinished_game_ids()

        assert unfinished == ["game-a", "game-b"]
        assert await repository.get("game-b") == make_record(active, public_code="CODE-B")
        assert await repository.get("game-c") is not None
        assert (await repository.get("game-c")).game.status is GameStatus.CANCELLED
        assert await repository.get_result("game-a") is None
        assert await repository.get_result("missing") is None
    finally:
        await database.close()
        reopened, reopened_repository = await connect_repository(migrated_database)
        try:
            assert await reopened_repository.list_unfinished_game_ids() == ["game-a", "game-b"]
        finally:
            await reopened.close()
