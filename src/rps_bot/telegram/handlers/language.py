from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.enums import ChatMemberStatus, ChatType, ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    InlineKeyboardMarkup,
    Message,
)

from rps_bot.i18n import current_language, use_language
from rps_bot.telegram import texts
from rps_bot.telegram.handlers.common import (
    answer_user,
    callback_bot,
    is_chat_admin,
    resolve_chat_language,
    resolve_user_language,
    send_private_localized,
)
from rps_bot.telegram.handlers.navigation import primary_username
from rps_bot.telegram.keyboards import (
    language_menu_keyboard,
    start_private_keyboard,
)
from rps_bot.telegram.language_callbacks import (
    LANGUAGE_ACTION_MENU,
    LANGUAGE_ACTION_ONBOARD,
    parse_language_callback,
)
from rps_bot.telegram.messages import build_start_private_text

if TYPE_CHECKING:
    from rps_bot.application.language_service import LanguageService


async def handle_language_command(
    message: Message,
    language_service: LanguageService | None = None,
) -> None:
    if message.chat.type == ChatType.PRIVATE:
        if message.from_user is None:
            return
        language = await resolve_user_language(
            language_service,
            message.from_user.id,
            fallback=current_language(),
        )
        with use_language(language):
            text = texts.LANGUAGE_MENU_PRIVATE()
            markup = language_menu_keyboard(language)
        await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=markup)
        return
    if message.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    if message.from_user is None:
        return
    bot = message.bot
    if not await is_chat_admin(bot, message.chat.id, message.from_user.id):
        if bot is not None:
            await send_private_localized(
                bot,
                user_id=message.from_user.id,
                language_service=language_service,
                builder=texts.LANGUAGE_ADMIN_ONLY,
                reply_message=message,
                fallback=current_language(),
            )
        return
    language = await resolve_chat_language(
        language_service,
        message.chat.id,
    )
    with use_language(language):
        text = texts.LANGUAGE_MENU_GROUP()
        markup = language_menu_keyboard(language)
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def handle_language_callback(
    callback: CallbackQuery,
    language_service: LanguageService | None = None,
    max_game_players: int = 20,
) -> None:
    parsed = parse_language_callback(callback.data)
    if parsed is None:
        await answer_user(
            callback,
            language_service,
            texts.INVALID_BUTTON,
            show_alert=True,
        )
        return
    action, language = parsed
    message = callback.message
    if not isinstance(message, Message):
        await answer_user(
            callback,
            language_service,
            texts.MESSAGE_UNAVAILABLE,
            show_alert=True,
        )
        return
    if action == LANGUAGE_ACTION_ONBOARD:
        if message.chat.type != ChatType.PRIVATE:
            await answer_user(
                callback,
                language_service,
                texts.ACTION_UNAVAILABLE,
                show_alert=True,
            )
            return
        if language_service is not None:
            await language_service.set_user_language(callback.from_user.id, language)
        bot = callback_bot(callback)
        username = await primary_username(bot)
        with use_language(language):
            welcome = build_start_private_text(callback.from_user, max_game_players)
            markup = start_private_keyboard(username)
        await _edit_message(message, welcome, markup)
        await callback.answer()
        return
    if language_service is None:
        await answer_user(
            callback,
            language_service,
            texts.ACTION_UNAVAILABLE,
            show_alert=True,
        )
        return
    if action == LANGUAGE_ACTION_MENU:
        if message.chat.type == ChatType.PRIVATE:
            await language_service.set_user_language(callback.from_user.id, language)
            with use_language(language):
                menu_text = texts.LANGUAGE_MENU_PRIVATE()
                markup = language_menu_keyboard(language)
                confirmation = texts.LANGUAGE_UPDATED()
            await _edit_message(message, menu_text, markup)
            await callback.answer(confirmation)
            return
        if message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
            bot = callback_bot(callback)
            if not await is_chat_admin(bot, message.chat.id, callback.from_user.id):
                await answer_user(
                    callback,
                    language_service,
                    texts.LANGUAGE_ADMIN_ONLY,
                    show_alert=True,
                )
                return
            await language_service.set_chat_language(message.chat.id, language)
            with use_language(language):
                menu_text = texts.LANGUAGE_MENU_GROUP()
                markup = language_menu_keyboard(language)
                confirmation = texts.LANGUAGE_UPDATED()
            await _edit_message(message, menu_text, markup)
            await callback.answer(confirmation)
            return
    await answer_user(
        callback,
        language_service,
        texts.ACTION_UNAVAILABLE,
        show_alert=True,
    )


async def _edit_message(
    message: Message,
    text: str,
    markup: InlineKeyboardMarkup | None,
) -> None:
    try:
        await message.edit_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


async def handle_my_chat_member(
    event: ChatMemberUpdated,
    language_service: LanguageService | None = None,
) -> None:
    if language_service is None:
        return
    chat = event.chat
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    old_status = event.old_chat_member.status
    new_status = event.new_chat_member.status
    added = old_status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED) and (
        new_status in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR)
    )
    if not added:
        return
    adder = event.from_user
    await language_service.ensure_chat_language(
        chat.id,
        adder_id=adder.id if adder is not None else None,
        telegram_language_code=adder.language_code if adder is not None else None,
    )


def create_router() -> Router:
    router = Router(name="language")
    router.message.register(handle_language_command, Command("language"))
    router.callback_query.register(handle_language_callback, F.data.startswith("lang:"))
    router.my_chat_member.register(handle_my_chat_member)
    return router
