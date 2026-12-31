from __future__ import annotations

from aiogram.methods import SetMyCommands
from aiogram.types import (
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeDefault,
)

from rps_bot.telegram.command_menu import setup_bot_commands
from tests.support.telegram import create_test_bot_and_dispatcher


async def test_setup_bot_commands_registers_localized_scopes() -> None:
    bot, _, session = create_test_bot_and_dispatcher()

    await setup_bot_commands(bot)

    requests = [item for item in session.requests if isinstance(item, SetMyCommands)]
    assert len(requests) == 9
    by_key = {
        (type(request.scope).__name__, request.language_code): [  # type: ignore[union-attr]
            (command.command, command.description) for command in request.commands
        ]
        for request in requests
    }
    assert set(by_key) == {
        ("BotCommandScopeDefault", None),
        ("BotCommandScopeDefault", "en"),
        ("BotCommandScopeDefault", "ru"),
        ("BotCommandScopeAllPrivateChats", None),
        ("BotCommandScopeAllPrivateChats", "en"),
        ("BotCommandScopeAllPrivateChats", "ru"),
        ("BotCommandScopeAllGroupChats", None),
        ("BotCommandScopeAllGroupChats", "en"),
        ("BotCommandScopeAllGroupChats", "ru"),
    }
    default_en = by_key[("BotCommandScopeDefault", "en")]
    default_ru = by_key[("BotCommandScopeDefault", "ru")]
    assert [name for name, _ in default_en] == [
        "start",
        "help",
        "rules",
        "language",
        "ping",
        "game",
        "duel",
        "stop",
    ]
    assert dict(default_en)["language"] == "Change language"
    assert dict(default_ru)["language"] == "Изменить язык"
    assert dict(default_ru)["game"] == "Создать групповую игру"
    assert dict(default_en)["start"] == "Welcome and main menu"
    assert dict(default_ru)["start"] == "Приветствие и главное меню"
    assert by_key[("BotCommandScopeAllPrivateChats", "en")] == [
        ("start", "Welcome and main menu"),
        ("help", "How to play"),
        ("rules", "Game rules"),
        ("language", "Change language"),
        ("ping", "Check bot availability"),
    ]
    assert by_key[("BotCommandScopeAllGroupChats", "ru")] == [
        ("start", "Приветствие и главное меню"),
        ("help", "Как играть"),
        ("rules", "Правила игры"),
        ("language", "Изменить язык"),
        ("ping", "Проверить связь с ботом"),
        ("game", "Создать групповую игру"),
        ("duel", "Вызвать игрока на дуэль"),
        ("stop", "Остановить свою игру"),
    ]
    assert all(
        isinstance(
            request.scope,
            (
                BotCommandScopeDefault,
                BotCommandScopeAllPrivateChats,
                BotCommandScopeAllGroupChats,
            ),
        )
        for request in requests
    )
