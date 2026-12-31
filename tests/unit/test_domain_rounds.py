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
    RoundStatus,
    Sign,
)
from rps_bot.domain.errors import (
    DomainError,
    PermissionDenied,
    StaleAction,
)
from tests.support.domain import T0, at, cast_votes, group_active


def test_first_vote_is_recorded_and_round_closes_when_everyone_voted() -> None:
    game = group_active(mode=GameMode.WIN, players=(1, 2), timeout=30)

    first_vote = game.vote(1, "r1", Sign.ROCK, at(seconds=1))
    assert first_vote.status is GameStatus.IN_PROGRESS
    assert first_vote.get_player(1).status is PlayerStatus.ACTIVE
    assert first_vote.current_round is not None
    assert first_vote.current_round.choice_for(1) is not None
    assert first_vote.current_round.choice_for(1).sign is Sign.ROCK
    assert first_vote.last_activity_at == at(seconds=1)

    finished = first_vote.vote(2, "r1", Sign.SCISSORS, at(seconds=2))

    assert finished.status is GameStatus.FINISHED
    assert finished.finish_reason is FinishReason.NORMAL
    assert finished.result_user_id == 1
    assert finished.result_kind is ResultKind.NORMAL
    assert finished.finished_at == at(seconds=2)
    assert finished.get_player(1).status is PlayerStatus.WINNER
    assert finished.get_player(2).status is PlayerStatus.ELIMINATED
    assert finished.get_player(2).eliminated_round == 1
    round_ = finished.current_round
    assert round_ is not None
    assert round_.status is RoundStatus.RESOLVED
    assert round_.outcome is RoundOutcome.DECIDED
    assert round_.winning_sign is Sign.ROCK
    assert round_.resolved_at == at(seconds=2)


def test_lose_mode_normal_resolution_marks_loser() -> None:
    game = group_active(mode=GameMode.LOSE, players=(1, 2))

    finished = cast_votes(
        game,
        {1: Sign.ROCK, 2: Sign.SCISSORS},
        now=at(seconds=1),
    )

    assert finished.status is GameStatus.FINISHED
    assert finished.finish_reason is FinishReason.NORMAL
    assert finished.result_user_id == 2
    assert finished.result_kind is ResultKind.NORMAL
    assert finished.get_player(1).status is PlayerStatus.ELIMINATED
    assert finished.get_player(2).status is PlayerStatus.LOSER
    assert finished.current_round is not None
    assert finished.current_round.winning_sign is Sign.ROCK


def test_duplicate_vote_same_sign_is_idempotent_and_does_not_refresh_activity() -> None:
    game = group_active(players=(1, 2, 3))
    voted = game.vote(1, "r1", Sign.ROCK, at(seconds=1))

    duplicate = voted.vote(1, "r1", Sign.ROCK, at(seconds=5))

    assert duplicate == voted
    assert duplicate.last_activity_at == at(seconds=1)
    assert duplicate.current_round is not None
    assert len(duplicate.current_round.choices) == 1


def test_different_choice_is_rejected_and_original_choice_is_kept() -> None:
    game = group_active(players=(1, 2, 3))
    voted = game.vote(1, "r1", Sign.ROCK, at(seconds=1))

    with pytest.raises(DomainError, match="choice"):
        voted.vote(1, "r1", Sign.PAPER, at(seconds=2))

    assert voted.current_round is not None
    assert voted.current_round.choice_for(1).sign is Sign.ROCK


def test_vote_for_outsider_or_forfeited_player_is_rejected() -> None:
    game = group_active(players=(1, 2, 3))
    voted = game.vote(1, "r1", Sign.ROCK, at(seconds=1))
    surrendered = voted.surrender(3, "r1", at(seconds=2))

    with pytest.raises(PermissionDenied):
        surrendered.vote(99, "r1", Sign.ROCK, at(seconds=3))
    with pytest.raises(PermissionDenied):
        surrendered.vote(3, "r1", Sign.ROCK, at(seconds=3))


def test_eliminated_player_cannot_vote_or_surrender_in_next_round() -> None:
    game = group_active(mode=GameMode.WIN, players=(1, 2, 3))
    first = game.vote(1, "r1", Sign.ROCK, T0)
    second = first.vote(2, "r1", Sign.ROCK, T0)
    continued = second.vote(
        3,
        "r1",
        Sign.SCISSORS,
        T0,
        next_round_id="r2",
    )
    active = continued.activate_round("r2", at(seconds=1))

    assert active.get_player(3).status is PlayerStatus.ELIMINATED
    with pytest.raises(PermissionDenied):
        active.vote(3, "r2", Sign.ROCK, at(seconds=2))
    with pytest.raises(PermissionDenied):
        active.surrender(3, "r2", at(seconds=2))


def test_vote_is_rejected_before_round_activation_and_after_deadline() -> None:
    preparing = group_active(players=(1, 2), activate=False)
    with pytest.raises(DomainError):
        preparing.vote(1, "r1", Sign.ROCK, T0)

    active = group_active(players=(1, 2), timeout=30)
    with pytest.raises(StaleAction):
        active.vote(1, "r1", Sign.ROCK, at(seconds=30))


def test_same_choice_after_deadline_is_still_rejected() -> None:
    active = group_active(players=(1, 2, 3), timeout=30)
    voted = active.vote(1, "r1", Sign.ROCK, at(seconds=5))

    with pytest.raises(StaleAction):
        voted.vote(1, "r1", Sign.ROCK, at(seconds=30))


def test_draw_creates_new_preparing_round_with_fresh_choices_and_deadline() -> None:
    game = group_active(mode=GameMode.WIN, players=(1, 2), timeout=30)

    first = game.vote(1, "r1", Sign.ROCK, at(seconds=1))
    drawn = first.vote(2, "r1", Sign.ROCK, at(seconds=2), next_round_id="r2")

    assert drawn.status is GameStatus.IN_PROGRESS
    assert drawn.finished_at is None
    assert len(drawn.rounds) == 2
    previous = drawn.rounds[0]
    assert previous.status is RoundStatus.RESOLVED
    assert previous.outcome is RoundOutcome.DRAW
    assert previous.winning_sign is None
    assert previous.resolved_at == at(seconds=2)
    assert drawn.current_round is not None
    assert drawn.current_round.id == "r2"
    assert drawn.current_round.number == 2
    assert drawn.current_round.status is RoundStatus.PREPARING
    assert drawn.current_round.participant_ids == frozenset({1, 2})
    assert drawn.current_round.choices == ()
    assert drawn.current_round.started_at is None
    assert drawn.current_round.deadline_at is None

    active = drawn.activate_round("r2", at(seconds=10))
    assert active.current_round is not None
    assert active.current_round.deadline_at == at(seconds=40)


def test_draw_requires_new_unique_round_id() -> None:
    game = group_active(players=(1, 2))
    first = game.vote(1, "r1", Sign.ROCK, T0)

    with pytest.raises(DomainError):
        first.vote(2, "r1", Sign.ROCK, T0)
    with pytest.raises(DomainError):
        first.vote(2, "r1", Sign.ROCK, T0, next_round_id="r1")


def test_all_three_signs_draw_and_keep_all_candidates() -> None:
    game = group_active(mode=GameMode.LOSE, players=(1, 2, 3))

    drawn = cast_votes(
        game,
        {1: Sign.ROCK, 2: Sign.PAPER, 3: Sign.SCISSORS},
        now=T0,
        next_round_id="r2",
    )

    assert drawn.status is GameStatus.IN_PROGRESS
    assert drawn.current_round is not None
    assert drawn.current_round.id == "r2"
    assert drawn.current_round.participant_ids == frozenset({1, 2, 3})


def test_win_mode_eliminates_losing_side_and_continues_with_winners() -> None:
    game = group_active(mode=GameMode.WIN, players=(1, 2, 3))
    first = game.vote(1, "r1", Sign.ROCK, T0)
    second = first.vote(2, "r1", Sign.ROCK, T0)
    continued = second.vote(
        3,
        "r1",
        Sign.SCISSORS,
        at(seconds=1),
        next_round_id="r2",
    )

    assert continued.status is GameStatus.IN_PROGRESS
    assert continued.get_player(3).status is PlayerStatus.ELIMINATED
    assert continued.get_player(3).eliminated_round == 1
    assert continued.get_player(1).status is PlayerStatus.ACTIVE
    assert continued.get_player(2).status is PlayerStatus.ACTIVE
    assert continued.current_round is not None
    assert continued.current_round.id == "r2"
    assert continued.current_round.participant_ids == frozenset({1, 2})

    active = continued.activate_round("r2", at(seconds=10))
    finished = cast_votes(
        active,
        {1: Sign.ROCK, 2: Sign.PAPER},
        now=at(seconds=11),
    )

    assert finished.status is GameStatus.FINISHED
    assert finished.result_user_id == 2
    assert finished.get_player(1).status is PlayerStatus.ELIMINATED
    assert finished.get_player(1).eliminated_round == 2
    assert finished.get_player(2).status is PlayerStatus.WINNER
    assert finished.get_player(3).status is PlayerStatus.ELIMINATED


def test_lose_mode_eliminates_winning_side_and_continues_with_losers() -> None:
    game = group_active(mode=GameMode.LOSE, players=(1, 2, 3))
    first = game.vote(1, "r1", Sign.PAPER, T0)
    second = first.vote(2, "r1", Sign.ROCK, T0)
    continued = second.vote(
        3,
        "r1",
        Sign.ROCK,
        at(seconds=1),
        next_round_id="r2",
    )

    assert continued.status is GameStatus.IN_PROGRESS
    assert continued.get_player(1).status is PlayerStatus.ELIMINATED
    assert continued.current_round is not None
    assert continued.current_round.participant_ids == frozenset({2, 3})

    active = continued.activate_round("r2", at(seconds=10))
    finished = cast_votes(
        active,
        {2: Sign.ROCK, 3: Sign.SCISSORS},
        now=at(seconds=11),
    )

    assert finished.status is GameStatus.FINISHED
    assert finished.finish_reason is FinishReason.NORMAL
    assert finished.result_user_id == 3
    assert finished.result_kind is ResultKind.NORMAL
    assert finished.get_player(2).status is PlayerStatus.ELIMINATED
    assert finished.get_player(3).status is PlayerStatus.LOSER


def test_surrender_keeps_previous_choice_for_history_but_excludes_it_from_result() -> None:
    game = group_active(mode=GameMode.WIN, players=(1, 2, 3, 4))
    first = game.vote(1, "r1", Sign.ROCK, T0)
    second = first.vote(2, "r1", Sign.SCISSORS, T0)
    third = second.vote(3, "r1", Sign.PAPER, T0)
    surrendered = third.surrender(1, "r1", at(seconds=1))

    assert surrendered.get_player(1).status is PlayerStatus.FORFEIT
    assert surrendered.get_player(1).forfeit_reason is ForfeitReason.SURRENDER
    assert surrendered.get_player(1).eliminated_round == 1
    assert surrendered.current_round is not None
    assert surrendered.current_round.choice_for(1).sign is Sign.ROCK

    continued = surrendered.vote(
        4,
        "r1",
        Sign.SCISSORS,
        at(seconds=2),
        next_round_id="r2",
    )

    assert continued.status is GameStatus.IN_PROGRESS
    assert continued.current_round is not None
    assert continued.current_round.id == "r2"
    assert continued.current_round.participant_ids == frozenset({2, 4})
    assert continued.get_player(3).status is PlayerStatus.ELIMINATED
    assert continued.rounds[0].winning_sign is Sign.SCISSORS
    assert continued.rounds[0].outcome is RoundOutcome.DECIDED


def test_surrender_leaving_one_candidate_in_win_is_technical_win() -> None:
    game = group_active(mode=GameMode.WIN, players=(1, 2))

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
    assert finished.current_round.winning_sign is None


def test_surrender_leaving_one_candidate_in_group_lose_has_no_main_loser() -> None:
    game = group_active(mode=GameMode.LOSE, players=(1, 2))

    finished = game.surrender(2, "r1", at(seconds=1))

    assert finished.status is GameStatus.FINISHED
    assert finished.finish_reason is FinishReason.NO_PRIMARY_RESULT
    assert finished.result_user_id is None
    assert finished.result_kind is None
    assert finished.get_player(1).status is PlayerStatus.NO_RESULT
    assert finished.get_player(2).status is PlayerStatus.FORFEIT
    assert finished.current_round is not None
    assert finished.current_round.outcome is RoundOutcome.TECHNICAL


def test_repeated_surrender_in_same_round_does_not_duplicate_forfeit() -> None:
    game = group_active(players=(1, 2, 3))
    first = game.surrender(3, "r1", at(seconds=1))

    duplicate = first.surrender(3, "r1", at(seconds=5))

    assert duplicate == first
    assert duplicate.last_activity_at == at(seconds=1)


def test_surrender_after_deadline_is_stale() -> None:
    game = group_active(players=(1, 2, 3), timeout=30)

    with pytest.raises(StaleAction):
        game.surrender(3, "r1", at(seconds=30))


def test_round_timeout_marks_non_voters_and_resolves_remaining_choices() -> None:
    game = group_active(mode=GameMode.WIN, players=(1, 2, 3), timeout=30)
    first = game.vote(1, "r1", Sign.ROCK, at(seconds=1))
    second = first.vote(2, "r1", Sign.SCISSORS, at(seconds=2))

    finished = second.expire_round(at(seconds=30))

    assert finished.status is GameStatus.FINISHED
    assert finished.finish_reason is FinishReason.NORMAL
    assert finished.result_user_id == 1
    assert finished.result_kind is ResultKind.NORMAL
    assert finished.get_player(3).status is PlayerStatus.FORFEIT
    assert finished.get_player(3).forfeit_reason is ForfeitReason.TIMEOUT
    assert finished.get_player(2).status is PlayerStatus.ELIMINATED
    assert finished.current_round is not None
    assert finished.current_round.winning_sign is Sign.ROCK


def test_timeout_when_nobody_voted_has_no_result() -> None:
    game = group_active(mode=GameMode.LOSE, players=(1, 2), timeout=30)

    finished = game.expire_round(at(seconds=30))

    assert finished.status is GameStatus.FINISHED
    assert finished.finish_reason is FinishReason.NO_ELIGIBLE_PLAYERS
    assert finished.result_user_id is None
    assert finished.result_kind is None
    assert all(
        player.status is PlayerStatus.FORFEIT and player.forfeit_reason is ForfeitReason.TIMEOUT
        for player in finished.players
    )
    assert finished.current_round is not None
    assert finished.current_round.outcome is RoundOutcome.NO_RESULT


def test_timeout_can_leave_single_winner_with_technical_result() -> None:
    game = group_active(mode=GameMode.WIN, players=(1, 2), timeout=30)
    voted = game.vote(1, "r1", Sign.ROCK, at(seconds=1))

    finished = voted.expire_round(at(seconds=30))

    assert finished.status is GameStatus.FINISHED
    assert finished.finish_reason is FinishReason.TECHNICAL
    assert finished.result_user_id == 1
    assert finished.result_kind is ResultKind.TECHNICAL
    assert finished.get_player(1).status is PlayerStatus.WINNER
    assert finished.get_player(2).status is PlayerStatus.FORFEIT
    assert finished.current_round is not None
    assert finished.current_round.outcome is RoundOutcome.TECHNICAL


def test_timeout_in_group_lose_with_single_remaining_candidate_has_no_loser() -> None:
    game = group_active(mode=GameMode.LOSE, players=(1, 2), timeout=30)
    voted = game.vote(1, "r1", Sign.ROCK, at(seconds=1))

    finished = voted.expire_round(at(seconds=30))

    assert finished.finish_reason is FinishReason.NO_PRIMARY_RESULT
    assert finished.result_user_id is None
    assert finished.get_player(1).status is PlayerStatus.NO_RESULT
    assert finished.get_player(2).status is PlayerStatus.FORFEIT


def test_timeout_with_draw_starts_next_round_with_only_active_voters() -> None:
    game = group_active(mode=GameMode.WIN, players=(1, 2, 3), timeout=30)
    first = game.vote(1, "r1", Sign.ROCK, T0)
    second = first.vote(2, "r1", Sign.ROCK, T0)

    drawn = second.expire_round(at(seconds=30), next_round_id="r2")

    assert drawn.status is GameStatus.IN_PROGRESS
    assert drawn.get_player(3).status is PlayerStatus.FORFEIT
    assert drawn.current_round is not None
    assert drawn.current_round.id == "r2"
    assert drawn.current_round.participant_ids == frozenset({1, 2})


def test_expire_round_rejects_early_unlimited_or_inactive_round() -> None:
    timed = group_active(players=(1, 2), timeout=30)
    with pytest.raises(DomainError):
        timed.expire_round(at(seconds=29))

    finished = timed.expire_round(at(seconds=30))
    assert finished.status is GameStatus.FINISHED
    with pytest.raises(DomainError):
        finished.expire_round(at(seconds=31))

    unlimited = group_active(players=(1, 2), timeout=None)
    with pytest.raises(DomainError):
        unlimited.expire_round(at(hours=1))

    preparing = group_active(players=(1, 2), timeout=30, activate=False)
    with pytest.raises(DomainError):
        preparing.expire_round(at(seconds=31))


def test_untimed_game_expires_after_twenty_four_hours_without_new_forfeits() -> None:
    game = group_active(players=(1, 2), timeout=None)

    assert game.expire_inactive(at(hours=23, minutes=59, seconds=59)) == game

    expired = game.expire_inactive(at(hours=24))

    assert expired.status is GameStatus.EXPIRED
    assert expired.finish_reason is FinishReason.INACTIVITY
    assert expired.finished_at == at(hours=24)
    assert expired.result_user_id is None
    assert expired.result_kind is None
    assert all(player.status is PlayerStatus.NO_RESULT for player in expired.players)
    assert all(player.forfeit_reason is None for player in expired.players)
    assert expired.current_round is not None
    assert expired.current_round.status is RoundStatus.CANCELLED


def test_only_meaningful_actions_refresh_untimed_inactivity() -> None:
    game = group_active(players=(1, 2, 3), timeout=None)
    voted = game.vote(1, "r1", Sign.ROCK, at(hours=5))
    duplicate = voted.vote(1, "r1", Sign.ROCK, at(hours=20))

    with pytest.raises(PermissionDenied):
        duplicate.vote(99, "r1", Sign.PAPER, at(hours=21))
    with pytest.raises(StaleAction):
        duplicate.vote(2, "r1", Sign.PAPER, at(hours=30))

    assert duplicate.last_activity_at == at(hours=5)
    assert duplicate.expire_inactive(at(hours=28)) == duplicate
    expired = duplicate.expire_inactive(at(hours=29))
    assert expired.status is GameStatus.EXPIRED


def test_timed_game_and_non_running_states_do_not_use_inactivity_expiry() -> None:
    timed = group_active(players=(1, 2), timeout=30)
    assert timed.expire_inactive(at(hours=48)) == timed

    lobby = group_active(players=(1, 2), activate=False).cancel(1, T0)
    assert lobby.expire_inactive(at(hours=48)) == lobby


def test_initiator_keeps_organizer_rights_after_surrender() -> None:
    game = group_active(mode=GameMode.WIN, players=(1, 2, 3, 4))
    first = game.vote(2, "r1", Sign.ROCK, T0)
    second = first.vote(3, "r1", Sign.SCISSORS, T0)
    third = second.vote(4, "r1", Sign.ROCK, T0)
    continued = third.surrender(1, "r1", at(seconds=1), next_round_id="r2")

    assert continued.status is GameStatus.IN_PROGRESS
    assert continued.get_player(1).status is PlayerStatus.FORFEIT
    assert continued.current_round is not None
    assert continued.current_round.id == "r2"

    cancelled = continued.cancel(1, at(seconds=2))
    assert cancelled.status is GameStatus.CANCELLED
    assert cancelled.get_player(1).status is PlayerStatus.FORFEIT
    assert cancelled.get_player(2).status is PlayerStatus.NO_RESULT
    assert cancelled.get_player(4).status is PlayerStatus.NO_RESULT


def test_inactivity_expiry_preserves_existing_forfeits() -> None:
    game = group_active(players=(1, 2, 3, 4), timeout=None)
    first = game.surrender(4, "r1", at(seconds=1))

    expired = first.expire_inactive(at(hours=24, seconds=1))

    assert expired.status is GameStatus.EXPIRED
    assert expired.get_player(4).status is PlayerStatus.FORFEIT
    assert expired.get_player(4).forfeit_reason is ForfeitReason.SURRENDER
    assert expired.get_player(1).status is PlayerStatus.NO_RESULT
    assert expired.get_player(2).status is PlayerStatus.NO_RESULT
    assert expired.get_player(3).status is PlayerStatus.NO_RESULT


def test_cancel_is_stale_after_untimed_inactivity_deadline() -> None:
    game = group_active(players=(1, 2), timeout=None)

    with pytest.raises(StaleAction):
        game.cancel(1, at(hours=24))


def test_terminal_games_cannot_be_revived() -> None:
    finished = cast_votes(
        group_active(players=(1, 2)),
        {1: Sign.ROCK, 2: Sign.SCISSORS},
        now=T0,
    )
    cancelled = group_active(players=(1, 2), game_id="game-2").cancel(1, at(seconds=1))
    expired = group_active(players=(1, 2), timeout=None, game_id="game-3").expire_inactive(
        at(hours=24)
    )
    now = at(hours=25)

    for game in (finished, cancelled, expired):
        assert game.current_round is not None
        round_id = game.current_round.id
        with pytest.raises(DomainError):
            game.vote(1, round_id, Sign.ROCK, now)
        with pytest.raises(DomainError):
            game.surrender(1, round_id, now)
        with pytest.raises(DomainError):
            game.activate_round(round_id, now)
        with pytest.raises(DomainError):
            game.cancel(1, now)
        with pytest.raises(DomainError):
            game.join_lobby(3, now)
        with pytest.raises(DomainError):
            game.leave_lobby(2)
        with pytest.raises(DomainError):
            game.start_group(1, "r9", now)


def test_old_round_events_are_stale_after_draw() -> None:
    game = group_active(players=(1, 2), timeout=30)
    first = game.vote(1, "r1", Sign.ROCK, T0)
    drawn = first.vote(2, "r1", Sign.ROCK, T0, next_round_id="r2")
    active = drawn.activate_round("r2", at(seconds=1))

    with pytest.raises(StaleAction):
        active.vote(1, "r1", Sign.PAPER, at(seconds=2))
    with pytest.raises(StaleAction):
        active.surrender(1, "r1", at(seconds=2))
    assert active.status is GameStatus.IN_PROGRESS
    assert active.current_round is not None
    assert active.current_round.choices == ()


def test_two_games_with_same_players_are_independent_sessions() -> None:
    first = group_active(
        mode=GameMode.WIN,
        players=(1, 2),
        game_id="game-a",
        round_id="r1",
    )
    second = group_active(
        mode=GameMode.LOSE,
        players=(1, 3),
        game_id="game-b",
        round_id="r1",
    )

    first = first.vote(1, "r1", Sign.ROCK, at(seconds=1))
    finished = first.vote(2, "r1", Sign.SCISSORS, at(seconds=2))

    assert finished.status is GameStatus.FINISHED
    assert second.status is GameStatus.IN_PROGRESS
    assert second.current_round is not None
    assert second.current_round.choices == ()
    assert second.get_player(1).status is PlayerStatus.ACTIVE
    assert second.get_player(3).status is PlayerStatus.ACTIVE

    cancelled = second.cancel(1, at(seconds=3))
    assert cancelled.status is GameStatus.CANCELLED
    assert finished.status is GameStatus.FINISHED
    assert finished.result_user_id == 1
