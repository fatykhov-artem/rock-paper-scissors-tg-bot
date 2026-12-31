from __future__ import annotations

from aiogram import Dispatcher, Router

from rps_bot.application.game_service import GameService
from rps_bot.application.language_service import LanguageService
from rps_bot.telegram.errors import handle_telegram_error
from rps_bot.telegram.handlers import callbacks, commands, game, language, ui
from rps_bot.telegram.i18n_middleware import DatabaseI18nMiddleware


def build_router() -> Router:
    router = Router(name="root")
    router.include_routers(
        commands.create_router(),
        game.create_router(),
        callbacks.create_router(),
        language.create_router(),
        ui.create_router(),
    )
    return router


def create_dispatcher(
    game_service: GameService | None = None,
    language_service: LanguageService | None = None,
) -> Dispatcher:
    router = build_router()
    DatabaseI18nMiddleware(language_service).setup(router)
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    dispatcher.errors.register(handle_telegram_error)
    dispatcher["max_game_players"] = 20
    if game_service is not None:
        dispatcher["game_service"] = game_service
    if language_service is not None:
        dispatcher["language_service"] = language_service
    return dispatcher
