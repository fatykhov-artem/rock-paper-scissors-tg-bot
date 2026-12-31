from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any


class MetricsRegistry:
    """Small bounded in-process metrics registry exposed through structured logs."""

    def __init__(self) -> None:
        self._counters: dict[str, float] = defaultdict(float)
        self._gauges: dict[str, float] = {}
        self._histograms: dict[str, list[float | int]] = {}

    def increment(self, name: str, amount: float = 1.0) -> None:
        self._counters[name] += amount

    def set_gauge(self, name: str, value: float) -> None:
        self._gauges[name] = float(value)

    def observe(self, name: str, value: float) -> None:
        observed = float(value)
        current = self._histograms.get(name)
        if current is None:
            self._histograms[name] = [1, observed, observed, observed]
            return
        current[0] = int(current[0]) + 1
        current[1] = float(current[1]) + observed
        current[2] = min(float(current[2]), observed)
        current[3] = max(float(current[3]), observed)

    def snapshot(self) -> dict[str, Any]:
        histograms: dict[str, dict[str, float | int | None]] = {}
        for name, summary in self._histograms.items():
            count = int(summary[0])
            total = float(summary[1])
            histograms[name] = {
                "count": count,
                "sum": total,
                "average": total / count if count else 0.0,
                "min": float(summary[2]),
                "max": float(summary[3]),
            }
        return {
            "counters": dict(self._counters),
            "gauges": dict(self._gauges),
            "histograms": histograms,
        }


def log_event(
    logger: logging.Logger,
    level: int,
    event_type: str,
    message: str,
    **fields: Any,
) -> None:
    logger.log(level, message, extra={"event_type": event_type, **fields})


def error_code(exc: BaseException) -> str:
    return type(exc).__name__
