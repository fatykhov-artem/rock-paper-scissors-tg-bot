from __future__ import annotations

from dataclasses import dataclass

CALLBACK_PREFIX = "g"
MAX_CALLBACK_BYTES = 64

ACTION_MODE = "mode"
ACTION_TIME = "time"
ACTION_CREATE = "create"
ACTION_JOIN = "join"
ACTION_LEAVE = "leave"
ACTION_START = "start"
ACTION_CANCEL = "cancel"
ACTION_ACCEPT = "ac"
ACTION_DECLINE = "dc"
ACTION_REMATCH = "rm"
ACTION_VOTE = "v"
ACTION_SURRENDER = "s"
ACTION_STOP = "x"
ACTION_SURRENDER_CONFIRM = "sc"
ACTION_SURRENDER_CANCEL = "sx"
ACTION_SCREEN = "scr"
ACTION_DETAILS = "det"
ACTION_DETAILS_CLOSE = "cl"

VALUE_WIN = "win"
VALUE_LOSE = "lose"
VALUE_TIMEOUT_30 = "30"
VALUE_TIMEOUT_60 = "60"
VALUE_TIMEOUT_UNLIMITED = "unlimited"


@dataclass(frozen=True, slots=True)
class GameCallback:
    action: str
    game_id: str
    value: str | None = None


def encode_game_callback(
    action: str,
    game_id: str,
    value: str | None = None,
) -> str:
    if not action or not game_id or ":" in action or ":" in game_id:
        raise ValueError("invalid game callback parts")
    if value is not None and (not value or ":" in value):
        raise ValueError("invalid game callback value")
    parts = [CALLBACK_PREFIX, action]
    if value is not None:
        parts.append(value)
    parts.append(game_id)
    data = ":".join(parts)
    if len(data.encode("utf-8")) > MAX_CALLBACK_BYTES:
        raise ValueError("game callback data exceeds Telegram limit")
    return data


def parse_game_callback(data: str | None) -> GameCallback | None:
    if not data or len(data.encode("utf-8")) > MAX_CALLBACK_BYTES:
        return None
    parts = data.split(":")
    if len(parts) not in {3, 4} or parts[0] != CALLBACK_PREFIX:
        return None
    if len(parts) == 3:
        action, game_id = parts[1], parts[2]
        value = None
    else:
        action, value, game_id = parts[1], parts[2], parts[3]
    if not action or not game_id or (value is not None and not value):
        return None
    return GameCallback(action=action, game_id=game_id, value=value)
