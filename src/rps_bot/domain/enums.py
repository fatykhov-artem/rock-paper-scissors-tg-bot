"""Domain enumerations for the Rock Paper Scissors game."""

from __future__ import annotations

from enum import StrEnum


class GameType(StrEnum):
    GROUP = "group"
    DUEL = "duel"


class GameMode(StrEnum):
    WIN = "win"
    LOSE = "lose"


class GameStatus(StrEnum):
    CREATING = "creating"
    CONFIGURING = "configuring"
    LOBBY = "lobby"
    DUEL_PENDING = "duel_pending"
    IN_PROGRESS = "in_progress"
    FINISHED = "finished"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class RoundStatus(StrEnum):
    PREPARING = "preparing"
    ACTIVE = "active"
    RESOLVED = "resolved"
    CANCELLED = "cancelled"


class Sign(StrEnum):
    ROCK = "rock"
    PAPER = "paper"
    SCISSORS = "scissors"


class PlayerStatus(StrEnum):
    JOINED = "joined"
    ACTIVE = "active"
    ELIMINATED = "eliminated"
    FORFEIT = "forfeit"
    WINNER = "winner"
    LOSER = "loser"
    NO_RESULT = "no_result"


class ForfeitReason(StrEnum):
    SURRENDER = "surrender"
    TIMEOUT = "timeout"


class ResultKind(StrEnum):
    NORMAL = "normal"
    TECHNICAL = "technical"


class FinishReason(StrEnum):
    NORMAL = "normal"
    TECHNICAL = "technical"
    NO_ELIGIBLE_PLAYERS = "no_eligible_players"
    NO_PRIMARY_RESULT = "no_primary_result"
    CANCELLED_BY_INITIATOR = "cancelled_by_initiator"
    INVITATION_WITHDRAWN = "invitation_withdrawn"
    STOPPED_BY_INITIATOR = "stopped_by_initiator"
    INACTIVITY = "inactivity"
    SYSTEM_FAILURE = "system_failure"


class RoundOutcome(StrEnum):
    DRAW = "draw"
    DECIDED = "decided"
    TECHNICAL = "technical"
    NO_RESULT = "no_result"
