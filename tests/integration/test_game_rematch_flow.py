from __future__ import annotations

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import SendMessage

from rps_bot.domain.enums import (
    ForfeitReason,
    GameMode,
    GameStatus,
    GameType,
    PlayerStatus,
    ResultKind,
    RoundStatus,
    Sign,
)
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.repository_models import GameRecord, StorageError
from rps_bot.telegram.game_callbacks import (
    ACTION_ACCEPT,
    ACTION_JOIN,
    ACTION_REMATCH,
    ACTION_START,
    encode_game_callback,
)
from rps_bot.telegram.game_worker import GameDeadlineWorker
from tests.support.domain import T0, cast_votes, group_active
from tests.support.game_flow import (
    CHAT_ID,
    THREAD_ID,
    UpdateCounter,
    answer_callback,
    click_game_callback,
    create_game_test_app,
    last_edit,
)
from tests.support.storage import make_record


async def _get(repository: GameRepository, game_id: str) -> GameRecord:
    record = await repository.get(game_id)
    assert record is not None
    return record


async def _create_finished_group(
    service,
    *,
    game_id: str = "game-1",
    message_id: int = 777,
) -> GameRecord:
    await service.create_group_game(
        chat_id=CHAT_ID,
        thread_id=THREAD_ID,
        initiator_id=1,
        display_name="Alice",
    )
    await service.confirm_card(game_id, message_id)
    await service.select_mode(game_id, 1, GameMode.WIN)
    await service.select_round_timeout(game_id, 1, 60)
    await service.complete_configuration(game_id, 1)
    await service.join_lobby(game_id, 2, "Bob")
    await service.start_group(game_id, 1)
    await service.ensure_round_active(game_id)
    active = await service.require_game(game_id)
    assert active.game.current_round is not None
    round_id = active.game.current_round.id
    await service.vote(game_id, 1, round_id, Sign.ROCK)
    finished = await service.vote(game_id, 2, round_id, Sign.SCISSORS)
    assert finished.record.game.status is GameStatus.FINISHED
    return finished.record


@pytest.mark.integration
async def test_group_rematch_after_cleanup_permissions_and_independent_lobby(
    migrated_database: str,
) -> None:
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1", "game-2", "game-3"),
        public_codes=("A1B2", "C3D4", "E5F6"),
        round_ids=tuple(f"round-{index}" for index in range(1, 20)),
    )
    counter = UpdateCounter()
    try:
        await _create_finished_group(service)
        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        assert await worker.run_once() >= 1
        old = await _get(repository, "game-1")
        assert old.game.status is GameStatus.FINISHED
        assert old.game.rounds == ()
        assert old.rounds_count == 1
        old_result = await repository.get_result("game-1")
        assert old_result is not None
        assert old_result.result_user_id == 1
        assert old_result.rounds_count == 1
        assert old_result.players[0].status is PlayerStatus.WINNER
        assert old_result.players[1].status is PlayerStatus.ELIMINATED

        denied = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_REMATCH, "game-1"),
            record=old,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(denied).text == "Реванш запускает создатель прошлой игры."
        assert last_edit(denied) is None
        assert not any(isinstance(item, SendMessage) for item in denied)
        assert await repository.get("game-2") is None
        assert (await _get(repository, "game-1")).version == old.version

        rematch = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_REMATCH, "game-1"),
            record=old,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(rematch).text == "🔄 Реванш создан!"
        new_card = next(
            item for item in rematch if isinstance(item, SendMessage) and item.chat_id == CHAT_ID
        )
        assert "<code>#C3D4</code>" in (new_card.text or "")
        assert "👥 <b>Игроки 1/3</b>" in (new_card.text or "")
        assert "👑 <b>Alice</b>" in (new_card.text or "")
        assert "Bob" not in (new_card.text or "")
        assert "<b>🏆 Один победитель</b>" in (new_card.text or "")
        assert "⏱ <i>На раунд</i> <b>1 мин</b>" in (new_card.text or "")
        created = await _get(repository, "game-2")
        assert created.game.status is GameStatus.LOBBY
        assert created.game.game_type is GameType.GROUP
        assert created.game.mode is GameMode.WIN
        assert created.game.round_timeout_seconds == 60
        assert created.game.max_players == 3
        assert created.game.initiator_id == 1
        assert [player.user_id for player in created.game.players] == [1]
        assert created.rematch_of == "game-1"
        assert created.public_code == "C3D4"
        assert created.message_id == session.message_ids[-1]
        assert created.display_names[1] == "Alice"
        old_after = await _get(repository, "game-1")
        assert old_after.game.status is GameStatus.FINISHED
        assert old_after.game.result_user_id == 1
        assert await repository.get_result("game-1") == old_result

        joined = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_JOIN, "game-2"),
            record=created,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(joined).text == "🎮 Ты в игре!"
        lobby = await _get(repository, "game-2")
        assert [player.user_id for player in lobby.game.players] == [1, 2]
        started = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_START, "game-2"),
            record=lobby,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(started).text is None
        rematch_active = await _get(repository, "game-2")
        assert rematch_active.game.status is GameStatus.IN_PROGRESS
        assert rematch_active.game.current_round is not None
        assert rematch_active.game.current_round.status is RoundStatus.ACTIVE

        await service.create_group_game(
            chat_id=CHAT_ID,
            thread_id=THREAD_ID,
            initiator_id=1,
            display_name="Alice",
        )
        await service.confirm_card("game-3", 779)
        cancelled = await service.cancel_prestart_game("game-3", 1)
        assert cancelled.record.game.status is GameStatus.CANCELLED
        cancelled_click = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_REMATCH, "game-3"),
            record=cancelled.record,
            user_id=1,
            name="Alice",
        )
        assert (
            answer_callback(cancelled_click).text == "Реванш можно начать после завершения партии."
        )
        assert not any(isinstance(item, SendMessage) for item in cancelled_click)
        assert await repository.get("game-4") is None
    finally:
        await database.close()


@pytest.mark.integration
async def test_rematch_send_or_confirm_failure_cleans_creating_game(
    migrated_database: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1", "game-2", "game-3"),
        public_codes=("A1B2", "C3D4", "E5F6"),
    )
    counter = UpdateCounter()
    try:
        old_finished = cast_votes(
            group_active(
                players=(1, 2),
                game_id="old-group",
                round_id="old-round",
                now=T0,
            ),
            {1: Sign.ROCK, 2: Sign.SCISSORS},
            now=T0,
        )
        old_record = await repository.create(
            make_record(
                old_finished,
                public_code="OLD1",
                chat_id=CHAT_ID,
                thread_id=THREAD_ID,
                message_id=777,
                display_names={1: "Alice", 2: "Bob"},
            )
        )

        session.send_failures.append(
            TelegramBadRequest(
                method=SendMessage(chat_id=CHAT_ID, text="fail"),
                message="Bad Request: chat not found",
            )
        )
        send_failed = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_REMATCH, "old-group"),
            record=old_record,
            user_id=1,
            name="Alice",
        )
        assert "Не удалось отправить карточку реванша" in answer_callback(send_failed).text
        assert "Код ошибки" not in answer_callback(send_failed).text
        assert "🔎 RPS-" in answer_callback(send_failed).text
        assert await repository.get("game-1") is None
        assert (await _get(repository, "old-group")).game.status is GameStatus.FINISHED

        async def failing_confirm(*args, **kwargs):
            del args, kwargs
            raise StorageError("database unavailable")

        # Handler must remove the unconfirmed CREATING record on persist failure.

        monkeypatch.setattr(service, "confirm_rematch_card", failing_confirm)
        confirm_failed = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_REMATCH, "old-group"),
            record=old_record,
            user_id=1,
            name="Alice",
        )
        assert "Не удалось сохранить отправленную карточку" in answer_callback(confirm_failed).text
        assert await repository.get("game-2") is None
        assert (await _get(repository, "old-group")).game.status is GameStatus.FINISHED

        session.send_failures.append(
            TelegramNetworkError(
                method=SendMessage(chat_id=CHAT_ID, text="timeout"),
                message="Timeout while sending",
            )
        )
        uncertain = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_REMATCH, "old-group"),
            record=old_record,
            user_id=1,
            name="Alice",
        )
        assert "Отправка карточки не подтверждена" in answer_callback(uncertain).text
        uncertain_record = await repository.get("game-3")
        assert uncertain_record is not None
        assert uncertain_record.game.status is GameStatus.CREATING
        assert uncertain_record.message_id is None
        assert (await _get(repository, "old-group")).game.status is GameStatus.FINISHED
        async with database.pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM games "
                    "WHERE status IN ('configuring', 'lobby', 'duel_pending')"
                )
                == 0
            )
    finally:
        await database.close()


@pytest.mark.integration
async def test_group_rematch_uses_current_limit_and_duel_rematch_reinvites_opponent(
    migrated_database: str,
) -> None:
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=5,
        game_ids=("game-1", "duel-1", "duel-2"),
        public_codes=("A1B2", "D1D2", "D3D4"),
        round_ids=tuple(f"round-{index}" for index in range(1, 20)),
    )
    counter = UpdateCounter()
    try:
        old_finished = cast_votes(
            group_active(
                players=(1, 2),
                max_players=2,
                game_id="old-group",
                round_id="old-round",
                now=T0,
            ),
            {1: Sign.ROCK, 2: Sign.SCISSORS},
            now=T0,
        )
        old_record = await repository.create(
            make_record(
                old_finished,
                public_code="OLD1",
                chat_id=CHAT_ID,
                thread_id=THREAD_ID,
                message_id=777,
                display_names={1: "Alice", 2: "Bob"},
            )
        )
        group_rematch = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_REMATCH, "old-group"),
            record=old_record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(group_rematch).text == "🔄 Реванш создан!"
        new_group = await _get(repository, "game-1")
        assert new_group.game.status is GameStatus.LOBBY
        assert new_group.game.max_players == 5
        assert new_group.game.mode is GameMode.WIN
        assert new_group.game.round_timeout_seconds == 30
        assert [player.user_id for player in new_group.game.players] == [1]
        assert new_group.rematch_of == "old-group"

        await service.create_duel_game(
            chat_id=CHAT_ID,
            thread_id=THREAD_ID,
            initiator_id=1,
            invited_user_id=2,
            initiator_name="Alice",
            invited_name="Bob",
        )
        await service.confirm_card("duel-1", 780)
        await service.select_mode("duel-1", 1, GameMode.LOSE)
        await service.select_round_timeout("duel-1", 1, 60)
        await service.complete_configuration("duel-1", 1)
        await service.accept_duel("duel-1", 2, "Bob")
        await service.ensure_round_active("duel-1")
        active_duel = await _get(repository, "duel-1")
        assert active_duel.game.current_round is not None
        surrendered = await service.surrender(
            "duel-1",
            2,
            active_duel.game.current_round.id,
        )
        assert surrendered.record.game.status is GameStatus.FINISHED
        assert surrendered.record.game.result_user_id == 2
        assert surrendered.record.game.result_kind is ResultKind.TECHNICAL
        assert surrendered.record.game.get_player(1).status is PlayerStatus.WINNER
        assert surrendered.record.game.get_player(2).status is PlayerStatus.FORFEIT
        assert surrendered.record.game.get_player(2).forfeit_reason is ForfeitReason.SURRENDER

        worker = GameDeadlineWorker(
            service,
            dispatcher["game_publisher"],
            interval_seconds=0.01,
        )
        assert await worker.run_once() >= 1
        old_duel = await _get(repository, "duel-1")
        assert old_duel.game.status is GameStatus.FINISHED
        assert old_duel.game.rounds == ()
        assert old_duel.rounds_count == 1
        old_duel_result = await repository.get_result("duel-1")
        assert old_duel_result is not None

        denied = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_REMATCH, "duel-1"),
            record=old_duel,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(denied).text == "Реванш запускает создатель прошлой игры."
        assert await repository.get("duel-2") is None

        duel_rematch = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_REMATCH, "duel-1"),
            record=old_duel,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(duel_rematch).text == "🔄 Реванш создан!"
        new_duel_card = next(
            item
            for item in duel_rematch
            if isinstance(item, SendMessage) and item.chat_id == CHAT_ID
        )
        assert "⚔️ <b>Вызов на дуэль!</b>" in (new_duel_card.text or "")
        assert "<code>#D3D4</code>" in (new_duel_card.text or "")
        assert "<b>Bob</b>, тебя вызывает <b>Alice</b>!" in (new_duel_card.text or "")
        new_duel = await _get(repository, "duel-2")
        assert new_duel.game.status is GameStatus.DUEL_PENDING
        assert new_duel.game.game_type is GameType.DUEL
        assert new_duel.game.initiator_id == 1
        assert new_duel.game.invited_user_id == 2
        assert new_duel.game.mode is GameMode.LOSE
        assert new_duel.game.round_timeout_seconds == 60
        assert [player.user_id for player in new_duel.game.players] == [1]
        assert new_duel.rematch_of == "duel-1"
        assert new_duel.invited_display_name == "Bob"
        assert new_duel.message_id == session.message_ids[-1]
        assert new_duel.game.id != old_duel.game.id

        accepted = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_ACCEPT, "duel-2"),
            record=new_duel,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(accepted).text == "⚔️ Вызов принят! Начинаем дуэль."
        started = await _get(repository, "duel-2")
        assert started.game.status is GameStatus.IN_PROGRESS
        assert started.game.current_round is not None
        assert started.game.current_round.status is RoundStatus.ACTIVE
        assert started.game.current_round.participant_ids == frozenset({1, 2})
        old_duel_after = await _get(repository, "duel-1")
        assert old_duel_after.game.status is GameStatus.FINISHED
        assert await repository.get_result("duel-1") == old_duel_result
    finally:
        await database.close()
