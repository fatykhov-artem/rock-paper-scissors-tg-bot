from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from rps_bot.domain.enums import (
    FinishReason,
    GameMode,
    GameStatus,
    GameType,
    PlayerStatus,
    RoundStatus,
)
from rps_bot.domain.errors import (
    CapacityExceeded,
    DomainError,
    PermissionDenied,
    StaleAction,
)
from rps_bot.domain.models import create_duel_game, create_group_game
from tests.support.domain import (
    DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
    T0,
    at,
    duel_pending,
    group_active,
    group_lobby,
)


def test_create_group_game_registers_initiator_and_snapshots_capacity() -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=10,
        max_players=3,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        now=T0,
    )

    assert game.id == "game-1"
    assert game.game_type is GameType.GROUP
    assert game.status is GameStatus.CREATING
    assert game.max_players == 3
    assert game.mode is None
    assert game.initiator_id == 10
    assert game.current_round is None
    assert len(game.players) == 1
    assert game.players[0].user_id == 10
    assert game.players[0].status is PlayerStatus.JOINED


def test_timestamps_must_be_aware_and_are_stored_in_utc() -> None:
    with pytest.raises(DomainError):
        create_group_game(
            game_id="game-1",
            initiator_id=1,
            max_players=20,
            inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
            now=datetime(2026, 1, 1, 12, 0),
        )

    source = datetime(2026, 1, 1, 15, 0, tzinfo=timezone(timedelta(hours=3)))
    game = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=20,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        now=source,
    )
    assert game.created_at == source.astimezone(UTC)


def test_game_timeouts_must_be_positive() -> None:
    with pytest.raises(DomainError):
        create_group_game(
            game_id="game-1",
            initiator_id=1,
            max_players=20,
            inactivity_timeout_seconds=0,
            now=T0,
        )
    with pytest.raises(DomainError):
        create_group_game(
            game_id="game-1",
            initiator_id=1,
            max_players=20,
            inactivity_timeout_seconds=10,
            configuring_timeout_seconds=0,
            now=T0,
        )


@pytest.mark.parametrize("max_players", [0, 1, -1])
def test_group_game_requires_at_least_two_places(max_players: int) -> None:
    with pytest.raises(DomainError):
        create_group_game(
            game_id="game-1",
            initiator_id=10,
            max_players=max_players,
            inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
            now=T0,
        )


def test_group_configuration_transitions_to_lobby() -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=10,
        max_players=20,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        now=T0,
    )

    game = game.confirm_card(T0)
    assert game.status is GameStatus.CONFIGURING

    game = game.configure_game(
        actor_id=10,
        mode=GameMode.LOSE,
        round_timeout_seconds=60,
        now=at(seconds=5),
    )
    assert game.status is GameStatus.LOBBY
    assert game.mode is GameMode.LOSE
    assert game.round_timeout_seconds == 60
    assert game.last_activity_at == at(seconds=5)


def test_configuration_rejects_non_initiator_and_invalid_timeout() -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=10,
        max_players=20,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        now=T0,
    )
    game = game.confirm_card(T0)

    with pytest.raises(PermissionDenied):
        game.configure_game(
            actor_id=11,
            mode=GameMode.WIN,
            round_timeout_seconds=30,
            now=T0,
        )
    with pytest.raises(DomainError):
        game.configure_game(
            actor_id=10,
            mode=GameMode.WIN,
            round_timeout_seconds=15,
            now=T0,
        )


@pytest.mark.parametrize("timeout", [30, 60, None])
def test_configuration_accepts_supported_round_timeouts(timeout: int | None) -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=10,
        max_players=20,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        now=T0,
    )
    game = game.confirm_card(T0)

    game = game.configure_game(
        actor_id=10,
        mode=GameMode.WIN,
        round_timeout_seconds=timeout,
        now=T0,
    )

    assert game.round_timeout_seconds is timeout


def test_settings_cannot_change_after_lobby() -> None:
    game = group_lobby(mode=GameMode.WIN, timeout=30)

    with pytest.raises(DomainError):
        game.configure_game(
            actor_id=1,
            mode=GameMode.LOSE,
            round_timeout_seconds=60,
            now=T0,
        )


def test_lobby_join_is_idempotent_and_capacity_is_released_by_leave() -> None:
    game = group_lobby(players=(1, 2, 3), max_players=3)

    assert game.join_lobby(2, T0) == game
    with pytest.raises(CapacityExceeded):
        game.join_lobby(4, T0)

    game = game.leave_lobby(2)
    assert {player.user_id for player in game.players} == {1, 3}
    assert game.leave_lobby(99) == game

    game = game.join_lobby(4, at(seconds=1))
    assert {player.user_id for player in game.players} == {1, 3, 4}


def test_initiator_cannot_leave_lobby_without_cancelling() -> None:
    game = group_lobby(players=(1, 2))

    with pytest.raises(PermissionDenied):
        game.leave_lobby(1)


def test_start_requires_initiator_and_two_players() -> None:
    single = group_lobby(players=(1,), max_players=3)
    with pytest.raises(DomainError):
        single.start_group(1, "r1", T0)

    game = group_lobby(players=(1, 2))
    with pytest.raises(PermissionDenied):
        game.start_group(2, "r1", T0)
    assert game.status is GameStatus.LOBBY
    assert game.current_round is None


def test_start_group_closes_lobby_and_prepares_first_round() -> None:
    game = group_lobby(players=(1, 2), timeout=30)

    started = game.start_group(1, "r1", T0)

    assert started.status is GameStatus.IN_PROGRESS
    assert started.started_at == T0
    assert started.current_round is not None
    assert started.current_round.id == "r1"
    assert started.current_round.number == 1
    assert started.current_round.status is RoundStatus.PREPARING
    assert started.current_round.participant_ids == frozenset({1, 2})
    assert started.current_round.started_at is None
    assert started.current_round.deadline_at is None
    assert all(player.status is PlayerStatus.ACTIVE for player in started.players)

    with pytest.raises(DomainError):
        started.start_group(1, "r2", T0)
    with pytest.raises(DomainError):
        started.join_lobby(3, T0)
    with pytest.raises(DomainError):
        started.leave_lobby(2)


@pytest.mark.parametrize(
    ("timeout", "expected_seconds"),
    [(30, 30), (60, 60), (None, None)],
)
def test_round_activation_sets_deadline_from_full_timeout(
    timeout: int | None,
    expected_seconds: int | None,
) -> None:
    started = group_lobby(timeout=timeout).start_group(1, "r1", T0)

    active = started.activate_round("r1", at(seconds=7))

    round_ = active.current_round
    assert round_ is not None
    assert round_.status is RoundStatus.ACTIVE
    assert round_.started_at == at(seconds=7)
    if expected_seconds is None:
        assert round_.deadline_at is None
    else:
        assert round_.deadline_at == at(seconds=7 + expected_seconds)


def test_round_cannot_be_activated_twice_or_with_stale_id() -> None:
    started = group_lobby().start_group(1, "r1", T0)
    active = started.activate_round("r1", T0)

    with pytest.raises(DomainError):
        active.activate_round("r1", at(seconds=1))
    with pytest.raises(DomainError):
        started.activate_round("old", T0)


def test_cancel_is_initiator_only_and_does_not_erase_existing_forfeits() -> None:
    game = group_lobby(players=(1, 2, 3))
    with pytest.raises(PermissionDenied):
        game.cancel(2, T0)

    active = game.start_group(1, "r1", T0).activate_round("r1", T0)
    active = active.surrender(3, "r1", at(seconds=1))
    cancelled = active.cancel(1, at(seconds=2))

    assert cancelled.status is GameStatus.CANCELLED
    assert cancelled.finish_reason is FinishReason.CANCELLED_BY_INITIATOR
    assert cancelled.finished_at == at(seconds=2)
    assert cancelled.result_user_id is None
    assert cancelled.result_kind is None
    assert cancelled.current_round is not None
    assert cancelled.current_round.status is RoundStatus.CANCELLED
    assert cancelled.get_player(3).status is PlayerStatus.FORFEIT
    assert cancelled.get_player(1).status is PlayerStatus.NO_RESULT
    assert cancelled.get_player(2).status is PlayerStatus.NO_RESULT

    with pytest.raises(DomainError):
        cancelled.cancel(1, at(seconds=3))


def test_cancel_is_not_allowed_while_creating() -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=20,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        now=T0,
    )

    with pytest.raises(DomainError):
        game.cancel(1, T0)


def test_partial_configuration_refreshes_activity_and_completes() -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=20,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        now=T0,
    ).confirm_card(T0)

    selected_mode = game.select_mode(1, GameMode.LOSE, at(seconds=50))
    assert selected_mode.status is GameStatus.CONFIGURING
    assert selected_mode.mode is GameMode.LOSE
    assert selected_mode.last_activity_at == at(seconds=50)
    assert selected_mode.expire_configuring(at(seconds=109)) == selected_mode

    selected_timeout = selected_mode.select_round_timeout(1, None, at(seconds=109))
    assert selected_timeout.status is GameStatus.CONFIGURING
    assert selected_timeout.round_timeout_seconds is None

    completed = selected_timeout.complete_configuration(1, at(seconds=120))
    assert completed.status is GameStatus.LOBBY
    assert completed.mode is GameMode.LOSE
    assert completed.round_timeout_seconds is None
    assert completed.last_activity_at == at(seconds=120)


def test_partial_configuration_activity_resets_sixty_second_window() -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=20,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        now=T0,
    ).confirm_card(T0)
    selected = game.select_mode(1, GameMode.WIN, at(seconds=50))

    assert selected.expire_configuring(at(seconds=109)) == selected
    expired = selected.expire_configuring(at(seconds=110))
    assert expired.status is GameStatus.EXPIRED


def test_partial_configuration_requires_initiator_valid_values_and_completion() -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=20,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        now=T0,
    ).confirm_card(T0)

    with pytest.raises(PermissionDenied):
        game.select_mode(2, GameMode.WIN, T0)
    with pytest.raises(DomainError):
        game.select_round_timeout(1, 15, T0)
    with pytest.raises(DomainError):
        game.complete_configuration(1, T0)
    with pytest.raises(DomainError):
        game.select_round_timeout(1, 30, T0).complete_configuration(1, T0)
    with pytest.raises(StaleAction):
        game.select_mode(1, GameMode.WIN, T0 + timedelta(seconds=60))


def test_repeating_same_partial_choice_does_not_refresh_activity() -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=20,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        now=T0,
    ).confirm_card(T0)
    selected = game.select_mode(1, GameMode.WIN, at(seconds=50))

    duplicate = selected.select_mode(1, GameMode.WIN, at(seconds=55))

    assert duplicate == selected
    assert duplicate.last_activity_at == at(seconds=50)


def test_configuring_expires_after_sixty_seconds_of_inactivity() -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=20,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        now=T0,
    )
    game = game.confirm_card(T0)

    assert game.expire_configuring(T0 + timedelta(seconds=59)) == game

    expired = game.expire_configuring(T0 + timedelta(seconds=60))
    assert expired.status is GameStatus.EXPIRED
    assert expired.finish_reason is FinishReason.INACTIVITY
    assert expired.finished_at == T0 + timedelta(seconds=60)
    assert expired.get_player(1).status is PlayerStatus.NO_RESULT


def test_configuration_actions_are_stale_at_configuring_deadline() -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=20,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        now=T0,
    ).confirm_card(T0)

    with pytest.raises(StaleAction):
        game.configure_game(
            actor_id=1,
            mode=GameMode.WIN,
            round_timeout_seconds=30,
            now=T0 + timedelta(seconds=60),
        )
    with pytest.raises(StaleAction):
        game.cancel(1, T0 + timedelta(seconds=60))


def test_cancel_works_from_configuring_and_lobby_before_deadline() -> None:
    configuring = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=20,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        now=T0,
    ).confirm_card(T0)
    cancelled_config = configuring.cancel(1, T0 + timedelta(seconds=59))
    assert cancelled_config.status is GameStatus.CANCELLED
    assert cancelled_config.get_player(1).status is PlayerStatus.NO_RESULT

    cancelled_lobby = group_lobby().cancel(1, at(seconds=10))
    assert cancelled_lobby.status is GameStatus.CANCELLED
    assert cancelled_lobby.finish_reason is FinishReason.CANCELLED_BY_INITIATOR


def test_configuring_timeout_is_snapshotted_per_game() -> None:
    game = create_group_game(
        game_id="game-1",
        initiator_id=1,
        max_players=20,
        inactivity_timeout_seconds=5,
        configuring_timeout_seconds=2,
        now=T0,
    ).confirm_card(T0)

    assert game.expire_configuring(T0 + timedelta(seconds=1)) == game
    expired = game.expire_configuring(T0 + timedelta(seconds=2))
    assert expired.status is GameStatus.EXPIRED


def test_inactivity_timeout_is_snapshotted_per_game() -> None:
    game = group_active(
        players=(1, 2),
        timeout=None,
        inactivity_timeout_seconds=5,
    )

    assert game.expire_inactive(T0 + timedelta(seconds=4)) == game
    expired = game.expire_inactive(T0 + timedelta(seconds=5))
    assert expired.status is GameStatus.EXPIRED


def test_configured_game_does_not_expire_as_configuring() -> None:
    game = group_lobby()

    assert game.expire_configuring(T0 + timedelta(hours=2)) == game


def test_duel_pending_is_indefinite_and_has_no_joined_opponent() -> None:
    game = duel_pending(timeout=30)

    assert game.game_type is GameType.DUEL
    assert game.status is GameStatus.DUEL_PENDING
    assert game.max_players == 2
    assert game.invited_user_id == 2
    assert [player.user_id for player in game.players] == [1]
    assert game.expire_configuring(T0 + timedelta(hours=2)) == game
    assert game.expire_inactive(T0 + timedelta(hours=48)) == game


def test_duel_cannot_invite_initiator_itself() -> None:
    with pytest.raises(DomainError):
        create_duel_game(
            game_id="duel-1",
            initiator_id=1,
            invited_user_id=1,
            inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
            now=T0,
        )


def test_only_invited_user_can_accept_duel_and_it_starts_automatically() -> None:
    game = duel_pending()

    with pytest.raises(PermissionDenied):
        game.accept_duel(3, "r1", T0)
    with pytest.raises(PermissionDenied):
        game.accept_duel(1, "r1", T0)

    started = game.accept_duel(2, "r1", T0)

    assert started.status is GameStatus.IN_PROGRESS
    assert started.started_at == T0
    assert {player.user_id for player in started.players} == {1, 2}
    assert all(player.status is PlayerStatus.ACTIVE for player in started.players)
    assert started.current_round is not None
    assert started.current_round.status is RoundStatus.PREPARING
    assert started.current_round.participant_ids == frozenset({1, 2})

    with pytest.raises(DomainError):
        started.accept_duel(2, "r2", T0)


def test_only_invited_user_can_decline_duel() -> None:
    game = duel_pending()

    with pytest.raises(PermissionDenied):
        game.decline_duel(1, T0)

    declined = game.decline_duel(2, at(seconds=1))

    assert declined.status is GameStatus.CANCELLED
    assert declined.finish_reason is FinishReason.NO_PRIMARY_RESULT
    assert declined.get_player(1).status is PlayerStatus.NO_RESULT
    assert declined.get_player(2) is None
    assert declined.result_user_id is None


def test_initiator_can_withdraw_duel_invitation_but_target_cannot_cancel_it() -> None:
    game = duel_pending()

    with pytest.raises(PermissionDenied):
        game.cancel(2, T0)

    withdrawn = game.cancel(1, T0)
    assert withdrawn.status is GameStatus.CANCELLED
    assert withdrawn.finish_reason is FinishReason.CANCELLED_BY_INITIATOR
    assert withdrawn.get_player(1).status is PlayerStatus.NO_RESULT


def test_expire_creating_game_with_system_failure_without_forfeits() -> None:
    game = create_group_game(
        game_id="creating-1",
        initiator_id=1,
        max_players=3,
        inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
        creating_timeout_seconds=60,
        now=T0,
    )
    assert game.expire_creating(at(seconds=59)) == game
    expired = game.expire_creating(at(seconds=60))
    assert expired.status is GameStatus.EXPIRED
    assert expired.finish_reason is FinishReason.SYSTEM_FAILURE
    assert expired.result_user_id is None
    initiator = expired.get_player(1)
    assert initiator is not None
    assert initiator.status is PlayerStatus.NO_RESULT
    assert initiator.forfeit_reason is None


def test_confirm_rematch_card_moves_prefilled_game_to_ready_state() -> None:
    group = replace(
        create_group_game(
            game_id="rematch-1",
            initiator_id=1,
            max_players=3,
            inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
            now=T0,
        ),
        mode=GameMode.LOSE,
        round_timeout_seconds=60,
        round_timeout_selected=True,
    )
    with pytest.raises(PermissionDenied):
        group.confirm_rematch_card(2, T0)
    confirmed = group.confirm_rematch_card(1, T0)
    assert confirmed.status is GameStatus.LOBBY
    assert confirmed.mode is GameMode.LOSE
    assert confirmed.round_timeout_seconds == 60

    duel = replace(
        create_duel_game(
            game_id="rematch-duel",
            initiator_id=1,
            invited_user_id=2,
            inactivity_timeout_seconds=DEFAULT_INACTIVITY_TIMEOUT_SECONDS,
            now=T0,
        ),
        mode=GameMode.WIN,
        round_timeout_seconds=None,
        round_timeout_selected=True,
    )
    assert duel.confirm_rematch_card(1, T0).status is GameStatus.DUEL_PENDING


def test_rematch_config_requires_finished_game_and_original_initiator() -> None:
    active = group_active(players=(1, 2), timeout=60)

    with pytest.raises(DomainError):
        active.rematch_config(1)
    with pytest.raises(PermissionDenied):
        active.rematch_config(2)

    finished = active.surrender(2, "r1", T0)
    assert finished.status is GameStatus.FINISHED
    assert finished.rematch_config(1) == (GameMode.WIN, 60)
    with pytest.raises(PermissionDenied):
        finished.rematch_config(2)
