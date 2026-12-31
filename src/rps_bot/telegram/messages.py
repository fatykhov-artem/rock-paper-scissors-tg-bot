from __future__ import annotations

import html

from aiogram.types import User

from rps_bot.i18n import t, tn
from rps_bot.telegram.texts import (
    PING_DONE_TEXT,
    PING_TEXT,
    SEPARATOR,
    UNKNOWN_COMMAND_TEXT,
)


def sender_name(user: User | None) -> str:
    if user is None:
        return t("player")
    return html.escape(user.full_name, quote=False)


def build_start_private_text(user: User | None, max_players: int) -> str:
    greeting = t("Hi, <b>{name}</b> 👋", name=sender_name(user)) if user is not None else t("Hi 👋")
    players = tn("{n} player", "{n} players", max_players)
    return t(
        "🎮 <b>Rock, Paper, Scissors!</b>\n"
        "\n"
        "{greeting}\n"
        "<i>Want to decide who gets coffee today?</i>\n"
        "\n"
        "👥 <b>Play with friends</b>\n"
        "Gather up to <b>{players}</b> in a group.\n"
        "\n"
        "⚔️ <b>Duel</b>\n"
        "Challenge a friend to a one-on-one match.\n"
        "{separator}\n"
        "Add me to a group and send /game there",
        greeting=greeting,
        players=players,
        separator=SEPARATOR,
    )


def build_start_group_text() -> str:
    return t(
        "🎮 <b>Rock, Paper, Scissors!</b>\n"
        "<i>Shall we play?</i>\n"
        "\n"
        "👥 /game · Gather a group\n"
        "⚔️ /duel · Challenge a friend to a duel\n"
        "\n"
        "<i>To start a duel, reply with /duel to your opponent's message.</i>"
    )


def build_help_text() -> str:
    return t(
        "❓ <b>How to play in a group</b>\n"
        "\n"
        "👥 <b>Gather a group</b>\n"
        "Send /game, choose the settings, and press “Create game”. You're already on "
        "the list. Once at least one more player joins, press “Start game”.\n"
        "\n"
        "🎯 <b>Join a game</b>\n"
        "Press “Join” before the game starts. In each round, choose your sign with "
        "the button under the card.\n"
        "\n"
        "⚔️ <b>Play one-on-one</b>\n"
        "Reply with /duel to your opponent's message. As soon as they accept the "
        "challenge, the first round starts.\n"
        "{separator}\n"
        "⛔ <b>Stop your game</b>\n"
        "Reply to its card with /stop or specify the code, e.g. /stop #A1B2\n"
        "\n"
        "📖 /rules · Modes and rules\n"
        "🎮 /start · Main menu",
        separator=SEPARATOR,
    )


def build_rules_text() -> str:
    return t(
        "📖 <b>How to play</b>\n"
        "\n"
        "Choose a sign. Until the round ends, others only see that you have made a "
        "move. It cannot be changed.\n"
        "\n"
        "✊ Rock beats scissors\n"
        "✌️ Scissors beats paper\n"
        "✋ Paper covers rock\n"
        "\n"
        "<i>Even one rock beats five scissors.</i>\n"
        "🤝 If everyone chose the same sign or all three signs appear, we play "
        "another round.\n"
        "{separator}\n"
        "🏆 <b>One winner</b>\n"
        "The round winners advance. The last remaining player wins.\n"
        "\n"
        "💀 <b>One loser</b>\n"
        "The round winners leave the game. The losers continue until only one "
        "remains.\n"
        "{separator}\n"
        "⚠️ <b>Technical loss</b>\n"
        "If you surrender or miss your move because of the timer, you are out. If "
        "time runs out for everyone, the game ends without a result.\n"
        "\n"
        "In an ordinary game, the last player is not the loser just because the "
        "others surrendered or missed their move.",
        separator=SEPARATOR,
    )


def build_ping_text() -> str:
    return PING_TEXT()


def build_ping_callback_text() -> str:
    return PING_DONE_TEXT()


def build_unknown_command_text() -> str:
    return UNKNOWN_COMMAND_TEXT()
