from __future__ import annotations

import logging

import pytest

from rps_bot.domain.enums import GameMode
from rps_bot.telegram.game_worker import GameDeadlineWorker
from tests.support.game_flow import CHAT_ID, THREAD_ID, create_game_test_app


@pytest.mark.integration
async def test_worker_updates_gauges_and_logs_structured_metrics(
    migrated_database: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    database, _, service, _, dispatcher, _ = await create_game_test_app(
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
        metrics = dispatcher["metrics"]
        caplog.set_level(logging.INFO, logger="rps_bot.telegram.game_worker")
        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            metrics=metrics,
        )
        await worker.run_once()

        snapshot = metrics.snapshot()
        gauges = snapshot["gauges"]
        assert gauges["games_in_progress"] == 1.0
        assert gauges["inbox_pending"] >= 0.0
        assert gauges["outbox_pending"] >= 0.0
        assert gauges["rounds_overdue"] >= 0.0
        counters = snapshot["counters"]
        assert counters["worker_cycles_total"] >= 1.0
        assert any(
            getattr(record, "event_type", None) == "metrics_snapshot"
            and isinstance(getattr(record, "metrics", None), dict)
            for record in caplog.records
        )
    finally:
        await database.close()
