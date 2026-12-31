from __future__ import annotations

import pytest
from pydantic import ValidationError

from rps_bot.config import (
    ConfigurationError,
    Settings,
    load_database_settings,
    load_settings,
)


def test_settings_loads_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.setenv("DATABASE_URL", "postgresql://rps:secret@localhost:5432/rps")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("POLLING_TIMEOUT_SECONDS", "15")
    monkeypatch.setenv("DB_POOL_MIN_SIZE", "2")
    monkeypatch.setenv("DB_POOL_MAX_SIZE", "4")

    settings = Settings(_env_file=None)

    assert settings.bot_token.get_secret_value() == "123456:TEST_TOKEN"
    assert settings.database_url.get_secret_value() == (
        "postgresql://rps:secret@localhost:5432/rps"
    )
    assert settings.log_level == "DEBUG"
    assert settings.polling_timeout_seconds == 15
    assert settings.db_pool_min_size == 2
    assert settings.db_pool_max_size == 4


def test_load_settings_reads_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    for name in (
        "BOT_TOKEN",
        "DATABASE_URL",
        "LOG_LEVEL",
        "POLLING_TIMEOUT_SECONDS",
        "DB_POOL_MIN_SIZE",
        "DB_POOL_MAX_SIZE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        "BOT_TOKEN=123456:DOTENV_TOKEN\nDATABASE_URL=postgresql://rps:secret@localhost:5432/rps\n",
        encoding="utf-8",
    )

    settings = load_settings()

    assert settings.bot_token.get_secret_value() == "123456:DOTENV_TOKEN"
    assert settings.log_level == "INFO"


def test_load_database_settings_does_not_require_bot_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://rps:secret@localhost:5432/rps")
    monkeypatch.setenv("LOG_LEVEL", "WARNING")

    settings = load_database_settings()

    assert settings.database_url.get_secret_value() == (
        "postgresql://rps:secret@localhost:5432/rps"
    )
    assert settings.log_level == "WARNING"


def test_settings_secret_values_include_decoded_and_encoded_password() -> None:
    settings = Settings(
        _env_file=None,
        bot_token="123456:TEST_TOKEN",
        database_url="postgresql://rps:p%40ss-word@localhost:5432/rps",
    )

    assert "p@ss-word" in settings.secret_values
    assert "p%40ss-word" in settings.secret_values


def test_settings_uses_documented_defaults() -> None:
    settings = Settings(
        _env_file=None,
        bot_token="123456:TEST_TOKEN",
        database_url="postgresql://rps:secret@localhost:5432/rps",
    )

    assert settings.log_level == "INFO"
    assert settings.polling_timeout_seconds == 20
    assert settings.db_pool_min_size == 1
    assert settings.db_pool_max_size == 10
    assert settings.max_game_players == 20
    assert settings.unlimited_game_idle_timeout_seconds == 86400
    assert settings.game_worker_interval_seconds == 1.0
    assert settings.creating_card_timeout_seconds == 60
    assert settings.game_create_rate_limit_count == 5
    assert settings.game_create_rate_limit_window_seconds == 60
    assert settings.invalid_request_rate_limit_count == 10
    assert settings.invalid_request_rate_limit_window_seconds == 60
    assert settings.polling_error_backoff_seconds == 5.0
    assert settings.inbox_retry_delay_seconds == 5.0
    assert settings.inbox_max_attempts == 5
    assert settings.inbox_retention_seconds == 86400
    assert settings.outbox_max_backoff_seconds == 60


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("bot_token", ""),
        ("bot_token", "not-a-token"),
        ("database_url", "sqlite:///tmp/test.db"),
        ("database_url", "postgresql://localhost"),
        ("log_level", "VERBOSE"),
        ("polling_timeout_seconds", "0"),
        ("db_pool_min_size", "0"),
        ("db_pool_max_size", "0"),
        ("max_game_players", "1"),
        ("unlimited_game_idle_timeout_seconds", "0"),
        ("game_worker_interval_seconds", "0"),
        ("creating_card_timeout_seconds", "0"),
        ("game_create_rate_limit_count", "0"),
        ("game_create_rate_limit_window_seconds", "0"),
        ("invalid_request_rate_limit_count", "0"),
        ("invalid_request_rate_limit_window_seconds", "0"),
        ("polling_error_backoff_seconds", "0"),
        ("inbox_retry_delay_seconds", "0"),
        ("inbox_max_attempts", "0"),
        ("inbox_retention_seconds", "0"),
        ("outbox_max_backoff_seconds", "0"),
    ],
)
def test_settings_rejects_invalid_values(field: str, value: str) -> None:
    values: dict[str, object] = {
        "bot_token": "123456:TEST_TOKEN",
        "database_url": "postgresql://rps:secret@localhost:5432/rps",
    }
    values[field] = value

    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


def test_settings_loads_operational_reliability_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.setenv("DATABASE_URL", "postgresql://rps:secret@localhost:5432/rps")
    monkeypatch.setenv("CREATING_CARD_TIMEOUT_SECONDS", "30")
    monkeypatch.setenv("GAME_CREATE_RATE_LIMIT_COUNT", "7")
    monkeypatch.setenv("GAME_CREATE_RATE_LIMIT_WINDOW_SECONDS", "120")
    monkeypatch.setenv("INVALID_REQUEST_RATE_LIMIT_COUNT", "12")
    monkeypatch.setenv("INVALID_REQUEST_RATE_LIMIT_WINDOW_SECONDS", "90")
    monkeypatch.setenv("POLLING_ERROR_BACKOFF_SECONDS", "2.5")
    monkeypatch.setenv("INBOX_RETRY_DELAY_SECONDS", "1.5")
    monkeypatch.setenv("INBOX_MAX_ATTEMPTS", "4")
    monkeypatch.setenv("INBOX_RETENTION_SECONDS", "3600")
    monkeypatch.setenv("OUTBOX_MAX_BACKOFF_SECONDS", "45")

    settings = Settings(_env_file=None)

    assert settings.creating_card_timeout_seconds == 30
    assert settings.game_create_rate_limit_count == 7
    assert settings.game_create_rate_limit_window_seconds == 120
    assert settings.invalid_request_rate_limit_count == 12
    assert settings.invalid_request_rate_limit_window_seconds == 90
    assert settings.polling_error_backoff_seconds == 2.5
    assert settings.inbox_retry_delay_seconds == 1.5
    assert settings.inbox_max_attempts == 4
    assert settings.inbox_retention_seconds == 3600
    assert settings.outbox_max_backoff_seconds == 45


def test_settings_rejects_inverted_pool_bounds() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            bot_token="123456:TEST_TOKEN",
            database_url="postgresql://rps:secret@localhost:5432/rps",
            db_pool_min_size=5,
            db_pool_max_size=2,
        )


def test_settings_repr_hides_secrets() -> None:
    settings = Settings(
        _env_file=None,
        bot_token="123456:TEST_TOKEN",
        database_url="postgresql://rps:top-secret@localhost:5432/rps",
    )

    rendered = repr(settings)

    assert "123456:TEST_TOKEN" not in rendered
    assert "top-secret" not in rendered


def test_load_settings_reports_only_field_names(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.setenv("DATABASE_URL", "postgresql://rps:top-secret@localhost")
    monkeypatch.delenv("LOG_LEVEL", raising=False)

    with pytest.raises(ConfigurationError) as error:
        load_settings()

    message = str(error.value)
    assert "database_url" in message
    assert "top-secret" not in message


def test_transport_defaults_to_polling() -> None:
    settings = Settings(
        _env_file=None,
        bot_token="123456:TEST_TOKEN",
        database_url="postgresql://rps:secret@localhost:5432/rps",
    )

    assert settings.telegram_update_mode == "polling"
    assert settings.polling_limit == 100
    assert settings.webhook_public_url is None
    assert settings.webhook_secret_token is None
    assert settings.webhook_path == "/telegram/webhook"
    assert settings.webhook_host == "0.0.0.0"
    assert settings.webhook_port == 8080
    assert settings.webhook_replace_existing is False


def test_webhook_settings_validate_and_build_public_url() -> None:
    settings = Settings(
        _env_file=None,
        bot_token="123456:TEST_TOKEN",
        database_url="postgresql://rps:secret@localhost:5432/rps",
        telegram_update_mode="WEBHOOK",
        webhook_public_url="https://bot.example.test/prefix/",
        webhook_path="/telegram/webhook",
        webhook_host="127.0.0.1",
        webhook_port=9443,
        webhook_secret_token="super_secret-token_123",
    )

    assert settings.telegram_update_mode == "webhook"
    assert settings.webhook_public_url == "https://bot.example.test/prefix"
    assert settings.webhook_url == "https://bot.example.test/prefix/telegram/webhook"
    assert settings.webhook_host == "127.0.0.1"
    assert settings.webhook_port == 9443
    assert settings.secret_values.count("super_secret-token_123") == 1
    assert "super_secret-token_123" not in repr(settings)


def test_webhook_settings_allow_http_only_for_localhost() -> None:
    local = Settings(
        _env_file=None,
        bot_token="123456:TEST_TOKEN",
        database_url="postgresql://rps:secret@localhost:5432/rps",
        telegram_update_mode="webhook",
        webhook_public_url="http://localhost:8080",
        webhook_secret_token="local-secret",
    )
    assert local.webhook_url == "http://localhost:8080/telegram/webhook"

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            bot_token="123456:TEST_TOKEN",
            database_url="postgresql://rps:secret@localhost:5432/rps",
            telegram_update_mode="webhook",
            webhook_public_url="http://example.test",
            webhook_secret_token="local-secret",
        )


def test_webhook_mode_requires_public_url_and_secret() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            bot_token="123456:TEST_TOKEN",
            database_url="postgresql://rps:secret@localhost:5432/rps",
            telegram_update_mode="webhook",
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("telegram_update_mode", "long-polling"),
        ("polling_limit", "0"),
        ("polling_limit", "101"),
        ("webhook_public_url", "ftp://example.test/hook"),
        ("webhook_public_url", "https://example.test/hook?x=1"),
        ("webhook_path", "telegram/webhook"),
        ("webhook_path", "/"),
        ("webhook_path", "/hook?x=1"),
        ("webhook_port", "0"),
        ("webhook_port", "65536"),
        ("webhook_secret_token", "secret with space"),
        ("webhook_secret_token", "x" * 257),
    ],
)
def test_transport_settings_reject_invalid_values(field: str, value: str) -> None:
    values: dict[str, object] = {
        "bot_token": "123456:TEST_TOKEN",
        "database_url": "postgresql://rps:secret@localhost:5432/rps",
    }
    values[field] = value
    if field in {"webhook_public_url", "webhook_path", "webhook_port", "webhook_secret_token"}:
        values["telegram_update_mode"] = "webhook"
        values.setdefault("webhook_public_url", "https://example.test")
        values.setdefault("webhook_secret_token", "secret-token")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


def test_load_settings_reports_missing_webhook_fields(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.setenv("DATABASE_URL", "postgresql://rps:secret@localhost:5432/rps")
    monkeypatch.setenv("TELEGRAM_UPDATE_MODE", "webhook")
    monkeypatch.delenv("WEBHOOK_PUBLIC_URL", raising=False)
    monkeypatch.delenv("WEBHOOK_SECRET_TOKEN", raising=False)

    with pytest.raises(ConfigurationError) as error:
        load_settings()

    message = str(error.value)
    assert "webhook_public_url" in message
    assert "webhook_secret_token" in message
    assert "secret" not in message.replace("webhook_secret_token", "")
