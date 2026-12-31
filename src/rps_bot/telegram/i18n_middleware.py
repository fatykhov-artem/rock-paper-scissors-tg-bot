from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aiogram.enums import ChatType
from aiogram.types import CallbackQuery, Chat, Message, TelegramObject
from aiogram.utils.i18n import I18nMiddleware

from rps_bot.i18n import DEFAULT_LANGUAGE, i18n

if TYPE_CHECKING:
    from rps_bot.application.language_service import LanguageService


class DatabaseI18nMiddleware(I18nMiddleware):
    def __init__(
        self,
        language_service: LanguageService | None = None,
    ) -> None:
        super().__init__(i18n=i18n)
        self._language_service = language_service

    async def get_locale(
        self,
        event: TelegramObject,
        data: dict[str, Any],
    ) -> str:
        service = self._language_service or data.get("language_service")
        if service is None:
            return DEFAULT_LANGUAGE
        chat = _event_chat(event)
        if chat is None:
            user = getattr(event, "from_user", None)
            if user is not None:
                return await service.resolve_user_language(
                    user.id,
                    fallback=DEFAULT_LANGUAGE,
                )
            return DEFAULT_LANGUAGE
        if chat.type == ChatType.PRIVATE or str(chat.type) == "private":
            user = getattr(event, "from_user", None)
            user_id = user.id if user is not None else chat.id
            return await service.resolve_user_language(
                user_id,
                fallback=DEFAULT_LANGUAGE,
            )
        if chat.type in (ChatType.GROUP, ChatType.SUPERGROUP) or str(chat.type) in {
            "group",
            "supergroup",
        }:
            chat_language = await service.resolve_chat_language(
                chat.id,
                fallback=DEFAULT_LANGUAGE,
            )
            if isinstance(event, CallbackQuery):
                return await service.resolve_user_language(
                    event.from_user.id,
                    fallback=chat_language,
                )
            return chat_language
        return DEFAULT_LANGUAGE


def _event_chat(event: TelegramObject) -> Chat | None:
    if isinstance(event, Message):
        return event.chat
    if isinstance(event, CallbackQuery):
        message = event.message
        if isinstance(message, Message):
            return message.chat
        chat = getattr(message, "chat", None)
        return chat if isinstance(chat, Chat) else None
    chat = getattr(event, "chat", None)
    return chat if isinstance(chat, Chat) else None
