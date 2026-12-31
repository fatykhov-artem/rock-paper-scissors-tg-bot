from __future__ import annotations

import html
from dataclasses import dataclass, replace

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from rps_bot.domain.enums import (
    FinishReason,
    ForfeitReason,
    GameMode,
    GameStatus,
    GameType,
    PlayerStatus,
    ResultKind,
    RoundOutcome,
    Sign,
)
from rps_bot.domain.models import Round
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
)

_MODE_LABELS = {
    GameMode.WIN: "🏆 Один победитель",
    GameMode.LOSE: "💀 Один проигравший",
}
_TIMEOUT_LABELS = {
    30: "30 секунд",
    60: "1 минута",
    None: "Без ограничений",
}
_SIGN_LABELS = {
    Sign.ROCK: "✊ Камень",
    Sign.SCISSORS: "✌️ Ножницы",
    Sign.PAPER: "✋ Бумага",
}
_SIGN_ORDER = (Sign.ROCK, Sign.SCISSORS, Sign.PAPER)
_PREVIOUS_ROUND_TITLE = "Предыдущий раунд"
_LAST_ROUND_TITLE = "Последний раунд"


@dataclass(frozen=True, slots=True)
class GameCard:
    text: str
    reply_markup: InlineKeyboardMarkup | None


def sign_label(sign: Sign) -> str:
    return _SIGN_LABELS[sign]


def _mode_label(mode: GameMode | None) -> str:
    return _MODE_LABELS[mode] if mode is not None else "не выбран"


def _timeout_label(timeout: int | None) -> str:
    return _TIMEOUT_LABELS[timeout]


def _player_name(record: GameRecord, user_id: int) -> str:
    name = record.display_names.get(user_id)
    if not name and record.game.invited_user_id == user_id:
        name = record.invited_display_name
    return html.escape(name or f"Игрок {user_id}", quote=False)


def _reason_label(reason: ForfeitReason | None) -> str:
    if reason is ForfeitReason.SURRENDER:
        return "сдался"
    if reason is ForfeitReason.TIMEOUT:
        return "время истекло"
    return "техническое поражение"


def _players_block(record: GameRecord) -> str:
    lines: list[str] = []
    for player in record.game.players:
        marker = " (инициатор)" if player.user_id == record.game.initiator_id else ""
        lines.append(f"• {_player_name(record, player.user_id)}{marker}")
    return "\n".join(lines)


def _button(
    text: str,
    action: str,
    record: GameRecord,
    value: str | None = None,
) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text=text,
        callback_data=encode_game_callback(action, record.game.id, value),
    )


def _config_keyboard(record: GameRecord) -> InlineKeyboardMarkup:
    game = record.game
    mode_buttons = []
    for mode, value in ((GameMode.WIN, VALUE_WIN), (GameMode.LOSE, VALUE_LOSE)):
        marker = "✅ " if game.mode is mode else ""
        mode_buttons.append([_button(f"{marker}{_MODE_LABELS[mode]}", ACTION_MODE, record, value)])

    time_buttons = []
    for value, timeout, short_label in (
        (VALUE_TIMEOUT_30, 30, "30 сек"),
        (VALUE_TIMEOUT_60, 60, "1 мин"),
        (VALUE_TIMEOUT_UNLIMITED, None, "Без лимита"),
    ):
        selected = game.round_timeout_selected and game.round_timeout_seconds is timeout
        marker = "✅ " if selected else ""
        time_buttons.append(_button(f"{marker}{short_label}", ACTION_TIME, record, value))

    create_label = "Отправить вызов" if game.game_type is GameType.DUEL else "Создать игру"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            *mode_buttons,
            time_buttons,
            [
                _button(create_label, ACTION_CREATE, record),
                _button("Отмена", ACTION_CANCEL, record),
            ],
        ]
    )


def _duel_pending_keyboard(record: GameRecord) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("Принять", ACTION_ACCEPT, record),
                _button("Отклонить", ACTION_DECLINE, record),
            ],
            [_button("Отозвать вызов", ACTION_CANCEL, record)],
        ]
    )


def _rematch_keyboard(record: GameRecord) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_button("Реванш", ACTION_REMATCH, record)]])


def _lobby_keyboard(record: GameRecord) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("Участвовать", ACTION_JOIN, record),
                _button("Покинуть", ACTION_LEAVE, record),
            ],
            [_button("Начать игру", ACTION_START, record)],
            [_button("Отменить игру", ACTION_CANCEL, record)],
        ]
    )


def _round_keyboard(record: GameRecord, round_: Round) -> InlineKeyboardMarkup:
    vote_buttons = [
        _button(
            _SIGN_LABELS[sign],
            ACTION_VOTE,
            record,
            f"{round_.number}.{sign.value}",
        )
        for sign in _SIGN_ORDER
    ]
    return InlineKeyboardMarkup(
        inline_keyboard=[
            vote_buttons,
            [
                _button("Сдаться", ACTION_SURRENDER, record, str(round_.number)),
                _button("Остановить игру", ACTION_STOP, record, str(round_.number)),
            ],
        ]
    )


def surrender_confirmation_keyboard(
    record: GameRecord,
    round_number: int,
    user_id: int,
) -> InlineKeyboardMarkup:
    value = f"{round_number}.{user_id}"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Подтвердить сдачу",
                    callback_data=encode_game_callback(
                        ACTION_SURRENDER_CONFIRM,
                        record.game.id,
                        value,
                    ),
                ),
                InlineKeyboardButton(
                    text="Отмена",
                    callback_data=encode_game_callback(
                        ACTION_SURRENDER_CANCEL,
                        record.game.id,
                        value,
                    ),
                ),
            ]
        ]
    )


def surrender_confirmation_text(record: GameRecord, round_number: int) -> str:
    code = html.escape(record.public_code, quote=False)
    return (
        "⚠️ <b>Подтверждение сдачи</b>\n"
        f"Игра #{code}, раунд {round_number}.\n"
        "Вы действительно хотите сдаться? Это техническое поражение."
    )


def _round_outcome_line(round_: Round) -> str:
    if round_.outcome is RoundOutcome.DRAW:
        return "Итог: ничья."
    if round_.outcome is RoundOutcome.DECIDED and round_.winning_sign is not None:
        return f"Победивший знак: {_SIGN_LABELS[round_.winning_sign]}."
    if round_.outcome is RoundOutcome.TECHNICAL:
        return "Итог: технический исход."
    if round_.outcome is RoundOutcome.NO_RESULT:
        return "Итог: основного результата нет."
    return "Раунд не завершён."


def _round_history_block(
    record: GameRecord,
    round_: Round,
    title: str,
) -> str:
    lines = [f"<b>{title}</b>"]
    for player in record.game.players:
        if player.user_id not in round_.participant_ids:
            continue
        choice = round_.choice_for(player.user_id)
        sign_text = _SIGN_LABELS[choice.sign] if choice is not None else "—"
        suffix = ""
        if player.status is PlayerStatus.FORFEIT and player.eliminated_round == round_.number:
            suffix = f" (техническое поражение: {_reason_label(player.forfeit_reason)})"
        elif player.status is PlayerStatus.ELIMINATED and player.eliminated_round == round_.number:
            suffix = " (выбыл)"
        lines.append(f"{_player_name(record, player.user_id)}: {sign_text}{suffix}")
    lines.append(_round_outcome_line(round_))
    return "\n".join(lines)


def _active_round_block(record: GameRecord, round_: Round) -> tuple[int, int, str]:
    lines: list[str] = []
    active_count = 0
    voted_count = 0
    for player in record.game.players:
        if player.user_id not in round_.participant_ids:
            continue
        name = _player_name(record, player.user_id)
        choice = round_.choice_for(player.user_id)
        if player.status is PlayerStatus.ACTIVE:
            active_count += 1
            if choice is not None:
                voted_count += 1
                lines.append(f"✅ {name}")
            else:
                lines.append(f"⏳ {name}")
        elif player.status is PlayerStatus.FORFEIT and player.eliminated_round == round_.number:
            lines.append(
                f"❌ {name} (техническое поражение: {_reason_label(player.forfeit_reason)})"
            )
        elif player.status is PlayerStatus.ELIMINATED and player.eliminated_round == round_.number:
            lines.append(f"❌ {name} (выбыл)")
    return voted_count, active_count, "\n".join(lines)


def _technical_forfeits_block(record: GameRecord) -> str:
    lines = [
        f"• {_player_name(record, player.user_id)}: {_reason_label(player.forfeit_reason)}"
        for player in record.game.players
        if player.status is PlayerStatus.FORFEIT
    ]
    if not lines:
        return ""
    return "Технические поражения:\n" + "\n".join(lines)


def _final_result_line(record: GameRecord) -> str:
    game = record.game
    if game.mode is GameMode.WIN:
        if game.result_user_id is not None:
            return f"Победитель: {_player_name(record, game.result_user_id)}"
        return "Победитель не определён."
    if game.mode is GameMode.LOSE:
        if game.result_user_id is not None:
            if game.game_type is GameType.DUEL:
                suffix = " (технический исход)" if game.result_kind is ResultKind.TECHNICAL else ""
                return f"Проигравший: {_player_name(record, game.result_user_id)}{suffix}"
            return f"Основной проигравший: {_player_name(record, game.result_user_id)}"
        return "Основной проигравший не определён."
    return "Основной результат не определён."


def render_rematch_card(record: GameRecord) -> GameCard:
    target_status = (
        GameStatus.LOBBY if record.game.game_type is GameType.GROUP else GameStatus.DUEL_PENDING
    )
    preview = replace(record, game=replace(record.game, status=target_status))
    return render_game_card(preview)


def render_game_card(record: GameRecord) -> GameCard:
    game = record.game
    code = html.escape(record.public_code, quote=False)
    mode = _mode_label(game.mode)

    if game.status in (GameStatus.CREATING, GameStatus.CONFIGURING):
        timeout = (
            _timeout_label(game.round_timeout_seconds)
            if game.round_timeout_selected
            else "не выбрано"
        )
        if game.game_type is GameType.DUEL:
            invited_id = game.invited_user_id
            invited_name = (
                _player_name(record, invited_id) if invited_id is not None else "не указан"
            )
            text = (
                "⚔️ <b>Быстрая дуэль</b>\n"
                f"Настройка вызова #{code}\n"
                f"Вызывает: {_player_name(record, game.initiator_id)}\n"
                f"Кого вызывает: {invited_name}\n\n"
                f"Цель игры: <b>{mode}</b>\n"
                f"Время на раунд: <b>{timeout}</b>\n\n"
                "Выберите параметры и нажмите «Отправить вызов»."
            )
        else:
            text = (
                "⚙️ <b>Камень, ножницы, бумага</b>\n"
                f"Настройка игры #{code}\n\n"
                f"Цель игры: <b>{mode}</b>\n"
                f"Время на раунд: <b>{timeout}</b>\n\n"
                "Выберите параметры и нажмите «Создать игру»."
            )
        return GameCard(text=text, reply_markup=_config_keyboard(record))

    if game.status is GameStatus.DUEL_PENDING:
        invited_id = game.invited_user_id
        invited_name = _player_name(record, invited_id) if invited_id is not None else "не указан"
        text = (
            f"⚔️ <b>Вызов на дуэль #{code}</b>\n"
            f"Кто вызывает: {_player_name(record, game.initiator_id)}\n"
            f"Кого вызывает: {invited_name}\n\n"
            f"Режим: {mode}\n"
            f"Время: {_timeout_label(game.round_timeout_seconds)}\n\n"
            "Адресат может принять или отклонить вызов. Инициатор может отозвать вызов."
        )
        return GameCard(text=text, reply_markup=_duel_pending_keyboard(record))

    if game.status is GameStatus.LOBBY:
        free_slots = max(game.max_players - len(game.players), 0)
        text = (
            "🎮 <b>Камень, ножницы, бумага</b>\n"
            f"Лобби #{code}\n"
            f"Режим: {mode}\n"
            f"Время: {_timeout_label(game.round_timeout_seconds)}\n\n"
            f"Игроки: {len(game.players)}/{game.max_players} · свободно {free_slots}\n"
            f"{_players_block(record)}\n\n"
            "Набор открыт до запуска или отмены инициатором."
        )
        return GameCard(text=text, reply_markup=_lobby_keyboard(record))

    if game.status is GameStatus.IN_PROGRESS and game.current_round is not None:
        round_ = game.current_round
        voted, active, players_block = _active_round_block(record, round_)
        parts = [
            f"⚔️ <b>Игра #{code} · Раунд {round_.number}</b>",
            f"Режим: {mode}",
            f"Время: {_timeout_label(game.round_timeout_seconds)}",
            "",
            f"Выбор сделали: {voted}/{active}",
            players_block,
        ]
        if len(game.rounds) >= 2:
            parts.extend(
                [
                    "",
                    _round_history_block(
                        record,
                        game.rounds[-2],
                        _PREVIOUS_ROUND_TITLE,
                    ),
                ]
            )
        return GameCard(
            text="\n".join(parts),
            reply_markup=_round_keyboard(record, round_),
        )

    if game.status is GameStatus.FINISHED:
        rounds_count = max(record.rounds_count, len(game.rounds))
        parts = [
            f"🏁 <b>Игра #{code} завершена</b>",
            _final_result_line(record),
            "",
            f"Режим: {mode}",
            f"Участников: {len(game.players)}",
            f"Раундов: {rounds_count}",
        ]
        forfeits = _technical_forfeits_block(record)
        if forfeits:
            parts.extend(["", forfeits])
        last_round = game.current_round
        if last_round is not None and last_round.outcome is not None:
            parts.extend(
                [
                    "",
                    _round_history_block(record, last_round, _LAST_ROUND_TITLE),
                ]
            )
        return GameCard(text="\n".join(parts), reply_markup=_rematch_keyboard(record))

    if game.status is GameStatus.CANCELLED:
        has_rounds = max(record.rounds_count, len(game.rounds)) > 0
        if game.finish_reason is FinishReason.NO_PRIMARY_RESULT:
            detail = (
                "Вызов на дуэль отклонён. Основного результата нет."
                if game.game_type is GameType.DUEL
                else "Игра отменена. Основного результата нет."
            )
        elif game.game_type is GameType.DUEL and has_rounds:
            detail = "Инициатор остановил дуэль. Основного результата нет."
        else:
            detail = "Инициатор отменил игру. Основного результата нет."
        text = f"❌ <b>Игра отменена</b>\nИгра #{code}\n{detail}"
        return GameCard(text=text, reply_markup=None)

    if game.status is GameStatus.EXPIRED:
        text = f"⌛ <b>Игра истекла</b>\nИгра #{code}\nСрок игры истёк. Основного результата нет."
        return GameCard(text=text, reply_markup=None)

    text = f"🏁 <b>Игра #{code} завершена</b>\nРежим: {mode}"
    return GameCard(text=text, reply_markup=None)
