from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import datetime


@dataclass
class UpdateContext:
    update_id: int
    received_at: datetime | None = None
    started_monotonic: float = 0.0
    failure: BaseException | None = None
    inbox_consumed: bool = False

    def consume_inbox_update_id(self) -> int | None:
        if self.inbox_consumed:
            return None
        self.inbox_consumed = True
        return self.update_id


_current_update: ContextVar[UpdateContext | None] = ContextVar(
    "current_update_context",
    default=None,
)


def current_update_context() -> UpdateContext | None:
    return _current_update.get()


def set_current_update_context(context: UpdateContext) -> Token[UpdateContext | None]:
    return _current_update.set(context)


def reset_current_update_context(token: Token[UpdateContext | None]) -> None:
    _current_update.reset(token)


def consume_inbox_update_id() -> int | None:
    context = current_update_context()
    if context is None:
        return None
    return context.consume_inbox_update_id()
