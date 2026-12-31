from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message

from rps_bot.i18n import use_language
from rps_bot.telegram.handlers.common import resolve_chat_language
from rps_bot.telegram.keyboards import PING_CALLBACK_DATA
from rps_bot.telegram.messages import build_ping_callback_text
from rps_bot.telegram.texts import MESSAGE_UNAVAILABLE

if TYPE_CHECKING:
    from rps_bot.application.language_service import LanguageService


async def handle_ping_callback(
    callback: CallbackQuery,
    language_service: LanguageService | None = None,
) -> None:
    if not isinstance(callback.message, Message):
        await callback.answer(MESSAGE_UNAVAILABLE(), show_alert=True)
        return

    message = callback.message
    if message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        language = await resolve_chat_language(
            language_service,
            message.chat.id,
        )
        with use_language(language):
            text = build_ping_callback_text()
    else:
        text = build_ping_callback_text()

    try:
        await message.edit_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=None,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise

    await callback.answer()


def create_router() -> Router:
    router = Router(name="callbacks")
    router.callback_query.register(handle_ping_callback, F.data == PING_CALLBACK_DATA)
    return router
