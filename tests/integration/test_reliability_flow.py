from __future__ import annotations

import pytest

from rps_bot.domain.enums import GameMode, Sign
from rps_bot.infrastructure.task_repository import InboxRepository, OutboxRepository
from rps_bot.telegram.game_worker import GameDeadlineWorker
from tests.support.game_flow import CHAT_ID, THREAD_ID, create_game_test_app, last_edit


@pytest.mark.integration
async def test_stale_outbox_row_cannot_overwrite_latest_final_card(
    migrated_database: str,
) -> None:
    database, repository, service, _, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 10)),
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
        active = await repository.get("game-1")
        assert active is not None
        assert active.game.current_round is not None
        round_id = active.game.current_round.id
        await service.vote("game-1", 1, round_id, Sign.ROCK)
        await service.vote("game-1", 2, round_id, Sign.SCISSORS)

        metrics = dispatcher["metrics"]
        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            metrics=metrics,
        )
        assert await worker.run_once() >= 1
        final_edit = last_edit(session.requests)
        assert final_edit is not None
        assert "Игра #A1B2 завершена" in (final_edit.text or "")
        assert "Победитель: Alice" in (final_edit.text or "")
        assert "Игра #A1B2 · Раунд" not in (final_edit.text or "")
        edits_before = len(session.requests)

        outbox = OutboxRepository(database.pool)
        stale_id = await outbox.enqueue("game-1", "card.update", 1, {})
        assert await worker.run_once() >= 1
        stale_item = await outbox.get(stale_id)
        assert stale_item is not None
        assert stale_item.status == "sent"
        stale_edit = last_edit(session.requests)
        assert stale_edit is not None
        assert len(session.requests) > edits_before
        assert "Игра #A1B2 завершена" in (stale_edit.text or "")
        assert "Победитель: Alice" in (stale_edit.text or "")
        assert "Игра #A1B2 · Раунд" not in (stale_edit.text or "")
        assert stale_edit.reply_markup is not None
    finally:
        await database.close()


@pytest.mark.integration
async def test_worker_cleans_finished_inbox_by_retention(
    migrated_database: str,
) -> None:
    database, _, service, _, dispatcher, _ = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    try:
        inbox = InboxRepository(database.pool)
        await inbox.enqueue(11, {"old": True})
        await inbox.enqueue(12, {"recent": True})
        await inbox.enqueue(13, {"pending": True})
        await inbox.mark_processed(11)
        await inbox.mark_processed(12)
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE inbox SET received_at = clock_timestamp() - interval '2 hours', "
                "processed_at = clock_timestamp() - interval '2 hours' "
                "WHERE update_id = 11"
            )
        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            inbox_retention_seconds=3600,
        )
        await worker.run_once()
        assert await inbox.get(11) is None
        assert await inbox.get(12) is not None
        assert await inbox.get(13) is not None
    finally:
        await database.close()
