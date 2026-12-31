from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.types import CallbackQuery, Message

from rps_bot.i18n import DEFAULT_LANGUAGE, current_language, normalize_language, use_language

if TYPE_CHECKING:
    from rps_bot.application.language_service import LanguageService


def callback_bot(callback: CallbackQuery) -> Bot:
    bot = callback.bot
    if bot is None and isinstance(callback.message, Message):
        bot = callback.message.bot
    if bot is None:
        raise RuntimeError("callback bot context is missing")
    return bot


async def resolve_user_language(
    language_service: LanguageService | None,
    user_id: int,
    *,
    fallback: str | None = None,
) -> str:
    fallback_language = normalize_language(fallback) or current_language()
    if language_service is None:
        return fallback_language
    return await language_service.resolve_user_language(
        user_id,
        fallback=fallback_language,
    )


async def resolve_chat_language(
    language_service: LanguageService | None,
    chat_id: int,
    *,
    fallback: str | None = None,
) -> str:
    fallback_language = normalize_language(fallback) or DEFAULT_LANGUAGE
    if language_service is None:
        return fallback_language
    return await language_service.resolve_chat_language(
        chat_id,
        fallback=fallback_language,
    )


def render_localized(language: str | None, builder: Callable[[], str]) -> str:
    with use_language(language):
        return builder()


async def answer_user(
    callback: CallbackQuery,
    language_service: LanguageService | None,
    builder: Callable[[], str] | str,
    *,
    fallback: str | None = None,
    show_alert: bool = False,
) -> None:
    language = await resolve_user_language(
        language_service,
        callback.from_user.id,
        fallback=fallback,
    )
    with use_language(language):
        resolved_text = builder() if callable(builder) else builder
    await callback.answer(resolved_text, show_alert=show_alert)


async def send_private_localized(
    bot: Bot,
    *,
    user_id: int,
    language_service: LanguageService | None,
    builder: Callable[[], str],
    reply_message: Message | None = None,
    fallback: str | None = None,
) -> bool:
    language = await resolve_user_language(
        language_service,
        user_id,
        fallback=fallback,
    )
    with use_language(language):
        text = builder()
    try:
        await bot.send_message(chat_id=user_id, text=text, parse_mode="HTML")
    except TelegramRetryAfter:
        raise
    except TelegramAPIError:
        if reply_message is not None:
            await reply_message.reply(text, parse_mode="HTML")
            return True
        return False
    return True


async def is_chat_admin(bot: Bot | None, chat_id: int, user_id: int) -> bool:
    if bot is None:
        return False
    try:
        member = await bot.get_chat_member(chat_id=chat_id, user_id=user_id)
    except TelegramAPIError:
        return False
    status = member.status
    return status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR)
