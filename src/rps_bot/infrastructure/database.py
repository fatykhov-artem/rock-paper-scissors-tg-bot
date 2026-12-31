from __future__ import annotations

import logging
from contextlib import suppress

import asyncpg

from rps_bot.config import Settings
from rps_bot.observability import log_event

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
        except Exception as exc:
            log_event(
                logger,
                logging.ERROR,
                "database_connect_failed",
                "Failed to connect to PostgreSQL",
                status="error",
                error_code=type(exc).__name__,
            )
            raise

        database = cls(pool)
        try:
            await database.ping()
        except Exception as exc:
            log_event(
                logger,
                logging.ERROR,
                "database_health_check_failed",
                "PostgreSQL startup health check failed",
                status="error",
                error_code=type(exc).__name__,
            )
            with suppress(Exception):
                await database.close()
            raise
        except BaseException:
            with suppress(Exception):
                await database.close()
            raise

        log_event(
            logger,
            logging.INFO,
            "database_connected",
            "PostgreSQL connection established "
            f"(pool min={settings.db_pool_min_size}, max={settings.db_pool_max_size})",
            status="ok",
            pool_min_size=settings.db_pool_min_size,
            pool_max_size=settings.db_pool_max_size,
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
        log_event(
            logger,
            logging.INFO,
            "database_closed",
            "PostgreSQL connection pool closed",
            status="closed",
        )

    @property
    def pool(self) -> asyncpg.Pool:
        return self._pool

    @property
    def is_closed(self) -> bool:
        return self._pool.is_closing()
