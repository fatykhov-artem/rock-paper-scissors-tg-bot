from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

from rps_bot.domain.enums import GameMode, Sign
from rps_bot.domain.models import Game, create_duel_game, create_group_game

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
DEFAULT_INACTIVITY_TIMEOUT_SECONDS = 86400
DEFAULT_CONFIGURING_TIMEOUT_SECONDS = 60


def at(*, seconds: int = 0, minutes: int = 0, hours: int = 0) -> datetime:
    return T0 + timedelta(seconds=seconds, minutes=minutes, hours=hours)


def group_lobby(
    *,
    mode: GameMode = GameMode.WIN,
    timeout: int | None = 30,
    players: tuple[int, ...] = (1, 2),
    max_players: int = 20,
    game_id: str = "game-1",
    now: datetime = T0,
    inactivity_timeout_seconds: int = DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
    configuring_timeout_seconds: int = DEFAULT_CONFIGURING_TIMEOUT_SECONDS,
) -> Game:
    game = create_group_game(
        game_id=game_id,
        initiator_id=players[0],
        max_players=max_players,
        inactivity_timeout_seconds=inactivity_timeout_seconds,
        configuring_timeout_seconds=configuring_timeout_seconds,
        now=now,
    )
    game = game.confirm_card(now)
    game = game.configure_game(
        actor_id=players[0],
        mode=mode,
        round_timeout_seconds=timeout,
        now=now,
    )
    for user_id in players[1:]:
        game = game.join_lobby(user_id, now)
    return game


def group_active(
    *,
    mode: GameMode = GameMode.WIN,
    timeout: int | None = 30,
    players: tuple[int, ...] = (1, 2),
    max_players: int = 20,
    game_id: str = "game-1",
    round_id: str = "r1",
    now: datetime = T0,
    activate: bool = True,
    inactivity_timeout_seconds: int = DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
    configuring_timeout_seconds: int = DEFAULT_CONFIGURING_TIMEOUT_SECONDS,
) -> Game:
    game = group_lobby(
        mode=mode,
        timeout=timeout,
        players=players,
        max_players=max_players,
        game_id=game_id,
        now=now,
        inactivity_timeout_seconds=inactivity_timeout_seconds,
        configuring_timeout_seconds=configuring_timeout_seconds,
    )
    game = game.start_group(players[0], round_id, now)
    if activate:
        game = game.activate_round(round_id, now)
    return game


def duel_pending(
    *,
    mode: GameMode = GameMode.WIN,
    timeout: int | None = 30,
    initiator_id: int = 1,
    invited_user_id: int = 2,
    game_id: str = "duel-1",
    now: datetime = T0,
    inactivity_timeout_seconds: int = DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
    configuring_timeout_seconds: int = DEFAULT_CONFIGURING_TIMEOUT_SECONDS,
    creating_timeout_seconds: int = 60,
) -> Game:
    game = create_duel_game(
        game_id=game_id,
        initiator_id=initiator_id,
        invited_user_id=invited_user_id,
        inactivity_timeout_seconds=inactivity_timeout_seconds,
        configuring_timeout_seconds=configuring_timeout_seconds,
        creating_timeout_seconds=creating_timeout_seconds,
        now=now,
    )
    game = game.confirm_card(now)
    return game.configure_game(
        actor_id=initiator_id,
        mode=mode,
        round_timeout_seconds=timeout,
        now=now,
    )


def duel_active(
    *,
    mode: GameMode = GameMode.WIN,
    timeout: int | None = 30,
    initiator_id: int = 1,
    invited_user_id: int = 2,
    game_id: str = "duel-1",
    round_id: str = "r1",
    now: datetime = T0,
    activate: bool = True,
    inactivity_timeout_seconds: int = DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
    configuring_timeout_seconds: int = DEFAULT_CONFIGURING_TIMEOUT_SECONDS,
) -> Game:
    game = duel_pending(
        mode=mode,
        timeout=timeout,
        initiator_id=initiator_id,
        invited_user_id=invited_user_id,
        game_id=game_id,
        now=now,
        inactivity_timeout_seconds=inactivity_timeout_seconds,
        configuring_timeout_seconds=configuring_timeout_seconds,
    )
    game = game.accept_duel(invited_user_id, round_id, now)
    if activate:
        game = game.activate_round(round_id, now)
    return game


def cast_votes(
    game: Game,
    choices: Mapping[int, Sign],
    *,
    now: datetime,
    next_round_id: str | None = None,
) -> Game:
    round_id = game.current_round.id if game.current_round is not None else ""
    for user_id, sign in choices.items():
        game = game.vote(
            user_id,
            round_id,
            sign,
            now,
            next_round_id=next_round_id,
        )
    return game
