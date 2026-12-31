from __future__ import annotations

from datetime import datetime

from rps_bot.config import Settings
from rps_bot.domain.enums import GameMode
from rps_bot.domain.models import Game
from rps_bot.infrastructure.database import Database
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.repository_models import GameRecord
from tests.support.domain import T0, group_lobby


async def connect_repository(database_url: str) -> tuple[Database, GameRepository]:
    settings = Settings(
        _env_file=None,
        bot_token="123456:TEST_TOKEN",
        database_url=database_url,
        db_pool_min_size=1,
        db_pool_max_size=5,
    )
    database = await Database.connect(settings)
    return database, GameRepository(database.pool)


def make_record(
    game: Game,
    *,
    public_code: str | None = None,
    chat_id: int = -1001,
    thread_id: int | None = None,
    message_id: int | None = None,
    display_names: dict[int, str] | None = None,
    rematch_of: str | None = None,
    invited_display_name: str | None = None,
) -> GameRecord:
    return GameRecord(
        game=game,
        public_code=public_code or f"CODE-{game.id}",
        chat_id=chat_id,
        thread_id=thread_id,
        message_id=message_id,
        rematch_of=rematch_of,
        display_names=display_names or {},
        rounds_count=len(game.rounds),
        invited_display_name=invited_display_name,
    )


def make_lobby_record(
    *,
    game_id: str = "game-1",
    players: tuple[int, ...] = (1, 2),
    max_players: int = 20,
    mode: GameMode = GameMode.WIN,
    timeout: int | None = 30,
    public_code: str | None = None,
    chat_id: int = -1001,
    thread_id: int | None = None,
    message_id: int | None = None,
    display_names: dict[int, str] | None = None,
    now: datetime = T0,
) -> GameRecord:
    game = group_lobby(
        mode=mode,
        timeout=timeout,
        players=players,
        max_players=max_players,
        game_id=game_id,
        now=now,
    )
    return make_record(
        game,
        public_code=public_code,
        chat_id=chat_id,
        thread_id=thread_id,
        message_id=message_id,
        display_names=display_names,
    )
