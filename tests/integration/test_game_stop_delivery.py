from __future__ import annotations

from datetime import timedelta

import pytest
from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import EditMessageText

from rps_bot.domain.enums import (
    FinishReason,
    GameStatus,
    PlayerStatus,
    RoundStatus,
    Sign,
)
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.infrastructure.task_repository import OutboxRepository
from rps_bot.telegram.game_callbacks import (
    ACTION_CREATE,
    ACTION_JOIN,
    ACTION_MODE,
    ACTION_START,
    ACTION_SURRENDER,
    ACTION_SURRENDER_CONFIRM,
    ACTION_TIME,
    ACTION_VOTE,
    VALUE_TIMEOUT_30,
    VALUE_WIN,
    encode_game_callback,
)
from rps_bot.telegram.game_worker import GameDeadlineWorker
from tests.support.game_flow import (
    CHAT_ID,
    UpdateCounter,
    answer_callback,
    click_game_callback,
    create_game_test_app,
    edit_messages,
    group_send_messages,
    last_edit,
    send_game_command,
)
from tests.support.telegram import RecordingSession


async def _get(repository: GameRepository, game_id: str = "game-1") -> GameRecord:
    record = await repository.get(game_id)
    assert record is not None
    return record


async def _create_lobby(
    bot: Bot,
    dispatcher: Dispatcher,
    session: RecordingSession,
    counter: UpdateCounter,
    repository: GameRepository,
    *,
    game_id: str = "game-1",
    join_players: tuple[tuple[int, str], ...] = ((2, "Bob"),),
) -> GameRecord:
    await send_game_command(bot, dispatcher, session, counter)
    record = await _get(repository, game_id)
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_MODE, game_id, VALUE_WIN),
        record=record,
    )
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_TIME, game_id, VALUE_TIMEOUT_30),
        record=record,
    )
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_CREATE, game_id),
        record=record,
    )
    for user_id, name in join_players:
        await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_JOIN, game_id),
            record=record,
            user_id=user_id,
            name=name,
        )
    return await _get(repository, game_id)


async def _start_game(
    bot: Bot,
    dispatcher: Dispatcher,
    session: RecordingSession,
    counter: UpdateCounter,
    repository: GameRepository,
    *,
    game_id: str = "game-1",
) -> GameRecord:
    record = await _get(repository, game_id)
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_START, game_id),
        record=record,
    )
    return await _get(repository, game_id)


@pytest.mark.integration
async def test_stop_command_without_target_stops_single_active_game(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 20)),
    )
    counter = UpdateCounter()
    try:
        await _create_lobby(bot, dispatcher, session, counter, repository)
        active = await _start_game(bot, dispatcher, session, counter, repository)
        assert active.game.status is GameStatus.IN_PROGRESS

        requests = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="stop",
            text="/stop",
        )

        assert any(
            getattr(item, "chat_id", None) == 1
            and getattr(item, "text", None) == "⛔ Игра #A1B2 остановлена"
            for item in requests
        )
        card_edit = last_edit(requests)
        assert card_edit is not None
        assert card_edit.chat_id == CHAT_ID
        assert "<b>⛔ Игра остановлена</b>" in (card_edit.text or "")
        assert card_edit.reply_markup is None
        stopped = await _get(repository)
        assert stopped.game.status is GameStatus.CANCELLED
        assert stopped.game.finish_reason is FinishReason.STOPPED_BY_INITIATOR
        outbox = OutboxRepository(database.pool)
        items = await outbox.list_for_game("game-1")
        assert items
        assert all(item.status == "sent" for item in items)
    finally:
        await database.close()


@pytest.mark.integration
async def test_stop_command_ambiguity_code_and_reply_permissions(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1", "game-2"),
        public_codes=("A1B2", "C3D4"),
    )
    counter = UpdateCounter()
    try:
        await send_game_command(bot, dispatcher, session, counter)
        await send_game_command(bot, dispatcher, session, counter)
        first = await _get(repository, "game-1")
        second = await _get(repository, "game-2")

        ambiguous = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="stop",
            text="/stop",
        )
        notice = [item for item in ambiguous if getattr(item, "chat_id", None) == 1]
        assert len(notice) == 1
        text = getattr(notice[0], "text", "") or ""
        assert "#A1B2" in text and "#C3D4" in text
        assert (await _get(repository, "game-1")).game.status is GameStatus.CONFIGURING
        assert (await _get(repository, "game-2")).game.status is GameStatus.CONFIGURING
        assert last_edit(ambiguous) is None

        by_code = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="stop",
            text="/stop #C3D4",
        )
        assert any("#C3D4 остановлена" in (getattr(item, "text", None) or "") for item in by_code)
        assert (await _get(repository, "game-2")).game.status is GameStatus.CANCELLED
        assert (await _get(repository, "game-1")).game.status is GameStatus.CONFIGURING
        edited_second = last_edit(by_code)
        assert edited_second is not None
        assert edited_second.message_id == second.message_id

        foreign_reply = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="stop",
            text="/stop",
            user_id=2,
            name="Bob",
            reply_to_message_id=first.message_id,
        )
        assert any(
            getattr(item, "chat_id", None) == 2
            and getattr(item, "text", None) == "Остановить игру может только её создатель."
            for item in foreign_reply
        )
        assert last_edit(foreign_reply) is None
        assert (await _get(repository, "game-1")).game.status is GameStatus.CONFIGURING

        by_reply = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="stop",
            text="/stop",
            reply_to_message_id=first.message_id,
        )
        assert any(
            getattr(item, "chat_id", None) == 1
            and "#A1B2 остановлена" in (getattr(item, "text", None) or "")
            for item in by_reply
        )
        assert (await _get(repository, "game-1")).game.status is GameStatus.CANCELLED
        edited_first = last_edit(by_reply)
        assert edited_first is not None
        assert edited_first.message_id == first.message_id
    finally:
        await database.close()


@pytest.mark.integration
async def test_failed_start_card_edit_keeps_round_preparing_until_retry(
    migrated_database: str,
) -> None:
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 20)),
    )
    counter = UpdateCounter()
    try:
        lobby = await _create_lobby(
            bot,
            dispatcher,
            session,
            counter,
            repository,
        )
        session.edit_failures.append(RuntimeError("edit failed"))
        started = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_START, "game-1"),
            record=lobby,
        )
        assert answer_callback(started).text is None

        preparing = await _get(repository)
        assert preparing.game.status is GameStatus.IN_PROGRESS
        assert preparing.game.current_round is not None
        assert preparing.game.current_round.status is RoundStatus.PREPARING
        assert preparing.game.current_round.deadline_at is None
        assert preparing.version == 5

        outbox = OutboxRepository(database.pool)
        pending = [
            item for item in await outbox.list_for_game("game-1") if item.status == "pending"
        ]
        assert len(pending) == 1
        async with database.pool.acquire() as conn:
            db_now = await conn.fetchval("SELECT clock_timestamp()")
        assert pending[0].attempts == 1
        assert pending[0].next_attempt_at > db_now
        edits_before = len(edit_messages(session.requests))

        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        assert await worker.run_once() == 0
        assert len(edit_messages(session.requests)) == edits_before
        still_preparing = await _get(repository)
        assert still_preparing.game.current_round is not None
        assert still_preparing.game.current_round.status is RoundStatus.PREPARING
        assert still_preparing.game.current_round.deadline_at is None

        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE outbox SET next_attempt_at = clock_timestamp() "
                "WHERE game_id = $1 AND status = 'pending'",
                "game-1",
            )
        assert await worker.run_once() >= 1

        active = await _get(repository)
        assert active.game.current_round is not None
        assert active.game.current_round.status is RoundStatus.ACTIVE
        assert active.game.current_round.deadline_at is not None
        assert active.version == 6
        assert all(item.status == "sent" for item in await outbox.list_for_game("game-1"))
        last = last_edit(session.requests)
        assert last is not None
        assert "🎮 <b>Раунд 1</b> · <code>#A1B2</code>" in (last.text or "")
        assert last.reply_markup is not None
    finally:
        await database.close()


@pytest.mark.integration
async def test_handler_rate_limit_reschedules_outbox_with_telegram_pause(
    migrated_database: str,
) -> None:
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 20)),
    )
    counter = UpdateCounter()
    try:
        await _create_lobby(bot, dispatcher, session, counter, repository)
        active = await _start_game(bot, dispatcher, session, counter, repository)
        assert active.game.current_round is not None
        session.edit_failures.append(
            TelegramRetryAfter(
                method=EditMessageText(
                    chat_id=CHAT_ID,
                    message_id=active.message_id or 1,
                    text="retry",
                ),
                message="Too Many Requests",
                retry_after=30,
            )
        )

        voted = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(
                ACTION_VOTE,
                "game-1",
                f"1.{Sign.ROCK.value}",
            ),
            record=active,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(voted).text == "🎯 Твой выбор принят · ✊ Камень"
        current = await _get(repository)
        assert current.game.current_round is not None
        assert len(current.game.current_round.choices) == 1

        outbox = OutboxRepository(database.pool)
        pending = [
            item for item in await outbox.list_for_game("game-1") if item.status == "pending"
        ]
        assert len(pending) == 1
        async with database.pool.acquire() as conn:
            db_now = await conn.fetchval("SELECT clock_timestamp()")
        assert pending[0].attempts == 1
        assert pending[0].next_attempt_at > db_now + timedelta(seconds=25)
        assert dispatcher["metrics"].snapshot()["counters"]["telegram_429_total"] >= 1
        edits_before = len(edit_messages(session.requests))

        second = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(
                ACTION_VOTE,
                "game-1",
                f"1.{Sign.ROCK.value}",
            ),
            record=current,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(second).text == "🎯 Твой выбор принят · ✊ Камень"
        assert edit_messages(second) == []
        assert len(edit_messages(session.requests)) == edits_before
        drawn = await _get(repository)
        assert drawn.game.current_round is not None
        assert drawn.game.current_round.number == 2
        assert drawn.game.current_round.status is RoundStatus.PREPARING
        pending = [
            item for item in await outbox.list_for_game("game-1") if item.status == "pending"
        ]
        assert len(pending) == 2
        async with database.pool.acquire() as conn:
            db_now = await conn.fetchval("SELECT clock_timestamp()")
        assert all(item.next_attempt_at > db_now + timedelta(seconds=25) for item in pending)
        assert len({item.next_attempt_at for item in pending}) == 1

        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        assert await worker.run_once() == 0
        assert len(edit_messages(session.requests)) == edits_before
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE outbox SET next_attempt_at = clock_timestamp() "
                "WHERE game_id = $1 AND status = 'pending'",
                "game-1",
            )
        assert await worker.run_once() >= 1
        refreshed = last_edit(session.requests)
        assert refreshed is not None
        assert "🎮 <b>Раунд 2</b> · <code>#A1B2</code>" in (refreshed.text or "")
        assert "🎯 <b>Сделали выбор 0/2</b>" in (refreshed.text or "")
        active_round = await _get(repository)
        assert active_round.game.current_round is not None
        assert active_round.game.current_round.status is RoundStatus.ACTIVE
        assert active_round.game.current_round.deadline_at is not None
        assert all(item.status == "sent" for item in await outbox.list_for_game("game-1"))
    finally:
        await database.close()


@pytest.mark.integration
async def test_failed_final_edit_is_retried_from_outbox(
    migrated_database: str,
) -> None:
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 20)),
    )
    counter = UpdateCounter()
    try:
        await _create_lobby(bot, dispatcher, session, counter, repository)
        active = await _start_game(bot, dispatcher, session, counter, repository)
        assert active.game.current_round is not None
        first_vote = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(
                ACTION_VOTE,
                "game-1",
                f"1.{Sign.ROCK.value}",
            ),
            record=active,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(first_vote).text == "🎯 Твой выбор принят · ✊ Камень"
        record = await _get(repository)

        session.edit_failures.append(RuntimeError("network"))
        final_vote = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(
                ACTION_VOTE,
                "game-1",
                f"1.{Sign.SCISSORS.value}",
            ),
            record=record,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(final_vote).text == "🎯 Твой выбор принят · ✌️ Ножницы"
        finished = await _get(repository)
        assert finished.game.status is GameStatus.FINISHED
        outbox = OutboxRepository(database.pool)
        pending = [
            item for item in await outbox.list_for_game("game-1") if item.status == "pending"
        ]
        assert len(pending) == 1
        async with database.pool.acquire() as conn:
            db_now = await conn.fetchval("SELECT clock_timestamp()")
        assert pending[0].attempts == 1
        assert pending[0].next_attempt_at > db_now + timedelta(seconds=1)
        edits_before = len(edit_messages(session.requests))

        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        assert await worker.run_once() == 0
        assert len(edit_messages(session.requests)) == edits_before
        async with database.pool.acquire() as conn:
            await conn.execute(
                "UPDATE outbox SET next_attempt_at = clock_timestamp() "
                "WHERE game_id = $1 AND status = 'pending'",
                "game-1",
            )
        assert await worker.run_once() >= 1

        assert len(edit_messages(session.requests)) == edits_before + 1
        retried_card = last_edit(session.requests)
        assert retried_card is not None
        assert "🏆 <b>Победитель · Alice</b>" in (retried_card.text or "")
        assert all(item.status == "sent" for item in await outbox.list_for_game("game-1"))
        assert len(group_send_messages(session.requests)) == 1
    finally:
        await database.close()


@pytest.mark.integration
async def test_private_confirmation_edit_failure_still_updates_public_card(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 20)),
    )
    counter = UpdateCounter()
    try:
        await _create_lobby(
            bot,
            dispatcher,
            session,
            counter,
            repository,
            join_players=((2, "Bob"), (3, "Cara")),
        )
        active = await _start_game(bot, dispatcher, session, counter, repository)
        await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_SURRENDER, "game-1", "1"),
            record=active,
            user_id=2,
            name="Bob",
        )
        private_message_id = session.message_ids[-1]
        session.edit_failures.append(RuntimeError("private message deleted"))

        confirmed = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_SURRENDER_CONFIRM, "game-1", "1.2"),
            record=None,
            user_id=2,
            name="Bob",
            chat_id=2,
            chat_type="private",
            message_id=private_message_id,
            thread_id=None,
        )
        assert (
            answer_callback(confirmed).text == "🏳️ Ты сдался. Тебе засчитано техническое поражение."
        )
        edits = edit_messages(confirmed)
        assert len(edits) == 2
        assert edits[0].chat_id == 2
        assert edits[-1].chat_id == CHAT_ID
        assert "🏳️ Bob · сдача" in (edits[-1].text or "")
        record = await _get(repository)
        assert record.game.get_player(2).status is PlayerStatus.FORFEIT
        outbox = OutboxRepository(database.pool)
        assert all(item.status == "sent" for item in await outbox.list_for_game("game-1"))
    finally:
        await database.close()
