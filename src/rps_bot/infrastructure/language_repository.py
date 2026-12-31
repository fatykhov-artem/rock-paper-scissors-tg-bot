from __future__ import annotations

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    import asyncpg


class LanguageRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def get_user_language(self, user_id: int) -> str | None:
        return await self._get("user", user_id)

    async def get_chat_language(self, chat_id: int) -> str | None:
        return await self._get("chat", chat_id)

    async def set_user_language(self, user_id: int, language: str) -> None:
        await self._set("user", user_id, language)

    async def set_chat_language(self, chat_id: int, language: str) -> None:
        await self._set("chat", chat_id, language)

    async def set_chat_language_if_absent(self, chat_id: int, language: str) -> bool:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "INSERT INTO language_preferences (scope, subject_id, language) "
                "VALUES ('chat', $1, $2) "
                "ON CONFLICT (scope, subject_id) DO NOTHING "
                "RETURNING subject_id",
                chat_id,
                language,
            )
        return row is not None

    async def _get(self, scope: str, subject_id: int) -> str | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT language FROM language_preferences WHERE scope = $1 AND subject_id = $2",
                scope,
                subject_id,
            )
        return cast(str, row["language"]) if row is not None else None

    async def _set(self, scope: str, subject_id: int, language: str) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO language_preferences (scope, subject_id, language, updated_at) "
                "VALUES ($1, $2, $3, clock_timestamp()) "
                "ON CONFLICT (scope, subject_id) DO UPDATE "
                "SET language = EXCLUDED.language, updated_at = clock_timestamp()",
                scope,
                subject_id,
                language,
            )
