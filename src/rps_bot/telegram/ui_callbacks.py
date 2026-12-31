from __future__ import annotations

from dataclasses import dataclass

UI_PREFIX = "ui"
UI_ACTION_NEW = "new"
UI_ACTION_HELP = "help"
UI_ACTION_RULES = "rules"


@dataclass(frozen=True, slots=True)
class UiCallback:
    action: str
    chat_id: int | None = None
    thread_id: int | None = None


def encode_ui_callback(
    action: str,
    *,
    chat_id: int | None = None,
    thread_id: int | None = None,
) -> str:
    if action not in {UI_ACTION_NEW, UI_ACTION_HELP, UI_ACTION_RULES}:
        raise ValueError("invalid ui callback action")
    parts = [UI_PREFIX, action]
    if chat_id is not None:
        parts.append(str(chat_id))
        if thread_id is not None:
            parts.append(str(thread_id))
    data = ":".join(parts)
    if len(data.encode("utf-8")) > 64:
        raise ValueError("ui callback data exceeds Telegram limit")
    return data


def parse_ui_callback(data: str | None) -> UiCallback | None:
    if not data or len(data.encode("utf-8")) > 64:
        return None
    parts = data.split(":")
    if len(parts) < 2 or parts[0] != UI_PREFIX:
        return None
    action = parts[1]
    if action not in {UI_ACTION_NEW, UI_ACTION_HELP, UI_ACTION_RULES}:
        return None
    if len(parts) == 2:
        return UiCallback(action=action)
    if len(parts) not in {3, 4}:
        return None
    chat_id = _parse_int(parts[2])
    if chat_id is None:
        return None
    thread_id = _parse_int(parts[3]) if len(parts) == 4 else None
    if len(parts) == 4 and thread_id is None:
        return None
    return UiCallback(action=action, chat_id=chat_id, thread_id=thread_id)


def _parse_int(value: str) -> int | None:
    try:
        return int(value)
    except ValueError:
        return None
