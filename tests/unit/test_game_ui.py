from __future__ import annotations

from dataclasses import replace

import pytest

from rps_bot.domain.enums import (
    FinishReason,
    ForfeitReason,
    GameMode,
    GameStatus,
    ResultKind,
    Sign,
)
from rps_bot.domain.models import create_duel_game, create_group_game
from rps_bot.i18n import use_language
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.telegram import game_views
from rps_bot.telegram.game_callbacks import (
    ACTION_ACCEPT,
    ACTION_CANCEL,
    ACTION_CREATE,
    ACTION_DECLINE,
    ACTION_DETAILS,
    ACTION_DETAILS_CLOSE,
    ACTION_JOIN,
    ACTION_LEAVE,
    ACTION_MODE,
    ACTION_REMATCH,
    ACTION_SCREEN,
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
    VALUE_TIMEOUT_UNLIMITED,
    VALUE_WIN,
    encode_game_callback,
    parse_game_callback,
)
from rps_bot.telegram.game_views import render_details_page, render_game_card
from tests.support.domain import (
    T0,
    at,
    cast_votes,
    duel_pending,
    group_active,
    group_lobby,
)


@pytest.fixture(autouse=True)
def _russian_locale():
    with use_language("ru"):
        yield


def _record(
    game,
    *,
    code="A1B2",
    names=None,
    rounds_count: int = 0,
    invited_display_name: str | None = None,
) -> GameRecord:
    return GameRecord(
        game=game,
        public_code=code,
        chat_id=-1001,
        thread_id=77,
        message_id=55,
        display_names=names or {},
        rounds_count=rounds_count,
        invited_display_name=invited_display_name,
    )


def _buttons(markup) -> list[tuple[str, str | None, str | None]]:
    return [
        (button.text, button.callback_data, button.url)
        for row in markup.inline_keyboard
        for button in row
    ]


def _callback_data(markup) -> list[str]:
    return [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data
    ]


def _buttons_by_action(markup) -> dict[str, set[str]]:
    grouped: dict[str, set[str]] = {}
    for row in markup.inline_keyboard:
        for button in row:
            if not button.callback_data:
                continue
            parsed = parse_game_callback(button.callback_data)
            assert parsed is not None
            grouped.setdefault(parsed.action, set()).add(button.text)
    return grouped


def test_callback_roundtrip_and_telegram_length_limit() -> None:
    game_id = "a" * 32
    cases = [
        (ACTION_MODE, VALUE_WIN),
        (ACTION_MODE, VALUE_LOSE),
        (ACTION_TIME, VALUE_TIMEOUT_30),
        (ACTION_TIME, VALUE_TIMEOUT_60),
        (ACTION_TIME, VALUE_TIMEOUT_UNLIMITED),
        (ACTION_CREATE, None),
        (ACTION_JOIN, None),
        (ACTION_LEAVE, None),
        (ACTION_START, None),
        (ACTION_CANCEL, None),
        (ACTION_ACCEPT, None),
        (ACTION_DECLINE, None),
        (ACTION_REMATCH, None),
        (ACTION_VOTE, "12.scissors"),
        (ACTION_SURRENDER, "12"),
        (ACTION_STOP, "12"),
        (ACTION_SURRENDER_CONFIRM, "12.1234567890"),
        (ACTION_SURRENDER_CANCEL, "12.1234567890"),
        (ACTION_SCREEN, "mode"),
        (ACTION_DETAILS, "round.12.1"),
        (ACTION_DETAILS_CLOSE, None),
    ]
    for action, value in cases:
        data = encode_game_callback(action, game_id, value)
        assert len(data.encode("utf-8")) <= 64
        parsed = parse_game_callback(data)
        assert parsed is not None
        assert parsed.action == action
        assert parsed.value == value
        assert parsed.game_id == game_id


@pytest.mark.parametrize(
    "data",
    [
        None,
        "",
        "x:join:game-1",
        "g:join",
        "g:join:game-1:extra:more",
        "g::game-1",
        "g:join:",
        "g:" + "x" * 70,
    ],
)
def test_invalid_callback_data_is_rejected(data: str | None) -> None:
    assert parse_game_callback(data) is None


def test_config_main_and_submenus_use_compact_settings() -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=3,
        inactivity_timeout_seconds=86400,
        now=T0,
    ).confirm_card(T0)
    record = _record(game, names={1: "Alice"})
    card = render_game_card(record)

    assert "🎮 <b>Новая игра</b>" in card.text
    assert "<code>#A1B2</code>" in card.text
    assert "👑 <i>Создатель</i> <b>Alice</b>" in card.text
    assert "👥 <i>До</i> <b>3 игрока</b>" in card.text
    assert card.reply_markup is not None
    rows = [[button.text for button in row] for row in card.reply_markup.inline_keyboard]
    assert rows == [
        ["🏆 Режим · Один победитель ›"],
        ["⏱ Время · 30 секунд ›"],
        ["🎮 Создать игру"],
        ["❌ Отмена"],
    ]

    mode_screen = render_game_card(record, screen="mode")
    assert "🎯 <b>Кого ищем?</b>" in mode_screen.text
    mode_buttons = _buttons(mode_screen.reply_markup)
    assert [text for text, _data, _url in mode_buttons] == [
        "✅ 🏆 Один победитель",
        "💀 Один проигравший",
        "◀️ Назад",
    ]
    assert _buttons_by_action(mode_screen.reply_markup)[ACTION_SCREEN] == {"◀️ Назад"}

    time_screen = render_game_card(record, screen="time")
    assert "⏱ <b>Время на раунд</b>" in time_screen.text
    time_buttons = _buttons(time_screen.reply_markup)
    assert [text for text, _data, _url in time_buttons] == [
        "✅ 30 секунд",
        "1 минута",
        "♾️ Без лимита",
        "◀️ Назад",
    ]

    changed = game.select_mode(1, GameMode.LOSE, T0).select_round_timeout(1, 60, T0)
    main = render_game_card(_record(changed, names={1: "Alice"}))
    assert main.reply_markup is not None
    rows = [[button.text for button in row] for row in main.reply_markup.inline_keyboard]
    assert rows[0] == ["💀 Режим · Один проигравший ›"]
    assert rows[1] == ["⏱ Время · 1 минута ›"]


def test_lobby_small_and_full_roster_is_adaptive() -> None:
    game = group_lobby(players=(1, 2, 3), max_players=5)
    card = render_game_card(
        _record(
            game,
            names={
                1: "Alice <script>",
                2: "Bob & Co",
                3: "Cara",
            },
        )
    )

    assert "🎮 <b>Камень, ножницы, бумага</b>" in card.text
    assert "<code>#A1B2</code>" in card.text
    assert "👥 <b>Игроки 3/5</b>" in card.text
    assert "👑 <b>Alice &lt;script&gt;</b>" in card.text
    assert "• Bob &amp; Co" in card.text
    assert "• Cara" in card.text
    assert "<script>" not in card.text
    assert "Когда все соберутся, создатель начнёт игру" in card.text
    assert card.reply_markup is not None
    rows = [[button.text for button in row] for row in card.reply_markup.inline_keyboard]
    assert rows == [
        ["➕ Участвовать", "🚪 Выйти"],
        ["▶️ Начать игру"],
        ["❌ Отменить игру"],
    ]

    full = group_lobby(players=(1, 2, 3), max_players=3)
    full_card = render_game_card(_record(full, names={1: "Alice"}))
    assert full_card.reply_markup is not None
    labels = [button.text for row in full_card.reply_markup.inline_keyboard for button in row]
    assert "➕ Участвовать" not in labels
    assert "🚪 Выйти" in labels
    assert "Все места заняты. Можно начинать!" in full_card.text


def test_lobby_medium_and_large_rosters_and_details_button() -> None:
    medium = group_lobby(players=tuple(range(1, 7)), max_players=20)
    names = {i: f"P{i}" for i in range(1, 7)}
    medium_card = render_game_card(_record(medium, names=names))
    assert "👑 <b>P1</b>, P2, P3, P4, P5, P6" in medium_card.text
    assert medium_card.reply_markup is not None
    assert ACTION_DETAILS not in {
        parsed.action
        for data in _callback_data(medium_card.reply_markup)
        if (parsed := parse_game_callback(data)) is not None
    }

    large = group_lobby(players=tuple(range(1, 12)), max_players=20)
    large_names = {i: f"P{i}" for i in range(1, 12)}
    large_card = render_game_card(_record(large, names=large_names))
    assert "👑 <i>Создатель</i> <b>P1</b>" in large_card.text
    assert "P11" not in large_card.text
    assert large_card.reply_markup is not None
    details = _buttons_by_action(large_card.reply_markup)[ACTION_DETAILS]
    assert details == {"👥 Все участники · 11"}

    long_names = {i: "ОченьДлинноеИмя" * 8 for i in range(1, 4)}
    long_game = group_lobby(players=(1, 2, 3), max_players=20)
    long_card = render_game_card(_record(long_game, names=long_names))
    assert "👑 <i>Создатель</i>" in long_card.text
    assert long_card.reply_markup is not None
    assert "👥 Все участники · 3" in _buttons_by_action(long_card.reply_markup)[ACTION_DETAILS]


def test_missing_and_duplicate_names_use_stable_numbers_without_ids() -> None:
    game = group_lobby(players=(1, 2, 300), max_players=20)
    card = render_game_card(
        _record(
            game,
            names={1: "Alex", 2: "Alex"},
        )
    )

    assert "👑 <b>Alex 1</b>" in card.text
    assert "• Alex 2" in card.text
    assert "• Игрок 3" in card.text
    assert "300" not in card.text


def test_active_round_preparing_progress_and_adaptation() -> None:
    active = group_active(players=(1, 2), game_id="game-1")
    card = render_game_card(_record(active, names={1: "Alice", 2: "Bob"}))
    assert "🎮 <b>Раунд 1</b> · <code>#A1B2</code>" in card.text
    assert "<b>🏆 Один победитель</b>" in card.text
    assert "⏱ <i>На раунд</i> <b>30 сек</b>" in card.text
    assert "🎯 <b>Сделали выбор 0/2</b>" in card.text
    assert "⏳ Alice" in card.text
    assert "⏳ Bob" in card.text
    assert "🔒 <i>Выбери знак. Изменить его нельзя.</i>" in card.text
    assert "Камень" not in card.text
    assert "Ножницы" not in card.text
    assert "Бумага" not in card.text
    assert card.reply_markup is not None
    buttons = _buttons_by_action(card.reply_markup)
    assert buttons[ACTION_VOTE] == {"✊ Камень", "✌️ Ножницы", "✋ Бумага"}
    assert buttons[ACTION_SURRENDER] == {"🏳️ Сдаться"}
    assert buttons[ACTION_STOP] == {"⛔ Остановить игру"}

    preparing = group_active(players=(1, 2), game_id="game-1", activate=False)
    preparing_card = render_game_card(_record(preparing, names={1: "Alice", 2: "Bob"}))
    assert "⏳ Готовим раунд 1" in preparing_card.text
    assert preparing_card.reply_markup is not None
    actions = _buttons_by_action(preparing_card.reply_markup)
    assert ACTION_VOTE not in actions

    voted = active.vote(1, "r1", Sign.ROCK, at(seconds=1))
    voted_card = render_game_card(_record(voted, names={1: "Alice", 2: "Bob"}))
    assert "🎯 <b>Сделали выбор 1/2</b>" in voted_card.text
    assert "✅ Alice" in voted_card.text
    assert "⏳ Bob" in voted_card.text
    assert "Камень" not in voted_card.text

    medium = group_active(players=tuple(range(1, 7)), game_id="game-1")
    medium_card = render_game_card(_record(medium, names={i: f"P{i}" for i in range(1, 7)}))
    assert "✅" not in medium_card.text
    assert "⏳ P1, P2, P3, P4, P5, P6" in medium_card.text

    large = group_active(players=tuple(range(1, 12)), game_id="game-1")
    large_card = render_game_card(_record(large, names={i: f"P{i}" for i in range(1, 12)}))
    assert "⏳ <i>Осталось сделать ход</i> <b>11</b>" in large_card.text
    assert large_card.reply_markup is not None
    assert _buttons_by_action(large_card.reply_markup)[ACTION_DETAILS] == {"👥 Игроки · 11"}


def test_active_round_shows_current_forfeits_without_revealing_choice() -> None:
    active = group_active(players=(1, 2, 3), game_id="game-1")
    active = active.vote(3, "r1", Sign.PAPER, at(seconds=1))
    active = active.surrender(3, "r1", at(seconds=2))
    card = render_game_card(_record(active, names={1: "Alice", 2: "Bob", 3: "Cara"}))
    assert "🎯 <b>Сделали выбор 0/2</b>" in card.text
    assert "🏳️ Cara · сдача" in card.text
    assert "✋" not in card.text
    assert "Бумага" not in card.text


def test_closed_round_small_medium_large_and_draw_formats() -> None:
    # Small closed round shown as history in active round 2.
    active = group_active(players=(1, 2, 3), game_id="game-1")
    resolved = cast_votes(
        active,
        {1: Sign.ROCK, 2: Sign.ROCK, 3: Sign.SCISSORS},
        now=at(seconds=1),
        next_round_id="r2",
    ).activate_round("r2", at(seconds=2))
    small_card = render_game_card(_record(resolved, names={1: "Alice", 2: "Bob", 3: "Cara"}))
    assert "📋 <b>Итоги раунда 1</b>" in small_card.text
    assert "✊ Alice" in small_card.text
    assert "✊ Bob" in small_card.text
    assert "✌️ Cara · <i>выбыл</i>" in small_card.text
    assert "<i>Камень бьёт ножницы!</i>" in small_card.text
    assert "⏳ Alice" in small_card.text

    # Medium closed round grouped by sign.
    medium = group_active(players=tuple(range(1, 7)), game_id="game-1")
    votes = {
        1: Sign.ROCK,
        2: Sign.ROCK,
        3: Sign.ROCK,
        4: Sign.SCISSORS,
        5: Sign.SCISSORS,
        6: Sign.SCISSORS,
    }
    medium_resolved = cast_votes(
        medium,
        votes,
        now=at(seconds=1),
        next_round_id="r2",
    ).activate_round("r2", at(seconds=2))
    medium_card = render_game_card(
        _record(medium_resolved, names={i: f"P{i}" for i in range(1, 7)})
    )
    assert "✊ <b>Камень · 3</b> · прошли дальше" in medium_card.text
    assert "P1, P2, P3" in medium_card.text
    assert "✌️ <b>Ножницы · 3</b> · выбыли" in medium_card.text
    assert "P4, P5, P6" in medium_card.text
    assert "<i>Камень бьёт ножницы!</i>" in medium_card.text

    # Large closed round is compact and exposes the details button.
    large = group_active(players=tuple(range(1, 12)), game_id="game-1")
    large_votes = {i: Sign.ROCK for i in range(1, 6)} | {i: Sign.SCISSORS for i in range(6, 12)}
    large_resolved = cast_votes(
        large,
        large_votes,
        now=at(seconds=1),
        next_round_id="r2",
    ).activate_round("r2", at(seconds=2))
    large_card = render_game_card(_record(large_resolved, names={i: f"P{i}" for i in range(1, 12)}))
    assert "✊ Камень · <b>5</b>" in large_card.text
    assert "✌️ Ножницы · <b>6</b>" in large_card.text
    assert "✅ Прошли дальше · <b>5</b>" in large_card.text
    assert "❌ Выбыли · <b>6</b>" in large_card.text
    assert large_card.reply_markup is not None
    assert _buttons_by_action(large_card.reply_markup)[ACTION_DETAILS] == {"📋 Раунд 1"}

    # Draw reasons.
    draw = group_active(players=(1, 2, 3), game_id="game-1")
    same_sign = cast_votes(
        draw,
        {1: Sign.ROCK, 2: Sign.ROCK, 3: Sign.ROCK},
        now=at(seconds=1),
        next_round_id="r2",
    ).activate_round("r2", at(seconds=2))
    same_card = render_game_card(_record(same_sign, names={1: "Alice", 2: "Bob", 3: "Cara"}))
    assert "🤝 Ничья! Играем ещё раунд · <i>У всех один знак</i>" in same_card.text

    three_signs = cast_votes(
        draw,
        {1: Sign.ROCK, 2: Sign.SCISSORS, 3: Sign.PAPER},
        now=at(seconds=1),
        next_round_id="r2",
    ).activate_round("r2", at(seconds=2))
    three_card = render_game_card(_record(three_signs, names={1: "Alice", 2: "Bob", 3: "Cara"}))
    assert "Выпали все три знака" in three_card.text

    # Small LOSE round uses LOSE wording instead of WIN elimination wording.
    lose_small = group_active(players=(1, 2, 3, 4), mode=GameMode.LOSE, game_id="game-1")
    lose_resolved = cast_votes(
        lose_small,
        {1: Sign.ROCK, 2: Sign.ROCK, 3: Sign.SCISSORS, 4: Sign.SCISSORS},
        now=at(seconds=1),
        next_round_id="r2",
    ).activate_round("r2", at(seconds=2))
    lose_card = render_game_card(_record(lose_resolved, names={i: f"P{i}" for i in range(1, 5)}))
    assert "✊ P1 · <i>вне риска</i>" in lose_card.text
    assert "✊ P2 · <i>вне риска</i>" in lose_card.text
    assert "✌️ P3 · <i>играют дальше</i>" in lose_card.text
    assert "✌️ P4 · <i>играют дальше</i>" in lose_card.text
    assert "выбыл" not in lose_card.text


def test_final_card_variants_and_details_button() -> None:
    active = group_active(players=(1, 2), game_id="game-1", timeout=30)
    finished = cast_votes(active, {1: Sign.ROCK, 2: Sign.SCISSORS}, now=T0)
    card = render_game_card(_record(finished, names={1: "Alice", 2: "Bob"}))
    assert "🏆 <b>Победитель · Alice</b>" in card.text
    assert "<code>#A1B2</code>" in card.text
    assert "<b>🏆 Один победитель</b>" in card.text
    assert "👥 Игроков · <b>2</b>" in card.text
    assert "🎯 Раундов · <b>1</b>" in card.text
    assert "📋 <b>Последний раунд · 1</b>" in card.text
    assert "✊ Alice · <i>победитель</i>" in card.text
    assert card.reply_markup is not None
    assert _buttons_by_action(card.reply_markup)[ACTION_REMATCH] == {"🔄 Реванш"}
    assert ACTION_DETAILS not in _buttons_by_action(card.reply_markup)

    cleaned = replace(finished, rounds=())
    cleaned_card = render_game_card(_record(cleaned, names={1: "Alice", 2: "Bob"}, rounds_count=3))
    assert "🏆 <b>Победитель · Alice</b>" in cleaned_card.text
    assert "Раундов · <b>3</b>" in cleaned_card.text
    assert "Последний раунд" not in cleaned_card.text

    technical_win = replace(
        finished,
        status=GameStatus.FINISHED,
        result_user_id=1,
        result_kind=ResultKind.TECHNICAL,
        finish_reason=FinishReason.TECHNICAL,
    )
    technical_card = render_game_card(_record(technical_win, names={1: "Alice", 2: "Bob"}))
    assert "🏆 <b>Техническая победа · Alice</b>" in technical_card.text

    lose_game = replace(
        finished,
        mode=GameMode.LOSE,
        result_user_id=2,
        result_kind=ResultKind.NORMAL,
    )
    lose_card = render_game_card(_record(lose_game, names={1: "Alice", 2: "Bob"}))
    assert "💀 <b>Проигравший · Bob</b>" in lose_card.text

    duel_tech = replace(
        finished,
        game_type=finished.game_type.DUEL,
        mode=GameMode.LOSE,
        result_user_id=2,
        result_kind=ResultKind.TECHNICAL,
    )
    duel_card = render_game_card(_record(duel_tech, names={1: "Alice", 2: "Bob"}))
    assert "🏳️ <b>Техническое поражение · Bob</b>" in duel_card.text

    no_result = replace(finished, result_user_id=None, result_kind=None)
    assert "🏁 <b>Победителя нет</b>" in render_game_card(_record(no_result)).text
    no_result_lose = replace(no_result, mode=GameMode.LOSE)
    assert "🏁 <b>Проигравший не определён</b>" in render_game_card(_record(no_result_lose)).text
    unknown_mode = replace(finished, mode=None, result_user_id=None, result_kind=None)
    unknown_card = render_game_card(_record(unknown_mode))
    assert "🏁 <b>Игра завершена без результата</b>" in unknown_card.text
    assert "Один победитель" not in unknown_card.text

    timed_out = replace(
        finished,
        players=tuple(
            replace(player, status=player.status.FORFEIT, forfeit_reason=ForfeitReason.TIMEOUT)
            for player in finished.players
        ),
        result_user_id=None,
        result_kind=None,
        finish_reason=FinishReason.NO_ELIGIBLE_PLAYERS,
    )
    assert "Никто не успел сделать ход" in render_game_card(_record(timed_out)).text

    large = group_active(players=tuple(range(1, 12)), game_id="game-1")
    large_finished = cast_votes(
        large,
        {1: Sign.ROCK} | {i: Sign.SCISSORS for i in range(2, 12)},
        now=T0,
    )
    large_card = render_game_card(_record(large_finished, names={i: f"P{i}" for i in range(1, 12)}))
    assert large_card.reply_markup is not None
    actions = _buttons_by_action(large_card.reply_markup)
    assert actions[ACTION_DETAILS] == {"📋 Подробности игры"}
    assert actions[ACTION_REMATCH] == {"🔄 Реванш"}


def test_closing_cards_distinguish_reasons() -> None:
    group_cancelled = group_lobby(players=(1, 2), game_id="game-1").cancel(1, T0)
    cancelled_card = render_game_card(_record(group_cancelled))
    assert cancelled_card.text == (
        "<b>❌ Игра отменена</b>\n<code>#A1B2</code>\n<i>Создатель отменил игру до начала.</i>"
    )
    assert cancelled_card.reply_markup is None

    duel_config = create_duel_game(
        game_id="duel-1",
        initiator_id=1,
        invited_user_id=2,
        inactivity_timeout_seconds=86400,
        now=T0,
    ).confirm_card(T0)
    duel_cancelled = duel_config.cancel(1, T0)
    assert "❌ Дуэль отменена" in render_game_card(_record(duel_cancelled)).text

    pending = duel_pending(game_id="duel-1")
    withdrawn = replace(
        pending.cancel(1, T0),
        finish_reason=FinishReason.INVITATION_WITHDRAWN,
    )
    assert withdrawn.finish_reason is FinishReason.INVITATION_WITHDRAWN
    withdrawn_card = render_game_card(_record(withdrawn))
    assert "<b>↩️ Вызов отозван</b>" in withdrawn_card.text
    assert "Создатель отозвал приглашение." in withdrawn_card.text

    declined = pending.decline_duel(2, T0)
    declined_card = render_game_card(_record(declined))
    assert "<b>⚔️ Вызов отклонён</b>" in declined_card.text
    assert "Дуэль не началась." in declined_card.text

    stopped = replace(
        group_active(players=(1, 2), game_id="game-1").cancel(1, T0),
        finish_reason=FinishReason.STOPPED_BY_INITIATOR,
    )
    stopped_card = render_game_card(_record(stopped))
    assert "<b>⛔ Игра остановлена</b>" in stopped_card.text
    assert "Создатель остановил партию. Результата нет." in stopped_card.text

    configuring = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=20,
        inactivity_timeout_seconds=86400,
        now=T0,
    ).confirm_card(T0)
    expired_config = configuring.expire_configuring(at(seconds=60))
    assert "Время настройки вышло" in render_game_card(_record(expired_config)).text

    expired_inactive = group_active(
        players=(1, 2),
        game_id="game-1",
        timeout=None,
    ).expire_inactive(at(hours=24))
    inactive_card = render_game_card(_record(expired_inactive))
    assert "<b>⌛ Игра закрыта</b>" in inactive_card.text
    assert "За 24 часа никто не сделал ход. Результата нет." in inactive_card.text

    creating = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=20,
        inactivity_timeout_seconds=86400,
        now=T0,
    ).expire_creating(at(seconds=60))
    creation_card = render_game_card(_record(creating))
    assert "<b>⚠️ Игра не создана</b>" in creation_card.text
    assert "Начни новую игру командой /game." in creation_card.text


def test_duel_config_and_pending_cards_show_target_and_controls() -> None:
    config_game = create_duel_game(
        game_id="duel-1",
        initiator_id=1,
        invited_user_id=2,
        inactivity_timeout_seconds=86400,
        now=T0,
    ).confirm_card(T0)
    config_card = render_game_card(
        _record(
            config_game,
            code="D1D2",
            names={1: "Alice <1>"},
            invited_display_name="Bob & Co",
        )
    )
    assert "⚔️ <b>Новая дуэль</b>" in config_card.text
    assert "<code>#D1D2</code>" in config_card.text
    assert "👑 <i>Вызывает</i> <b>Alice &lt;1&gt;</b>" in config_card.text
    assert "🎯 <i>Соперник</i> <b>Bob &amp; Co</b>" in config_card.text
    assert config_card.reply_markup is not None
    rows = [[button.text for button in row] for row in config_card.reply_markup.inline_keyboard]
    assert rows[2] == ["⚔️ Отправить вызов"]
    assert rows[3] == ["❌ Отмена"]

    pending_game = duel_pending(mode=GameMode.LOSE, timeout=60, game_id="duel-1")
    pending_card = render_game_card(
        _record(
            pending_game,
            code="D1D2",
            names={1: "Alice"},
            invited_display_name="Bob & Co",
        )
    )
    assert "⚔️ <b>Вызов на дуэль!</b>" in pending_card.text
    assert "<b>Bob &amp; Co</b>, тебя вызывает <b>Alice</b>!" in pending_card.text
    assert "<b>💀 Один проигравший</b>" in pending_card.text
    assert "⏱ <i>На раунд</i> <b>1 мин</b>" in pending_card.text
    assert pending_card.reply_markup is not None
    pending_buttons = _buttons_by_action(pending_card.reply_markup)
    assert pending_buttons[ACTION_ACCEPT] == {"⚔️ Принять"}
    assert pending_buttons[ACTION_DECLINE] == {"❌ Отклонить"}
    assert pending_buttons[ACTION_CANCEL] == {"↩️ Отозвать вызов"}


def test_surrender_confirmation_card_and_buttons() -> None:
    from rps_bot.telegram.game_views import (
        surrender_confirmation_keyboard,
        surrender_confirmation_text,
    )

    active = group_active(players=(1, 2), game_id="game-1")
    record = _record(active, names={1: "Alice", 2: "Bob"})
    text = surrender_confirmation_text(record, 1)
    assert text == (
        "🏳️ <b>Хочешь сдаться?</b>\n"
        "<code>#A1B2 · Раунд 1</code>\n"
        "\n"
        "Ты выйдешь из игры и получишь <b>техническое поражение</b>.\n"
        "<i>Вернуться в эту партию уже не получится.</i>"
    )
    markup = surrender_confirmation_keyboard(record, 1, 1)
    assert [button.text for row in markup.inline_keyboard for button in row] == [
        "🏳️ Да, сдаться",
        "🎮 Продолжить игру",
    ]
    assert _buttons_by_action(markup)[ACTION_SURRENDER_CONFIRM] == {"🏳️ Да, сдаться"}
    assert _buttons_by_action(markup)[ACTION_SURRENDER_CANCEL] == {"🎮 Продолжить игру"}


def test_personal_details_pages_navigation_and_snapshots() -> None:
    game = group_lobby(players=tuple(range(1, 13)), max_players=20)
    record = _record(game, names={i: f"P{i}" for i in range(1, 13)})
    first = render_details_page(record, kind="roster", round_number=None, page=1)
    assert first is not None
    assert first.pages == 2
    assert "👥 <b>Участники · 12/20</b>" in first.card.text
    assert first.card.reply_markup is not None
    nav = _buttons_by_action(first.card.reply_markup)
    assert nav[ACTION_DETAILS] == {"Дальше ▶️"}
    assert ACTION_DETAILS_CLOSE in nav
    second = render_details_page(record, kind="roster", round_number=None, page=2)
    assert second is not None
    assert "P12" in second.card.text
    assert _buttons_by_action(second.card.reply_markup)[ACTION_DETAILS] == {"◀️ Назад"}

    # Current round details.
    active = group_active(players=tuple(range(1, 12)), game_id="game-1")
    active_record = _record(active, names={i: f"P{i}" for i in range(1, 12)})
    active_page = render_details_page(
        active_record,
        kind="current",
        round_number=1,
        page=1,
    )
    assert active_page is not None
    assert "👥 <b>Раунд 1 · 0/11</b>" in active_page.card.text
    assert active_page.pages == 2

    # Personal round results for a large closed round.
    large = group_active(players=tuple(range(1, 12)), game_id="game-1")
    finished = cast_votes(
        large,
        {1: Sign.ROCK} | {i: Sign.SCISSORS for i in range(2, 12)},
        now=T0,
    )
    finished_record = _record(finished, names={i: f"P{i}" for i in range(1, 12)})
    round_page = render_details_page(
        finished_record,
        kind="round",
        round_number=1,
        page=1,
    )
    assert round_page is not None
    assert "📋 <b>Итоги раунда 1</b>" in round_page.card.text
    assert "#A1B2 · 1/" in round_page.card.text
    assert "<i>Камень бьёт ножницы!</i>" in round_page.card.text
    final_page = render_details_page(
        finished_record,
        kind="final",
        round_number=None,
        page=1,
    )
    assert final_page is not None
    assert "🏁 <b>Итоги игры</b>" in final_page.card.text
    assert "📋 <b>Последний раунд · 1</b>" in final_page.card.text

    # Final details include all forfeits once without duplicating last-round names.
    with_forfeit = group_active(players=(1, 2, 3), game_id="game-1").surrender(
        3,
        "r1",
        at(seconds=1),
    )
    with_forfeit_final = cast_votes(
        with_forfeit,
        {1: Sign.ROCK, 2: Sign.SCISSORS},
        now=at(seconds=2),
    )
    forfeit_record = _record(
        with_forfeit_final,
        names={1: "P1", 2: "P2", 3: "P3"},
    )
    forfeit_page = render_details_page(
        forfeit_record,
        kind="final",
        round_number=None,
        page=1,
    )
    assert forfeit_page is not None
    assert forfeit_page.card.text.count("P3") == 1
    assert "⚠️ <b>Технические поражения · 1</b>" in forfeit_page.card.text
    assert "🏳️ P3 · сдача" in forfeit_page.card.text
    forfeit_card = render_game_card(forfeit_record)
    assert forfeit_card.text.count("P3") == 1
    assert "🏳️ Сдача · P3" in forfeit_card.text

    # Snapshot unavailable after cleanup or wrong state.
    cleaned = replace(finished, rounds=())
    assert (
        render_details_page(
            _record(cleaned, names={1: "Alice"}),
            kind="round",
            round_number=1,
            page=1,
        )
        is None
    )
    assert (
        render_details_page(
            record,
            kind="round",
            round_number=1,
            page=1,
        )
        is None
    )
    assert (
        render_details_page(
            _record(cleaned, names={1: "Alice"}),
            kind="final",
            round_number=None,
            page=1,
        )
        is None
    )


def test_details_render_failure_returns_card_render_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    caplog.set_level(logging.ERROR, logger="rps_bot.telegram.game_views")
    active = group_active(players=(1, 2), game_id="game-1")
    record = _record(active, names={1: "Alice", 2: "Bob"})

    def boom(*args, **kwargs):
        del args, kwargs
        raise RuntimeError("broken details")

    monkeypatch.setattr(game_views, "_details_page_current", boom)
    page = render_details_page(record, kind="current", round_number=1, page=1)
    assert page is not None
    assert "⚠️ <b>Не удалось отобразить игру</b>" in page.card.text
    assert "#A1B2" in page.card.text
    assert "🔎 Код ошибки · <code>RPS-" in page.card.text
    assert page.card.reply_markup is None
    error_record = caplog.records[-1]
    assert error_record.event_type == "card.render_failed"  # type: ignore[attr-defined]
    assert error_record.error_code == "CARD_RENDER"  # type: ignore[attr-defined]
    assert "broken details" not in caplog.text


def test_unknown_status_returns_error_fallback_without_victory_claim() -> None:
    active = group_active(players=(1, 2), game_id="game-1")
    broken = replace(active, status="unknown")  # type: ignore[arg-type]
    card = render_game_card(_record(broken))
    assert "⚠️ <b>Не удалось отобразить игру</b>" in card.text
    assert "#A1B2" in card.text
    assert "Код ошибки" in card.text
    assert "Победитель" not in card.text
    assert card.reply_markup is None
