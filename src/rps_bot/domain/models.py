"""Immutable game aggregate and state transitions."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from rps_bot.domain.enums import (
    FinishReason,
    ForfeitReason,
    GameMode,
    GameStatus,
    GameType,
    PlayerStatus,
    ResultKind,
    RoundOutcome,
    RoundStatus,
    Sign,
)
from rps_bot.domain.errors import (
    CapacityExceeded,
    DomainError,
    PermissionDenied,
    StaleAction,
)
from rps_bot.domain.rules import resolve_round

ALLOWED_ROUND_TIMEOUTS = (30, 60)
_CANCELLABLE_STATUSES = frozenset(
    {
        GameStatus.CONFIGURING,
        GameStatus.LOBBY,
        GameStatus.DUEL_PENDING,
        GameStatus.IN_PROGRESS,
    }
)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise DomainError("timestamps must be timezone-aware")
    return value.astimezone(UTC)


def _require_text(value: str, field_name: str) -> str:
    if not value or not value.strip():
        raise DomainError(f"{field_name} must not be empty")
    return value


def _require_positive_seconds(value: int, field_name: str) -> int:
    if value < 1:
        raise DomainError(f"{field_name} must be positive")
    return value


@dataclass(frozen=True, slots=True)
class Choice:
    user_id: int
    sign: Sign
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Player:
    user_id: int
    status: PlayerStatus
    joined_at: datetime
    eliminated_round: int | None = None
    forfeit_reason: ForfeitReason | None = None
    result_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Round:
    id: str
    number: int
    status: RoundStatus
    participant_ids: frozenset[int]
    choices: tuple[Choice, ...] = ()
    started_at: datetime | None = None
    deadline_at: datetime | None = None
    resolved_at: datetime | None = None
    outcome: RoundOutcome | None = None
    winning_sign: Sign | None = None

    def choice_for(self, user_id: int) -> Choice | None:
        for choice in self.choices:
            if choice.user_id == user_id:
                return choice
        return None


@dataclass(frozen=True, slots=True, kw_only=True)
class Game:
    id: str
    game_type: GameType
    initiator_id: int
    max_players: int
    created_at: datetime
    inactivity_timeout_seconds: int
    status: GameStatus
    configuring_timeout_seconds: int = 60
    creating_timeout_seconds: int = 60
    mode: GameMode | None = None
    round_timeout_seconds: int | None = None
    round_timeout_selected: bool = False
    invited_user_id: int | None = None
    players: tuple[Player, ...] = ()
    rounds: tuple[Round, ...] = ()
    result_user_id: int | None = None
    result_kind: ResultKind | None = None
    finish_reason: FinishReason | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    last_activity_at: datetime | None = None

    @property
    def current_round(self) -> Round | None:
        return self.rounds[-1] if self.rounds else None

    def get_player(self, user_id: int) -> Player | None:
        for player in self.players:
            if player.user_id == user_id:
                return player
        return None

    def confirm_card(self, now: datetime) -> Game:
        if self.status is not GameStatus.CREATING:
            raise DomainError("only a creating game can confirm its card")
        timestamp = _utc(now)
        return replace(
            self,
            status=GameStatus.CONFIGURING,
            last_activity_at=timestamp,
        )

    def confirm_rematch_card(self, actor_id: int, now: datetime) -> Game:
        if actor_id != self.initiator_id:
            raise PermissionDenied("only the initiator can confirm a rematch card")
        if self.status is not GameStatus.CREATING:
            raise DomainError("only a creating game can confirm its card")
        if self.mode is None or not self.round_timeout_selected:
            raise DomainError("rematch settings are missing")
        timestamp = _utc(now)
        next_status = (
            GameStatus.LOBBY if self.game_type is GameType.GROUP else GameStatus.DUEL_PENDING
        )
        return replace(
            self,
            status=next_status,
            last_activity_at=timestamp,
        )

    def configure_game(
        self,
        actor_id: int,
        mode: GameMode,
        round_timeout_seconds: int | None,
        now: datetime,
    ) -> Game:
        if actor_id != self.initiator_id:
            raise PermissionDenied("only the initiator can configure the game")
        if self.status is not GameStatus.CONFIGURING:
            raise DomainError("game is not configuring")
        if round_timeout_seconds not in (*ALLOWED_ROUND_TIMEOUTS, None):
            raise DomainError("round timeout must be 30, 60, or None")
        timestamp = _utc(now)
        if self._configuring_expired(timestamp):
            raise StaleAction("configuration window has expired")
        next_status = (
            GameStatus.LOBBY if self.game_type is GameType.GROUP else GameStatus.DUEL_PENDING
        )
        return replace(
            self,
            mode=mode,
            round_timeout_seconds=round_timeout_seconds,
            round_timeout_selected=True,
            status=next_status,
            last_activity_at=timestamp,
        )

    def select_mode(
        self,
        actor_id: int,
        mode: GameMode,
        now: datetime,
    ) -> Game:
        if actor_id != self.initiator_id:
            raise PermissionDenied("only the initiator can configure the game")
        if self.status is not GameStatus.CONFIGURING:
            raise DomainError("game is not configuring")
        timestamp = _utc(now)
        if self._configuring_expired(timestamp):
            raise StaleAction("configuration window has expired")
        if self.mode is mode:
            return self
        return replace(self, mode=mode, last_activity_at=timestamp)

    def select_round_timeout(
        self,
        actor_id: int,
        round_timeout_seconds: int | None,
        now: datetime,
    ) -> Game:
        if actor_id != self.initiator_id:
            raise PermissionDenied("only the initiator can configure the game")
        if self.status is not GameStatus.CONFIGURING:
            raise DomainError("game is not configuring")
        if round_timeout_seconds not in (*ALLOWED_ROUND_TIMEOUTS, None):
            raise DomainError("round timeout must be 30, 60, or None")
        timestamp = _utc(now)
        if self._configuring_expired(timestamp):
            raise StaleAction("configuration window has expired")
        if self.round_timeout_selected and self.round_timeout_seconds == round_timeout_seconds:
            return self
        return replace(
            self,
            round_timeout_seconds=round_timeout_seconds,
            round_timeout_selected=True,
            last_activity_at=timestamp,
        )

    def complete_configuration(self, actor_id: int, now: datetime) -> Game:
        if actor_id != self.initiator_id:
            raise PermissionDenied("only the initiator can configure the game")
        if self.status is not GameStatus.CONFIGURING:
            raise DomainError("game is not configuring")
        timestamp = _utc(now)
        if self._configuring_expired(timestamp):
            raise StaleAction("configuration window has expired")
        if self.mode is None or not self.round_timeout_selected:
            raise DomainError("mode and round timeout must be selected first")
        next_status = (
            GameStatus.LOBBY if self.game_type is GameType.GROUP else GameStatus.DUEL_PENDING
        )
        return replace(
            self,
            status=next_status,
            last_activity_at=timestamp,
        )

    def join_lobby(self, user_id: int, now: datetime) -> Game:
        if self.status is not GameStatus.LOBBY or self.game_type is not GameType.GROUP:
            raise DomainError("only a group lobby accepts new players")
        if self.get_player(user_id) is not None:
            return self
        if len(self.players) >= self.max_players:
            raise CapacityExceeded("lobby is full")
        timestamp = _utc(now)
        player = Player(
            user_id=user_id,
            status=PlayerStatus.JOINED,
            joined_at=timestamp,
        )
        return replace(
            self,
            players=(*self.players, player),
            last_activity_at=timestamp,
        )

    def leave_lobby(self, user_id: int) -> Game:
        if self.status is not GameStatus.LOBBY:
            raise DomainError("players can leave only before the game starts")
        if user_id == self.initiator_id:
            raise PermissionDenied("initiator must cancel the game instead of leaving")
        if self.get_player(user_id) is None:
            return self
        return replace(
            self,
            players=tuple(player for player in self.players if player.user_id != user_id),
        )

    def start_group(self, actor_id: int, round_id: str, now: datetime) -> Game:
        if actor_id != self.initiator_id:
            raise PermissionDenied("only the initiator can start the game")
        if self.game_type is not GameType.GROUP or self.status is not GameStatus.LOBBY:
            raise DomainError("only a group lobby can be started")
        if len(self.players) < 2:
            raise DomainError("at least two players are required to start")
        _require_text(round_id, "round_id")
        timestamp = _utc(now)
        round_ = Round(
            id=round_id,
            number=1,
            status=RoundStatus.PREPARING,
            participant_ids=frozenset(player.user_id for player in self.players),
        )
        players = tuple(replace(player, status=PlayerStatus.ACTIVE) for player in self.players)
        return replace(
            self,
            status=GameStatus.IN_PROGRESS,
            players=players,
            rounds=(round_,),
            started_at=timestamp,
            last_activity_at=timestamp,
        )

    def accept_duel(self, actor_id: int, round_id: str, now: datetime) -> Game:
        if actor_id != self.invited_user_id:
            raise PermissionDenied("only the invited user can accept the duel")
        if self.game_type is not GameType.DUEL or self.status is not GameStatus.DUEL_PENDING:
            raise DomainError("duel is not pending")
        _require_text(round_id, "round_id")
        timestamp = _utc(now)
        opponent = Player(
            user_id=actor_id,
            status=PlayerStatus.JOINED,
            joined_at=timestamp,
        )
        players = tuple(
            replace(player, status=PlayerStatus.ACTIVE) for player in (*self.players, opponent)
        )
        round_ = Round(
            id=round_id,
            number=1,
            status=RoundStatus.PREPARING,
            participant_ids=frozenset(player.user_id for player in players),
        )
        return replace(
            self,
            status=GameStatus.IN_PROGRESS,
            players=players,
            rounds=(round_,),
            started_at=timestamp,
            last_activity_at=timestamp,
        )

    def decline_duel(self, actor_id: int, now: datetime) -> Game:
        if actor_id != self.invited_user_id:
            raise PermissionDenied("only the invited user can decline the duel")
        if self.game_type is not GameType.DUEL or self.status is not GameStatus.DUEL_PENDING:
            raise DomainError("duel is not pending")
        return _terminate_without_result(
            self,
            GameStatus.CANCELLED,
            FinishReason.NO_PRIMARY_RESULT,
            _utc(now),
        )

    def rematch_config(self, actor_id: int) -> tuple[GameMode, int | None]:
        if actor_id != self.initiator_id:
            raise PermissionDenied("only the original initiator can start a rematch")
        if self.status is not GameStatus.FINISHED:
            raise DomainError("rematch is available only for a finished game")
        if self.mode is None or not self.round_timeout_selected:
            raise DomainError("finished game settings are missing")
        return self.mode, self.round_timeout_seconds

    def cancel(self, actor_id: int, now: datetime) -> Game:
        if actor_id != self.initiator_id:
            raise PermissionDenied("only the initiator can cancel the game")
        if self.status not in _CANCELLABLE_STATUSES:
            raise DomainError("game cannot be cancelled in its current state")
        timestamp = _utc(now)
        if self.status is GameStatus.CONFIGURING and self._configuring_expired(timestamp):
            raise StaleAction("configuration window has expired")
        if self.status is GameStatus.IN_PROGRESS:
            self._ensure_not_inactive(timestamp)
        return _terminate_without_result(
            self,
            GameStatus.CANCELLED,
            FinishReason.CANCELLED_BY_INITIATOR,
            timestamp,
        )

    def activate_round(self, round_id: str, now: datetime) -> Game:
        timestamp = _utc(now)
        round_ = self._require_current_round(round_id)
        if self.status is not GameStatus.IN_PROGRESS:
            raise DomainError("game is not in progress")
        if round_.status is not RoundStatus.PREPARING:
            raise DomainError("round is not preparing")
        self._ensure_not_inactive(timestamp)
        deadline = None
        if self.round_timeout_seconds is not None:
            deadline = timestamp + timedelta(seconds=self.round_timeout_seconds)
        updated_round = replace(
            round_,
            status=RoundStatus.ACTIVE,
            started_at=timestamp,
            deadline_at=deadline,
        )
        return replace(
            _replace_round(self, round_.id, updated_round),
            last_activity_at=timestamp,
        )

    def vote(
        self,
        user_id: int,
        round_id: str,
        sign: Sign,
        now: datetime,
        next_round_id: str | None = None,
    ) -> Game:
        timestamp = _utc(now)
        round_ = self._require_current_round(round_id)
        if self.status is not GameStatus.IN_PROGRESS:
            raise DomainError("game is not in progress")
        if round_.status is not RoundStatus.ACTIVE:
            raise DomainError("round is not active")
        player = self.get_player(user_id)
        if (
            player is None
            or player.status is not PlayerStatus.ACTIVE
            or user_id not in round_.participant_ids
        ):
            raise PermissionDenied("user is not an active round participant")
        self._ensure_round_open(round_, timestamp)

        existing = round_.choice_for(user_id)
        if existing is not None:
            if existing.sign is sign:
                return self
            raise DomainError("choice is already fixed for this round")

        choice = Choice(user_id=user_id, sign=sign, created_at=timestamp)
        updated_round = replace(round_, choices=(*round_.choices, choice))
        updated = replace(
            _replace_round(self, round_.id, updated_round),
            last_activity_at=timestamp,
        )
        return updated._resolve_if_ready(timestamp, next_round_id)

    def surrender(
        self,
        user_id: int,
        round_id: str,
        now: datetime,
        next_round_id: str | None = None,
    ) -> Game:
        timestamp = _utc(now)
        round_ = self._require_current_round(round_id)
        if self.status is not GameStatus.IN_PROGRESS:
            raise DomainError("game is not in progress")
        if round_.status is not RoundStatus.ACTIVE:
            raise DomainError("round is not active")
        player = self.get_player(user_id)
        if player is None or user_id not in round_.participant_ids:
            raise PermissionDenied("user is not a current round participant")
        if player.status is PlayerStatus.FORFEIT and player.eliminated_round == round_.number:
            self._ensure_round_open(round_, timestamp)
            return self
        if player.status is not PlayerStatus.ACTIVE:
            raise PermissionDenied("user is not an active round participant")
        self._ensure_round_open(round_, timestamp)

        updated = _replace_player(
            self,
            user_id,
            status=PlayerStatus.FORFEIT,
            forfeit_reason=ForfeitReason.SURRENDER,
            eliminated_round=round_.number,
            result_at=timestamp,
        )
        updated = replace(updated, last_activity_at=timestamp)
        return updated._resolve_if_ready(timestamp, next_round_id)

    def expire_round(
        self,
        now: datetime,
        next_round_id: str | None = None,
    ) -> Game:
        timestamp = _utc(now)
        if self.status is not GameStatus.IN_PROGRESS:
            raise DomainError("game is not in progress")
        round_ = self.current_round
        if round_ is None or round_.status is not RoundStatus.ACTIVE:
            raise DomainError("round is not active")
        if round_.deadline_at is None:
            raise DomainError("round has no deadline")
        if timestamp < round_.deadline_at:
            raise DomainError("round deadline has not been reached")

        updated = self
        for player in self.players:
            if (
                player.status is PlayerStatus.ACTIVE
                and player.user_id in round_.participant_ids
                and round_.choice_for(player.user_id) is None
            ):
                updated = _replace_player(
                    updated,
                    player.user_id,
                    status=PlayerStatus.FORFEIT,
                    forfeit_reason=ForfeitReason.TIMEOUT,
                    eliminated_round=round_.number,
                    result_at=timestamp,
                )
        updated = replace(updated, last_activity_at=timestamp)
        return updated._resolve_if_ready(timestamp, next_round_id)

    def expire_configuring(self, now: datetime) -> Game:
        if self.status is not GameStatus.CONFIGURING:
            return self
        timestamp = _utc(now)
        if not self._configuring_expired(timestamp):
            return self
        return _terminate_without_result(
            self,
            GameStatus.EXPIRED,
            FinishReason.INACTIVITY,
            timestamp,
        )

    def expire_creating(self, now: datetime) -> Game:
        if self.status is not GameStatus.CREATING:
            return self
        timestamp = _utc(now)
        if timestamp - self.created_at < timedelta(seconds=self.creating_timeout_seconds):
            return self
        return _terminate_without_result(
            self,
            GameStatus.EXPIRED,
            FinishReason.SYSTEM_FAILURE,
            timestamp,
        )

    def expire_inactive(self, now: datetime) -> Game:
        if self.status is not GameStatus.IN_PROGRESS or self.round_timeout_seconds is not None:
            return self
        timestamp = _utc(now)
        if not self._inactivity_expired(timestamp):
            return self
        return _terminate_without_result(
            self,
            GameStatus.EXPIRED,
            FinishReason.INACTIVITY,
            timestamp,
        )

    def _require_current_round(self, round_id: str) -> Round:
        round_ = self.current_round
        if round_ is None or round_.id != round_id:
            raise StaleAction("round is no longer current")
        return round_

    def _configuring_expired(self, now: datetime) -> bool:
        base = self.last_activity_at or self.created_at
        return now - base >= timedelta(seconds=self.configuring_timeout_seconds)

    def _inactivity_expired(self, now: datetime) -> bool:
        base = self.last_activity_at or self.started_at or self.created_at
        return now - base >= timedelta(seconds=self.inactivity_timeout_seconds)

    def _ensure_not_inactive(self, now: datetime) -> None:
        if self.round_timeout_seconds is not None:
            return
        if self._inactivity_expired(now):
            raise StaleAction("untimed game has expired by inactivity")

    def _ensure_round_open(self, round_: Round, now: datetime) -> None:
        if round_.deadline_at is not None:
            if now >= round_.deadline_at:
                raise StaleAction("round deadline has passed")
            return
        self._ensure_not_inactive(now)

    def _resolve_if_ready(
        self,
        now: datetime,
        next_round_id: str | None,
    ) -> Game:
        round_ = self.current_round
        if round_ is None or round_.status is not RoundStatus.ACTIVE:
            return self
        active = tuple(
            player
            for player in self.players
            if player.status is PlayerStatus.ACTIVE and player.user_id in round_.participant_ids
        )
        if not active:
            return self._finish_without_eligible(round_, now)
        if len(active) == 1:
            return self._finish_single_candidate(active[0], round_, now)

        choices: dict[int, Sign] = {}
        for player in active:
            choice = round_.choice_for(player.user_id)
            if choice is None:
                return self
            choices[player.user_id] = choice.sign
        return self._apply_resolution(round_, active, choices, now, next_round_id)

    def _apply_resolution(
        self,
        round_: Round,
        active: tuple[Player, ...],
        choices: dict[int, Sign],
        now: datetime,
        next_round_id: str | None,
    ) -> Game:
        if self.mode is None:
            raise DomainError("game mode is not configured")
        resolution = resolve_round(
            self.mode,
            (player.user_id for player in active),
            choices,
        )

        if resolution.outcome is RoundOutcome.DRAW:
            resolved = _mark_round_resolved(
                self,
                round_.id,
                now,
                RoundOutcome.DRAW,
                None,
            )
            return _start_next_round(
                resolved,
                resolution.next_candidates,
                now,
                next_round_id,
            )

        if resolution.outcome is RoundOutcome.DECIDED:
            updated = self
            for user_id in sorted(resolution.eliminated):
                updated = _replace_player(
                    updated,
                    user_id,
                    status=PlayerStatus.ELIMINATED,
                    eliminated_round=round_.number,
                    forfeit_reason=None,
                    result_at=now,
                )
            if resolution.primary_result is not None:
                primary = resolution.primary_result
                final_status = (
                    PlayerStatus.WINNER if self.mode is GameMode.WIN else PlayerStatus.LOSER
                )
                updated = _replace_player(
                    updated,
                    primary.user_id,
                    status=final_status,
                    result_at=now,
                )
                return _finish(
                    updated,
                    now,
                    outcome=resolution.outcome,
                    winning_sign=resolution.winning_sign,
                    result_user_id=primary.user_id,
                    result_kind=primary.kind,
                    finish_reason=(
                        FinishReason.NORMAL
                        if primary.kind is ResultKind.NORMAL
                        else FinishReason.TECHNICAL
                    ),
                )
            resolved = _mark_round_resolved(
                updated,
                round_.id,
                now,
                resolution.outcome,
                resolution.winning_sign,
            )
            return _start_next_round(
                resolved,
                resolution.next_candidates,
                now,
                next_round_id,
            )

        raise DomainError("a round with two or more candidates must be drawn or decided")

    def _finish_without_eligible(self, round_: Round, now: datetime) -> Game:
        del round_
        if self.mode is None:
            raise DomainError("game mode is not configured")
        resolution = resolve_round(self.mode, (), {})
        return _finish(
            self,
            now,
            outcome=resolution.outcome,
            winning_sign=resolution.winning_sign,
            result_user_id=None,
            result_kind=None,
            finish_reason=FinishReason.NO_ELIGIBLE_PLAYERS,
        )

    def _finish_single_candidate(
        self,
        remaining: Player,
        round_: Round,
        now: datetime,
    ) -> Game:
        if self.mode is None:
            raise DomainError("game mode is not configured")
        resolution = resolve_round(self.mode, (remaining.user_id,), {})
        if resolution.primary_result is not None:
            primary = resolution.primary_result
            updated = _replace_player(
                self,
                remaining.user_id,
                status=PlayerStatus.WINNER,
                result_at=now,
            )
            return _finish(
                updated,
                now,
                outcome=resolution.outcome,
                winning_sign=resolution.winning_sign,
                result_user_id=primary.user_id,
                result_kind=primary.kind,
                finish_reason=FinishReason.TECHNICAL,
            )

        if self.game_type is GameType.DUEL:
            forfeited = tuple(
                player
                for player in self.players
                if player.status is PlayerStatus.FORFEIT
                and player.eliminated_round == round_.number
            )
            if len(forfeited) == 1:
                updated = _replace_player(
                    self,
                    remaining.user_id,
                    status=PlayerStatus.WINNER,
                    result_at=now,
                )
                return _finish(
                    updated,
                    now,
                    outcome=resolution.outcome,
                    winning_sign=resolution.winning_sign,
                    result_user_id=forfeited[0].user_id,
                    result_kind=ResultKind.TECHNICAL,
                    finish_reason=FinishReason.TECHNICAL,
                )

        updated = _replace_player(
            self,
            remaining.user_id,
            status=PlayerStatus.NO_RESULT,
            result_at=now,
        )
        return _finish(
            updated,
            now,
            outcome=resolution.outcome,
            winning_sign=resolution.winning_sign,
            result_user_id=None,
            result_kind=None,
            finish_reason=FinishReason.NO_PRIMARY_RESULT,
        )


def create_group_game(
    *,
    game_id: str,
    initiator_id: int,
    max_players: int,
    inactivity_timeout_seconds: int,
    now: datetime,
    configuring_timeout_seconds: int = 60,
    creating_timeout_seconds: int = 60,
) -> Game:
    _require_text(game_id, "game_id")
    if max_players < 2:
        raise DomainError("max_players must be at least two")
    _require_positive_seconds(inactivity_timeout_seconds, "inactivity_timeout_seconds")
    _require_positive_seconds(configuring_timeout_seconds, "configuring_timeout_seconds")
    _require_positive_seconds(creating_timeout_seconds, "creating_timeout_seconds")
    timestamp = _utc(now)
    initiator = Player(
        user_id=initiator_id,
        status=PlayerStatus.JOINED,
        joined_at=timestamp,
    )
    return Game(
        id=game_id,
        game_type=GameType.GROUP,
        initiator_id=initiator_id,
        max_players=max_players,
        created_at=timestamp,
        inactivity_timeout_seconds=inactivity_timeout_seconds,
        status=GameStatus.CREATING,
        configuring_timeout_seconds=configuring_timeout_seconds,
        creating_timeout_seconds=creating_timeout_seconds,
        players=(initiator,),
        last_activity_at=timestamp,
    )


def create_duel_game(
    *,
    game_id: str,
    initiator_id: int,
    invited_user_id: int,
    inactivity_timeout_seconds: int,
    now: datetime,
    configuring_timeout_seconds: int = 60,
    creating_timeout_seconds: int = 60,
    invited_is_bot: bool = False,
) -> Game:
    _require_text(game_id, "game_id")
    if invited_is_bot:
        raise DomainError("a bot cannot be invited to a duel")
    if invited_user_id == initiator_id:
        raise DomainError("user cannot invite themselves to a duel")
    _require_positive_seconds(inactivity_timeout_seconds, "inactivity_timeout_seconds")
    _require_positive_seconds(configuring_timeout_seconds, "configuring_timeout_seconds")
    _require_positive_seconds(creating_timeout_seconds, "creating_timeout_seconds")
    timestamp = _utc(now)
    initiator = Player(
        user_id=initiator_id,
        status=PlayerStatus.JOINED,
        joined_at=timestamp,
    )
    return Game(
        id=game_id,
        game_type=GameType.DUEL,
        initiator_id=initiator_id,
        max_players=2,
        invited_user_id=invited_user_id,
        created_at=timestamp,
        inactivity_timeout_seconds=inactivity_timeout_seconds,
        status=GameStatus.CREATING,
        configuring_timeout_seconds=configuring_timeout_seconds,
        creating_timeout_seconds=creating_timeout_seconds,
        players=(initiator,),
        last_activity_at=timestamp,
    )


def _replace_player(
    game: Game,
    user_id: int,
    **changes: Any,
) -> Game:
    found = False
    players: list[Player] = []
    for player in game.players:
        if player.user_id == user_id:
            players.append(replace(player, **changes))
            found = True
        else:
            players.append(player)
    if not found:
        raise DomainError("player is not part of the game")
    return replace(game, players=tuple(players))


def _replace_round(game: Game, round_id: str, new_round: Round) -> Game:
    rounds = tuple(new_round if round_.id == round_id else round_ for round_ in game.rounds)
    return replace(game, rounds=rounds)


def _mark_round_resolved(
    game: Game,
    round_id: str,
    now: datetime,
    outcome: RoundOutcome,
    winning_sign: Sign | None,
) -> Game:
    current = game.current_round
    if current is None or current.id != round_id:
        raise StaleAction("round is no longer current")
    resolved = replace(
        current,
        status=RoundStatus.RESOLVED,
        resolved_at=now,
        outcome=outcome,
        winning_sign=winning_sign,
    )
    return _replace_round(game, round_id, resolved)


def _start_next_round(
    game: Game,
    next_candidates: frozenset[int],
    now: datetime,
    next_round_id: str | None,
) -> Game:
    if next_round_id is None:
        raise DomainError("next_round_id is required when play continues")
    _require_text(next_round_id, "next_round_id")
    if any(round_.id == next_round_id for round_ in game.rounds):
        raise DomainError("next_round_id must be new for this game")
    if not next_candidates:
        raise DomainError("next round requires at least one candidate")
    current = game.current_round
    if current is None:
        raise DomainError("current round is missing")
    next_round = Round(
        id=next_round_id,
        number=current.number + 1,
        status=RoundStatus.PREPARING,
        participant_ids=next_candidates,
    )
    return replace(
        game,
        status=GameStatus.IN_PROGRESS,
        rounds=(*game.rounds, next_round),
        last_activity_at=now,
    )


def _finish(
    game: Game,
    now: datetime,
    *,
    outcome: RoundOutcome,
    winning_sign: Sign | None,
    result_user_id: int | None,
    result_kind: ResultKind | None,
    finish_reason: FinishReason,
) -> Game:
    updated = game
    current = updated.current_round
    if current is not None and current.status in (
        RoundStatus.PREPARING,
        RoundStatus.ACTIVE,
    ):
        updated = _mark_round_resolved(
            updated,
            current.id,
            now,
            outcome,
            winning_sign,
        )

    players = tuple(
        replace(player, status=PlayerStatus.NO_RESULT, result_at=now)
        if player.status is PlayerStatus.ACTIVE
        else player
        for player in updated.players
    )
    return replace(
        updated,
        status=GameStatus.FINISHED,
        players=players,
        result_user_id=result_user_id,
        result_kind=result_kind,
        finish_reason=finish_reason,
        finished_at=now,
        last_activity_at=now,
    )


def _terminate_without_result(
    game: Game,
    status: GameStatus,
    finish_reason: FinishReason,
    now: datetime,
) -> Game:
    updated = game
    current = updated.current_round
    if current is not None and current.status in (
        RoundStatus.PREPARING,
        RoundStatus.ACTIVE,
    ):
        cancelled = replace(
            current,
            status=RoundStatus.CANCELLED,
            resolved_at=now,
            outcome=None,
            winning_sign=None,
        )
        updated = _replace_round(updated, current.id, cancelled)

    players = tuple(
        replace(player, status=PlayerStatus.NO_RESULT, result_at=now)
        if player.status in (PlayerStatus.JOINED, PlayerStatus.ACTIVE)
        else player
        for player in updated.players
    )
    return replace(
        updated,
        status=status,
        players=players,
        result_user_id=None,
        result_kind=None,
        finish_reason=finish_reason,
        finished_at=now,
        last_activity_at=now,
    )
