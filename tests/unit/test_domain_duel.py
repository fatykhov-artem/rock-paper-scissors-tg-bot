from __future__ import annotations

import pytest

from rps_bot.domain.enums import (
    FinishReason,
    ForfeitReason,
    GameMode,
    GameStatus,
    PlayerStatus,
    ResultKind,
    RoundOutcome,
    Sign,
)
from rps_bot.domain.errors import DomainError, PermissionDenied, StaleAction
from rps_bot.domain.models import create_duel_game
from tests.support.domain import (
    DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
    T0,
    at,
    cast_votes,
    duel_active,
    duel_pending,
)


def test_duel_cannot_invite_bot() -> None:
    with pytest.raises(DomainError):
        create_duel_game(
            game_id="duel-1",
            initiator_id=1,
            invited_user_id=999,
            invited_is_bot=True,
            inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
            now=T0,
        )


def test_duel_pending_rejects_lobby_join() -> None:
    with pytest.raises(DomainError):
        duel_pending().join_lobby(3, T0)


def test_duel_uses_same_normal_round_engine_in_win_mode() -> None:
    game = duel_active(mode=GameMode.WIN, timeout=30)

    finished = cast_votes(
        game,
        {1: Sign.PAPER, 2: Sign.ROCK},
        now=at(seconds=1),
    )

    assert finished.status is GameStatus.FINISHED
    assert finished.finish_reason is FinishReason.NORMAL
    assert finished.result_user_id == 1
    assert finished.result_kind is ResultKind.NORMAL
    assert finished.get_player(1).status is PlayerStatus.WINNER
    assert finished.get_player(2).status is PlayerStatus.ELIMINATED
    assert finished.current_round is not None
    assert finished.current_round.winning_sign is Sign.PAPER


def test_duel_lose_mode_normal_result_is_loser() -> None:
    game = duel_active(mode=GameMode.LOSE, timeout=30)

    finished = cast_votes(
        game,
        {1: Sign.PAPER, 2: Sign.ROCK},
        now=at(seconds=1),
    )

    assert finished.status is GameStatus.FINISHED
    assert finished.finish_reason is FinishReason.NORMAL
    assert finished.result_user_id == 2
    assert finished.result_kind is ResultKind.NORMAL
    assert finished.get_player(1).status is PlayerStatus.ELIMINATED
    assert finished.get_player(2).status is PlayerStatus.LOSER


def test_duel_draw_starts_next_round() -> None:
    game = duel_active(mode=GameMode.LOSE, timeout=30)
    first = game.vote(1, "r1", Sign.SCISSORS, T0)

    drawn = first.vote(
        2,
        "r1",
        Sign.SCISSORS,
        T0,
        next_round_id="r2",
    )

    assert drawn.status is GameStatus.IN_PROGRESS
    assert drawn.current_round is not None
    assert drawn.current_round.id == "r2"
    assert drawn.current_round.participant_ids == frozenset({1, 2})


def test_duel_win_one_surrender_is_technical_win_for_remaining_player() -> None:
    game = duel_active(mode=GameMode.WIN, timeout=30)

    finished = game.surrender(2, "r1", at(seconds=1))

    assert finished.status is GameStatus.FINISHED
    assert finished.finish_reason is FinishReason.TECHNICAL
    assert finished.result_user_id == 1
    assert finished.result_kind is ResultKind.TECHNICAL
    assert finished.get_player(1).status is PlayerStatus.WINNER
    assert finished.get_player(2).status is PlayerStatus.FORFEIT
    assert finished.get_player(2).forfeit_reason is ForfeitReason.SURRENDER
    assert finished.current_round is not None
    assert finished.current_round.outcome is RoundOutcome.TECHNICAL


def test_duel_lose_one_surrender_is_technical_duel_result() -> None:
    game = duel_active(mode=GameMode.LOSE, timeout=30)

    finished = game.surrender(2, "r1", at(seconds=1))

    assert finished.status is GameStatus.FINISHED
    assert finished.finish_reason is FinishReason.TECHNICAL
    assert finished.result_user_id == 2
    assert finished.result_kind is ResultKind.TECHNICAL
    assert finished.get_player(1).status is PlayerStatus.WINNER
    assert finished.get_player(2).status is PlayerStatus.FORFEIT
    assert finished.get_player(2).forfeit_reason is ForfeitReason.SURRENDER
    assert finished.current_round is not None
    assert finished.current_round.outcome is RoundOutcome.TECHNICAL


def test_duel_lose_one_timeout_is_technical_duel_result() -> None:
    game = duel_active(mode=GameMode.LOSE, timeout=30)
    voted = game.vote(1, "r1", Sign.ROCK, at(seconds=1))

    finished = voted.expire_round(at(seconds=30))

    assert finished.status is GameStatus.FINISHED
    assert finished.finish_reason is FinishReason.TECHNICAL
    assert finished.result_user_id == 2
    assert finished.result_kind is ResultKind.TECHNICAL
    assert finished.get_player(1).status is PlayerStatus.WINNER
    assert finished.get_player(2).status is PlayerStatus.FORFEIT
    assert finished.get_player(2).forfeit_reason is ForfeitReason.TIMEOUT


def test_duel_lose_both_timeout_has_no_result() -> None:
    game = duel_active(mode=GameMode.LOSE, timeout=30)

    finished = game.expire_round(at(seconds=30))

    assert finished.status is GameStatus.FINISHED
    assert finished.finish_reason is FinishReason.NO_ELIGIBLE_PLAYERS
    assert finished.result_user_id is None
    assert finished.result_kind is None
    assert all(player.status is PlayerStatus.FORFEIT for player in finished.players)


def test_duel_events_from_old_round_are_stale() -> None:
    game = duel_active(mode=GameMode.WIN, timeout=30)
    first = game.vote(1, "r1", Sign.ROCK, T0)
    drawn = first.vote(2, "r1", Sign.ROCK, T0, next_round_id="r2")
    active = drawn.activate_round("r2", at(seconds=1))

    with pytest.raises(StaleAction):
        active.vote(2, "r1", Sign.PAPER, at(seconds=2))
    with pytest.raises(StaleAction):
        active.surrender(2, "r1", at(seconds=2))


def test_finished_duel_rejects_accept_and_decline() -> None:
    game = duel_active(mode=GameMode.WIN, timeout=30)
    finished = cast_votes(
        game,
        {1: Sign.ROCK, 2: Sign.SCISSORS},
        now=at(seconds=1),
    )

    with pytest.raises(DomainError):
        finished.accept_duel(2, "r2", at(seconds=2))
    with pytest.raises(DomainError):
        finished.decline_duel(2, at(seconds=2))


def test_third_user_cannot_vote_or_surrender_in_duel() -> None:
    game = duel_active(mode=GameMode.WIN, timeout=30)

    with pytest.raises(PermissionDenied):
        game.vote(3, "r1", Sign.ROCK, at(seconds=1))
    with pytest.raises(PermissionDenied):
        game.surrender(3, "r1", at(seconds=1))
