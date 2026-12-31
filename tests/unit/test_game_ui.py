from __future__ import annotations

from dataclasses import replace

import pytest

from rps_bot.domain.enums import GameMode, Sign
from rps_bot.domain.models import create_duel_game, create_group_game
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.telegram.game_callbacks import (
    ACTION_ACCEPT,
    ACTION_CANCEL,
    ACTION_CREATE,
    ACTION_DECLINE,
    ACTION_JOIN,
    ACTION_LEAVE,
    ACTION_MODE,
    ACTION_REMATCH,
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
from rps_bot.telegram.game_views import render_game_card
from tests.support.domain import T0, cast_votes, duel_pending, group_active, group_lobby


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


def _callback_data(markup) -> list[str]:
    return [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data
    ]


def _buttons_by_action(markup) -> dict[str, set[str]]:
    grouped: dict[str, set[str]] = {}
    for data in _callback_data(markup):
        parsed = parse_game_callback(data)
        assert parsed is not None
        grouped.setdefault(parsed.action, set()).add(
            next(
                button.text
                for row in markup.inline_keyboard
                for button in row
                if button.callback_data == data
            )
        )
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


def test_config_card_shows_selection_and_builds_valid_callbacks() -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=3,
        inactivity_timeout_seconds=86400,
        now=T0,
    )
    game = game.confirm_card(T0)
    game = game.select_mode(1, GameMode.LOSE, T0)
    game = game.select_round_timeout(1, 60, T0)
    card = render_game_card(_record(game, names={1: "Alice"}))

    assert "Настройка игры #A1B2" in card.text
    assert "Один проигравший" in card.text
    assert "1 минута" in card.text
    assert card.reply_markup is not None
    data = _callback_data(card.reply_markup)
    assert len(data) == 7
    assert all(len(item.encode("utf-8")) <= 64 for item in data)
    parsed_actions = {parse_game_callback(item).action for item in data}
    assert parsed_actions == {
        ACTION_MODE,
        ACTION_TIME,
        ACTION_CREATE,
        ACTION_CANCEL,
    }
    selected = [
        button.text
        for row in card.reply_markup.inline_keyboard
        for button in row
        if button.text.startswith("✅")
    ]
    assert len(selected) == 2


def test_lobby_card_escapes_names_and_shows_capacity() -> None:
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

    assert "Лобби #A1B2" in card.text
    assert "Игроки: 3/5" in card.text
    assert "свободно 2" in card.text
    assert "Alice &lt;script&gt; (инициатор)" in card.text
    assert "Bob &amp; Co" in card.text
    assert "<script>" not in card.text
    assert card.reply_markup is not None
    assert _callback_data(card.reply_markup) == [
        encode_game_callback(ACTION_JOIN, "game-1"),
        encode_game_callback(ACTION_LEAVE, "game-1"),
        encode_game_callback(ACTION_START, "game-1"),
        encode_game_callback(ACTION_CANCEL, "game-1"),
    ]
    labels = [button.text for row in card.reply_markup.inline_keyboard for button in row]
    assert labels == ["Участвовать", "Покинуть", "Начать игру", "Отменить игру"]


def test_active_and_cancelled_card_rendering() -> None:
    active = group_active(players=(1, 2), game_id="game-1")
    active_card = render_game_card(_record(active, names={1: "Alice", 2: "Bob"}))
    assert "Игра #A1B2 · Раунд 1" in active_card.text
    assert "Выбор сделали: 0/2" in active_card.text
    assert "Камень" not in active_card.text
    assert "Ножницы" not in active_card.text
    assert "Бумага" not in active_card.text
    assert active_card.reply_markup is not None
    buttons = _buttons_by_action(active_card.reply_markup)
    assert buttons[ACTION_VOTE] == {"✊ Камень", "✌️ Ножницы", "✋ Бумага"}
    assert "Сдаться" in buttons[ACTION_SURRENDER]
    assert "Остановить игру" in buttons[ACTION_STOP]

    preparing = group_active(players=(1, 2), game_id="game-1", activate=False)
    preparing_card = render_game_card(_record(preparing, names={1: "Alice", 2: "Bob"}))
    assert "Игра #A1B2 · Раунд 1" in preparing_card.text
    assert "Выбор сделали: 0/2" in preparing_card.text
    assert preparing_card.reply_markup is not None

    cancelled = group_lobby(players=(1, 2), game_id="game-1").cancel(1, T0)
    cancelled_card = render_game_card(_record(cancelled))
    assert "Игра отменена" in cancelled_card.text
    assert "Основного результата нет" in cancelled_card.text
    assert cancelled_card.reply_markup is None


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
    assert "Быстрая дуэль" in config_card.text
    assert "Настройка вызова #D1D2" in config_card.text
    assert "Вызывает: Alice &lt;1&gt;" in config_card.text
    assert "Кого вызывает: Bob &amp; Co" in config_card.text
    assert config_card.reply_markup is not None
    labels = [button.text for row in config_card.reply_markup.inline_keyboard for button in row]
    assert "Отправить вызов" in labels
    actions = {
        parse_game_callback(button.callback_data or "").action
        for row in config_card.reply_markup.inline_keyboard
        for button in row
    }
    assert actions == {ACTION_MODE, ACTION_TIME, ACTION_CREATE, ACTION_CANCEL}

    pending_game = duel_pending(mode=GameMode.LOSE, timeout=60, game_id="duel-1")
    pending_card = render_game_card(
        _record(
            pending_game,
            code="D1D2",
            names={1: "Alice"},
            invited_display_name="Bob & Co",
        )
    )
    assert "Вызов на дуэль #D1D2" in pending_card.text
    assert "Кто вызывает: Alice" in pending_card.text
    assert "Кого вызывает: Bob &amp; Co" in pending_card.text
    assert "1 минута" in pending_card.text
    assert pending_card.reply_markup is not None
    pending_buttons = _buttons_by_action(pending_card.reply_markup)
    assert pending_buttons[ACTION_ACCEPT] == {"Принять"}
    assert pending_buttons[ACTION_DECLINE] == {"Отклонить"}
    assert pending_buttons[ACTION_CANCEL] == {"Отозвать вызов"}


def test_finished_card_shows_rematch_and_survives_round_cleanup_projection() -> None:
    active = group_active(players=(1, 2), game_id="game-1", timeout=30)
    finished = cast_votes(
        active,
        {1: Sign.ROCK, 2: Sign.SCISSORS},
        now=T0,
    )
    card = render_game_card(_record(finished, names={1: "Alice", 2: "Bob"}))
    assert "Победитель: Alice" in card.text
    assert "Раундов: 1" in card.text
    assert "Последний раунд" in card.text
    assert card.reply_markup is not None
    buttons = _buttons_by_action(card.reply_markup)
    assert buttons[ACTION_REMATCH] == {"Реванш"}

    cleaned = replace(finished, rounds=())
    cleaned_card = render_game_card(
        _record(
            cleaned,
            names={1: "Alice", 2: "Bob"},
            rounds_count=3,
        )
    )
    assert "Победитель: Alice" in cleaned_card.text
    assert "Раундов: 3" in cleaned_card.text
    assert "Последний раунд" not in cleaned_card.text
    assert cleaned_card.reply_markup is not None
    assert _buttons_by_action(cleaned_card.reply_markup)[ACTION_REMATCH] == {"Реванш"}
