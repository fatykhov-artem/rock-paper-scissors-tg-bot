from __future__ import annotations

from aiogram import Router
from aiogram.enums import ChatType, ParseMode
from aiogram.filters import Command
from aiogram.types import Message

from rps_bot.application.language_service import LanguageService
from rps_bot.telegram import texts
from rps_bot.telegram.handlers.navigation import primary_username, send_help, send_rules
from rps_bot.telegram.keyboards import (
    language_selection_keyboard,
    ping_keyboard,
    start_group_keyboard,
    start_private_keyboard,
)
from rps_bot.telegram.messages import (
    build_ping_text,
    build_start_group_text,
    build_start_private_text,
)


async def handle_start(
    message: Message,
    max_game_players: int,
    language_service: LanguageService | None = None,
) -> None:
    if message.chat.type == ChatType.PRIVATE:
        if message.from_user is not None and (
            language_service is None
            or await language_service.get_user_language(message.from_user.id) is None
        ):
            await message.answer(
                texts.LANGUAGE_SELECTION_TEXT(),
                parse_mode=ParseMode.HTML,
                reply_markup=language_selection_keyboard(),
            )
            return
        username = await primary_username(message.bot)
        await message.answer(
            build_start_private_text(message.from_user, max_game_players),
            parse_mode=ParseMode.HTML,
            reply_markup=start_private_keyboard(username),
        )
        return
    if message.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    await message.answer(
        build_start_group_text(),
        parse_mode=ParseMode.HTML,
        reply_markup=start_group_keyboard(
            message.chat.id,
            message.message_thread_id,
        ),
    )


async def handle_help(
    message: Message,
    language_service: LanguageService | None = None,
) -> None:
    user_id = message.from_user.id if message.from_user is not None else None
    await send_help(
        message.bot,
        chat_type=message.chat.type,
        chat_id=message.chat.id,
        thread_id=message.message_thread_id,
        user_id=user_id,
        language_service=language_service,
    )


async def handle_rules(
    message: Message,
    language_service: LanguageService | None = None,
) -> None:
    await send_rules(
        message.bot,
        chat_type=message.chat.type,
        chat_id=message.chat.id,
        thread_id=message.message_thread_id,
        language_service=language_service,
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
    router.message.register(handle_rules, Command("rules", "rule_game"))
    return router
