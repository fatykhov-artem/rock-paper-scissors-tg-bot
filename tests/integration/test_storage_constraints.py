from __future__ import annotations

import asyncpg
import pytest

from rps_bot.domain.enums import Sign
from tests.support.domain import at, group_active
from tests.support.storage import connect_repository, make_record


@pytest.mark.integration
async def test_database_rejects_mutable_duplicate_votes_and_second_open_round(
    migrated_database: str,
) -> None:
    database, repository = await connect_repository(migrated_database)
    try:
        game = group_active(players=(1, 2, 3), game_id="game-1")
        game = game.vote(1, "r1", Sign.ROCK, at(seconds=5))
        await repository.create(make_record(game, public_code="CONSTRAINT-1"))

        async with database.pool.acquire() as conn:
            with pytest.raises(asyncpg.RaiseError, match="votes are immutable"):
                await conn.execute(
                    "UPDATE votes SET sign = 'paper' WHERE round_id = 'r1' AND user_id = 1"
                )
            with pytest.raises(asyncpg.UniqueViolationError):
                await conn.execute(
                    "INSERT INTO votes (round_id, user_id, sign, created_at, vote_order) "
                    "VALUES ('r1', 1, 'paper', clock_timestamp(), 1)"
                )
            with pytest.raises(asyncpg.UniqueViolationError):
                await conn.execute(
                    "INSERT INTO rounds (id, game_id, number, status) "
                    "VALUES ('r2', 'game-1', 2, 'preparing')"
                )
            with pytest.raises(asyncpg.ForeignKeyViolationError):
                await conn.execute(
                    "INSERT INTO round_players (round_id, user_id, game_id, round_status) "
                    "VALUES ('r1', 99, 'game-1', 'active')"
                )

            triggers = await conn.fetchval(
                "SELECT count(*) FROM pg_trigger "
                "WHERE tgname = 'votes_immutable' AND NOT tgisinternal"
            )
            assert triggers == 1
    finally:
        await database.close()
