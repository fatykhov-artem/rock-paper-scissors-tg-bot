from __future__ import annotations

from datetime import timedelta

import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import EditMessageText, SendMessage

from rps_bot.application.game_service import GameService
from rps_bot.domain.enums import (
    FinishReason,
    ForfeitReason,
    GameMode,
    GameStatus,
    PlayerStatus,
    RoundStatus,
    Sign,
)
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.infrastructure.task_repository import OutboxRepository
from rps_bot.telegram.game_worker import GameDeadlineWorker
from tests.support.game_flow import CHAT_ID, create_game_test_app

CARD_MESSAGE_ID = 777


async def _setup_active_game(
    service: GameService,
    repository: GameRepository,
    *,
    mode: GameMode = GameMode.WIN,
    round_timeout: int | None = 30,
    players: tuple[tuple[int, str], ...] = ((2, "Bob"), (3, "Cara")),
) -> GameRecord:
    record = await service.create_group_game(
        chat_id=CHAT_ID,
        thread_id=None,
        initiator_id=1,
        display_name="Alice",
    )
    game_id = record.game.id
    record = (await service.confirm_card(game_id, CARD_MESSAGE_ID)).record
    record = (await service.select_mode(game_id, 1, mode)).record
    record = (await service.select_round_timeout(game_id, 1, round_timeout)).record
    record = (await service.complete_configuration(game_id, 1)).record
    for user_id, name in players:
        record = (await service.join_lobby(game_id, user_id, name)).record
    record = (await service.start_group(game_id, 1)).record
    record = (await service.ensure_round_active(game_id)).record
    loaded = await repository.get(game_id)
    assert loaded is not None
    assert loaded.game.status is GameStatus.IN_PROGRESS
    return loaded


def _edits(requests: list[object]) -> list[EditMessageText]:
    return [item for item in requests if isinstance(item, EditMessageText)]


@pytest.mark.integration
async def test_worker_expires_timed_round_without_votes(migrated_database: str) -> None:
    database, repository, service, _, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 30)),
    )
    try:
        active = await _setup_active_game(
            service,
            repository,
            mode=GameMode.LOSE,
            players=((2, "Bob"),),
        )
        assert active.game.current_round is not None
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE rounds SET deadline_at = clock_timestamp() - interval '1 second' "
                "WHERE game_id = $1 AND id = $2",
                "game-1",
                active.game.current_round.id,
            )

        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        processed = await worker.run_once()

        record = await repository.get("game-1")
        assert record is not None
        assert processed >= 1
        assert record.game.status is GameStatus.FINISHED
        assert record.game.finish_reason is FinishReason.NO_ELIGIBLE_PLAYERS
        assert all(
            player.status is PlayerStatus.FORFEIT and player.forfeit_reason is ForfeitReason.TIMEOUT
            for player in record.game.players
        )
        edits = _edits(session.requests)
        assert len(edits) == 1
        edit = edits[0]
        assert edit.chat_id == CHAT_ID
        assert edit.message_id == CARD_MESSAGE_ID
        assert "🏁 <b>Проигравший не определён</b>" in (edit.text or "")
        assert "Никто не успел сделать ход" in (edit.text or "")
        assert "⚠️ <b>Технические поражения</b>" in (edit.text or "")
        assert "⌛ Время вышло" in (edit.text or "")
        assert edit.reply_markup is not None
        assert any(
            button.text == "🔄 Реванш"
            for row in edit.reply_markup.inline_keyboard
            for button in row
        )
        assert not any(isinstance(item, SendMessage) for item in session.requests)

        assert await worker.run_once() == 0
        assert len(_edits(session.requests)) == 1
    finally:
        await database.close()


@pytest.mark.integration
async def test_worker_reschedules_failed_card_delivery_and_retries(
    migrated_database: str,
) -> None:
    database, repository, service, _, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 30)),
    )
    try:
        active = await _setup_active_game(
            service,
            repository,
            mode=GameMode.LOSE,
            players=((2, "Bob"),),
        )
        assert active.game.current_round is not None
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE rounds SET deadline_at = clock_timestamp() - interval '1 second' "
                "WHERE game_id = $1 AND id = $2",
                "game-1",
                active.game.current_round.id,
            )
        session.edit_failures.append(RuntimeError("telegram unavailable"))
        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )

        assert await worker.run_once() == 0
        finished = await repository.get("game-1")
        assert finished is not None
        assert finished.game.status is GameStatus.FINISHED
        outbox = OutboxRepository(database.pool)
        pending = [
            item for item in await outbox.list_for_game("game-1") if item.status == "pending"
        ]
        assert pending
        assert not any(item.status == "sent" for item in await outbox.list_for_game("game-1"))

        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE outbox SET next_attempt_at = clock_timestamp() "
                "WHERE game_id = $1 AND status = 'pending'",
                "game-1",
            )
        assert await worker.run_once() >= 1
        assert all(item.status == "sent" for item in await outbox.list_for_game("game-1"))
        final_card = _edits(session.requests)[-1]
        assert "🏁 <b>Проигравший не определён</b>" in (final_card.text or "")
    finally:
        await database.close()


@pytest.mark.integration
async def test_worker_respects_retry_after_for_preparing_round_delivery(
    migrated_database: str,
) -> None:
    database, repository, service, _, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 20)),
    )
    try:
        await service.create_group_game(
            chat_id=CHAT_ID,
            thread_id=None,
            initiator_id=1,
            display_name="Alice",
        )
        await service.confirm_card("game-1", CARD_MESSAGE_ID)
        await service.select_mode("game-1", 1, GameMode.WIN)
        await service.select_round_timeout("game-1", 1, 30)
        await service.complete_configuration("game-1", 1)
        await service.join_lobby("game-1", 2, "Bob")
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE outbox SET status = 'sent' WHERE game_id = $1 AND status = 'pending'",
                "game-1",
            )
        started = await service.start_group("game-1", 1)
        assert started.record.game.current_round is not None
        assert started.record.game.current_round.status is RoundStatus.PREPARING

        session.edit_failures.append(
            TelegramRetryAfter(
                method=EditMessageText(
                    chat_id=CHAT_ID,
                    message_id=CARD_MESSAGE_ID,
                    text="retry",
                ),
                message="Too Many Requests",
                retry_after=30,
            )
        )
        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        assert await worker.run_once() == 0
        preparing = await repository.get("game-1")
        assert preparing is not None
        assert preparing.game.current_round is not None
        assert preparing.game.current_round.status is RoundStatus.PREPARING
        assert preparing.game.current_round.deadline_at is None
        outbox = OutboxRepository(database.pool)
        pending = [
            item for item in await outbox.list_for_game("game-1") if item.status == "pending"
        ]
        assert len(pending) == 1
        async with database.pool.acquire() as conn:
            db_now = await conn.fetchval("SELECT clock_timestamp()")
        assert pending[0].attempts == 1
        assert pending[0].next_attempt_at > db_now + timedelta(seconds=25)

        edits_before = len(_edits(session.requests))
        assert edits_before == 1
        assert await worker.run_once() == 0
        assert len(_edits(session.requests)) == edits_before
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE outbox SET next_attempt_at = clock_timestamp() "
                "WHERE game_id = $1 AND status = 'pending'",
                "game-1",
            )
        assert await worker.run_once() >= 1
        active = await repository.get("game-1")
        assert active is not None
        assert active.game.current_round is not None
        assert active.game.current_round.status is RoundStatus.ACTIVE
        assert active.game.current_round.deadline_at is not None
        edits = _edits(session.requests)
        assert len(edits) == 3
        assert "⏳ Готовим раунд 1" in (edits[1].text or "")
        assert "🎮 <b>Раунд 1</b> · <code>#A1B2</code>" in (edits[-1].text or "")
        assert edits[-1].reply_markup is not None
        assert all(item.status == "sent" for item in await outbox.list_for_game("game-1"))
    finally:
        await database.close()


@pytest.mark.integration
async def test_worker_preparing_fallback_persists_rate_limit_pause(
    migrated_database: str,
) -> None:
    database, repository, service, _, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 20)),
    )
    try:
        await service.create_group_game(
            chat_id=CHAT_ID,
            thread_id=None,
            initiator_id=1,
            display_name="Alice",
        )
        await service.confirm_card("game-1", CARD_MESSAGE_ID)
        await service.select_mode("game-1", 1, GameMode.WIN)
        await service.select_round_timeout("game-1", 1, 30)
        await service.complete_configuration("game-1", 1)
        await service.join_lobby("game-1", 2, "Bob")
        await service.start_group("game-1", 1)
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE outbox SET status = 'sent' WHERE game_id = $1 AND status = 'pending'",
                "game-1",
            )

        session.edit_failures.append(
            TelegramRetryAfter(
                method=EditMessageText(
                    chat_id=CHAT_ID,
                    message_id=CARD_MESSAGE_ID,
                    text="retry",
                ),
                message="Too Many Requests",
                retry_after=30,
            )
        )
        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        assert await worker.run_once() == 0
        preparing = await repository.get("game-1")
        assert preparing is not None
        assert preparing.game.current_round is not None
        assert preparing.game.current_round.status is RoundStatus.PREPARING
        assert preparing.game.current_round.deadline_at is None
        outbox = OutboxRepository(database.pool)
        pending = [
            item for item in await outbox.list_for_game("game-1") if item.status == "pending"
        ]
        assert len(pending) == 1
        async with database.pool.acquire() as conn:
            db_now = await conn.fetchval("SELECT clock_timestamp()")
        assert pending[0].next_attempt_at > db_now + timedelta(seconds=25)
        edits_before = len(_edits(session.requests))
        assert edits_before == 1

        assert await worker.run_once() == 0
        assert len(_edits(session.requests)) == edits_before
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE outbox SET next_attempt_at = clock_timestamp() "
                "WHERE game_id = $1 AND status = 'pending'",
                "game-1",
            )
        assert await worker.run_once() >= 1
        active = await repository.get("game-1")
        assert active is not None
        assert active.game.current_round is not None
        assert active.game.current_round.status is RoundStatus.ACTIVE
        assert active.game.current_round.deadline_at is not None
        assert len(_edits(session.requests)) == edits_before + 2
        final_card = _edits(session.requests)[-1]
        assert "🎮 <b>Раунд 1</b> · <code>#A1B2</code>" in (final_card.text or "")
        assert final_card.reply_markup is not None
        assert all(item.status == "sent" for item in await outbox.list_for_game("game-1"))
    finally:
        await database.close()


@pytest.mark.integration
async def test_worker_draw_creates_and_activates_next_round(migrated_database: str) -> None:
    database, repository, service, _, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 40)),
    )
    try:
        active = await _setup_active_game(service, repository)
        round_id = active.game.current_round.id
        await service.vote("game-1", 1, round_id, Sign.ROCK)
        await service.vote("game-1", 2, round_id, Sign.ROCK)
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE rounds SET deadline_at = clock_timestamp() - interval '1 second' "
                "WHERE game_id = $1 AND id = $2",
                "game-1",
                round_id,
            )

        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        assert await worker.run_once() >= 1

        record = await repository.get("game-1")
        assert record is not None
        assert record.game.status is GameStatus.IN_PROGRESS
        assert record.game.current_round is not None
        assert record.game.current_round.number == 2
        assert record.game.current_round.status is RoundStatus.ACTIVE
        assert record.game.current_round.participant_ids == frozenset({1, 2})
        assert record.game.current_round.deadline_at is not None
        async with database.pool.acquire() as conn:
            db_now = await conn.fetchval("SELECT clock_timestamp()")
        assert record.game.current_round.deadline_at > db_now
        assert record.game.get_player(3).status is PlayerStatus.FORFEIT
        assert record.game.get_player(3).forfeit_reason is ForfeitReason.TIMEOUT

        edits = _edits(session.requests)
        assert len(edits) == 2
        assert "⏳ Готовим раунд 2" in (edits[0].text or "")
        active_card = edits[-1]
        assert "🎮 <b>Раунд 2</b> · <code>#A1B2</code>" in (active_card.text or "")
        assert "🎯 <b>Сделали выбор 0/2</b>" in (active_card.text or "")
        assert "📋 <b>Итоги раунда 1</b>" in (active_card.text or "")
        assert "⌛ Cara · время вышло" in (active_card.text or "")
    finally:
        await database.close()


@pytest.mark.integration
async def test_worker_expires_untimed_game_after_24_hours_without_forfeit(
    migrated_database: str,
) -> None:
    database, repository, service, _, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 20)),
    )
    try:
        active = await _setup_active_game(
            service,
            repository,
            round_timeout=None,
            players=((2, "Bob"),),
        )
        assert active.game.current_round is not None
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE games SET last_activity_at = clock_timestamp() - interval '25 hours' "
                "WHERE id = $1",
                "game-1",
            )

        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        assert await worker.run_once() >= 1

        record = await repository.get("game-1")
        assert record is not None
        assert record.game.status is GameStatus.EXPIRED
        assert record.game.finish_reason is FinishReason.INACTIVITY
        assert all(
            player.status is PlayerStatus.NO_RESULT and player.forfeit_reason is None
            for player in record.game.players
        )
        assert record.game.current_round is None
        assert record.rounds_count == 1
        result = await repository.get_result("game-1")
        assert result is not None
        assert result.rounds_count == 1
        assert result.finish_reason is FinishReason.INACTIVITY
        async with database.pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM rounds WHERE game_id = $1",
                    "game-1",
                )
                == 0
            )
            assert (
                await conn.fetchval("SELECT count(*) FROM votes WHERE round_id LIKE 'round-%'") == 0
            )
        edits = _edits(session.requests)
        assert len(edits) == 1
        assert "<b>⌛ Игра закрыта</b>" in (edits[0].text or "")
        assert "За 24 часа никто не сделал ход. Результата нет." in (edits[0].text or "")
        assert edits[0].reply_markup is None
    finally:
        await database.close()


@pytest.mark.integration
async def test_worker_expires_abandoned_configuration(migrated_database: str) -> None:
    database, _, service, _, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    try:
        record = await service.create_group_game(
            chat_id=CHAT_ID,
            thread_id=None,
            initiator_id=1,
            display_name="Alice",
        )
        await service.confirm_card("game-1", CARD_MESSAGE_ID)
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE games SET last_activity_at = clock_timestamp() - interval '2 minutes' "
                "WHERE id = $1",
                "game-1",
            )

        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        assert await worker.run_once() >= 1

        loaded = await service.get_game("game-1")
        assert loaded is not None
        assert record.game.id == "game-1"
        assert loaded.game.status is GameStatus.EXPIRED
        assert loaded.game.finish_reason is FinishReason.INACTIVITY
        edits = _edits(session.requests)
        assert len(edits) == 1
        assert "<b>⌛ Игра закрыта</b>" in (edits[0].text or "")
        assert "Время настройки вышло. Начни заново командой /game" in (edits[0].text or "")
    finally:
        await database.close()
