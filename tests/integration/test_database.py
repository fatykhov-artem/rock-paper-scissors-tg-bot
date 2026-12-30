from __future__ import annotations

import pytest

from rps_bot.config import Settings
from rps_bot.infrastructure.database import Database


@pytest.mark.integration
async def test_database_connects_pings_and_closes(temporary_database: str) -> None:
    settings = Settings(
        _env_file=None,
        bot_token="123456:TEST_TOKEN",
        database_url=temporary_database,
        db_pool_min_size=1,
        db_pool_max_size=2,
    )

    database = await Database.connect(settings)

    try:
        assert await database.ping() is True
        assert database.is_closed is False
    finally:
        await database.close()

    assert database.is_closed is True
