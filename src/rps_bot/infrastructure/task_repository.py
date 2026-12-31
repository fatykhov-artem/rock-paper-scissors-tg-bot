from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any

import asyncpg

from rps_bot.infrastructure.repository_models import (
    InboxItem,
    InboxUpdateNotFound,
    OutboxItem,
    StorageError,
    decode_payload,
    encode_payload,
)

if TYPE_CHECKING:
    from asyncpg.pool import PoolConnectionProxy

    type DbConnection = asyncpg.Connection[asyncpg.Record] | PoolConnectionProxy[asyncpg.Record]

INSERT_OUTBOX_SQL = """
INSERT INTO outbox (game_id, kind, expected_version, payload)
VALUES ($1, $2, $3, $4::jsonb)
RETURNING id
"""

INSERT_OUTBOX_WITH_PAUSE_SQL = """
INSERT INTO outbox (game_id, kind, expected_version, payload, next_attempt_at)
VALUES (
    $1,
    $2,
    $3,
    $4::jsonb,
    COALESCE(
        (
            SELECT max(pending.next_attempt_at)
            FROM outbox AS pending
            WHERE pending.game_id = $1
              AND pending.status = 'pending'
              AND pending.next_attempt_at > clock_timestamp()
        ),
        clock_timestamp()
    )
)
RETURNING id
"""

INSERT_OUTBOX_SCHEDULED_SQL = """
INSERT INTO outbox (game_id, kind, expected_version, payload, next_attempt_at)
VALUES ($1, $2, $3, $4::jsonb, $5)
RETURNING id
"""

MARK_INBOX_PROCESSED_SQL = """
UPDATE inbox
SET status = 'processed',
    processed_at = $2,
    attempts = attempts + 1
WHERE update_id = $1
  AND status <> 'processed'
RETURNING update_id
"""


async def insert_outbox_row(
    connection: DbConnection,
    *,
    game_id: str,
    kind: str,
    expected_version: int,
    payload: Mapping[str, Any],
    inherit_pending_pause: bool = False,
) -> int:
    if not kind.strip():
        raise StorageError("outbox kind must not be empty")
    sql = INSERT_OUTBOX_WITH_PAUSE_SQL if inherit_pending_pause else INSERT_OUTBOX_SQL
    row = await connection.fetchrow(
        sql,
        game_id,
        kind,
        expected_version,
        encode_payload(payload),
    )
    if row is None:  # pragma: no cover - INSERT RETURNING always yields a row
        raise StorageError("outbox insert did not return an id")
    return int(row["id"])


async def mark_inbox_processed_row(
    connection: DbConnection,
    update_id: int,
    processed_at: datetime,
) -> bool:
    row = await connection.fetchrow(
        MARK_INBOX_PROCESSED_SQL,
        update_id,
        processed_at,
    )
    return row is not None


async def cleanup_finished_inbox_rows(
    connection: DbConnection,
    retention_seconds: int,
) -> int:
    if retention_seconds < 1:
        raise StorageError("inbox retention must be positive")
    rows = await connection.fetch(
        "DELETE FROM inbox "
        "WHERE status IN ('processed', 'failed') "
        "AND COALESCE(processed_at, received_at) "
        "+ $1 * interval '1 second' <= clock_timestamp() "
        "RETURNING update_id",
        retention_seconds,
    )
    return len(rows)


def _inbox_item(row: asyncpg.Record) -> InboxItem:
    return InboxItem(
        update_id=int(row["update_id"]),
        payload=decode_payload(row["payload"]),
        received_at=row["received_at"],
        processed_at=row["processed_at"],
        status=str(row["status"]),
        attempts=int(row["attempts"]),
    )


def _outbox_item(row: asyncpg.Record) -> OutboxItem:
    return OutboxItem(
        id=int(row["id"]),
        game_id=str(row["game_id"]),
        kind=str(row["kind"]),
        expected_version=int(row["expected_version"]),
        payload=decode_payload(row["payload"]),
        status=str(row["status"]),
        attempts=int(row["attempts"]),
        next_attempt_at=row["next_attempt_at"],
        created_at=row["created_at"],
    )


class InboxRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def enqueue(
        self,
        update_id: int,
        payload: Mapping[str, Any],
        *,
        connection: DbConnection | None = None,
    ) -> bool:
        sql = """
            INSERT INTO inbox (update_id, payload)
            VALUES ($1, $2::jsonb)
            ON CONFLICT (update_id) DO NOTHING
            RETURNING update_id
        """
        encoded = encode_payload(payload)
        if connection is not None:
            row = await connection.fetchrow(sql, update_id, encoded)
            return row is not None

        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(sql, update_id, encoded)
            return row is not None

    async def enqueue_batch(
        self,
        items: Sequence[tuple[int, Mapping[str, Any]]],
    ) -> int:
        if not items:
            return 0
        sql = """
            INSERT INTO inbox (update_id, payload)
            VALUES ($1, $2::jsonb)
            ON CONFLICT (update_id) DO NOTHING
            RETURNING update_id
        """
        inserted = 0
        async with self._pool.acquire() as conn, conn.transaction():
            for update_id, payload in items:
                row = await conn.fetchrow(sql, update_id, encode_payload(payload))
                if row is not None:
                    inserted += 1
        return inserted

    async def max_update_id(self) -> int | None:
        async with self._pool.acquire() as conn:
            value = await conn.fetchval("SELECT max(update_id) FROM inbox")
        return int(value) if value is not None else None

    async def get(self, update_id: int) -> InboxItem | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM inbox WHERE update_id = $1",
                update_id,
            )
        return None if row is None else _inbox_item(row)

    async def record_failure(
        self,
        update_id: int,
        *,
        max_attempts: int | None = None,
    ) -> tuple[str, int]:
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT status, attempts FROM inbox WHERE update_id = $1 FOR UPDATE",
                update_id,
            )
            if row is None:
                raise InboxUpdateNotFound(f"inbox update {update_id} not found")
            status = str(row["status"])
            attempts = int(row["attempts"])
            if status == "processed":
                return ("processed", attempts)
            if status == "failed":
                return ("failed", attempts)
            attempts += 1
            if max_attempts is not None and attempts >= max_attempts:
                await conn.execute(
                    "UPDATE inbox SET status = 'failed', attempts = $2 WHERE update_id = $1",
                    update_id,
                    attempts,
                )
                return ("failed", attempts)
            await conn.execute(
                "UPDATE inbox SET status = 'pending', attempts = $2 WHERE update_id = $1",
                update_id,
                attempts,
            )
            return ("pending", attempts)

    async def cleanup_finished(self, retention_seconds: int) -> int:
        async with self._pool.acquire() as conn:
            return await cleanup_finished_inbox_rows(conn, retention_seconds)

    async def list_pending(self, limit: int = 100) -> list[InboxItem]:
        if limit < 1:
            return []
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM inbox WHERE status = 'pending' "
                "ORDER BY received_at, update_id LIMIT $1",
                limit,
            )
        return [_inbox_item(row) for row in rows]

    async def mark_processed(
        self,
        update_id: int,
        *,
        connection: DbConnection | None = None,
        now: datetime | None = None,
    ) -> bool:
        if connection is not None:
            processed_at = now or await connection.fetchval("SELECT clock_timestamp()")
            return await mark_inbox_processed_row(connection, update_id, processed_at)

        async with self._pool.acquire() as conn, conn.transaction():
            processed_at = now or await conn.fetchval("SELECT clock_timestamp()")
            return await mark_inbox_processed_row(conn, update_id, processed_at)

    async def mark_failed(self, update_id: int) -> bool:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE inbox SET status = 'failed', attempts = attempts + 1 "
                "WHERE update_id = $1 AND status <> 'processed' RETURNING update_id",
                update_id,
            )
        return row is not None


class OutboxRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def enqueue(
        self,
        game_id: str,
        kind: str,
        expected_version: int,
        payload: Mapping[str, Any],
        *,
        connection: DbConnection | None = None,
    ) -> int:
        if connection is not None:
            return await insert_outbox_row(
                connection,
                game_id=game_id,
                kind=kind,
                expected_version=expected_version,
                payload=payload,
            )

        async with self._pool.acquire() as conn, conn.transaction():
            return await insert_outbox_row(
                conn,
                game_id=game_id,
                kind=kind,
                expected_version=expected_version,
                payload=payload,
            )

    async def reschedule_or_enqueue_for_game(
        self,
        game_id: str,
        next_attempt_at: datetime,
        kind: str,
        expected_version: int,
        payload: Mapping[str, Any],
    ) -> int:
        if not kind.strip():
            raise StorageError("outbox kind must not be empty")
        encoded = encode_payload(payload)
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.fetchrow(
                "SELECT id FROM games WHERE id = $1 FOR UPDATE",
                game_id,
            )
            rows = await conn.fetch(
                "UPDATE outbox "
                "SET next_attempt_at = GREATEST(next_attempt_at, $2), "
                "    attempts = attempts + 1 "
                "WHERE game_id = $1 AND status = 'pending' RETURNING id",
                game_id,
                next_attempt_at,
            )
            if rows:
                return len(rows)
            row = await conn.fetchrow(
                INSERT_OUTBOX_SCHEDULED_SQL,
                game_id,
                kind,
                expected_version,
                encoded,
                next_attempt_at,
            )
        if row is None:  # pragma: no cover - INSERT RETURNING always yields a row
            raise StorageError("outbox insert did not return an id")
        return 1

    async def get(self, outbox_id: int) -> OutboxItem | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM outbox WHERE id = $1", outbox_id)
        return None if row is None else _outbox_item(row)

    async def list_for_game(self, game_id: str) -> list[OutboxItem]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM outbox WHERE game_id = $1 ORDER BY id",
                game_id,
            )
        return [_outbox_item(row) for row in rows]

    async def list_due_pending(self, limit: int = 100) -> list[OutboxItem]:
        if limit < 1:
            return []
        sql = """
            SELECT *
            FROM outbox
            WHERE status = 'pending'
              AND next_attempt_at <= clock_timestamp()
            ORDER BY next_attempt_at, id
            LIMIT $1
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, limit)
        return [_outbox_item(row) for row in rows]

    async def has_pending(self, game_id: str) -> bool:
        async with self._pool.acquire() as conn:
            return bool(
                await conn.fetchval(
                    "SELECT EXISTS ("
                    "  SELECT 1 FROM outbox "
                    "  WHERE game_id = $1 AND status = 'pending'"
                    ")",
                    game_id,
                )
            )

    async def has_pending_future(self, game_id: str) -> bool:
        async with self._pool.acquire() as conn:
            return bool(
                await conn.fetchval(
                    "SELECT EXISTS ("
                    "  SELECT 1 FROM outbox "
                    "  WHERE game_id = $1 AND status = 'pending' "
                    "    AND next_attempt_at > clock_timestamp()"
                    ")",
                    game_id,
                )
            )

    async def mark_pending_sent(self, outbox_id: int) -> bool:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE outbox SET status = 'sent' "
                "WHERE id = $1 AND status = 'pending' RETURNING id",
                outbox_id,
            )
        return row is not None

    async def reschedule_pending(self, outbox_id: int, next_attempt_at: datetime) -> bool:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE outbox "
                "SET next_attempt_at = $2, attempts = attempts + 1 "
                "WHERE id = $1 AND status = 'pending' RETURNING id",
                outbox_id,
                next_attempt_at,
            )
        return row is not None

    async def reschedule_pending_for_game(
        self,
        game_id: str,
        next_attempt_at: datetime,
    ) -> int:
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.fetchrow(
                "SELECT id FROM games WHERE id = $1 FOR UPDATE",
                game_id,
            )
            rows = await conn.fetch(
                "UPDATE outbox "
                "SET next_attempt_at = GREATEST(next_attempt_at, $2), "
                "    attempts = attempts + 1 "
                "WHERE game_id = $1 AND status = 'pending' RETURNING id",
                game_id,
                next_attempt_at,
            )
        return len(rows)

    async def claim_due(self, limit: int = 10) -> list[OutboxItem]:
        if limit < 1:
            return []
        sql = """
            WITH due AS (
                SELECT id
                FROM outbox
                WHERE status = 'pending'
                  AND next_attempt_at <= clock_timestamp()
                ORDER BY next_attempt_at, created_at, id
                LIMIT $1
                FOR UPDATE SKIP LOCKED
            )
            UPDATE outbox AS item
            SET status = 'processing',
                attempts = item.attempts + 1
            FROM due
            WHERE item.id = due.id
            RETURNING item.*
        """
        async with self._pool.acquire() as conn, conn.transaction():
            rows = await conn.fetch(sql, limit)
        items = [_outbox_item(row) for row in rows]
        return sorted(items, key=lambda item: (item.next_attempt_at, item.created_at, item.id))

    async def mark_sent(self, outbox_id: int) -> bool:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE outbox SET status = 'sent' "
                "WHERE id = $1 AND status = 'processing' RETURNING id",
                outbox_id,
            )
        return row is not None

    async def reschedule(self, outbox_id: int, next_attempt_at: datetime) -> bool:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE outbox SET status = 'pending', next_attempt_at = $2 "
                "WHERE id = $1 AND status = 'processing' RETURNING id",
                outbox_id,
                next_attempt_at,
            )
        return row is not None

    async def mark_failed(self, outbox_id: int) -> bool:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE outbox SET status = 'failed' "
                "WHERE id = $1 AND status = 'processing' RETURNING id",
                outbox_id,
            )
        return row is not None
