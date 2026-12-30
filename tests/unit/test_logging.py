from __future__ import annotations

import json
import logging

from rps_bot.logging_config import JsonFormatter


def _record(message: str, *, exc_info: tuple | None = None) -> logging.LogRecord:
    return logging.LogRecord(
        name="rps_bot.test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg=message,
        args=(),
        exc_info=exc_info,
    )


def test_json_formatter_outputs_structured_fields() -> None:
    formatted = JsonFormatter().format(_record("hello"))
    payload = json.loads(formatted)

    assert payload["level"] == "ERROR"
    assert payload["logger"] == "rps_bot.test"
    assert payload["message"] == "hello"
    assert "timestamp" in payload


def test_json_formatter_redacts_message_and_traceback() -> None:
    token = "123456:TOP_SECRET_TOKEN"
    dsn = "postgresql://rps:db-password@localhost:5432/rps"
    formatter = JsonFormatter(secrets=(token, dsn, "db-password"))

    try:
        raise RuntimeError(f"failed with {dsn}")
    except RuntimeError:
        import sys

        formatted = formatter.format(_record(f"bot token {token}", exc_info=sys.exc_info()))

    assert token not in formatted
    assert dsn not in formatted
    assert "db-password" not in formatted
    payload = json.loads(formatted)
    assert "***" in payload["message"]
    assert "***" in payload["exception"]
