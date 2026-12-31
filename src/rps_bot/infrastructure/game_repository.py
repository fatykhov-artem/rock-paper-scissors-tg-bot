from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, cast

import asyncpg

from rps_bot.domain.enums import (
    FinishReason,
    ForfeitReason,
    GameMode,
    GameStatus,
    GameType,
    PlayerStatus,
    ResultKind,
    RoundOutcome,
    RoundStatus,
    Sign,
)
from rps_bot.domain.models import Choice, Game, Player, Round
from rps_bot.infrastructure.repository_models import (
    GameAlreadyExists,
    GameNotFound,
    GameRecord,
    GameReference,
    GameResult,
    InboxUpdateAlreadyProcessed,
    InboxUpdateNotFound,
    OutboxMessage,
    RepositoryConflict,
    StorageError,
    TransitionResult,
)
from rps_bot.infrastructure.task_repository import (
    cleanup_finished_inbox_rows,
    insert_outbox_row,
    mark_inbox_processed_row,
)

if TYPE_CHECKING:
    from asyncpg.pool import PoolConnectionProxy

    type DbConnection = asyncpg.Connection[asyncpg.Record] | PoolConnectionProxy[asyncpg.Record]

_TERMINAL_STATUSES = (GameStatus.FINISHED, GameStatus.CANCELLED, GameStatus.EXPIRED)

_INSERT_GAME_SQL = """
INSERT INTO games (
    id, public_code, chat_id, thread_id, message_id, initiator_id, type, mode,
    round_timeout_seconds, round_timeout_selected, max_players,
    inactivity_timeout_seconds, configuring_timeout_seconds, status,
    current_round_id, version, rounds_count, result_user_id, result_kind,
    finish_reason, created_at, started_at, finished_at, last_activity_at,
    rematch_of, invited_user_id, invited_display_name, creating_timeout_seconds
)
VALUES (
    $1, $2, $3, $4, $5, $6, $7, $8,
    $9, $10, $11,
    $12, $13, $14,
    NULL, 1, $15, $16, $17,
    $18, $19, $20, $21, $22,
    $23, $24, $25, $26
)
RETURNING version
"""

_UPDATE_GAME_SQL = """
UPDATE games
SET mode = $2,
    round_timeout_seconds = $3,
    round_timeout_selected = $4,
    status = $5,
    current_round_id = $6,
    version = $7,
    rounds_count = $8,
    result_user_id = $9,
    result_kind = $10,
    finish_reason = $11,
    started_at = $12,
    finished_at = $13,
    last_activity_at = $14
WHERE id = $1
  AND version = $15
RETURNING version
"""

_UPSERT_PLAYER_SQL = """
INSERT INTO game_players (
    game_id, user_id, display_name, join_position, status, joined_at,
    eliminated_round, forfeit_reason, result_at
)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
ON CONFLICT (game_id, user_id) DO UPDATE
SET display_name = CASE
        WHEN EXCLUDED.display_name <> '' THEN EXCLUDED.display_name
        ELSE game_players.display_name
    END,
    join_position = EXCLUDED.join_position,
    status = EXCLUDED.status,
    joined_at = EXCLUDED.joined_at,
    eliminated_round = EXCLUDED.eliminated_round,
    forfeit_reason = EXCLUDED.forfeit_reason,
    result_at = EXCLUDED.result_at
"""

_UPSERT_ROUND_SQL = """
INSERT INTO rounds (
    id, game_id, number, status, started_at, deadline_at, resolved_at,
    outcome, winning_sign
)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
ON CONFLICT (id) DO UPDATE
SET status = EXCLUDED.status,
    started_at = EXCLUDED.started_at,
    deadline_at = EXCLUDED.deadline_at,
    resolved_at = EXCLUDED.resolved_at,
    outcome = EXCLUDED.outcome,
    winning_sign = EXCLUDED.winning_sign
WHERE rounds.game_id = EXCLUDED.game_id
RETURNING id
"""

_UPSERT_ROUND_PLAYER_SQL = """
INSERT INTO round_players (round_id, user_id, game_id, round_status)
VALUES ($1, $2, $3, $4)
ON CONFLICT (round_id, user_id) DO UPDATE
SET round_status = EXCLUDED.round_status
"""

_INSERT_VOTE_SQL = """
INSERT INTO votes (round_id, user_id, sign, created_at, vote_order)
VALUES ($1, $2, $3, $4, $5)
ON CONFLICT (round_id, user_id) DO NOTHING
"""


class GameRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def create(
        self,
        record: GameRecord,
        *,
        inbox_update_id: int | None = None,
    ) -> GameRecord:
        game = record.game
        invited_display_name = record.invited_display_name
        if invited_display_name is None and game.invited_user_id is not None:
            invited_display_name = record.display_names.get(game.invited_user_id)
        async with self._pool.acquire() as conn, conn.transaction():
            if inbox_update_id is not None:
                inbox_row = await conn.fetchrow(
                    "SELECT status FROM inbox WHERE update_id = $1 FOR UPDATE",
                    inbox_update_id,
                )
                if inbox_row is None:
                    raise InboxUpdateNotFound(f"inbox update {inbox_update_id} not found")
                if str(inbox_row["status"]) == "processed":
                    raise InboxUpdateAlreadyProcessed(
                        f"inbox update {inbox_update_id} already processed"
                    )
            try:
                row = await conn.fetchrow(
                    _INSERT_GAME_SQL,
                    game.id,
                    record.public_code,
                    record.chat_id,
                    record.thread_id,
                    record.message_id,
                    game.initiator_id,
                    game.game_type.value,
                    game.mode.value if game.mode is not None else None,
                    game.round_timeout_seconds,
                    game.round_timeout_selected,
                    game.max_players,
                    game.inactivity_timeout_seconds,
                    game.configuring_timeout_seconds,
                    game.status.value,
                    len(game.rounds),
                    game.result_user_id,
                    game.result_kind.value if game.result_kind is not None else None,
                    game.finish_reason.value if game.finish_reason is not None else None,
                    game.created_at,
                    game.started_at,
                    game.finished_at,
                    game.last_activity_at,
                    record.rematch_of,
                    game.invited_user_id,
                    invited_display_name,
                    game.creating_timeout_seconds,
                )
            except asyncpg.UniqueViolationError as exc:
                raise GameAlreadyExists(f"game {game.id} already exists") from exc
            if row is None:  # pragma: no cover - INSERT RETURNING always yields a row
                raise StorageError("game insert did not return a version")

            await self._sync_players(conn, game, record.display_names, delete_missing=False)
            await self._sync_rounds(conn, game, existing_round_ids=set())
            await self._update_current_round(conn, game)
            if inbox_update_id is not None:
                processed_at = await conn.fetchval("SELECT clock_timestamp()")
                await mark_inbox_processed_row(conn, inbox_update_id, processed_at)

        return replace(
            record,
            version=int(row["version"]),
            rounds_count=len(game.rounds),
            invited_display_name=invited_display_name,
        )

    async def get(
        self,
        game_id: str,
        *,
        for_update: bool = False,
        connection: DbConnection | None = None,
    ) -> GameRecord | None:
        if for_update:
            if connection is None or not connection.is_in_transaction():
                raise StorageError("for_update=True requires a caller-owned active transaction")
            return await self._load_record(connection, game_id, for_update=True)
        if connection is not None:
            return await self._load_record(connection, game_id, for_update=False)

        async with (
            self._pool.acquire() as conn,
            conn.transaction(
                isolation="repeatable_read",
                readonly=True,
            ),
        ):
            return await self._load_record(conn, game_id, for_update=False)

    async def server_now(self) -> datetime:
        async with self._pool.acquire() as conn:
            return cast(datetime, await conn.fetchval("SELECT clock_timestamp()"))

    async def get_by_card(self, chat_id: int, message_id: int) -> GameRecord | None:
        async with (
            self._pool.acquire() as conn,
            conn.transaction(
                isolation="repeatable_read",
                readonly=True,
            ),
        ):
            row = await conn.fetchrow(
                "SELECT id FROM games WHERE chat_id = $1 AND message_id = $2",
                chat_id,
                message_id,
            )
            if row is None:
                return None
            return await self._load_record(conn, str(row["id"]), for_update=False)

    async def get_by_public_code(self, public_code: str) -> GameRecord | None:
        async with (
            self._pool.acquire() as conn,
            conn.transaction(
                isolation="repeatable_read",
                readonly=True,
            ),
        ):
            row = await conn.fetchrow(
                "SELECT id FROM games WHERE public_code = upper($1)",
                public_code,
            )
            if row is None:
                return None
            return await self._load_record(conn, str(row["id"]), for_update=False)

    async def list_stoppable_games(
        self,
        chat_id: int,
        thread_id: int | None,
        initiator_id: int,
    ) -> list[GameReference]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, public_code FROM games "
                "WHERE chat_id = $1 "
                "AND thread_id IS NOT DISTINCT FROM $2 "
                "AND initiator_id = $3 "
                "AND status IN ('configuring', 'lobby', 'duel_pending', 'in_progress') "
                "ORDER BY created_at, id",
                chat_id,
                thread_id,
                initiator_id,
            )
        return [
            GameReference(game_id=str(row["id"]), public_code=str(row["public_code"]))
            for row in rows
        ]

    async def apply_transition(
        self,
        game_id: str,
        transition: Callable[[Game, datetime], Game],
        *,
        inbox_update_id: int | None = None,
        outbox: OutboxMessage | None = None,
        display_names: Mapping[int, str] | None = None,
        message_id: int | None = None,
    ) -> TransitionResult:
        async with self._pool.acquire() as conn, conn.transaction():
            if inbox_update_id is not None:
                inbox_row = await conn.fetchrow(
                    "SELECT status FROM inbox WHERE update_id = $1 FOR UPDATE",
                    inbox_update_id,
                )
                if inbox_row is None:
                    raise InboxUpdateNotFound(f"inbox update {inbox_update_id} not found")
                if str(inbox_row["status"]) == "processed":
                    current = await self._load_record(conn, game_id, for_update=True)
                    if current is None:
                        raise GameNotFound(f"game {game_id} not found")
                    return TransitionResult(
                        record=current,
                        changed=False,
                        duplicate=True,
                    )

            record = await self._load_record(conn, game_id, for_update=True)
            if record is None:
                raise GameNotFound(f"game {game_id} not found")

            now = await conn.fetchval("SELECT clock_timestamp()")
            new_game = transition(record.game, now)
            if new_game.id != record.game.id:
                raise StorageError("transition cannot change game id")

            changed = new_game != record.game
            if not changed:
                if inbox_update_id is not None:
                    await mark_inbox_processed_row(conn, inbox_update_id, now)
                return TransitionResult(record=record, changed=False)

            names = _merge_display_names(new_game, record.display_names, display_names)
            next_record = replace(
                record,
                game=new_game,
                version=record.version + 1,
                display_names=names,
                rounds_count=len(new_game.rounds),
            )

            await self._persist_existing(conn, record, next_record)
            if message_id is not None and next_record.message_id != message_id:
                await self._set_message_id(conn, game_id, message_id)
                next_record = replace(next_record, message_id=message_id)
            outbox_id: int | None = None
            if outbox is not None:
                outbox_id = await insert_outbox_row(
                    conn,
                    game_id=game_id,
                    kind=outbox.kind,
                    expected_version=next_record.version,
                    payload=outbox.payload,
                    inherit_pending_pause=True,
                )
            if inbox_update_id is not None:
                await mark_inbox_processed_row(conn, inbox_update_id, now)

            return TransitionResult(
                record=next_record,
                changed=True,
                outbox_id=outbox_id,
            )

    async def list_unfinished_game_ids(self) -> list[str]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id FROM games WHERE status <> ALL($1::text[]) ORDER BY created_at, id",
                [status.value for status in _TERMINAL_STATUSES],
            )
        return [str(row["id"]) for row in rows]

    async def delete_creating_game(self, game_id: str) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT status FROM games WHERE id = $1 FOR UPDATE",
                game_id,
            )
            if row is None or GameStatus(str(row["status"])) is not GameStatus.CREATING:
                return False
            await conn.execute("DELETE FROM games WHERE id = $1", game_id)
        return True

    async def list_cleanup_ready_game_ids(self, limit: int = 100) -> list[str]:
        if limit < 1:
            return []
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT g.id FROM games AS g "
                "WHERE g.status = ANY($1::text[]) "
                "AND g.message_id IS NOT NULL "
                "AND EXISTS (SELECT 1 FROM rounds AS r WHERE r.game_id = g.id) "
                "AND EXISTS ("
                "  SELECT 1 FROM outbox AS o "
                "  WHERE o.game_id = g.id AND o.status = 'sent' "
                "    AND o.expected_version = g.version"
                ") "
                "AND NOT EXISTS ("
                "  SELECT 1 FROM outbox AS o "
                "  WHERE o.game_id = g.id AND o.status <> 'sent'"
                ") "
                "ORDER BY g.finished_at, g.id LIMIT $2",
                [status.value for status in _TERMINAL_STATUSES],
                limit,
            )
        return [str(row["id"]) for row in rows]

    async def collect_metrics(self) -> dict[str, float]:
        async with self._pool.acquire() as conn:
            status_rows = await conn.fetch(
                "SELECT status, count(*) AS count FROM games GROUP BY status"
            )
            inbox_row = await conn.fetchrow(
                "SELECT "
                "count(*) FILTER (WHERE status = 'pending') AS pending, "
                "count(*) FILTER (WHERE status = 'failed') AS failed, "
                "COALESCE(MAX(EXTRACT(EPOCH FROM (clock_timestamp() - received_at))) "
                "  FILTER (WHERE status = 'pending'), 0) AS oldest_pending_age "
                "FROM inbox"
            )
            outbox_row = await conn.fetchrow(
                "SELECT "
                "count(*) FILTER (WHERE status = 'pending') AS pending, "
                "count(*) FILTER (WHERE status = 'processing') AS processing, "
                "count(*) FILTER (WHERE status = 'failed') AS failed, "
                "count(*) FILTER (WHERE status = 'pending' "
                "  AND next_attempt_at <= clock_timestamp()) AS due, "
                "COALESCE(MAX(EXTRACT(EPOCH FROM (clock_timestamp() - created_at))) "
                "  FILTER (WHERE status = 'pending'), 0) AS oldest_pending_age "
                "FROM outbox"
            )
            overdue_rounds = await conn.fetchval(
                "SELECT count(*) FROM rounds "
                "WHERE status = 'active' AND deadline_at IS NOT NULL "
                "AND deadline_at <= clock_timestamp()"
            )

        metrics: dict[str, float] = {f"games_{status.value}": 0.0 for status in GameStatus}
        for row in status_rows:
            metrics[f"games_{row['status']}"] = float(row["count"])
        metrics.update(
            {
                "inbox_pending": float(inbox_row["pending"]) if inbox_row else 0.0,
                "inbox_failed": float(inbox_row["failed"]) if inbox_row else 0.0,
                "inbox_oldest_pending_age_seconds": (
                    float(inbox_row["oldest_pending_age"]) if inbox_row else 0.0
                ),
                "outbox_pending": float(outbox_row["pending"]) if outbox_row else 0.0,
                "outbox_processing": (float(outbox_row["processing"]) if outbox_row else 0.0),
                "outbox_failed": float(outbox_row["failed"]) if outbox_row else 0.0,
                "outbox_due": float(outbox_row["due"]) if outbox_row else 0.0,
                "outbox_oldest_pending_age_seconds": (
                    float(outbox_row["oldest_pending_age"]) if outbox_row else 0.0
                ),
                "rounds_overdue": float(overdue_rounds or 0),
            }
        )
        return metrics

    async def cleanup_finished_inbox(self, retention_seconds: int) -> int:
        async with self._pool.acquire() as conn:
            return await cleanup_finished_inbox_rows(conn, retention_seconds)

    async def cleanup_operational_data(self, game_id: str) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT status, version, message_id FROM games WHERE id = $1 FOR UPDATE",
                game_id,
            )
            if (
                row is None
                or GameStatus(str(row["status"])) not in _TERMINAL_STATUSES
                or row["message_id"] is None
            ):
                return False
            has_incomplete = await conn.fetchval(
                "SELECT EXISTS (  SELECT 1 FROM outbox   WHERE game_id = $1 AND status <> 'sent')",
                game_id,
            )
            if has_incomplete:
                return False
            has_final_delivery = await conn.fetchval(
                "SELECT EXISTS ("
                "  SELECT 1 FROM outbox "
                "  WHERE game_id = $1 AND status = 'sent' "
                "    AND expected_version = $2"
                ")",
                game_id,
                int(row["version"]),
            )
            if not has_final_delivery:
                return False
            deleted = await conn.fetchval(
                "WITH removed AS ("
                "  DELETE FROM rounds WHERE game_id = $1 RETURNING id"
                ") SELECT count(*) FROM removed",
                game_id,
            )
        return bool(deleted)

    async def list_preparing_round_game_ids(self) -> list[str]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT g.id FROM games AS g "
                "JOIN rounds AS r ON r.id = g.current_round_id "
                "WHERE g.status = 'in_progress' AND r.status = 'preparing' "
                "AND NOT EXISTS ("
                "  SELECT 1 FROM outbox AS o "
                "  WHERE o.game_id = g.id AND o.status = 'pending'"
                ") "
                "ORDER BY g.created_at, g.id"
            )
        return [str(row["id"]) for row in rows]

    async def list_due_round_game_ids(self) -> list[str]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT g.id FROM games AS g "
                "JOIN rounds AS r ON r.id = g.current_round_id "
                "WHERE g.status = 'in_progress' "
                "AND r.status = 'active' "
                "AND r.deadline_at IS NOT NULL "
                "AND r.deadline_at <= clock_timestamp() "
                "ORDER BY r.deadline_at, g.id"
            )
        return [str(row["id"]) for row in rows]

    async def list_inactive_game_ids(self) -> list[str]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id FROM games "
                "WHERE status = 'in_progress' "
                "AND round_timeout_seconds IS NULL "
                "AND COALESCE(last_activity_at, started_at, created_at) "
                "+ inactivity_timeout_seconds * interval '1 second' "
                "<= clock_timestamp() "
                "ORDER BY created_at, id"
            )
        return [str(row["id"]) for row in rows]

    async def list_expired_configuring_game_ids(self) -> list[str]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id FROM games "
                "WHERE status = 'configuring' "
                "AND COALESCE(last_activity_at, created_at) "
                "+ configuring_timeout_seconds * interval '1 second' "
                "<= clock_timestamp() "
                "ORDER BY created_at, id"
            )
        return [str(row["id"]) for row in rows]

    async def list_expired_creating_game_ids(self) -> list[str]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id FROM games "
                "WHERE status = 'creating' AND message_id IS NULL "
                "AND created_at + creating_timeout_seconds * interval '1 second' "
                "<= clock_timestamp() "
                "ORDER BY created_at, id"
            )
        return [str(row["id"]) for row in rows]

    async def get_result(self, game_id: str) -> GameResult | None:
        async with (
            self._pool.acquire() as conn,
            conn.transaction(
                isolation="repeatable_read",
                readonly=True,
            ),
        ):
            row = await conn.fetchrow(
                "SELECT id, type, mode, rounds_count, result_user_id, result_kind, "
                "finish_reason, started_at, finished_at "
                "FROM games WHERE id = $1 AND status = ANY($2::text[])",
                game_id,
                [status.value for status in _TERMINAL_STATUSES],
            )
            if row is None:
                return None
            player_rows = await conn.fetch(
                "SELECT * FROM game_players WHERE game_id = $1 ORDER BY join_position, user_id",
                game_id,
            )

        players = tuple(self._player_from_row(player_row) for player_row in player_rows)
        names = {
            player.user_id: str(player_row["display_name"])
            for player, player_row in zip(players, player_rows, strict=True)
            if str(player_row["display_name"])
        }
        return GameResult(
            game_id=str(row["id"]),
            game_type=GameType(str(row["type"])),
            mode=GameMode(str(row["mode"])) if row["mode"] is not None else None,
            rounds_count=int(row["rounds_count"]),
            result_user_id=(
                int(row["result_user_id"]) if row["result_user_id"] is not None else None
            ),
            result_kind=(
                ResultKind(str(row["result_kind"])) if row["result_kind"] is not None else None
            ),
            finish_reason=(
                FinishReason(str(row["finish_reason"]))
                if row["finish_reason"] is not None
                else None
            ),
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            players=players,
            display_names=names,
        )

    async def _load_record(
        self,
        connection: DbConnection,
        game_id: str,
        *,
        for_update: bool,
    ) -> GameRecord | None:
        suffix = " FOR UPDATE" if for_update else ""
        row = await connection.fetchrow(
            f"SELECT * FROM games WHERE id = $1{suffix}",
            game_id,
        )
        if row is None:
            return None

        player_rows = await connection.fetch(
            "SELECT * FROM game_players WHERE game_id = $1 ORDER BY join_position, user_id",
            game_id,
        )
        round_rows = await connection.fetch(
            "SELECT * FROM rounds WHERE game_id = $1 ORDER BY number",
            game_id,
        )
        round_player_rows = await connection.fetch(
            "SELECT * FROM round_players WHERE game_id = $1 ORDER BY round_id, user_id",
            game_id,
        )
        vote_rows = await connection.fetch(
            "SELECT v.* FROM votes AS v "
            "JOIN rounds AS r ON r.id = v.round_id "
            "WHERE r.game_id = $1 ORDER BY v.round_id, v.vote_order, v.user_id",
            game_id,
        )

        players = tuple(self._player_from_row(player_row) for player_row in player_rows)
        participants: dict[str, set[int]] = {}
        for round_player_row in round_player_rows:
            round_key = str(round_player_row["round_id"])
            participants.setdefault(round_key, set()).add(int(round_player_row["user_id"]))

        votes: dict[str, list[tuple[int, Sign, datetime]]] = {}
        for vote_row in vote_rows:
            round_key = str(vote_row["round_id"])
            votes.setdefault(round_key, []).append(
                (
                    int(vote_row["user_id"]),
                    Sign(str(vote_row["sign"])),
                    vote_row["created_at"],
                )
            )

        rounds = tuple(
            Round(
                id=str(round_row["id"]),
                number=int(round_row["number"]),
                status=RoundStatus(str(round_row["status"])),
                participant_ids=frozenset(participants.get(str(round_row["id"]), set())),
                choices=tuple(
                    Choice(user_id=user_id, sign=sign, created_at=created_at)
                    for user_id, sign, created_at in votes.get(str(round_row["id"]), [])
                ),
                started_at=round_row["started_at"],
                deadline_at=round_row["deadline_at"],
                resolved_at=round_row["resolved_at"],
                outcome=(
                    RoundOutcome(str(round_row["outcome"]))
                    if round_row["outcome"] is not None
                    else None
                ),
                winning_sign=(
                    Sign(str(round_row["winning_sign"]))
                    if round_row["winning_sign"] is not None
                    else None
                ),
            )
            for round_row in round_rows
        )

        game = Game(
            id=str(row["id"]),
            game_type=GameType(str(row["type"])),
            initiator_id=int(row["initiator_id"]),
            max_players=int(row["max_players"]),
            created_at=row["created_at"],
            inactivity_timeout_seconds=int(row["inactivity_timeout_seconds"]),
            status=GameStatus(str(row["status"])),
            configuring_timeout_seconds=int(row["configuring_timeout_seconds"]),
            creating_timeout_seconds=int(row["creating_timeout_seconds"]),
            mode=GameMode(str(row["mode"])) if row["mode"] is not None else None,
            round_timeout_seconds=(
                int(row["round_timeout_seconds"])
                if row["round_timeout_seconds"] is not None
                else None
            ),
            round_timeout_selected=bool(row["round_timeout_selected"]),
            invited_user_id=(
                int(row["invited_user_id"]) if row["invited_user_id"] is not None else None
            ),
            players=players,
            rounds=rounds,
            result_user_id=(
                int(row["result_user_id"]) if row["result_user_id"] is not None else None
            ),
            result_kind=(
                ResultKind(str(row["result_kind"])) if row["result_kind"] is not None else None
            ),
            finish_reason=(
                FinishReason(str(row["finish_reason"]))
                if row["finish_reason"] is not None
                else None
            ),
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            last_activity_at=row["last_activity_at"],
        )
        display_names = {
            int(player_row["user_id"]): str(player_row["display_name"])
            for player_row in player_rows
            if str(player_row["display_name"])
        }
        return GameRecord(
            game=game,
            public_code=str(row["public_code"]),
            chat_id=int(row["chat_id"]),
            thread_id=int(row["thread_id"]) if row["thread_id"] is not None else None,
            message_id=int(row["message_id"]) if row["message_id"] is not None else None,
            version=int(row["version"]),
            rematch_of=str(row["rematch_of"]) if row["rematch_of"] is not None else None,
            display_names=display_names,
            rounds_count=int(row["rounds_count"]),
            invited_display_name=(
                str(row["invited_display_name"])
                if row["invited_display_name"] is not None
                else None
            ),
        )

    async def _set_message_id(
        self,
        connection: DbConnection,
        game_id: str,
        message_id: int,
    ) -> None:
        try:
            row = await connection.fetchrow(
                "UPDATE games SET message_id = $2 "
                "WHERE id = $1 AND (message_id IS NULL OR message_id = $2) "
                "RETURNING id",
                game_id,
                message_id,
            )
        except asyncpg.UniqueViolationError as exc:
            raise GameAlreadyExists("card message is already bound") from exc
        if row is None:
            raise StorageError("game card is already bound to another message")

    async def _persist_existing(
        self,
        connection: DbConnection,
        previous: GameRecord,
        next_record: GameRecord,
    ) -> None:
        game = next_record.game
        await self._sync_players(
            connection,
            game,
            next_record.display_names,
            delete_missing=True,
        )
        existing_round_ids = {
            str(row["id"])
            for row in await connection.fetch(
                "SELECT id FROM rounds WHERE game_id = $1",
                game.id,
            )
        }
        await self._sync_rounds(connection, game, existing_round_ids)

        current_round_id = game.current_round.id if game.current_round is not None else None
        row = await connection.fetchrow(
            _UPDATE_GAME_SQL,
            game.id,
            game.mode.value if game.mode is not None else None,
            game.round_timeout_seconds,
            game.round_timeout_selected,
            game.status.value,
            current_round_id,
            next_record.version,
            len(game.rounds),
            game.result_user_id,
            game.result_kind.value if game.result_kind is not None else None,
            game.finish_reason.value if game.finish_reason is not None else None,
            game.started_at,
            game.finished_at,
            game.last_activity_at,
            previous.version,
        )
        if row is None:
            raise RepositoryConflict(f"game {game.id} version changed concurrently")

    async def _sync_players(
        self,
        connection: DbConnection,
        game: Game,
        display_names: Mapping[int, str],
        *,
        delete_missing: bool,
    ) -> None:
        for position, player in enumerate(game.players):
            await connection.execute(
                _UPSERT_PLAYER_SQL,
                game.id,
                player.user_id,
                display_names.get(player.user_id, ""),
                position,
                player.status.value,
                player.joined_at,
                player.eliminated_round,
                player.forfeit_reason.value if player.forfeit_reason is not None else None,
                player.result_at,
            )
        if delete_missing:
            await connection.execute(
                "DELETE FROM game_players WHERE game_id = $1 AND user_id <> ALL($2::bigint[])",
                game.id,
                [player.user_id for player in game.players],
            )

    async def _sync_rounds(
        self,
        connection: DbConnection,
        game: Game,
        existing_round_ids: set[str],
    ) -> None:
        current_round_id = game.current_round.id if game.current_round is not None else None
        for round_ in game.rounds:
            if round_.id in existing_round_ids:
                await connection.execute(
                    "UPDATE rounds SET status = $3, started_at = $4, deadline_at = $5, "
                    "resolved_at = $6, outcome = $7, winning_sign = $8 "
                    "WHERE id = $1 AND game_id = $2",
                    round_.id,
                    game.id,
                    round_.status.value,
                    round_.started_at,
                    round_.deadline_at,
                    round_.resolved_at,
                    round_.outcome.value if round_.outcome is not None else None,
                    round_.winning_sign.value if round_.winning_sign is not None else None,
                )
            else:
                row = await connection.fetchrow(
                    _UPSERT_ROUND_SQL,
                    round_.id,
                    game.id,
                    round_.number,
                    round_.status.value,
                    round_.started_at,
                    round_.deadline_at,
                    round_.resolved_at,
                    round_.outcome.value if round_.outcome is not None else None,
                    round_.winning_sign.value if round_.winning_sign is not None else None,
                )
                if row is None:
                    raise StorageError(f"round {round_.id} belongs to another game")

            for participant_id in sorted(round_.participant_ids):
                await connection.execute(
                    _UPSERT_ROUND_PLAYER_SQL,
                    round_.id,
                    participant_id,
                    game.id,
                    self._round_player_status(
                        game,
                        round_,
                        participant_id,
                        is_current=round_.id == current_round_id,
                    ),
                )

            for order, choice in enumerate(round_.choices):
                await connection.execute(
                    _INSERT_VOTE_SQL,
                    round_.id,
                    choice.user_id,
                    choice.sign.value,
                    choice.created_at,
                    order,
                )

    async def _update_current_round(
        self,
        connection: DbConnection,
        game: Game,
    ) -> None:
        current_round_id = game.current_round.id if game.current_round is not None else None
        await connection.execute(
            "UPDATE games SET current_round_id = $2, rounds_count = $3 WHERE id = $1",
            game.id,
            current_round_id,
            len(game.rounds),
        )

    @staticmethod
    def _round_player_status(
        game: Game,
        round_: Round,
        user_id: int,
        *,
        is_current: bool,
    ) -> str:
        player = game.get_player(user_id)
        if player is None:
            raise StorageError(f"round participant {user_id} is not in game {game.id}")
        if (
            player.status in (PlayerStatus.ELIMINATED, PlayerStatus.FORFEIT)
            and player.eliminated_round == round_.number
        ):
            return player.status.value
        if is_current and player.status in (
            PlayerStatus.WINNER,
            PlayerStatus.LOSER,
            PlayerStatus.NO_RESULT,
        ):
            return player.status.value
        return PlayerStatus.ACTIVE.value

    @staticmethod
    def _player_from_row(row: asyncpg.Record) -> Player:
        return Player(
            user_id=int(row["user_id"]),
            status=PlayerStatus(str(row["status"])),
            joined_at=row["joined_at"],
            eliminated_round=(
                int(row["eliminated_round"]) if row["eliminated_round"] is not None else None
            ),
            forfeit_reason=(
                ForfeitReason(str(row["forfeit_reason"]))
                if row["forfeit_reason"] is not None
                else None
            ),
            result_at=row["result_at"],
        )


def _merge_display_names(
    game: Game,
    current: Mapping[int, str],
    updates: Mapping[int, str] | None,
) -> dict[int, str]:
    names = {
        user_id: name
        for user_id, name in current.items()
        if name and game.get_player(user_id) is not None
    }
    if updates:
        for user_id, name in updates.items():
            if not name or game.get_player(user_id) is None:
                continue
            names[user_id] = name
    return names
