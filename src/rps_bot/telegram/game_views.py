from __future__ import annotations

import html
import logging
from collections import Counter
from collections.abc import Mapping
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
    RoundStatus,
    Sign,
)
from rps_bot.domain.models import Player, Round
from rps_bot.i18n import format_number, t, tn
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.telegram import texts
from rps_bot.telegram.error_reporting import (
    incident_for_card_render,
    log_incident,
    render_user_error,
)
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
)
from rps_bot.telegram.texts import SEPARATOR

logger = logging.getLogger(__name__)

_SIGN_EMOJIS = {
    Sign.ROCK: "✊",
    Sign.SCISSORS: "✌️",
    Sign.PAPER: "✋",
}
_SIGN_ORDER = (Sign.ROCK, Sign.SCISSORS, Sign.PAPER)
_SMALL_MAX = 5
_MEDIUM_MAX = 10
_NAME_BLOCK_LIMIT = 240
_PAGE_MAX_PLAYERS = 10
_PAGE_NAME_LIMIT = 240
_SCREEN_MAIN = "main"
_SCREEN_MODE = "mode"
_SCREEN_TIME = "time"
_DEFAULT_MODE = GameMode.WIN
_DEFAULT_TIMEOUT = 30


@dataclass(frozen=True, slots=True)
class GameCard:
    text: str
    reply_markup: InlineKeyboardMarkup | None


@dataclass(frozen=True, slots=True)
class DetailsPage:
    card: GameCard
    kind: str
    round_number: int | None
    page: int
    pages: int


def sign_label(sign: Sign) -> str:
    return _SIGN_EMOJIS[sign] + " " + _sign_name(sign)


def _sign_name(sign: Sign) -> str:
    if sign is Sign.ROCK:
        return t("Rock")
    if sign is Sign.SCISSORS:
        return t("Scissors")
    return t("Paper")


def _mode_label(mode: GameMode | None) -> str:
    if mode is GameMode.WIN:
        return t("🏆 One winner")
    if mode is GameMode.LOSE:
        return t("💀 One loser")
    return t("not selected")


def _mode_short_label(mode: GameMode) -> str:
    return t("One winner") if mode is GameMode.WIN else t("One loser")


def _timeout_short(timeout: int | None) -> str:
    if timeout == 30:
        return t("30 sec")
    if timeout == 60:
        return t("1 min")
    return t("unlimited")


def _timeout_long(timeout: int | None) -> str:
    if timeout == 30:
        return t("30 seconds")
    if timeout == 60:
        return t("1 minute")
    return t("Unlimited")


def _timeout_button_long(timeout: int | None) -> str:
    if timeout == 30:
        return t("30 seconds")
    if timeout == 60:
        return t("1 minute")
    return t("♾️ Unlimited")


def _effective_mode(game_mode: GameMode | None) -> GameMode:
    return game_mode if game_mode is not None else _DEFAULT_MODE


def _effective_timeout(record: GameRecord) -> int | None:
    if record.game.round_timeout_selected:
        return record.game.round_timeout_seconds
    return _DEFAULT_TIMEOUT


def _reason_label(reason: ForfeitReason | None) -> str:
    if reason is ForfeitReason.SURRENDER:
        return t("surrender")
    if reason is ForfeitReason.TIMEOUT:
        return t("time ran out")
    return t("technical loss")


def _reason_icon(reason: ForfeitReason | None) -> str:
    if reason is ForfeitReason.SURRENDER:
        return "🏳️"
    if reason is ForfeitReason.TIMEOUT:
        return "⌛"
    return "⚠️"


def _known_player_ids(record: GameRecord) -> list[int]:
    ids = [player.user_id for player in record.game.players]
    invited = record.game.invited_user_id
    if invited is not None and invited not in ids:
        ids.append(invited)
    return ids


def _position_map(record: GameRecord) -> dict[int, int]:
    positions = {player.user_id: index + 1 for index, player in enumerate(record.game.players)}
    invited = record.game.invited_user_id
    if invited is not None and invited not in positions:
        positions[invited] = len(record.game.players) + 1
    return positions


def _raw_display_name(record: GameRecord, user_id: int, position: int) -> str:
    name = record.display_names.get(user_id)
    if not name and record.game.invited_user_id == user_id:
        name = record.invited_display_name
    return name or t("Player {position}", position=position)


def _visible_names(record: GameRecord) -> dict[int, str]:
    positions = _position_map(record)
    raw = {
        user_id: _raw_display_name(record, user_id, positions[user_id])
        for user_id in _known_player_ids(record)
    }
    counts = Counter(raw.values())
    return {
        user_id: f"{name} {positions[user_id]}" if counts[name] > 1 else name
        for user_id, name in raw.items()
    }


def _escaped_names(record: GameRecord) -> dict[int, str]:
    return {
        user_id: html.escape(name, quote=False) for user_id, name in _visible_names(record).items()
    }


def _player_name(record: GameRecord, user_id: int) -> str:
    names = _escaped_names(record)
    if user_id in names:
        return names[user_id]
    return html.escape(
        t("Player {position}", position=_position_map(record).get(user_id, 0)),
        quote=False,
    )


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


def _details_value(kind: str, round_number: int | None, page: int) -> str:
    return f"{kind}.{round_number or 0}.{page}"


def _screen_keyboard(record: GameRecord, screen: str) -> InlineKeyboardMarkup:
    game = record.game
    code = html.escape(record.public_code, quote=False)
    del code
    if screen == _SCREEN_MODE:
        mode = _effective_mode(game.mode)
        win_text = t("🏆 One winner")
        lose_text = t("💀 One loser")
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    _button(
                        f"✅ {win_text}" if mode is GameMode.WIN else win_text,
                        ACTION_MODE,
                        record,
                        VALUE_WIN,
                    )
                ],
                [
                    _button(
                        f"✅ {lose_text}" if mode is GameMode.LOSE else lose_text,
                        ACTION_MODE,
                        record,
                        VALUE_LOSE,
                    )
                ],
                [_button(t("◀️ Back"), ACTION_SCREEN, record, _SCREEN_MAIN)],
            ]
        )
    if screen == _SCREEN_TIME:
        timeout = _effective_timeout(record)
        rows = []
        for value, seconds in (
            (VALUE_TIMEOUT_30, 30),
            (VALUE_TIMEOUT_60, 60),
            (VALUE_TIMEOUT_UNLIMITED, None),
        ):
            label = _timeout_button_long(seconds)
            marker = "✅ " if timeout == seconds else ""
            rows.append([_button(f"{marker}{label}", ACTION_TIME, record, value)])
        rows.append([_button(t("◀️ Back"), ACTION_SCREEN, record, _SCREEN_MAIN)])
        return InlineKeyboardMarkup(inline_keyboard=rows)

    mode = _effective_mode(game.mode)
    timeout = _effective_timeout(record)
    create_label = t("⚔️ Send challenge") if game.game_type is GameType.DUEL else t("🎮 Create game")
    mode_icon = "🏆" if mode is GameMode.WIN else "💀"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    t(
                        "{icon} Mode · {mode} ›",
                        icon=mode_icon,
                        mode=_mode_short_label(mode),
                    ),
                    ACTION_SCREEN,
                    record,
                    _SCREEN_MODE,
                )
            ],
            [
                _button(
                    t("⏱ Time · {time} ›", time=_timeout_long(timeout)),
                    ACTION_SCREEN,
                    record,
                    _SCREEN_TIME,
                )
            ],
            [_button(create_label, ACTION_CREATE, record)],
            [_button(t("❌ Cancel"), ACTION_CANCEL, record)],
        ]
    )


def _render_config(record: GameRecord, screen: str) -> GameCard:
    game = record.game
    code = html.escape(record.public_code, quote=False)
    names = _escaped_names(record)
    if screen == _SCREEN_MODE:
        text = t(
            "🎯 <b>Who are we looking for?</b>\n"
            "<code>#{code}</code>\n"
            "\n"
            "🏆 <b>One winner</b>\n"
            "Round winners advance.\n"
            "\n"
            "💀 <b>One loser</b>\n"
            "Round winners leave the game, and losers continue.",
            code=code,
        )
        return GameCard(text=text, reply_markup=_screen_keyboard(record, _SCREEN_MODE))
    if screen == _SCREEN_TIME:
        text = t(
            "⏱ <b>Round time</b>\n"
            "<code>#{code}</code>\n"
            "\n"
            "<i>If time runs out before your move, you get a technical loss.</i>\n"
            "\n"
            "With no limit you can think longer. After 24 hours without activity, a "
            "started game will close.",
            code=code,
        )
        return GameCard(text=text, reply_markup=_screen_keyboard(record, _SCREEN_TIME))

    owner = names.get(game.initiator_id, t("Player 1"))
    if game.game_type is GameType.DUEL:
        invited_id = game.invited_user_id
        guest = names.get(invited_id, t("Player 2")) if invited_id is not None else t("Player 2")
        text = t(
            "⚔️ <b>New duel</b>\n"
            "<code>#{code}</code>\n"
            "\n"
            "👑 <i>Challenger</i> <b>{owner}</b>\n"
            "🎯 <i>Opponent</i> <b>{guest}</b>",
            code=code,
            owner=owner,
            guest=guest,
        )
        return GameCard(text=text, reply_markup=_screen_keyboard(record, _SCREEN_MAIN))

    max_players = tn("{n} player", "{n} players", game.max_players)
    text = t(
        "🎮 <b>New game</b>\n"
        "<code>#{code}</code>\n"
        "\n"
        "<i>You can open sign-up right away or change the settings.</i>\n"
        "{separator}\n"
        "👑 <i>Creator</i> <b>{owner}</b>\n"
        "👥 <i>Up to</i> <b>{max_players}</b>",
        code=code,
        separator=SEPARATOR,
        owner=owner,
        max_players=max_players,
    )
    return GameCard(text=text, reply_markup=_screen_keyboard(record, _SCREEN_MAIN))


def _duel_pending_keyboard(record: GameRecord) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(t("⚔️ Accept"), ACTION_ACCEPT, record),
                _button(t("❌ Decline"), ACTION_DECLINE, record),
            ],
            [_button(t("↩️ Withdraw challenge"), ACTION_CANCEL, record)],
        ]
    )


def _rematch_keyboard(record: GameRecord, *, show_details: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if show_details:
        rows.append(
            [
                _button(
                    t("📋 Game details"),
                    ACTION_DETAILS,
                    record,
                    _details_value("final", None, 1),
                )
            ]
        )
    rows.append([_button(t("🔄 Rematch"), ACTION_REMATCH, record)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _lobby_keyboard(
    record: GameRecord,
    *,
    full: bool,
    show_details: bool,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    join_row: list[InlineKeyboardButton] = []
    if not full:
        join_row.append(_button(t("➕ Join"), ACTION_JOIN, record))
    join_row.append(_button(t("🚪 Leave"), ACTION_LEAVE, record))
    rows.append(join_row)
    if show_details:
        rows.append(
            [
                _button(
                    t(
                        "👥 All players · {count}",
                        count=format_number(len(record.game.players)),
                    ),
                    ACTION_DETAILS,
                    record,
                    _details_value("roster", None, 1),
                )
            ]
        )
    rows.append([_button(t("▶️ Start game"), ACTION_START, record)])
    rows.append([_button(t("❌ Cancel game"), ACTION_CANCEL, record)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _round_keyboard(
    record: GameRecord,
    round_: Round,
    *,
    active: bool,
    show_current_details: bool,
    previous_round: Round | None,
    show_previous_details: bool,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if active:
        rows.append(
            [
                _button(
                    sign_label(sign),
                    ACTION_VOTE,
                    record,
                    f"{round_.number}.{sign.value}",
                )
                for sign in _SIGN_ORDER
            ]
        )
    detail_row: list[InlineKeyboardButton] = []
    if show_current_details:
        active_count = sum(
            1
            for player in record.game.players
            if player.user_id in round_.participant_ids and player.status is PlayerStatus.ACTIVE
        )
        detail_row.append(
            _button(
                t("👥 Players · {count}", count=format_number(active_count)),
                ACTION_DETAILS,
                record,
                _details_value("current", round_.number, 1),
            )
        )
    if show_previous_details and previous_round is not None:
        detail_row.append(
            _button(
                t("📋 Round {round}", round=previous_round.number),
                ACTION_DETAILS,
                record,
                _details_value("round", previous_round.number, 1),
            )
        )
    if detail_row:
        rows.append(detail_row)
    rows.append(
        [
            _button(t("🏳️ Surrender"), ACTION_SURRENDER, record, str(round_.number)),
            _button(t("⛔ Stop game"), ACTION_STOP, record, str(round_.number)),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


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
                    text=t("🏳️ Yes, surrender"),
                    callback_data=encode_game_callback(
                        ACTION_SURRENDER_CONFIRM,
                        record.game.id,
                        value,
                    ),
                ),
                InlineKeyboardButton(
                    text=t("🎮 Continue game"),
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
    return t(
        "🏳️ <b>Want to surrender?</b>\n"
        "<code>#{code} · Round {round}</code>\n"
        "\n"
        "You will leave the game and receive a <b>technical loss</b>.\n"
        "<i>You won't be able to return to this game.</i>",
        code=code,
        round=round_number,
    )


# Roster -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Block:
    text: str
    visible_chars: int
    compacted: bool


def _roster_block(record: GameRecord, names: Mapping[int, str]) -> _Block:
    players = record.game.players
    owner_id = record.game.initiator_id
    count = len(players)
    fallback_name = t("Player")
    if count <= _SMALL_MAX:
        lines = []
        visible = 0
        for player in players:
            name = names.get(player.user_id, fallback_name)
            visible += len(html.unescape(name)) + 3
            if player.user_id == owner_id:
                lines.append(f"👑 <b>{name}</b>")
            else:
                lines.append(f"• {name}")
        if visible <= _NAME_BLOCK_LIMIT:
            return _Block(text="\n".join(lines), visible_chars=visible, compacted=False)
    elif count <= _MEDIUM_MAX:
        parts = []
        visible = 0
        for player in players:
            name = names.get(player.user_id, fallback_name)
            visible += len(html.unescape(name)) + 2
            if player.user_id == owner_id:
                parts.append(f"👑 <b>{name}</b>")
            else:
                parts.append(name)
        if visible <= _NAME_BLOCK_LIMIT:
            return _Block(text=", ".join(parts), visible_chars=visible, compacted=False)

    owner = names.get(owner_id, t("Player 1"))
    text = t("👑 <i>Creator</i> <b>{owner}</b>", owner=owner)
    return _Block(text=text, visible_chars=len(html.unescape(owner)), compacted=True)


def _render_lobby(record: GameRecord) -> GameCard:
    game = record.game
    code = html.escape(record.public_code, quote=False)
    names = _escaped_names(record)
    count = len(game.players)
    roster = _roster_block(record, names)
    full = count >= game.max_players
    if full:
        hint = t("All spots are taken. You can start!")
    elif count == 1:
        hint = t("At least one more player is needed to start")
    else:
        hint = t("Once everyone is ready, the creator will start the game")
    mode = _mode_label(_effective_mode(game.mode))
    timeout = _timeout_short(_effective_timeout(record))
    header = t(
        "🎮 <b>Rock, Paper, Scissors</b>\n<code>#{code}</code>\n<i>Gathering the group!</i>",
        code=code,
    )
    settings = t(
        "<b>{mode}</b>\n"
        "⏱ <i>Per round</i> <b>{timeout}</b>\n"
        "\n"
        "👥 <b>Players {count}/{max_players}</b>\n"
        "{roster}\n"
        "\n"
        "<i>{hint}</i>",
        mode=mode,
        timeout=timeout,
        count=format_number(count),
        max_players=format_number(game.max_players),
        roster=roster.text,
        hint=hint,
    )
    text = t(
        "{header}\n{separator}\n{settings}", header=header, separator=SEPARATOR, settings=settings
    )
    return GameCard(
        text=text,
        reply_markup=_lobby_keyboard(
            record,
            full=full,
            show_details=roster.compacted,
        ),
    )


# Round results ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _RoundParticipantView:
    player: Player
    name: str
    sign: Sign | None


def _round_views(
    record: GameRecord,
    round_: Round,
    names: Mapping[int, str],
) -> tuple[list[_RoundParticipantView], list[_RoundParticipantView], list[_RoundParticipantView]]:
    participants = [
        player for player in record.game.players if player.user_id in round_.participant_ids
    ]
    forfeits: list[_RoundParticipantView] = []
    counted: list[_RoundParticipantView] = []
    no_choice: list[_RoundParticipantView] = []
    for player in participants:
        choice = round_.choice_for(player.user_id)
        view = _RoundParticipantView(
            player=player,
            name=names.get(player.user_id, t("Player")),
            sign=choice.sign if choice is not None else None,
        )
        if player.status is PlayerStatus.FORFEIT and player.eliminated_round == round_.number:
            forfeits.append(view)
        elif view.sign is not None:
            counted.append(view)
        else:
            no_choice.append(view)
    return forfeits, counted, no_choice


def _sign_groups(
    counted: list[_RoundParticipantView],
) -> list[tuple[Sign, list[_RoundParticipantView]]]:
    groups: list[tuple[Sign, list[_RoundParticipantView]]] = []
    for sign in _SIGN_ORDER:
        members = [view for view in counted if view.sign is sign]
        if members:
            groups.append((sign, members))
    return groups


def _group_label(
    record: GameRecord,
    round_: Round,
    sign: Sign,
    *,
    final: bool,
) -> str | None:
    game = record.game
    if round_.outcome is not RoundOutcome.DECIDED or round_.winning_sign is None:
        return None
    staying = sign is round_.winning_sign
    if game.mode is GameMode.WIN:
        if staying:
            return t("winner") if final else t("advanced")
        return t("eliminated")
    if game.mode is GameMode.LOSE:
        if staying:
            return t("safe")
        return t("loser") if final else t("continue")
    return None


def _beat_phrase(sign: Sign) -> str:
    if sign is Sign.ROCK:
        return t("Rock beats scissors!")
    if sign is Sign.SCISSORS:
        return t("Scissors beats paper!")
    return t("Paper covers rock!")


def _outcome_phrase(round_: Round, counted: list[_RoundParticipantView]) -> str:
    if round_.outcome is RoundOutcome.DRAW:
        signs = {view.sign for view in counted if view.sign is not None}
        reason = ""
        if len(signs) == 1:
            reason = t(" · <i>Everyone chose the same sign</i>")
        elif len(signs) == 3:
            reason = t(" · <i>All three signs appeared</i>")
        return t("🤝 Draw! Playing another round{reason}", reason=reason)
    if round_.outcome is RoundOutcome.DECIDED and round_.winning_sign is not None:
        return t("<i>{phrase}</i>", phrase=_beat_phrase(round_.winning_sign))
    if round_.outcome is RoundOutcome.TECHNICAL:
        return t("<i>Technical loss decided the round</i>")
    if round_.outcome is RoundOutcome.NO_RESULT:
        return t("<i>Round without a result</i>")
    return t("<i>Round not finished</i>")


def _small_status_suffix(
    record: GameRecord,
    round_: Round,
    view: _RoundParticipantView,
    *,
    final: bool,
) -> str:
    if round_.outcome is not RoundOutcome.DECIDED or round_.winning_sign is None:
        return ""
    game = record.game
    if game.mode is GameMode.WIN:
        if view.sign is not round_.winning_sign:
            return t(" · <i>eliminated</i>")
        if final and view.player.status is PlayerStatus.WINNER:
            return t(" · <i>winner</i>")
        return ""
    if game.mode is GameMode.LOSE:
        if view.sign is round_.winning_sign:
            return t(" · <i>safe</i>")
        if final:
            return t(" · <i>loser</i>")
        return t(" · <i>continue playing</i>")
    return ""


def _forfeit_detail(view: _RoundParticipantView) -> str:
    reason = _reason_label(view.player.forfeit_reason)
    icon = _reason_icon(view.player.forfeit_reason)
    line = t("{icon} {name} · {reason}", icon=icon, name=view.name, reason=reason)
    if view.sign is not None:
        line += t(
            " · {sign} not counted",
            sign=_SIGN_EMOJIS[view.sign],
        )
    return line


def _counted_visible_chars(
    forfeits: list[_RoundParticipantView],
    counted: list[_RoundParticipantView],
    no_choice: list[_RoundParticipantView],
) -> int:
    total = 0
    for view in (*counted, *no_choice):
        total += len(html.unescape(view.name)) + 5
    for view in forfeits:
        total += len(html.unescape(_forfeit_detail(view))) + 1
    return total


def _closed_round_block(
    record: GameRecord,
    round_: Round,
    names: Mapping[int, str],
    *,
    title: str,
    final: bool,
    include_forfeits: bool = True,
) -> _Block:
    participants_count = len(round_.participant_ids)
    forfeits, counted, no_choice = _round_views(record, round_, names)
    if not include_forfeits:
        forfeits = []
    lines = [f"📋 <b>{title}</b>"]
    if round_.outcome is None or round_.status is not RoundStatus.RESOLVED:
        lines.append(_outcome_phrase(round_, counted))
        return _Block(text="\n".join(lines), visible_chars=0, compacted=False)

    visible_chars = _counted_visible_chars(forfeits, counted, no_choice)
    compacted = participants_count > _MEDIUM_MAX or visible_chars > _NAME_BLOCK_LIMIT
    phrase = _outcome_phrase(round_, counted)
    groups = _sign_groups(counted)

    if not compacted and participants_count <= _SMALL_MAX:
        for view in counted:
            emoji = _SIGN_EMOJIS[view.sign] if view.sign is not None else "—"
            suffix = _small_status_suffix(record, round_, view, final=final)
            lines.append(f"{emoji} {view.name}{suffix}")
        for view in no_choice:
            lines.append(f"— {view.name}")
        if phrase:
            lines.append(phrase)
    elif not compacted:
        for sign, members in groups:
            label = _group_label(record, round_, sign, final=final)
            suffix = f" · {label}" if label else ""
            lines.append(
                f"{_SIGN_EMOJIS[sign]} <b>{_sign_name(sign)} · "
                f"{format_number(len(members))}</b>{suffix}"
            )
            lines.append(", ".join(view.name for view in members))
        if no_choice:
            lines.append(
                t(
                    "— <b>No sign · {count}</b>",
                    count=format_number(len(no_choice)),
                )
            )
            lines.append(", ".join(view.name for view in no_choice))
        if phrase:
            lines.append(phrase)
    else:
        for sign, members in groups:
            lines.append(
                f"{_SIGN_EMOJIS[sign]} {_sign_name(sign)} · <b>{format_number(len(members))}</b>"
            )
        if no_choice:
            lines.append(t("— No sign · <b>{count}</b>", count=format_number(len(no_choice))))
        if phrase:
            lines.append(phrase)
        if round_.outcome is RoundOutcome.DECIDED and round_.winning_sign is not None:
            winners = sum(1 for view in counted if view.sign is round_.winning_sign)
            losers = len(counted) - winners
            if record.game.mode is GameMode.WIN:
                if winners:
                    if final:
                        lines.append(t("🏆 Winner · <b>{count}</b>", count=format_number(winners)))
                    else:
                        lines.append(
                            t("✅ Advanced · <b>{count}</b>", count=format_number(winners))
                        )
                if losers:
                    lines.append(t("❌ Eliminated · <b>{count}</b>", count=format_number(losers)))
            elif record.game.mode is GameMode.LOSE:
                if winners:
                    lines.append(t("✅ Safe · <b>{count}</b>", count=format_number(winners)))
                if losers:
                    if final:
                        lines.append(t("💀 Loser · <b>{count}</b>", count=format_number(losers)))
                    else:
                        lines.append(
                            t(
                                "▶️ Continue playing · <b>{count}</b>",
                                count=format_number(losers),
                            )
                        )

    if forfeits:
        lines.append(
            t(
                "⚠️ Technical losses · {count}",
                count=format_number(len(forfeits)),
            )
        )
        show_details = (not compacted) and (
            len(forfeits) <= _MEDIUM_MAX and visible_chars <= _NAME_BLOCK_LIMIT
        )
        if show_details:
            lines.extend(_forfeit_detail(view) for view in forfeits)
    return _Block(
        text="\n".join(lines),
        visible_chars=visible_chars,
        compacted=compacted,
    )


# Active round -----------------------------------------------------------------


def _active_round_block(record: GameRecord, round_: Round) -> GameCard:
    game = record.game
    code = html.escape(record.public_code, quote=False)
    names = _escaped_names(record)
    mode = _mode_label(_effective_mode(game.mode))
    timeout = _timeout_short(_effective_timeout(record))
    title = (
        t(
            "⚔️ <b>Duel · Round {round}</b> · <code>#{code}</code>",
            round=round_.number,
            code=code,
        )
        if game.game_type is GameType.DUEL
        else t(
            "🎮 <b>Round {round}</b> · <code>#{code}</code>",
            round=round_.number,
            code=code,
        )
    )
    header = t(
        "{title}\n<b>{mode}</b>\n⏱ <i>Per round</i> <b>{timeout}</b>",
        title=title,
        mode=mode,
        timeout=timeout,
    )
    blocks = [header]
    active = round_.status is RoundStatus.ACTIVE

    if not active:
        blocks.append(t("⏳ Preparing round {round}", round=round_.number))
        return GameCard(
            text=f"\n{SEPARATOR}\n".join(blocks),
            reply_markup=_round_keyboard(
                record,
                round_,
                active=False,
                show_current_details=False,
                previous_round=None,
                show_previous_details=False,
            ),
        )

    active_players = [
        player
        for player in game.players
        if player.user_id in round_.participant_ids and player.status is PlayerStatus.ACTIVE
    ]
    voted_players = [p for p in active_players if round_.choice_for(p.user_id) is not None]
    waiting_players = [p for p in active_players if round_.choice_for(p.user_id) is None]
    active_count = len(active_players)
    voted_count = len(voted_players)

    read_lines, readiness_compacted = _readiness_lines(
        record,
        names,
        active_players,
        voted_players,
        waiting_players,
        active_count,
    )
    progress_lines = [
        t(
            "🎯 <b>Choices made {voted}/{active}</b>",
            voted=format_number(voted_count),
            active=format_number(active_count),
        ),
        *read_lines,
    ]

    forfeits, _counted, _no_choice = _round_views(record, round_, names)
    current_forfeits, forfeits_shortened = _active_forfeits_lines(forfeits)
    progress_lines.extend(current_forfeits)
    blocks.append("\n".join(progress_lines))

    previous_round = game.rounds[-2] if len(game.rounds) >= 2 else None
    previous_compacted = False
    if previous_round is not None:
        previous_block = _closed_round_block(
            record,
            previous_round,
            names,
            title=t("Round {round} results", round=previous_round.number),
            final=False,
        )
        blocks.append(previous_block.text)
        previous_compacted = previous_block.compacted
    else:
        blocks.append(t("🔒 <i>Choose a sign. It cannot be changed.</i>"))

    text = f"\n{SEPARATOR}\n".join(blocks)
    return GameCard(
        text=text,
        reply_markup=_round_keyboard(
            record,
            round_,
            active=True,
            show_current_details=readiness_compacted or forfeits_shortened,
            previous_round=previous_round,
            show_previous_details=previous_compacted,
        ),
    )


def _readiness_lines(
    record: GameRecord,
    names: Mapping[int, str],
    active_players: list[Player],
    voted_players: list[Player],
    waiting_players: list[Player],
    active_count: int,
) -> tuple[list[str], bool]:
    del record
    fallback_name = t("Player")
    voted_names = [names.get(player.user_id, fallback_name) for player in voted_players]
    waiting_names = [names.get(player.user_id, fallback_name) for player in waiting_players]
    waiting_count = len(waiting_names)

    def compact_lines() -> list[str]:
        if waiting_count == 0:
            return [t("⏳ Tallying results")]
        if waiting_count <= 5:
            line = t(
                "⏳ <i>Waiting for move</i> · {names}",
                names=", ".join(waiting_names[:5]),
            )
            if _visible_len(line) <= _NAME_BLOCK_LIMIT:
                return [line]
        return [
            t(
                "⏳ <i>Still waiting for a move</i> <b>{count}</b>",
                count=format_number(waiting_count),
            )
        ]

    if active_count <= _SMALL_MAX:
        lines = []
        for player in active_players:
            name = names.get(player.user_id, fallback_name)
            if player in voted_players:
                lines.append(f"✅ {name}")
            else:
                lines.append(f"⏳ {name}")
        if waiting_count == 0:
            lines.append(t("⏳ Tallying results"))
        if sum(_visible_len(line) for line in lines) <= _NAME_BLOCK_LIMIT:
            return lines, False
        return compact_lines(), True

    if active_count <= _MEDIUM_MAX:
        lines = []
        if voted_names:
            lines.append(f"✅ {', '.join(voted_names)}")
        if waiting_names:
            lines.append(f"⏳ {', '.join(waiting_names)}")
        if waiting_count == 0:
            lines.append(t("⏳ Tallying results"))
        if sum(_visible_len(line) for line in lines) <= _NAME_BLOCK_LIMIT:
            return lines, False
        return compact_lines(), True

    return compact_lines(), True


def _visible_len(text: str) -> int:
    return len(html.unescape(text))


def _active_forfeits_lines(
    forfeits: list[_RoundParticipantView],
) -> tuple[list[str], bool]:
    if not forfeits:
        return [], False
    lines = []
    for view in forfeits:
        if view.player.status is PlayerStatus.ELIMINATED:
            lines.append(t("❌ {name} · eliminated", name=view.name))
        else:
            lines.append(
                t(
                    "{icon} {name} · {reason}",
                    icon=_reason_icon(view.player.forfeit_reason),
                    name=view.name,
                    reason=_reason_label(view.player.forfeit_reason),
                )
            )
    if len(lines) <= 5 and sum(_visible_len(line) for line in lines) <= _NAME_BLOCK_LIMIT:
        return lines, False
    count = format_number(len(forfeits))
    if any(view.player.status is PlayerStatus.ELIMINATED for view in forfeits):
        return [t("⚠️ Eliminated · {count}", count=count)], True
    return [t("⚠️ Technical losses · {count}", count=count)], True


# Final card -------------------------------------------------------------------


def _all_forfeits(
    record: GameRecord, names: Mapping[int, str]
) -> list[tuple[ForfeitReason | None, str]]:
    entries: list[tuple[ForfeitReason | None, str]] = []
    for player in record.game.players:
        if player.status is PlayerStatus.FORFEIT:
            entries.append(
                (
                    player.forfeit_reason,
                    names.get(player.user_id, t("Player")),
                )
            )
    return entries


def _forfeits_block(
    record: GameRecord,
    names: Mapping[int, str],
) -> tuple[str, bool]:
    entries = _all_forfeits(record, names)
    if not entries:
        return "", False
    grouped: dict[ForfeitReason | None, list[str]] = {}
    for reason, name in entries:
        grouped.setdefault(reason, []).append(name)
    lines = [t("⚠️ <b>Technical losses</b>")]
    visible = 0
    for reason in (ForfeitReason.SURRENDER, ForfeitReason.TIMEOUT, None):
        if reason not in grouped:
            continue
        names_list = grouped[reason]
        if reason is ForfeitReason.SURRENDER:
            label = t("🏳️ Surrendered")
        elif reason is ForfeitReason.TIMEOUT:
            label = t("⌛ Time ran out")
        else:
            label = t("⚠️ Technical loss")
        line = t("{label} · {names}", label=label, names=", ".join(names_list))
        lines.append(line)
        visible += _visible_len(line)
    shortened = len(entries) > _MEDIUM_MAX or visible > _NAME_BLOCK_LIMIT
    if shortened:
        return (
            t(
                "⚠️ <b>Technical losses · {count}</b>",
                count=format_number(len(entries)),
            ),
            True,
        )
    return "\n".join(lines), False


def _all_timed_out(record: GameRecord) -> bool:
    game = record.game
    round_ = game.current_round
    if round_ is not None:
        participants = [
            player for player in game.players if player.user_id in round_.participant_ids
        ]
    else:
        participants = list(game.players)
    if not participants:
        return False
    return all(
        player.status is PlayerStatus.FORFEIT and player.forfeit_reason is ForfeitReason.TIMEOUT
        for player in participants
    )


def _single_remaining_lose(record: GameRecord) -> bool:
    game = record.game
    if game.game_type is not GameType.GROUP or game.mode is not GameMode.LOSE:
        return False
    if game.result_user_id is not None:
        return False
    remaining = [player for player in game.players if player.status is PlayerStatus.NO_RESULT]
    return len(remaining) == 1 and any(
        player.status is PlayerStatus.FORFEIT for player in game.players
    )


def _final_headline(record: GameRecord, names: Mapping[int, str]) -> str:
    game = record.game
    if game.mode is None:
        return t("🏁 <b>Game finished without a result</b>")
    if game.mode is GameMode.WIN:
        if game.result_user_id is not None:
            name = names.get(game.result_user_id, t("Player"))
            if game.result_kind is ResultKind.TECHNICAL:
                return t("🏆 <b>Technical win · {name}</b>", name=name)
            return t("🏆 <b>Winner · {name}</b>", name=name)
        return t("🏁 <b>No winner</b>")
    if game.result_user_id is not None:
        name = names.get(game.result_user_id, t("Player"))
        if game.game_type is GameType.DUEL and game.result_kind is ResultKind.TECHNICAL:
            return t("🏳️ <b>Technical loss · {name}</b>", name=name)
        return t("💀 <b>Loser · {name}</b>", name=name)
    return t("🏁 <b>No loser determined</b>")


def _render_finished(record: GameRecord) -> GameCard:
    game = record.game
    code = html.escape(record.public_code, quote=False)
    names = _escaped_names(record)
    rounds_count = max(record.rounds_count, len(game.rounds))
    headline = _final_headline(record, names)
    lines = [headline]
    if _all_timed_out(record):
        lines.append(t("<i>Nobody managed to make a move</i>"))
    if _single_remaining_lose(record):
        lines.append(t("<i>One player remained, but they did not lose the round</i>"))
    lines.append(f"<code>#{code}</code>")
    if game.mode is not None:
        lines.append(f"<b>{_mode_label(game.mode)}</b>")
    lines.append(
        t(
            "👥 Players · <b>{count}</b>",
            count=format_number(len(game.players)),
        )
    )
    lines.append(t("🎯 Rounds · <b>{count}</b>", count=format_number(rounds_count)))

    show_details = False
    last_round = game.current_round
    if last_round is not None and last_round.outcome is not None:
        block = _closed_round_block(
            record,
            last_round,
            names,
            title=t("Last round · {round}", round=last_round.number),
            final=True,
            include_forfeits=False,
        )
        lines.extend([SEPARATOR, block.text])
        show_details = show_details or block.compacted
    forfeits_text, forfeits_shortened = _forfeits_block(record, names)
    if forfeits_text:
        lines.extend([SEPARATOR, forfeits_text])
        show_details = show_details or forfeits_shortened
    return GameCard(
        text="\n".join(lines),
        reply_markup=_rematch_keyboard(record, show_details=show_details),
    )


# Closing cards ----------------------------------------------------------------


def _render_cancelled(record: GameRecord) -> GameCard:
    game = record.game
    code = html.escape(record.public_code, quote=False)
    rounds_present = max(record.rounds_count, len(game.rounds)) > 0
    if game.finish_reason is FinishReason.NO_PRIMARY_RESULT:
        title = t("⚔️ Challenge declined")
        reason = t("The duel did not start.")
    elif game.finish_reason is FinishReason.INVITATION_WITHDRAWN:
        title = t("↩️ Challenge withdrawn")
        reason = t("The creator withdrew the invitation.")
    elif game.finish_reason is FinishReason.STOPPED_BY_INITIATOR or (
        game.game_type is GameType.GROUP and rounds_present
    ):
        title = t("⛔ Duel stopped") if game.game_type is GameType.DUEL else t("⛔ Game stopped")
        reason = t("The creator stopped the game. There is no result.")
    elif game.game_type is GameType.DUEL:
        title = t("❌ Duel cancelled")
        reason = t("The challenge was not sent.")
    else:
        title = t("❌ Game cancelled")
        reason = t("The creator cancelled the game before it started.")
    text = t(
        "<b>{title}</b>\n<code>#{code}</code>\n<i>{reason}</i>",
        title=title,
        code=code,
        reason=reason,
    )
    return GameCard(text=text, reply_markup=None)


def _render_expired(record: GameRecord) -> GameCard:
    game = record.game
    code = html.escape(record.public_code, quote=False)
    if game.finish_reason is FinishReason.SYSTEM_FAILURE:
        title = t("⚠️ {title}", title=texts.CREATION_FAILED_TITLE())
        reason = (
            texts.CREATION_FAILED_DUEL_REASON()
            if game.game_type is GameType.DUEL
            else texts.CREATION_FAILED_GROUP_REASON()
        )
        return GameCard(
            text=t(
                "<b>{title}</b>\n<code>#{code}</code>\n<i>{reason}</i>",
                title=title,
                code=code,
                reason=reason,
            ),
            reply_markup=None,
        )
    if game.started_at is None:
        title = t("⌛ Game closed")
        if game.game_type is GameType.DUEL:
            reason = t("Setup time is over. Start again with /duel")
        else:
            reason = t("Setup time is over. Start again with /game")
        return GameCard(
            text=t(
                "<b>{title}</b>\n<code>#{code}</code>\n<i>{reason}</i>",
                title=title,
                code=code,
                reason=reason,
            ),
            reply_markup=None,
        )
    title = t("⌛ Game closed")
    reason = t("Nobody made a move for 24 hours. There is no result.")
    return GameCard(
        text=t(
            "<b>{title}</b>\n<code>#{code}</code>\n<i>{reason}</i>",
            title=title,
            code=code,
            reason=reason,
        ),
        reply_markup=None,
    )


def _fallback_error_card(record: GameRecord, *, action: str) -> GameCard:
    incident = incident_for_card_render(record, action=action)
    log_incident(logger, incident, event_type="card.render_failed")
    round_ = record.game.current_round
    text = render_user_error(
        incident,
        code=record.public_code,
        round_number=round_.number if round_ is not None else None,
    )
    return GameCard(text=text, reply_markup=None)


def render_rematch_card(record: GameRecord) -> GameCard:
    target_status = (
        GameStatus.LOBBY if record.game.game_type is GameType.GROUP else GameStatus.DUEL_PENDING
    )
    preview = replace(record, game=replace(record.game, status=target_status))
    return render_game_card(preview)


def _render_game_card_inner(record: GameRecord, screen: str) -> GameCard:
    game = record.game
    if game.status in (GameStatus.CREATING, GameStatus.CONFIGURING):
        return _render_config(record, screen)
    if game.status is GameStatus.LOBBY:
        return _render_lobby(record)
    if game.status is GameStatus.DUEL_PENDING:
        code = html.escape(record.public_code, quote=False)
        names = _escaped_names(record)
        invited_id = game.invited_user_id
        guest = names.get(invited_id, t("Player 2")) if invited_id is not None else t("Player 2")
        owner = names.get(game.initiator_id, t("Player 1"))
        mode = _mode_label(_effective_mode(game.mode))
        timeout = _timeout_short(_effective_timeout(record))
        text = t(
            "⚔️ <b>Duel challenge!</b>\n"
            "<code>#{code}</code>\n"
            "\n"
            "<b>{guest}</b>, <b>{owner}</b> challenges you!\n"
            "{separator}\n"
            "<b>{mode}</b>\n"
            "⏱ <i>Per round</i> <b>{timeout}</b>\n"
            "\n"
            "<i>Accept the challenge? The first round starts immediately.</i>",
            code=code,
            guest=guest,
            owner=owner,
            separator=SEPARATOR,
            mode=mode,
            timeout=timeout,
        )
        return GameCard(text=text, reply_markup=_duel_pending_keyboard(record))
    if game.status is GameStatus.IN_PROGRESS and game.current_round is not None:
        return _active_round_block(record, game.current_round)
    if game.status is GameStatus.FINISHED:
        return _render_finished(record)
    if game.status is GameStatus.CANCELLED:
        return _render_cancelled(record)
    if game.status is GameStatus.EXPIRED:
        return _render_expired(record)
    return _fallback_error_card(record, action="render_game_card")


def render_game_card(record: GameRecord, *, screen: str = _SCREEN_MAIN) -> GameCard:
    try:
        return _render_game_card_inner(record, screen)
    except Exception as exc:
        incident = incident_for_card_render(
            record,
            action="render_game_card",
            exception=exc,
        )
        log_incident(logger, incident, event_type="card.render_failed")
        text = render_user_error(incident, code=record.public_code)
        return GameCard(text=text, reply_markup=None)


# Personal details -------------------------------------------------------------


def _paginate_entries(
    entries: list[tuple[str, str, int]],
    *,
    max_players: int = _PAGE_MAX_PLAYERS,
    max_chars: int = _PAGE_NAME_LIMIT,
) -> list[list[tuple[str, str, int]]]:
    # entry = (group_key, text, player_count); player_count == 0 is a group header.
    groups: list[tuple[str, str | None, list[tuple[str, str, int]]]] = []
    for group_key, text, player_count in entries:
        if groups and groups[-1][0] == group_key:
            key, header, members = groups[-1]
            if player_count == 0 and header is None:
                groups[-1] = (key, text, members)
            else:
                members.append((group_key, text, player_count))
        else:
            if player_count == 0:
                groups.append((group_key, text, []))
            else:
                groups.append((group_key, None, [(group_key, text, player_count)]))

    pages: list[list[tuple[str, str, int]]] = []
    current: list[tuple[str, str, int]] = []
    current_players = 0
    current_chars = 0
    current_headers: set[str] = set()

    def flush() -> None:
        nonlocal current, current_players, current_chars, current_headers
        if current:
            pages.append(current)
            current = []
            current_players = 0
            current_chars = 0
            current_headers = set()

    for group_key, header, members in groups:
        for _key, text, player_count in members:
            chars = _visible_len(text)
            header_chars = _visible_len(header) if header else 0
            header_is_new = header is not None and group_key not in current_headers
            would_overflow = current_players > 0 and (
                current_players + player_count > max_players
                or current_chars + chars + (header_chars if header_is_new else 0) > max_chars
            )
            if would_overflow:
                flush()
                header_is_new = header is not None
            if header_is_new and header is not None:
                current.append((group_key, header, 0))
                current_chars += header_chars
                current_headers.add(group_key)
            current.append((group_key, text, player_count))
            current_players += player_count
            current_chars += chars
    flush()
    return pages or [[]]


def _round_detail_entries(
    record: GameRecord,
    round_: Round,
    names: Mapping[int, str],
    *,
    final: bool,
    include_forfeits: bool = True,
) -> list[tuple[str, str, int]]:
    entries: list[tuple[str, str, int]] = []
    forfeits, counted, no_choice = _round_views(record, round_, names)
    if not include_forfeits:
        forfeits = []
    for sign, members in _sign_groups(counted):
        label = _group_label(record, round_, sign, final=final)
        suffix = f" · {label}" if label else ""
        group_key = f"sign-{sign.value}"
        entries.append(
            (
                group_key,
                f"{_SIGN_EMOJIS[sign]} <b>{_sign_name(sign)}{suffix}</b>",
                0,
            )
        )
        for view in members:
            entries.append((group_key, view.name, 1))
    if no_choice:
        entries.append(("no-choice", t("<b>No sign</b>"), 0))
        for view in no_choice:
            entries.append(("no-choice", view.name, 1))
    if forfeits:
        entries.append(
            (
                "forfeits",
                t(
                    "⚠️ <b>Technical losses · {count}</b>",
                    count=format_number(len(forfeits)),
                ),
                0,
            )
        )
        for view in forfeits:
            entries.append(("forfeits", _forfeit_detail(view), 1))
    return entries


def _details_navigation(
    record: GameRecord,
    kind: str,
    round_number: int | None,
    page: int,
    pages: int,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    nav: list[InlineKeyboardButton] = []
    if page > 1:
        nav.append(
            _button(
                t("◀️ Back"),
                ACTION_DETAILS,
                record,
                _details_value(kind, round_number, page - 1),
            )
        )
    if page < pages:
        nav.append(
            _button(
                t("Next ▶️"),
                ACTION_DETAILS,
                record,
                _details_value(kind, round_number, page + 1),
            )
        )
    if nav:
        rows.append(nav)
    rows.append(
        [
            InlineKeyboardButton(
                text=t("Close"),
                callback_data=encode_game_callback(
                    ACTION_DETAILS_CLOSE,
                    record.game.id,
                ),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _details_page_round(record: GameRecord, round_number: int, page: int) -> DetailsPage | None:
    game = record.game
    round_ = next((item for item in game.rounds if item.number == round_number), None)
    if round_ is None:
        return None
    names = _escaped_names(record)
    code = html.escape(record.public_code, quote=False)
    forfeits, counted, no_choice = _round_views(record, round_, names)
    final = game.status is GameStatus.FINISHED and round_.number == (
        game.current_round.number if game.current_round is not None else -1
    )
    unresolved = round_.outcome is None or round_.status is not RoundStatus.RESOLVED
    entries = [] if unresolved else _round_detail_entries(record, round_, names, final=final)
    pages_entries = _paginate_entries(entries)
    pages = len(pages_entries)
    page = min(max(page, 1), pages)
    page_header = t(
        "📋 <b>Round {round} results</b>\n<code>#{code} · {page}/{pages}</code>",
        round=round_.number,
        code=code,
        page=format_number(page),
        pages=format_number(pages),
    )
    phrase = t("<i>Round not finished</i>") if unresolved else _outcome_phrase(round_, counted)
    lines = [page_header]
    if phrase:
        lines.append(phrase)
    if not unresolved:
        lines.append(SEPARATOR)
        lines.extend(text for _group, text, _players in pages_entries[page - 1])
    del forfeits, no_choice
    return DetailsPage(
        card=GameCard(
            text="\n".join(lines),
            reply_markup=_details_navigation(record, "round", round_number, page, pages),
        ),
        kind="round",
        round_number=round_number,
        page=page,
        pages=pages,
    )


def _details_page_roster(record: GameRecord, page: int) -> DetailsPage | None:
    game = record.game
    if game.status is not GameStatus.LOBBY:
        return None
    names = _escaped_names(record)
    entries: list[tuple[str, str, int]] = []
    for player in game.players:
        name = names.get(player.user_id, t("Player"))
        if player.user_id == game.initiator_id:
            entries.append(("roster", f"👑 <b>{name}</b>", 1))
        else:
            entries.append(("roster", f"• {name}", 1))
    pages_entries = _paginate_entries(entries)
    pages = len(pages_entries)
    page = min(max(page, 1), pages)
    lines = [
        t(
            "👥 <b>Players · {count}/{max_players}</b>",
            count=format_number(len(game.players)),
            max_players=format_number(game.max_players),
        )
    ]
    lines.extend(text for _group, text, _players in pages_entries[page - 1])
    return DetailsPage(
        card=GameCard(
            text="\n".join(lines),
            reply_markup=_details_navigation(record, "roster", None, page, pages),
        ),
        kind="roster",
        round_number=None,
        page=page,
        pages=pages,
    )


def _details_page_current(record: GameRecord, round_number: int, page: int) -> DetailsPage | None:
    game = record.game
    round_ = game.current_round
    if game.status is not GameStatus.IN_PROGRESS or round_ is None or round_.number != round_number:
        return None
    names = _escaped_names(record)
    active_players = [
        player
        for player in game.players
        if player.user_id in round_.participant_ids and player.status is PlayerStatus.ACTIVE
    ]
    voted = [p for p in active_players if round_.choice_for(p.user_id) is not None]
    waiting = [p for p in active_players if round_.choice_for(p.user_id) is None]
    forfeits, _counted, _no_choice = _round_views(record, round_, names)
    entries: list[tuple[str, str, int]] = []
    entries.append(("ready", t("✅ <b>Choices made</b>"), 0))
    for player in voted:
        entries.append(("ready", f"✅ {names.get(player.user_id, t('Player'))}", 1))
    if waiting:
        entries.append(("waiting", t("⏳ <b>Still choosing</b>"), 0))
        for player in waiting:
            entries.append(("waiting", f"⏳ {names.get(player.user_id, t('Player'))}", 1))
    if forfeits:
        entries.append(("forfeits", t("⚠️ <b>Technical losses</b>"), 0))
        for view in forfeits:
            if view.player.status is PlayerStatus.ELIMINATED:
                text = t("❌ {name} · eliminated", name=view.name)
            else:
                text = t(
                    "{icon} {name} · {reason}",
                    icon=_reason_icon(view.player.forfeit_reason),
                    name=view.name,
                    reason=_reason_label(view.player.forfeit_reason),
                )
            entries.append(("forfeits", text, 1))
    pages_entries = _paginate_entries(entries)
    pages = len(pages_entries)
    page = min(max(page, 1), pages)
    code = html.escape(record.public_code, quote=False)
    lines = [
        t(
            "👥 <b>Round {round} · {voted}/{active}</b>",
            round=round_.number,
            voted=format_number(len(voted)),
            active=format_number(len(active_players)),
        ),
        f"<code>#{code} · {format_number(page)}/{format_number(pages)}</code>",
        SEPARATOR,
    ]
    lines.extend(text for _group, text, _players in pages_entries[page - 1])
    return DetailsPage(
        card=GameCard(
            text="\n".join(lines),
            reply_markup=_details_navigation(record, "current", round_number, page, pages),
        ),
        kind="current",
        round_number=round_number,
        page=page,
        pages=pages,
    )


def _details_page_final(record: GameRecord, page: int) -> DetailsPage | None:
    game = record.game
    if game.status is not GameStatus.FINISHED:
        return None
    last_round = game.current_round
    if last_round is None:
        return None
    names = _escaped_names(record)
    code = html.escape(record.public_code, quote=False)
    entries = _round_detail_entries(
        record,
        last_round,
        names,
        final=True,
        include_forfeits=False,
    )
    all_forfeits = _all_forfeits(record, names)
    if all_forfeits:
        entries.append(
            (
                "all-forfeits",
                t(
                    "⚠️ <b>Technical losses · {count}</b>",
                    count=format_number(len(all_forfeits)),
                ),
                0,
            )
        )
        for reason, name in all_forfeits:
            icon = _reason_icon(reason)
            entries.append(
                (
                    "all-forfeits",
                    t(
                        "{icon} {name} · {reason}",
                        icon=icon,
                        name=name,
                        reason=_reason_label(reason),
                    ),
                    1,
                )
            )
    pages_entries = _paginate_entries(entries)
    pages = len(pages_entries)
    page = min(max(page, 1), pages)
    _forfeits, counted, _no_choice = _round_views(record, last_round, names)
    phrase = _outcome_phrase(last_round, counted)
    lines = [
        t("🏁 <b>Game summary</b>"),
        f"<code>#{code} · {format_number(page)}/{format_number(pages)}</code>",
        SEPARATOR,
        t("📋 <b>Last round · {round}</b>", round=last_round.number),
    ]
    if phrase:
        lines.append(phrase)
    lines.extend(text for _group, text, _players in pages_entries[page - 1])
    return DetailsPage(
        card=GameCard(
            text="\n".join(lines),
            reply_markup=_details_navigation(record, "final", None, page, pages),
        ),
        kind="final",
        round_number=None,
        page=page,
        pages=pages,
    )


def render_details_page(
    record: GameRecord,
    *,
    kind: str,
    round_number: int | None,
    page: int,
) -> DetailsPage | None:
    try:
        if kind == "roster":
            return _details_page_roster(record, page)
        if kind == "current":
            if round_number is None:
                return None
            return _details_page_current(record, round_number, page)
        if kind == "round":
            if round_number is None:
                return None
            return _details_page_round(record, round_number, page)
        if kind == "final":
            return _details_page_final(record, page)
        return None
    except Exception as exc:
        incident = incident_for_card_render(
            record,
            action="render_details_page",
            exception=exc,
        )
        log_incident(logger, incident, event_type="card.render_failed")
        text = render_user_error(incident, code=record.public_code)
        return DetailsPage(
            card=GameCard(text=text, reply_markup=None),
            kind=kind,
            round_number=round_number,
            page=1,
            pages=1,
        )
