from __future__ import annotations

import asyncio

import pytest

from rps_bot.infrastructure.task_repository import InboxRepository, OutboxRepository
from tests.support.storage import connect_repository, make_lobby_record


@pytest.mark.integration
async def test_inbox_enqueue_is_idempotent_and_processing_is_tracked(
    migrated_database: str,
) -> None:
    database, _ = await connect_repository(migrated_database)
    try:
        inbox = InboxRepository(database.pool)

        assert await inbox.enqueue(10, {"update_id": 10, "text": "first"}) is True
        assert await inbox.enqueue(10, {"update_id": 10, "text": "second"}) is False
        assert await inbox.enqueue(11, {"update_id": 11}) is True

        item = await inbox.get(10)
        pending = await inbox.list_pending()
        assert item is not None
        assert item.payload == {"update_id": 10, "text": "first"}
        assert item.status == "pending"
        assert item.attempts == 0
        assert item.processed_at is None
        assert [entry.update_id for entry in pending] == [10, 11]

        assert await inbox.mark_processed(10) is True
        assert await inbox.mark_processed(10) is False
        processed = await inbox.get(10)
        assert processed is not None
        assert processed.status == "processed"
        assert processed.attempts == 1
        assert processed.processed_at is not None

        assert await inbox.mark_failed(11) is True
        failed = await inbox.get(11)
        assert failed is not None
        assert failed.status == "failed"
        assert failed.attempts == 1
        assert await inbox.list_pending() == []
    finally:
        await database.close()


@pytest.mark.integration
async def test_outbox_enqueue_claim_sent_and_reschedule_flow(
    migrated_database: str,
) -> None:
    database, games = await connect_repository(migrated_database)
    try:
        await games.create(make_lobby_record(game_id="game-1", players=(1,)))
        outbox = OutboxRepository(database.pool)

        first_id = await outbox.enqueue(
            "game-1",
            "card.update",
            1,
            {"stage": "lobby"},
        )
        second_id = await outbox.enqueue(
            "game-1",
            "card.final",
            2,
            {"stage": "finished"},
        )

        claimed = await outbox.claim_due(10)
        assert [item.id for item in claimed] == [first_id, second_id]
        assert all(item.status == "processing" for item in claimed)
        assert all(item.attempts == 1 for item in claimed)
        assert await outbox.claim_due(10) == []

        assert await outbox.mark_sent(first_id) is True
        assert await outbox.mark_sent(first_id) is False
        sent = await outbox.get(first_id)
        assert sent is not None
        assert sent.status == "sent"

        future = await database.pool.fetchval("SELECT clock_timestamp() + interval '5 minutes'")
        assert await outbox.reschedule(second_id, future) is True
        assert await outbox.reschedule(second_id, future) is False
        rescheduled = await outbox.get(second_id)
        assert rescheduled is not None
        assert rescheduled.status == "pending"
        assert rescheduled.next_attempt_at == future
        assert await outbox.claim_due(10) == []

        third_id = await outbox.enqueue("game-1", "card.update", 2, {})
        assert [item.id for item in await outbox.claim_due(10)] == [third_id]
        assert await outbox.mark_failed(third_id) is True
        failed = await outbox.get(third_id)
        assert failed is not None
        assert failed.status == "failed"
    finally:
        await database.close()


@pytest.mark.integration
async def test_two_outbox_claimers_do_not_take_the_same_task(
    migrated_database: str,
) -> None:
    database, games = await connect_repository(migrated_database)
    try:
        await games.create(make_lobby_record(game_id="game-1", players=(1,)))
        outbox = OutboxRepository(database.pool)
        await outbox.enqueue("game-1", "card.update", 1, {"only": "once"})

        first, second = await asyncio.gather(
            outbox.claim_due(1),
            outbox.claim_due(1),
        )
        claimed = [*first, *second]

        assert len(claimed) == 1
        assert claimed[0].attempts == 1
        assert claimed[0].status == "processing"
    finally:
        await database.close()
