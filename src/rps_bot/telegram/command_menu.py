from __future__ import annotations

import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeDefault,
)

from rps_bot.i18n import DEFAULT_LANGUAGE, N_, SUPPORTED_LANGUAGES, t, use_language

logger = logging.getLogger(__name__)

_PRIVATE_COMMANDS = frozenset({"start", "help", "rules", "language", "ping"})
_GROUP_COMMANDS = frozenset({"start", "help", "rules", "language", "ping", "game", "duel", "stop"})


def _all_command_defs() -> tuple[tuple[str, str], ...]:
    return (
        ("start", N_("Welcome and main menu")),
        ("help", N_("How to play")),
        ("rules", N_("Game rules")),
        ("language", N_("Change language")),
        ("ping", N_("Check bot availability")),
        ("game", N_("Create a group game")),
        ("duel", N_("Challenge a player to a duel")),
        ("stop", N_("Stop your game")),
    )


def _commands_for(scope_kind: str) -> list[BotCommand]:
    definitions = _all_command_defs()
    allowed = {
        "private": _PRIVATE_COMMANDS,
        "group": _GROUP_COMMANDS,
        "default": frozenset(name for name, _ in definitions),
    }[scope_kind]
    return [
        BotCommand(command=name, description=t(description))
        for name, description in definitions
        if name in allowed
    ]


async def setup_bot_commands(bot: Bot) -> None:
    scopes: tuple[
        tuple[
            BotCommandScopeDefault | BotCommandScopeAllPrivateChats | BotCommandScopeAllGroupChats,
            str,
        ],
        ...,
    ] = (
        (BotCommandScopeDefault(), "default"),
        (BotCommandScopeAllPrivateChats(), "private"),
        (BotCommandScopeAllGroupChats(), "group"),
    )
    try:
        for scope, kind in scopes:
            for language_code in (None, *SUPPORTED_LANGUAGES):
                language = language_code or DEFAULT_LANGUAGE
                with use_language(language):
                    commands = _commands_for(kind)
                await bot.set_my_commands(
                    commands=commands,
                    scope=scope,
                    language_code=language_code,
                )
    except TelegramAPIError:
        logger.warning("Failed to configure Telegram command menu")
