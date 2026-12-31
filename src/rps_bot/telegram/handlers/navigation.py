from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram import Bot
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.types import InlineKeyboardMarkup

from rps_bot.i18n import current_language, use_language
from rps_bot.telegram.handlers.common import resolve_chat_language, resolve_user_language
from rps_bot.telegram.keyboards import (
    help_fallback_keyboard,
    help_group_keyboard,
    help_private_keyboard,
    rules_group_keyboard,
    rules_private_keyboard,
)
from rps_bot.telegram.messages import build_help_text, build_rules_text
from rps_bot.telegram.texts import HELP_GROUP_FALLBACK_TEXT

if TYPE_CHECKING:
    from rps_bot.application.language_service import LanguageService


async def bot_usernames(bot: Bot | None) -> set[str]:
    if bot is None:
        return set()
    try:
        me = await bot.me()
    except TelegramAPIError:
        return set()
    names: set[str] = set()
    username = getattr(me, "username", None)
    if username:
        names.add(str(username).lower())
    for item in getattr(me, "active_usernames", None) or ():
        if item:
            names.add(str(item).lower())
    return names


async def primary_username(bot: Bot | None) -> str | None:
    if bot is None:
        return None
    try:
        me = await bot.me()
    except TelegramAPIError:
        return None
    username = getattr(me, "username", None)
    return str(username) if username else None


async def _send(
    bot: Bot,
    *,
    chat_id: int,
    thread_id: int | None,
    text: str,
    reply_markup: InlineKeyboardMarkup | None,
) -> None:
    await bot.send_message(
        chat_id=chat_id,
        message_thread_id=thread_id,
        text=text,
        parse_mode=ParseMode.HTML,
        reply_markup=reply_markup,
    )


async def send_rules(
    bot: Bot | None,
    *,
    chat_type: str,
    chat_id: int,
    thread_id: int | None,
    language_service: LanguageService | None = None,
) -> None:
    if bot is None:
        return
    if chat_type == ChatType.PRIVATE:
        username = await primary_username(bot)
        await _send(
            bot,
            chat_id=chat_id,
            thread_id=thread_id,
            text=build_rules_text(),
            reply_markup=rules_private_keyboard(username),
        )
        return
    if chat_type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    language = await resolve_chat_language(
        language_service,
        chat_id,
    )
    with use_language(language):
        text = build_rules_text()
        markup = rules_group_keyboard(chat_id, thread_id)
    await _send(
        bot,
        chat_id=chat_id,
        thread_id=thread_id,
        text=text,
        reply_markup=markup,
    )


async def send_help(
    bot: Bot | None,
    *,
    chat_type: str,
    chat_id: int,
    thread_id: int | None,
    user_id: int | None,
    language_service: LanguageService | None = None,
) -> None:
    if bot is None:
        return
    context_language = current_language()
    if chat_type in (ChatType.GROUP, ChatType.SUPERGROUP):
        context_language = await resolve_chat_language(
            language_service,
            chat_id,
        )
    if chat_type == ChatType.PRIVATE:
        username = await primary_username(bot)
        await _send(
            bot,
            chat_id=chat_id,
            thread_id=thread_id,
            text=build_help_text(),
            reply_markup=help_private_keyboard(username),
        )
        return
    if chat_type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    if user_id is not None:
        user_language = await resolve_user_language(
            language_service,
            user_id,
            fallback=context_language,
        )
        with use_language(user_language):
            help_text = build_help_text()
            help_markup = help_group_keyboard(chat_id, thread_id)
        try:
            await _send(
                bot,
                chat_id=user_id,
                thread_id=None,
                text=help_text,
                reply_markup=help_markup,
            )
            return
        except TelegramRetryAfter:
            raise
        except TelegramAPIError:
            pass
    with use_language(context_language):
        fallback_text = HELP_GROUP_FALLBACK_TEXT()
        username = await primary_username(bot)
        fallback_markup = help_fallback_keyboard(username)
    await _send(
        bot,
        chat_id=chat_id,
        thread_id=thread_id,
        text=fallback_text,
        reply_markup=fallback_markup,
    )
