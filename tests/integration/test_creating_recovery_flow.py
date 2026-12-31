from __future__ import annotations

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError, TelegramRetryAfter
from aiogram.methods import SendMessage

from rps_bot.domain.enums import FinishReason, GameStatus, PlayerStatus
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.telegram.game_worker import GameDeadlineWorker
from tests.support.game_flow import CHAT_ID, UpdateCounter, create_game_test_app, send_game_command


async def _get(repository: GameRepository, game_id: str):
    record = await repository.get(game_id)
    assert record is not None
    return record


@pytest.mark.integration
async def test_worker_expires_uncertain_creating_game_and_notifies_initiator(
    migrated_database: str,
) -> None:
    database, repository, service, _, dispatcher, session = await create_game_test_app(
        migrated_database,
        creating_timeout_seconds=1,
        game_ids=("game-1", "game-2"),
        public_codes=("A1B2", "C3D4"),
    )
    try:
        await service.create_group_game(
            chat_id=CHAT_ID,
            thread_id=77,
            initiator_id=1,
            display_name="Alice",
        )
        await service.create_group_game(
            chat_id=CHAT_ID,
            thread_id=77,
            initiator_id=1,
            display_name="Alice",
        )
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE games SET created_at = clock_timestamp() - interval '2 seconds' "
                "WHERE id = 'game-1'"
            )
        metrics = dispatcher["metrics"]
        worker = GameDeadlineWorker(service, dispatcher["game_publisher"], metrics=metrics)
        assert await worker.run_once() >= 1

        expired = await _get(repository, "game-1")
        assert expired.game.status is GameStatus.EXPIRED
        assert expired.game.finish_reason is FinishReason.SYSTEM_FAILURE
        assert expired.message_id is None
        assert expired.game.result_user_id is None
        initiator = expired.game.get_player(1)
        assert initiator is not None
        assert initiator.status is PlayerStatus.NO_RESULT
        assert initiator.forfeit_reason is None
        recent = await _get(repository, "game-2")
        assert recent.game.status is GameStatus.CREATING
        async with database.pool.acquire() as conn:
            outbox_count = await conn.fetchval(
                "SELECT count(*) FROM outbox WHERE game_id = 'game-1'"
            )
            assert outbox_count == 0
        notifications = [item for item in session.requests if isinstance(item, SendMessage)]
        assert len(notifications) == 1
        assert notifications[0].chat_id == 1
        notice_text = notifications[0].text or ""
        assert "⚠️ <b>Игра не создана</b>" in notice_text
        assert "Не удалось подтвердить отправку карточки. Начни новую игру командой /game." in (
            notice_text
        )
        assert "#A1B2" in notice_text
        assert "🔎 Код ошибки · <code>RPS-" in notice_text
        assert not any(item.chat_id == CHAT_ID for item in notifications)
        counters = metrics.snapshot()["counters"]
        assert counters["games_creating_expired_total"] == 1
        assert await worker.run_once() == 0
        assert len([item for item in session.requests if isinstance(item, SendMessage)]) == 1
    finally:
        await database.close()


@pytest.mark.integration
async def test_ambiguous_initial_send_is_kept_for_recovery_expiry(
    migrated_database: str,
) -> None:
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        creating_timeout_seconds=1,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    counter = UpdateCounter()
    try:
        session.send_failures.append(
            TelegramNetworkError(
                method=SendMessage(chat_id=CHAT_ID, text="timeout"),
                message="Timeout while sending",
            )
        )
        await send_game_command(bot, dispatcher, session, counter)
        creating = await _get(repository, "game-1")
        assert creating.game.status is GameStatus.CREATING
        assert creating.message_id is None
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE games SET created_at = clock_timestamp() - interval '2 seconds' "
                "WHERE id = 'game-1'"
            )
        metrics = dispatcher["metrics"]
        worker = GameDeadlineWorker(service, dispatcher["game_publisher"], metrics=metrics)
        assert await worker.run_once() >= 1
        expired = await _get(repository, "game-1")
        assert expired.game.status is GameStatus.EXPIRED
        assert expired.game.finish_reason is FinishReason.SYSTEM_FAILURE
        assert expired.game.result_user_id is None
        personal_notices = [
            item for item in session.requests if isinstance(item, SendMessage) and item.chat_id == 1
        ]
        assert len(personal_notices) == 1
        assert "⚠️ <b>Игра не создана</b>" in (personal_notices[0].text or "")
        assert "Не удалось подтвердить отправку карточки" in (personal_notices[0].text or "")
    finally:
        await database.close()


@pytest.mark.integration
async def test_initial_send_rate_limit_is_kept_for_recovery_expiry(
    migrated_database: str,
) -> None:
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        creating_timeout_seconds=1,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    counter = UpdateCounter()
    try:
        session.send_failures.append(
            TelegramRetryAfter(
                method=SendMessage(chat_id=CHAT_ID, text="retry"),
                message="Too Many Requests",
                retry_after=30,
            )
        )
        await send_game_command(bot, dispatcher, session, counter)
        creating = await _get(repository, "game-1")
        assert creating.game.status is GameStatus.CREATING
        assert creating.message_id is None
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE games SET created_at = clock_timestamp() - interval '2 seconds' "
                "WHERE id = 'game-1'"
            )
        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            metrics=dispatcher["metrics"],
        )
        assert await worker.run_once() >= 1
        expired = await _get(repository, "game-1")
        assert expired.game.status is GameStatus.EXPIRED
        assert expired.game.finish_reason is FinishReason.SYSTEM_FAILURE
        assert any(
            isinstance(item, SendMessage)
            and item.chat_id == 1
            and "⚠️ <b>Игра не создана</b>" in (item.text or "")
            and "Не удалось подтвердить отправку карточки" in (item.text or "")
            for item in session.requests
        )
    finally:
        await database.close()


@pytest.mark.integration
async def test_known_initial_send_rejection_removes_creating_game(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
    )
    counter = UpdateCounter()
    try:
        session.send_failures.append(
            TelegramBadRequest(
                method=SendMessage(chat_id=CHAT_ID, text="bad"),
                message="Bad Request: chat not found",
            )
        )
        await send_game_command(bot, dispatcher, session, counter)
        assert await repository.get("game-1") is None
    finally:
        await database.close()
