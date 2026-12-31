from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Callable


class RateLimiter:
    """Fixed-key sliding-window limiter for creation and invalid requests."""

    def __init__(
        self,
        *,
        game_create_limit: int,
        game_create_window_seconds: float,
        invalid_request_limit: int,
        invalid_request_window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if game_create_limit < 1 or game_create_window_seconds <= 0:
            raise ValueError("game creation rate limit must be positive")
        if invalid_request_limit < 1 or invalid_request_window_seconds <= 0:
            raise ValueError("invalid request rate limit must be positive")
        self._limits = {
            "create": (game_create_limit, game_create_window_seconds),
            "invalid": (invalid_request_limit, invalid_request_window_seconds),
        }
        self._clock = clock
        self._events: dict[tuple[str, int, int], deque[float]] = defaultdict(deque)

    def allow(self, kind: str, *, chat_id: int, user_id: int) -> bool:
        limit, window = self._limits[kind]
        now = self._clock()
        events = self._events[(kind, chat_id, user_id)]
        cutoff = now - window
        while events and events[0] <= cutoff:
            events.popleft()
        if len(events) >= limit:
            return False
        events.append(now)
        return True
