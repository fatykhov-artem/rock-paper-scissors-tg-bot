from __future__ import annotations

from rps_bot.observability import MetricsRegistry
from rps_bot.telegram.rate_limits import RateLimiter


def test_metrics_registry_tracks_counters_gauges_and_histograms() -> None:
    metrics = MetricsRegistry()
    metrics.increment("updates_processed_total")
    metrics.increment("updates_processed_total", 2)
    metrics.set_gauge("games_in_progress", 3)
    metrics.observe("duration_seconds", 1.0)
    metrics.observe("duration_seconds", 3.0)

    snapshot = metrics.snapshot()
    assert snapshot["counters"] == {"updates_processed_total": 3.0}
    assert snapshot["gauges"] == {"games_in_progress": 3.0}
    histogram = snapshot["histograms"]["duration_seconds"]
    assert histogram["count"] == 2
    assert histogram["sum"] == 4.0
    assert histogram["average"] == 2.0
    assert histogram["min"] == 1.0
    assert histogram["max"] == 3.0


def test_rate_limiter_uses_window_and_independent_keys() -> None:
    now = 0.0

    def clock() -> float:
        return now

    limiter = RateLimiter(
        game_create_limit=2,
        game_create_window_seconds=60,
        invalid_request_limit=1,
        invalid_request_window_seconds=60,
        clock=clock,
    )
    assert limiter.allow("create", chat_id=1, user_id=1) is True
    assert limiter.allow("create", chat_id=1, user_id=1) is True
    assert limiter.allow("create", chat_id=1, user_id=1) is False
    assert limiter.allow("create", chat_id=1, user_id=2) is True
    assert limiter.allow("create", chat_id=2, user_id=1) is True
    assert limiter.allow("invalid", chat_id=1, user_id=1) is True
    assert limiter.allow("invalid", chat_id=1, user_id=1) is False

    now = 61.0
    assert limiter.allow("create", chat_id=1, user_id=1) is True
    assert limiter.allow("invalid", chat_id=1, user_id=1) is True


def test_rate_limiter_rejects_invalid_configuration() -> None:
    for kwargs in (
        {
            "game_create_limit": 0,
            "game_create_window_seconds": 60,
            "invalid_request_limit": 1,
            "invalid_request_window_seconds": 60,
        },
        {
            "game_create_limit": 1,
            "game_create_window_seconds": 0,
            "invalid_request_limit": 1,
            "invalid_request_window_seconds": 60,
        },
        {
            "game_create_limit": 1,
            "game_create_window_seconds": 60,
            "invalid_request_limit": 0,
            "invalid_request_window_seconds": 60,
        },
        {
            "game_create_limit": 1,
            "game_create_window_seconds": 60,
            "invalid_request_limit": 1,
            "invalid_request_window_seconds": 0,
        },
    ):
        try:
            RateLimiter(**kwargs)  # type: ignore[arg-type]
        except ValueError:
            continue
        raise AssertionError(f"expected ValueError for {kwargs}")
