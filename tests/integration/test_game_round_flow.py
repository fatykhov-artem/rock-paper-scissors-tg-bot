from __future__ import annotations

import pytest
from aiogram import Bot, Dispatcher
from aiogram.methods import SendMessage, TelegramMethod

from rps_bot.domain.enums import (
    FinishReason,
    ForfeitReason,
    GameStatus,
    PlayerStatus,
    ResultKind,
    RoundOutcome,
    RoundStatus,
    Sign,
)
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.telegram.game_callbacks import (
    ACTION_CREATE,
    ACTION_JOIN,
    ACTION_MODE,
    ACTION_START,
    ACTION_STOP,
    ACTION_SURRENDER,
    ACTION_SURRENDER_CANCEL,
    ACTION_SURRENDER_CONFIRM,
    ACTION_TIME,
    ACTION_VOTE,
    VALUE_LOSE,
    VALUE_TIMEOUT_30,
    VALUE_TIMEOUT_60,
    VALUE_WIN,
    encode_game_callback,
)
from tests.support.game_flow import (
    CHAT_ID,
    UpdateCounter,
    answer_callback,
    button_map,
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


async def _setup_active_game(
    bot: Bot,
    dispatcher: Dispatcher,
    session: RecordingSession,
    counter: UpdateCounter,
    repository: GameRepository,
    *,
    mode_value: str = VALUE_WIN,
    time_value: str = VALUE_TIMEOUT_30,
    players: tuple[tuple[int, str], ...] = ((2, "Bob"), (3, "Cara")),
    max_players: int = 3,
) -> GameRecord:
    del max_players
    await send_game_command(bot, dispatcher, session, counter)
    record = await _get(repository)
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_MODE, "game-1", mode_value),
        record=record,
    )
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_TIME, "game-1", time_value),
        record=record,
    )
    await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_CREATE, "game-1"),
        record=record,
    )
    for user_id, name in players:
        await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_JOIN, "game-1"),
            record=record,
            user_id=user_id,
            name=name,
        )
    started = await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=encode_game_callback(ACTION_START, "game-1"),
        record=record,
    )
    assert answer_callback(started).text is None
    started_edits = edit_messages(started)
    assert len(started_edits) == 2
    assert "⏳ Готовим раунд 1" in (started_edits[0].text or "")
    assert "🎯 <b>Сделали выбор 0/" in (started_edits[-1].text or "")
    return await _get(repository)


def _vote_data(round_number: int, sign: Sign) -> str:
    return encode_game_callback(
        ACTION_VOTE,
        "game-1",
        f"{round_number}.{sign.value}",
    )


async def _click(
    bot: Bot,
    dispatcher: Dispatcher,
    session: RecordingSession,
    counter: UpdateCounter,
    *,
    data: str,
    record: GameRecord | None,
    **kwargs: object,
) -> list[TelegramMethod[object]]:
    return await click_game_callback(
        bot,
        dispatcher,
        session,
        counter,
        data=data,
        record=record,
        **kwargs,
    )


@pytest.mark.integration
async def test_win_round_flow_draws_history_and_final_result(migrated_database: str) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 60)),
    )
    counter = UpdateCounter()
    try:
        active = await _setup_active_game(bot, dispatcher, session, counter, repository)
        assert active.game.status is GameStatus.IN_PROGRESS
        assert active.game.current_round is not None
        assert active.game.current_round.status is RoundStatus.ACTIVE
        assert active.game.current_round.number == 1
        assert active.game.current_round.deadline_at is not None
        first_round_id = active.game.current_round.id

        first_vote = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=_vote_data(1, Sign.ROCK),
            record=active,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(first_vote).text == "🎯 Твой выбор принят · ✊ Камень"
        first_card = last_edit(first_vote)
        assert first_card is not None
        assert "🎯 <b>Сделали выбор 1/3</b>" in (first_card.text or "")
        assert "✅ Alice" in (first_card.text or "")
        assert "⏳ Bob" in (first_card.text or "")
        assert "⏳ Cara" in (first_card.text or "")
        assert "Камень" not in (first_card.text or "")
        assert "Ножницы" not in (first_card.text or "")
        assert "Бумага" not in (first_card.text or "")
        assert first_card.reply_markup is not None
        record = await _get(repository)
        assert record.version == 8

        repeated = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=_vote_data(1, Sign.ROCK),
            record=record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(repeated).text == "Твой выбор уже принят"
        assert last_edit(repeated) is None
        assert (await _get(repository)).version == 8

        changed = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=_vote_data(1, Sign.PAPER),
            record=record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(changed).text == "🔒 Ты уже сделал ход. Изменить его нельзя."
        assert last_edit(changed) is None
        record = await _get(repository)
        assert record.version == 8
        assert record.game.current_round.choice_for(1).sign is Sign.ROCK

        second_vote = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=_vote_data(1, Sign.SCISSORS),
            record=record,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(second_vote).text == "🎯 Твой выбор принят · ✌️ Ножницы"
        second_card = last_edit(second_vote)
        assert second_card is not None
        assert "🎯 <b>Сделали выбор 2/3</b>" in (second_card.text or "")
        assert "✅ Bob" in (second_card.text or "")
        record = await _get(repository)
        assert record.version == 9

        draw_vote = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=_vote_data(1, Sign.PAPER),
            record=record,
            user_id=3,
            name="Cara",
        )
        assert answer_callback(draw_vote).text == "🎯 Твой выбор принят · ✋ Бумага"
        draw_edits = edit_messages(draw_vote)
        assert len(draw_edits) == 2
        assert "⏳ Готовим раунд 2" in (draw_edits[0].text or "")
        round_two_card = draw_edits[-1]
        assert "🎮 <b>Раунд 2</b> · <code>#A1B2</code>" in (round_two_card.text or "")
        assert "🎯 <b>Сделали выбор 0/3</b>" in (round_two_card.text or "")
        assert "📋 <b>Итоги раунда 1</b>" in (round_two_card.text or "")
        assert "✊ Alice" in (round_two_card.text or "")
        assert "✌️ Bob" in (round_two_card.text or "")
        assert "✋ Cara" in (round_two_card.text or "")
        assert "🤝 Ничья! Играем ещё раунд" in (round_two_card.text or "")
        assert "Выпали все три знака" in (round_two_card.text or "")
        record = await _get(repository)
        assert record.version == 11
        assert record.game.current_round is not None
        assert record.game.current_round.number == 2
        assert record.game.current_round.status is RoundStatus.ACTIVE
        assert record.game.current_round.id != first_round_id
        assert record.game.current_round.deadline_at is not None
        assert record.game.rounds[0].outcome is RoundOutcome.DRAW

        old_vote = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=_vote_data(1, Sign.ROCK),
            record=record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(old_vote).text == "Этот раунд уже закончился"
        assert last_edit(old_vote) is None
        assert (await _get(repository)).version == 11

        old_confirmation = await _click(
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
            message_id=999,
            thread_id=None,
        )
        assert answer_callback(old_confirmation).text == "Этот раунд уже закончился"
        assert last_edit(old_confirmation) is None
        assert (await _get(repository)).version == 11

        old_stop = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_STOP, "game-1", "1"),
            record=record,
        )
        assert answer_callback(old_stop).text == "Этот раунд уже закончился"
        assert last_edit(old_stop) is None
        assert (await _get(repository)).version == 11

        for user_id, sign in ((1, Sign.ROCK), (2, Sign.SCISSORS)):
            await _click(
                bot,
                dispatcher,
                session,
                counter,
                data=_vote_data(2, sign),
                record=record,
                user_id=user_id,
                name="Alice" if user_id == 1 else "Bob",
            )
        record = await _get(repository)
        assert record.version == 13

        round_two_done = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=_vote_data(2, Sign.ROCK),
            record=record,
            user_id=3,
            name="Cara",
        )
        assert answer_callback(round_two_done).text == "🎯 Твой выбор принят · ✊ Камень"
        round_two_edits = edit_messages(round_two_done)
        assert len(round_two_edits) == 2
        round_three_card = round_two_edits[-1]
        assert "🎮 <b>Раунд 3</b> · <code>#A1B2</code>" in (round_three_card.text or "")
        assert "🎯 <b>Сделали выбор 0/2</b>" in (round_three_card.text or "")
        assert "✌️ Bob · <i>выбыл</i>" in (round_three_card.text or "")
        assert "<i>Камень бьёт ножницы!</i>" in (round_three_card.text or "")
        record = await _get(repository)
        assert record.version == 15
        assert record.game.current_round is not None
        assert record.game.current_round.participant_ids == frozenset({1, 3})

        await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=_vote_data(3, Sign.ROCK),
            record=record,
            user_id=1,
            name="Alice",
        )
        record = await _get(repository)
        assert record.version == 16

        final_vote = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=_vote_data(3, Sign.PAPER),
            record=record,
            user_id=3,
            name="Cara",
        )
        assert answer_callback(final_vote).text == "🎯 Твой выбор принят · ✋ Бумага"
        final_edits = edit_messages(final_vote)
        assert len(final_edits) == 1
        final_card = final_edits[0]
        assert "🏆 <b>Победитель · Cara</b>" in (final_card.text or "")
        assert "Раундов · <b>3</b>" in (final_card.text or "")
        assert "📋 <b>Последний раунд · 3</b>" in (final_card.text or "")
        assert "✊ Alice · <i>выбыл</i>" in (final_card.text or "")
        assert "✋ Cara · <i>победитель</i>" in (final_card.text or "")
        assert "<i>Бумага накрывает камень!</i>" in (final_card.text or "")
        assert final_card.reply_markup is not None
        buttons = [button.text for row in final_card.reply_markup.inline_keyboard for button in row]
        assert "🔄 Реванш" in buttons

        final_record = await _get(repository)
        assert final_record.version == 17
        assert final_record.game.status is GameStatus.FINISHED
        assert final_record.game.result_user_id == 3
        assert final_record.game.result_kind is ResultKind.NORMAL
        assert final_record.game.finish_reason is FinishReason.NORMAL
        assert final_record.game.get_player(1).status is PlayerStatus.ELIMINATED
        assert final_record.game.get_player(2).status is PlayerStatus.ELIMINATED
        assert final_record.game.get_player(3).status is PlayerStatus.WINNER
        assert len(final_record.game.rounds) == 3
        assert len(group_send_messages(session.requests)) == 1
    finally:
        await database.close()


@pytest.mark.integration
async def test_lose_mode_finishes_with_primary_loser(migrated_database: str) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 20)),
    )
    counter = UpdateCounter()
    try:
        active = await _setup_active_game(
            bot,
            dispatcher,
            session,
            counter,
            repository,
            mode_value=VALUE_LOSE,
            time_value=VALUE_TIMEOUT_60,
            players=((2, "Bob"),),
        )
        card = last_edit(
            await click_game_callback(
                bot,
                dispatcher,
                session,
                counter,
                data=_vote_data(1, Sign.ROCK),
                record=active,
                user_id=2,
                name="Bob",
            )
        )
        assert card is not None
        assert "⏱ <i>На раунд</i> <b>1 мин</b>" in (card.text or "")
        record = await _get(repository)
        final = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=_vote_data(1, Sign.PAPER),
            record=record,
            user_id=1,
            name="Alice",
        )
        assert answer_callback(final).text == "🎯 Твой выбор принят · ✋ Бумага"
        final_card = last_edit(final)
        assert final_card is not None
        assert "💀 <b>Проигравший · Bob</b>" in (final_card.text or "")
        assert "<i>Бумага накрывает камень!</i>" in (final_card.text or "")
        final_record = await _get(repository)
        assert final_record.game.status is GameStatus.FINISHED
        assert final_record.game.result_user_id == 2
        assert final_record.game.result_kind is ResultKind.NORMAL
        assert final_record.game.get_player(1).status is PlayerStatus.ELIMINATED
        assert final_record.game.get_player(2).status is PlayerStatus.LOSER
    finally:
        await database.close()


@pytest.mark.integration
async def test_stop_active_game_is_initiator_only(migrated_database: str) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=tuple(f"round-{index}" for index in range(1, 20)),
    )
    counter = UpdateCounter()
    try:
        active = await _setup_active_game(bot, dispatcher, session, counter, repository)
        foreign = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_STOP, "game-1", "1"),
            record=active,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(foreign).text == "Остановить игру может только её создатель."
        assert last_edit(foreign) is None
        assert (await _get(repository)).game.status is GameStatus.IN_PROGRESS

        stopped = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_STOP, "game-1", "1"),
            record=active,
        )
        assert answer_callback(stopped).text is None
        stopped_card = last_edit(stopped)
        assert stopped_card is not None
        assert "<b>⛔ Игра остановлена</b>" in (stopped_card.text or "")
        assert "Создатель остановил партию. Результата нет." in (stopped_card.text or "")
        assert stopped_card.reply_markup is None
        record = await _get(repository)
        assert record.game.status is GameStatus.CANCELLED
        assert record.game.finish_reason is FinishReason.STOPPED_BY_INITIATOR
        assert record.game.current_round is not None
        assert record.game.current_round.status is RoundStatus.CANCELLED
        assert all(player.status is PlayerStatus.NO_RESULT for player in record.game.players)
        assert len(group_send_messages(session.requests)) == 1
    finally:
        await database.close()


@pytest.mark.integration
async def test_surrender_requires_private_confirmation_and_keeps_round_running(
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
        active = await _setup_active_game(bot, dispatcher, session, counter, repository)
        before_ask = await _get(repository)

        ask = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_SURRENDER, "game-1", "1"),
            record=active,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(ask).text == "🏳️ Подтверди сдачу в личном чате со мной."
        assert last_edit(ask) is None
        private_sends = [
            item for item in ask if isinstance(item, SendMessage) and item.chat_id == 2
        ]
        assert len(private_sends) == 1
        private_send = private_sends[0]
        assert "🏳️ <b>Хочешь сдаться?</b>" in (private_send.text or "")
        assert "техническое поражение" in (private_send.text or "")
        private_buttons = button_map(private_send.reply_markup)
        assert (
            encode_game_callback(
                ACTION_SURRENDER_CONFIRM,
                "game-1",
                "1.2",
            )
            in private_buttons
        )
        assert (
            encode_game_callback(
                ACTION_SURRENDER_CANCEL,
                "game-1",
                "1.2",
            )
            in private_buttons
        )
        assert (await _get(repository)).version == before_ask.version
        private_message_id = session.message_ids[-1]

        cancelled = await _click(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_SURRENDER_CANCEL, "game-1", "1.2"),
            record=None,
            user_id=2,
            name="Bob",
            chat_id=2,
            chat_type="private",
            message_id=private_message_id,
            thread_id=None,
        )
        assert answer_callback(cancelled).text == "🎮 Ты остаёшься в игре!"
        cancel_edit = last_edit(cancelled)
        assert cancel_edit is not None
        assert cancel_edit.chat_id == 2
        assert cancel_edit.text == "🎮 Ты остаёшься в игре!\n<code>#A1B2</code>"
        assert (await _get(repository)).version == before_ask.version

        await _click(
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
        confirmed = await _click(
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
        confirmed_edits = edit_messages(confirmed)
        assert len(confirmed_edits) == 2
        assert confirmed_edits[0].chat_id == 2
        assert confirmed_edits[0].text == (
            "🏳️ Ты сдался. Тебе засчитано техническое поражение.\n<code>#A1B2</code>"
        )
        public_card = confirmed_edits[-1]
        assert public_card.chat_id == CHAT_ID
        assert public_card.message_id == active.message_id
        assert "🎯 <b>Сделали выбор 0/2</b>" in (public_card.text or "")
        assert "🏳️ Bob · сдача" in (public_card.text or "")
        assert "⏳ Alice" in (public_card.text or "")
        assert "⏳ Cara" in (public_card.text or "")
        assert "Камень" not in (public_card.text or "")

        record = await _get(repository)
        assert record.game.status is GameStatus.IN_PROGRESS
        assert record.game.current_round is not None
        assert record.game.current_round.status is RoundStatus.ACTIVE
        player = record.game.get_player(2)
        assert player is not None
        assert player.status is PlayerStatus.FORFEIT
        assert player.forfeit_reason is ForfeitReason.SURRENDER
        assert player.eliminated_round == 1
        assert record.version == before_ask.version + 1
        assert len(group_send_messages(session.requests)) == 1
    finally:
        await database.close()
