from __future__ import annotations

import logging
from contextlib import suppress

import asyncpg

from rps_bot.config import Settings

logger = logging.getLogger(__name__)


class Database:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    @classmethod
    async def connect(cls, settings: Settings) -> Database:
        try:
            pool = await asyncpg.create_pool(
                dsn=settings.database_url.get_secret_value(),
                min_size=settings.db_pool_min_size,
                max_size=settings.db_pool_max_size,
            )
        except Exception:
            logger.exception("Failed to connect to PostgreSQL")
            raise

        database = cls(pool)
        try:
            await database.ping()
        except Exception:
            logger.exception("PostgreSQL startup health check failed")
            with suppress(Exception):
                await database.close()
            raise
        except BaseException:
            with suppress(Exception):
                await database.close()
            raise

        logger.info(
            "PostgreSQL connection established (pool min=%d, max=%d)",
            settings.db_pool_min_size,
            settings.db_pool_max_size,
        )
        return database

    async def ping(self) -> bool:
        async with self._pool.acquire() as connection:
            result = await connection.fetchval("SELECT 1")
            return bool(result == 1)

    async def close(self) -> None:
        if self._pool.is_closing():
            return
        await self._pool.close()
        logger.info("PostgreSQL connection pool closed")

    @property
    def is_closed(self) -> bool:
        return self._pool.is_closing()
