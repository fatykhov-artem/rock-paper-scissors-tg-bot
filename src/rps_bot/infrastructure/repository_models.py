from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from rps_bot.domain.enums import (
    FinishReason,
    GameMode,
    GameType,
    PlayerStatus,
    ResultKind,
)
from rps_bot.domain.models import Game, Player


class StorageError(RuntimeError):
    """Base storage-layer error."""


class GameNotFound(StorageError):
    """The requested game does not exist."""


class GameAlreadyExists(StorageError):
    """A game with the same primary key already exists."""


class InboxUpdateNotFound(StorageError):
    """The requested inbox update does not exist."""


class InboxUpdateAlreadyProcessed(StorageError):
    """The requested inbox update was already processed."""


class OutboxNotFound(StorageError):
    """The requested outbox item does not exist."""


class RepositoryConflict(StorageError):
    """The stored aggregate changed while the operation was running."""


@dataclass(frozen=True, slots=True)
class GameRecord:
    game: Game
    public_code: str
    chat_id: int
    version: int = 1
    thread_id: int | None = None
    message_id: int | None = None
    rematch_of: str | None = None
    display_names: Mapping[int, str] = field(default_factory=dict)
    rounds_count: int = 0
    invited_display_name: str | None = None


@dataclass(frozen=True, slots=True)
class OutboxMessage:
    kind: str
    payload: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TransitionResult:
    record: GameRecord
    changed: bool
    duplicate: bool = False
    outbox_id: int | None = None


@dataclass(frozen=True, slots=True)
class InboxItem:
    update_id: int
    payload: dict[str, Any]
    received_at: datetime
    processed_at: datetime | None
    status: str
    attempts: int


@dataclass(frozen=True, slots=True)
class OutboxItem:
    id: int
    game_id: str
    kind: str
    expected_version: int
    payload: dict[str, Any]
    status: str
    attempts: int
    next_attempt_at: datetime
    created_at: datetime


@dataclass(frozen=True, slots=True)
class GameReference:
    game_id: str
    public_code: str


@dataclass(frozen=True, slots=True)
class GameResult:
    game_id: str
    game_type: GameType
    mode: GameMode | None
    rounds_count: int
    result_user_id: int | None
    result_kind: ResultKind | None
    finish_reason: FinishReason | None
    started_at: datetime | None
    finished_at: datetime | None
    players: tuple[Player, ...]
    display_names: Mapping[int, str] = field(default_factory=dict)


def encode_payload(payload: Mapping[str, Any]) -> str:
    if not isinstance(payload, Mapping):
        raise StorageError("payload must be a JSON object")
    return json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":"))


def decode_payload(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        decoded = json.loads(value)
    elif isinstance(value, Mapping):
        decoded = dict(value)
    else:
        raise StorageError("stored payload is not a JSON object")
    if not isinstance(decoded, dict):
        raise StorageError("stored payload is not a JSON object")
    return decoded


def player_status(value: str) -> PlayerStatus:
    return PlayerStatus(value)
