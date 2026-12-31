from __future__ import annotations

from typing import TYPE_CHECKING

from rps_bot.application.language_service import LanguageService
from rps_bot.i18n import t, use_language

if TYPE_CHECKING:
    import asyncpg


def russian_text(message: str) -> str:
    with use_language("ru"):
        return t(message)


# Regression game-flow tests were written against the Russian UI. Seed the
# Russian preference for the identifiers those flows use so they keep covering
# the Russian localization; localization tests manage their own preferences.
TEST_RUSSIAN_USER_IDS = (1, 2, 3, 4, 42)
TEST_RUSSIAN_CHAT_IDS = (
    -1001234567890,
    -1001,
    -1002,
    -1003,
    -100,
    -100999,
)


async def seed_russian_language(pool: asyncpg.Pool) -> None:
    rows = [("user", user_id, "ru") for user_id in TEST_RUSSIAN_USER_IDS] + [
        ("chat", chat_id, "ru") for chat_id in TEST_RUSSIAN_CHAT_IDS
    ]
    async with pool.acquire() as conn:
        await conn.executemany(
            "INSERT INTO language_preferences (scope, subject_id, language) "
            "VALUES ($1, $2, $3) "
            "ON CONFLICT (scope, subject_id) DO UPDATE "
            "SET language = EXCLUDED.language, updated_at = clock_timestamp()",
            rows,
        )


class MemoryLanguageRepository:
    def __init__(self) -> None:
        self.users: dict[int, str] = {}
        self.chats: dict[int, str] = {}

    async def get_user_language(self, user_id: int) -> str | None:
        return self.users.get(user_id)

    async def get_chat_language(self, chat_id: int) -> str | None:
        return self.chats.get(chat_id)

    async def set_user_language(self, user_id: int, language: str) -> None:
        self.users[user_id] = language

    async def set_chat_language(self, chat_id: int, language: str) -> None:
        self.chats[chat_id] = language

    async def set_chat_language_if_absent(self, chat_id: int, language: str) -> bool:
        if chat_id in self.chats:
            return False
        self.chats[chat_id] = language
        return True


def create_memory_language_service() -> tuple[LanguageService, MemoryLanguageRepository]:
    repository = MemoryLanguageRepository()
    return LanguageService(repository), repository
