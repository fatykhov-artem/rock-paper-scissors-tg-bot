from __future__ import annotations

from aiogram import Dispatcher, Router

from rps_bot.application.game_service import GameService
from rps_bot.telegram.errors import handle_telegram_error
from rps_bot.telegram.handlers import callbacks, commands, game


def build_router() -> Router:
    router = Router(name="root")
    router.include_routers(
        commands.create_router(),
        game.create_router(),
        callbacks.create_router(),
    )
    return router


def create_dispatcher(game_service: GameService | None = None) -> Dispatcher:
    dispatcher = Dispatcher()
    dispatcher.include_router(build_router())
    dispatcher.errors.register(handle_telegram_error)
    if game_service is not None:
        dispatcher["game_service"] = game_service
    return dispatcher
