from __future__ import annotations

import asyncio

import pytest
from aiogram import Bot, Dispatcher
from aiogram.methods import SendMessage

from rps_bot.domain.enums import (
    FinishReason,
    GameMode,
    GameStatus,
    GameType,
    PlayerStatus,
    ResultKind,
    RoundStatus,
    Sign,
)
from rps_bot.domain.errors import DomainError
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.telegram.game_callbacks import (
    ACTION_ACCEPT,
    ACTION_CANCEL,
    ACTION_CREATE,
    ACTION_DECLINE,
    ACTION_JOIN,
    ACTION_MODE,
    ACTION_STOP,
    ACTION_TIME,
    ACTION_VOTE,
    VALUE_TIMEOUT_30,
    VALUE_WIN,
    encode_game_callback,
)
from tests.support.game_flow import (
    CHAT_ID,
    THREAD_ID,
    UpdateCounter,
    answer_callback,
    click_game_callback,
    create_game_test_app,
    last_edit,
    send_game_command,
)
from tests.support.telegram import RecordingSession


async def _get(repository: GameRepository, game_id: str = "game-1") -> GameRecord:
    record = await repository.get(game_id)
    assert record is not None
    return record


async def _send_duel(
    bot: Bot,
    dispatcher: Dispatcher,
    session: RecordingSession,
    counter: UpdateCounter,
    repository: GameRepository,
    *,
    game_id: str = "game-1",
    target_id: int = 2,
    target_name: str = "Bob",
) -> tuple[GameRecord, list[object]]:
    requests = await send_game_command(
        bot,
        dispatcher,
        session,
        counter,
        command="duel",
        text="/duel",
        reply_to_message_id=500,
        reply_to_user_id=target_id,
        reply_to_first_name=target_name,
        reply_to_is_bot=False,
    )
    return await _get(repository, game_id), requests


async def _configure_duel(
    bot: Bot,
    dispatcher: Dispatcher,
    session: RecordingSession,
    counter: UpdateCounter,
    repository: GameRepository,
    record: GameRecord,
    *,
    mode_value: str = VALUE_WIN,
    timeout_value: str = VALUE_TIMEOUT_30,
) -> tuple[GameRecord, list[object]]:
    game_id = record.game.id
    initiator_id = record.game.initiator_id
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_MODE, game_id, mode_value),
        record=record,
        user_id=initiator_id,
        name="Alice",
    )
    record = await _get(repository, game_id)
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_TIME, game_id, timeout_value),
        record=record,
        user_id=initiator_id,
        name="Alice",
    )
    record = await _get(repository, game_id)
    sent = await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_CREATE, game_id),
        record=record,
        user_id=initiator_id,
        name="Alice",
    )
    return await _get(repository, game_id), sent


@pytest.mark.integration
async def test_duel_command_rejects_invalid_targets_and_private_chat(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("duel-1",),
        public_codes=("A1B2",),
    )
    counter = UpdateCounter()
    try:
        private = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="duel",
            text="/duel",
            chat_type="private",
            chat_id=2,
            thread_id=None,
        )
        assert any(
            isinstance(item, SendMessage)
            and item.text == "⚔️ В группе ответь командой /duel на сообщение соперника."
            for item in private
        )

        no_reply = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="duel",
            text="/duel",
        )
        assert any(
            isinstance(item, SendMessage)
            and item.chat_id == 1
            and item.text == "⚔️ Ответь командой /duel на сообщение соперника."
            for item in no_reply
        )

        anonymous = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="duel",
            text="/duel",
            reply_to_message_id=500,
            reply_to_has_user=False,
        )
        assert any(
            isinstance(item, SendMessage)
            and item.chat_id == 1
            and item.text
            == "Не вижу, кто отправил сообщение. Ответь /duel на сообщение самого игрока"
            for item in anonymous
        )

        bot_reply = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="duel",
            text="/duel",
            reply_to_message_id=500,
            reply_to_user_id=42,
            reply_to_first_name="Bot",
            reply_to_is_bot=True,
        )
        assert any(
            isinstance(item, SendMessage)
            and item.chat_id == 1
            and item.text == "Бота вызвать нельзя. Выбери другого соперника."
            for item in bot_reply
        )

        self_reply = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="duel",
            text="/duel",
            reply_to_message_id=500,
            reply_to_user_id=1,
            reply_to_first_name="Alice",
            reply_to_is_bot=False,
        )
        assert any(
            isinstance(item, SendMessage)
            and item.chat_id == 1
            and item.text == "С собой сыграть не получится. Ответь /duel на сообщение друга."
            for item in self_reply
        )
        assert await repository.get("duel-1") is None
    finally:
        await database.close()


@pytest.mark.integration
async def test_duel_invite_accept_auto_starts_and_uses_shared_engine(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("duel-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 10)),
    )
    counter = UpdateCounter()
    try:
        record, command_requests = await _send_duel(
            bot,
            dispatcher,
            session,
            counter,
            repository,
            game_id="duel-1",
        )
        assert record.game.game_type is GameType.DUEL
        assert record.game.status is GameStatus.CONFIGURING
        assert record.game.invited_user_id == 2
        assert record.invited_display_name == "Bob"
        assert record.message_id is not None
        config_card = next(
            item
            for item in command_requests
            if isinstance(item, SendMessage) and item.chat_id == CHAT_ID
        )
        assert "⚔️ <b>Новая дуэль</b>" in (config_card.text or "")
        assert "<code>#A1B2</code>" in (config_card.text or "")
        assert "Alice" in (config_card.text or "")
        assert "Bob" in (config_card.text or "")
        assert config_card.reply_markup is not None
        labels = [button.text for row in config_card.reply_markup.inline_keyboard for button in row]
        assert "⚔️ Отправить вызов" in labels

        denied = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_MODE, "duel-1", VALUE_WIN),
            record=record,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(denied).text == "Настройки меняет только создатель игры."
        assert (await _get(repository, "duel-1")).game.mode is GameMode.WIN

        pending, create_requests = await _configure_duel(
            bot,
            dispatcher,
            session,
            counter,
            repository,
            record,
        )
        assert pending.game.status is GameStatus.DUEL_PENDING
        assert pending.game.mode is GameMode.WIN
        assert pending.game.round_timeout_seconds == 30
        assert pending.game.current_round is None
        invitation_edit = last_edit(create_requests)
        assert invitation_edit is not None
        assert "⚔️ <b>Вызов на дуэль!</b>" in (invitation_edit.text or "")
        assert "<code>#A1B2</code>" in (invitation_edit.text or "")
        assert "<b>Bob</b>, тебя вызывает <b>Alice</b>!" in (invitation_edit.text or "")
        assert invitation_edit.reply_markup is not None
        invitation_labels = [
            button.text for row in invitation_edit.reply_markup.inline_keyboard for button in row
        ]
        assert invitation_labels == ["⚔️ Принять", "❌ Отклонить", "↩️ Отозвать вызов"]

        third_accept = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_ACCEPT, "duel-1"),
            record=pending,
            user_id=3,
            name="Cara",
        )
        assert (
            answer_callback(third_accept).text
            == "Ответить может только тот, кого вызвали на дуэль."
        )
        assert (await _get(repository, "duel-1")).game.status is GameStatus.DUEL_PENDING

        initiator_accept = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_ACCEPT, "duel-1"),
            record=pending,
            user_id=1,
            name="Alice",
        )
        assert (
            answer_callback(initiator_accept).text
            == "Ответить может только тот, кого вызвали на дуэль."
        )
        assert (await _get(repository, "duel-1")).game.status is GameStatus.DUEL_PENDING

        pending_join = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_JOIN, "duel-1"),
            record=pending,
            user_id=3,
            name="Cara",
        )
        assert answer_callback(pending_join).text == "Присоединиться можно только во время набора."
        assert (await _get(repository, "duel-1")).game.status is GameStatus.DUEL_PENDING

        accepted = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_ACCEPT, "duel-1"),
            record=pending,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(accepted).text == "⚔️ Вызов принят! Начинаем дуэль."
        active = await _get(repository, "duel-1")
        assert active.game.status is GameStatus.IN_PROGRESS
        assert active.game.current_round is not None
        assert active.game.current_round.status is RoundStatus.ACTIVE
        assert active.game.current_round.participant_ids == frozenset({1, 2})
        assert active.game.current_round.deadline_at is not None
        assert len(active.game.rounds) == 1
        assert {player.user_id for player in active.game.players} == {1, 2}
        assert all(player.status is PlayerStatus.ACTIVE for player in active.game.players)
        assert active.display_names[2] == "Bob"
        active_edit = last_edit(accepted)
        assert active_edit is not None
        assert "⚔️ <b>Дуэль · Раунд 1</b> · <code>#A1B2</code>" in (active_edit.text or "")
        assert "🎯 <b>Сделали выбор 0/2</b>" in (active_edit.text or "")
        assert active_edit.reply_markup is not None

        duplicate = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_ACCEPT, "duel-1"),
            record=active,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(duplicate).text == "Дуэль уже началась"
        assert last_edit(duplicate) is None
        after_duplicate = await _get(repository, "duel-1")
        assert len(after_duplicate.game.rounds) == 1
        assert after_duplicate.version == active.version

        forged_join = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_JOIN, "duel-1"),
            record=active,
            user_id=3,
            name="Cara",
        )
        assert answer_callback(forged_join).text == "Игра уже началась. Присоединяйся к следующей!"
        assert (await _get(repository, "duel-1")).game.status is GameStatus.IN_PROGRESS

        first_vote = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(
                ACTION_VOTE,
                "duel-1",
                f"1.{Sign.ROCK.value}",
            ),
            record=active,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(first_vote).text == "🎯 Твой выбор принят · ✊ Камень"
        after_first = await _get(repository, "duel-1")
        final_vote = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(
                ACTION_VOTE,
                "duel-1",
                f"1.{Sign.SCISSORS.value}",
            ),
            record=after_first,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(final_vote).text == "🎯 Твой выбор принят · ✌️ Ножницы"
        finished = await _get(repository, "duel-1")
        assert finished.game.status is GameStatus.FINISHED
        assert finished.game.result_user_id == 1
        assert finished.game.result_kind is ResultKind.NORMAL
        assert finished.game.get_player(1).status is PlayerStatus.WINNER
        assert finished.game.get_player(2).status is PlayerStatus.ELIMINATED
        final_card = last_edit(final_vote)
        assert final_card is not None
        assert "🏆 <b>Победитель · Alice</b>" in (final_card.text or "")
        assert final_card.reply_markup is not None
        assert any(
            button.text == "🔄 Реванш"
            for row in final_card.reply_markup.inline_keyboard
            for button in row
        )
    finally:
        await database.close()


@pytest.mark.integration
async def test_duel_decline_withdraw_and_stop_pending(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("duel-1", "duel-2", "duel-3"),
        public_codes=("A1B2", "C3D4", "E5F6"),
    )
    counter = UpdateCounter()
    try:
        first, _ = await _send_duel(
            bot,
            dispatcher,
            session,
            counter,
            repository,
            game_id="duel-1",
        )
        pending, _ = await _configure_duel(
            bot,
            dispatcher,
            session,
            counter,
            repository,
            first,
        )
        assert pending.game.status is GameStatus.DUEL_PENDING

        for user_id, name in ((3, "Cara"), (1, "Alice")):
            denied = await click_game_callback(
                bot,
                dispatcher,
                session,
                counter,
                data=encode_game_callback(ACTION_DECLINE, "duel-1"),
                record=pending,
                user_id=user_id,
                name=name,
            )
            assert (
                answer_callback(denied).text == "Ответить может только тот, кого вызвали на дуэль."
            )
        target_cancel = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_CANCEL, "duel-1"),
            record=pending,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(target_cancel).text == "Отменить игру может только её создатель."
        assert (await _get(repository, "duel-1")).game.status is GameStatus.DUEL_PENDING

        declined = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_DECLINE, "duel-1"),
            record=pending,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(declined).text is None
        cancelled = await _get(repository, "duel-1")
        assert cancelled.game.status is GameStatus.CANCELLED
        assert cancelled.game.finish_reason is FinishReason.NO_PRIMARY_RESULT
        assert cancelled.game.result_user_id is None
        assert cancelled.game.get_player(2) is None
        assert cancelled.game.get_player(1).status is PlayerStatus.NO_RESULT
        cancelled_edit = last_edit(declined)
        assert cancelled_edit is not None
        assert "<b>⚔️ Вызов отклонён</b>" in (cancelled_edit.text or "")
        assert "Дуэль не началась." in (cancelled_edit.text or "")
        assert cancelled_edit.reply_markup is None

        repeated = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_DECLINE, "duel-1"),
            record=cancelled,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(repeated).text == "Это приглашение больше не действует"
        assert last_edit(repeated) is None
        assert (await _get(repository, "duel-1")).version == cancelled.version

        second, _ = await _send_duel(
            bot,
            dispatcher,
            session,
            counter,
            repository,
            game_id="duel-2",
        )
        pending_second, _ = await _configure_duel(
            bot,
            dispatcher,
            session,
            counter,
            repository,
            second,
        )
        withdrawn = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_CANCEL, "duel-2"),
            record=pending_second,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(withdrawn).text is None
        cancelled_second = await _get(repository, "duel-2")
        assert cancelled_second.game.status is GameStatus.CANCELLED
        assert cancelled_second.game.finish_reason is FinishReason.INVITATION_WITHDRAWN
        assert cancelled_second.game.result_user_id is None
        withdrawn_edit = last_edit(withdrawn)
        assert withdrawn_edit is not None
        assert "<b>↩️ Вызов отозван</b>" in (withdrawn_edit.text or "")
        assert "Создатель отозвал приглашение." in (withdrawn_edit.text or "")
        assert withdrawn_edit.reply_markup is None

        third, _ = await _send_duel(
            bot,
            dispatcher,
            session,
            counter,
            repository,
            game_id="duel-3",
        )
        pending_third, _ = await _configure_duel(
            bot,
            dispatcher,
            session,
            counter,
            repository,
            third,
        )
        stop_requests = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            command="stop",
            text="/stop #E5F6",
        )
        assert any(
            isinstance(item, SendMessage)
            and item.chat_id == 1
            and item.text == "⛔ Игра #E5F6 остановлена"
            for item in stop_requests
        )
        stopped = await _get(repository, "duel-3")
        assert stopped.game.status is GameStatus.CANCELLED
        assert stopped.game.finish_reason is FinishReason.STOPPED_BY_INITIATOR
        stop_edit = last_edit(stop_requests)
        assert stop_edit is not None
        assert "<b>⛔ Дуэль остановлена</b>" in (stop_edit.text or "")
        assert "Создатель остановил партию. Результата нет." in (stop_edit.text or "")
        assert pending_third.game.status is GameStatus.DUEL_PENDING
    finally:
        await database.close()


@pytest.mark.integration
async def test_stopped_active_duel_card_reports_stop_not_withdraw(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("duel-1",),
        public_codes=("A1B2",),
        round_ids=("round-1", "round-2", "round-3"),
    )
    counter = UpdateCounter()
    try:
        record, _ = await _send_duel(
            bot,
            dispatcher,
            session,
            counter,
            repository,
            game_id="duel-1",
        )
        pending, _ = await _configure_duel(
            bot,
            dispatcher,
            session,
            counter,
            repository,
            record,
        )
        accepted = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_ACCEPT, "duel-1"),
            record=pending,
            user_id=2,
            name="Bob",
        )
        active = await _get(repository, "duel-1")
        assert active.game.current_round is not None
        assert accepted[0] is not None
        stopped = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_STOP, "duel-1", "1"),
            record=active,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(stopped).text is None
        cancelled = await _get(repository, "duel-1")
        assert cancelled.game.status is GameStatus.CANCELLED
        assert cancelled.rounds_count == 1
        stopped_card = last_edit(stopped)
        assert stopped_card is not None
        assert "<b>⛔ Дуэль остановлена</b>" in (stopped_card.text or "")
        assert "Создатель остановил партию. Результата нет." in (stopped_card.text or "")
        assert "отозвал вызов" not in (stopped_card.text or "")
        assert stopped_card.reply_markup is None
    finally:
        await database.close()


@pytest.mark.integration
async def test_duel_accept_concurrency_yields_single_transition(
    migrated_database: str,
) -> None:
    database, repository, service, _, _, _ = await create_game_test_app(
        migrated_database,
        game_ids=("duel-1", "duel-2"),
        public_codes=("A1B2", "C3D4"),
        round_ids=tuple(f"round-{index}" for index in range(1, 10)),
    )
    try:
        await service.create_duel_game(
            chat_id=CHAT_ID,
            thread_id=THREAD_ID,
            initiator_id=1,
            invited_user_id=2,
            initiator_name="Alice",
            invited_name="Bob",
        )
        await service.confirm_card("duel-1", 700)
        await service.select_mode("duel-1", 1, GameMode.WIN)
        await service.select_round_timeout("duel-1", 1, 30)
        await service.complete_configuration("duel-1", 1)

        results = await asyncio.gather(
            service.accept_duel("duel-1", 2, "Bob"),
            service.accept_duel("duel-1", 2, "Bob"),
            return_exceptions=True,
        )
        successes = [item for item in results if not isinstance(item, Exception)]
        failures = [item for item in results if isinstance(item, Exception)]
        assert len(successes) == 1
        assert successes[0].changed is True
        assert len(failures) == 1
        assert isinstance(failures[0], DomainError)
        accepted = await _get(repository, "duel-1")
        assert accepted.game.status is GameStatus.IN_PROGRESS
        assert accepted.game.current_round is not None
        assert accepted.game.current_round.number == 1
        assert len(accepted.game.rounds) == 1
        async with database.pool.acquire() as conn:
            rounds_count = await conn.fetchval(
                "SELECT count(*) FROM rounds WHERE game_id = $1",
                "duel-1",
            )
        assert rounds_count == 1

        await service.create_duel_game(
            chat_id=CHAT_ID,
            thread_id=THREAD_ID,
            initiator_id=1,
            invited_user_id=2,
            initiator_name="Alice",
            invited_name="Bob",
        )
        await service.confirm_card("duel-2", 701)
        await service.select_mode("duel-2", 1, GameMode.WIN)
        await service.select_round_timeout("duel-2", 1, 30)
        await service.complete_configuration("duel-2", 1)

        race = await asyncio.gather(
            service.accept_duel("duel-2", 2, "Bob"),
            service.decline_duel("duel-2", 2),
            return_exceptions=True,
        )
        race_successes = [item for item in race if not isinstance(item, Exception)]
        race_failures = [item for item in race if isinstance(item, Exception)]
        assert len(race_successes) == 1
        assert len(race_failures) == 1
        assert isinstance(race_failures[0], DomainError)
        raced = await _get(repository, "duel-2")
        if raced.game.status is GameStatus.IN_PROGRESS:
            assert raced.game.current_round is not None
            assert len(raced.game.rounds) == 1
        else:
            assert raced.game.status is GameStatus.CANCELLED
            assert raced.game.finish_reason is FinishReason.NO_PRIMARY_RESULT
            assert raced.game.rounds == ()
    finally:
        await database.close()
