from __future__ import annotations

from aiogram import Router
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import Message

from rps_bot.telegram.keyboards import ping_keyboard
from rps_bot.telegram.messages import build_help_text, build_ping_text, build_start_text


async def handle_start(message: Message) -> None:
    await message.answer(
        build_start_text(message.from_user),
        parse_mode=ParseMode.HTML,
        reply_markup=ping_keyboard(),
    )


async def handle_help(message: Message) -> None:
    await message.answer(
        build_help_text(),
        parse_mode=ParseMode.HTML,
    )


async def handle_ping(message: Message) -> None:
    await message.answer(
        build_ping_text(),
        parse_mode=ParseMode.HTML,
        reply_markup=ping_keyboard(),
    )


def create_router() -> Router:
    router = Router(name="commands")
    router.message.register(handle_start, Command("start"))
    router.message.register(handle_help, Command("help"))
    router.message.register(handle_ping, Command("ping"))
    return router
