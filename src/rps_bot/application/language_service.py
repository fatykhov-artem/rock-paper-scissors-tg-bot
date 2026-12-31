from __future__ import annotations

from rps_bot.i18n import normalize_language, resolve_language
from rps_bot.infrastructure.language_repository import LanguageRepository


class LanguageService:
    def __init__(self, repository: LanguageRepository) -> None:
        self._repository = repository

    async def get_user_language(self, user_id: int) -> str | None:
        language = await self._repository.get_user_language(user_id)
        return normalize_language(language)

    async def get_chat_language(self, chat_id: int) -> str | None:
        language = await self._repository.get_chat_language(chat_id)
        return normalize_language(language)

    async def resolve_user_language(
        self,
        user_id: int,
        *,
        fallback: str | None = None,
    ) -> str:
        language = await self.get_user_language(user_id)
        return resolve_language(language, fallback)

    async def resolve_chat_language(
        self,
        chat_id: int,
        *,
        fallback: str | None = None,
    ) -> str:
        language = await self.get_chat_language(chat_id)
        return resolve_language(language, fallback)

    async def set_user_language(self, user_id: int, language: str) -> str:
        normalized = normalize_language(language)
        if normalized is None:
            raise ValueError("unsupported language")
        await self._repository.set_user_language(user_id, normalized)
        return normalized

    async def set_chat_language(self, chat_id: int, language: str) -> str:
        normalized = normalize_language(language)
        if normalized is None:
            raise ValueError("unsupported language")
        await self._repository.set_chat_language(chat_id, normalized)
        return normalized

    async def ensure_chat_language(
        self,
        chat_id: int,
        *,
        adder_id: int | None,
        telegram_language_code: str | None,
    ) -> str:
        existing = await self.get_chat_language(chat_id)
        if existing is not None:
            return existing
        user_language = await self.get_user_language(adder_id) if adder_id is not None else None
        language = resolve_language(user_language, telegram_language_code)
        await self._repository.set_chat_language_if_absent(chat_id, language)
        return await self.get_chat_language(chat_id) or language
