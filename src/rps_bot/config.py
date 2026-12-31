from __future__ import annotations

import re
from typing import Literal, Self
from urllib.parse import quote, unquote, urlsplit

from pydantic import SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
UpdateMode = Literal["polling", "webhook"]

_WEBHOOK_SECRET_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,256}$")
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class ConfigurationError(RuntimeError):
    """Raised when environment configuration is invalid or incomplete."""


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        frozen=True,
    )

    database_url: SecretStr
    log_level: LogLevel = "INFO"

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        database_url = value.get_secret_value().strip()
        try:
            parsed = urlsplit(database_url)
            _ = parsed.port
        except ValueError:
            raise ValueError("DATABASE_URL must be a valid PostgreSQL URL") from None
        if parsed.scheme not in {"postgresql", "postgres"}:
            raise ValueError("DATABASE_URL must use the postgresql scheme")
        if not parsed.hostname or not parsed.path.lstrip("/"):
            raise ValueError("DATABASE_URL must contain a host and database name")
        return SecretStr(database_url)

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @property
    def secret_values(self) -> tuple[str, ...]:
        database_url = self.database_url.get_secret_value()
        values = [database_url]
        parsed = urlsplit(database_url)
        if parsed.password:
            password = unquote(parsed.password)
            values.extend([password, quote(password, safe="")])
        return tuple(dict.fromkeys(value for value in values if value))


class Settings(DatabaseSettings):
    bot_token: SecretStr
    telegram_update_mode: UpdateMode = "polling"
    polling_timeout_seconds: int = 20
    polling_limit: int = 100
    webhook_public_url: str | None = None
    webhook_path: str = "/telegram/webhook"
    webhook_host: str = "0.0.0.0"
    webhook_port: int = 8080
    webhook_secret_token: SecretStr | None = None
    webhook_replace_existing: bool = False
    db_pool_min_size: int = 1
    db_pool_max_size: int = 10
    max_game_players: int = 20
    unlimited_game_idle_timeout_seconds: int = 86400
    game_worker_interval_seconds: float = 1.0
    creating_card_timeout_seconds: int = 60
    game_create_rate_limit_count: int = 5
    game_create_rate_limit_window_seconds: int = 60
    invalid_request_rate_limit_count: int = 10
    invalid_request_rate_limit_window_seconds: int = 60
    polling_error_backoff_seconds: float = 5.0
    inbox_retry_delay_seconds: float = 5.0
    inbox_max_attempts: int = 5
    inbox_retention_seconds: int = 86400
    outbox_max_backoff_seconds: int = 60

    @field_validator("bot_token")
    @classmethod
    def validate_bot_token(cls, value: SecretStr) -> SecretStr:
        token = value.get_secret_value().strip()
        prefix, separator, secret = token.partition(":")
        if not separator or not prefix.isdigit() or not secret:
            raise ValueError("BOT_TOKEN must be a Telegram bot token")
        return SecretStr(token)

    @field_validator("telegram_update_mode", mode="before")
    @classmethod
    def normalize_update_mode(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("polling_timeout_seconds")
    @classmethod
    def validate_polling_timeout(cls, value: int) -> int:
        if value < 1:
            raise ValueError("POLLING_TIMEOUT_SECONDS must be positive")
        return value

    @field_validator("polling_limit")
    @classmethod
    def validate_polling_limit(cls, value: int) -> int:
        if value < 1 or value > 100:
            raise ValueError("POLLING_LIMIT must be between 1 and 100")
        return value

    @field_validator("webhook_public_url")
    @classmethod
    def validate_webhook_public_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        url = value.strip()
        if not url:
            return None
        try:
            parsed = urlsplit(url)
            _ = parsed.port
        except ValueError:
            raise ValueError("WEBHOOK_PUBLIC_URL must be a valid URL") from None
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("WEBHOOK_PUBLIC_URL must use http or https")
        if not parsed.hostname:
            raise ValueError("WEBHOOK_PUBLIC_URL must contain a host")
        if parsed.query or parsed.fragment:
            raise ValueError("WEBHOOK_PUBLIC_URL must not contain query or fragment")
        if parsed.scheme != "https" and parsed.hostname not in _LOCAL_HOSTS:
            raise ValueError("WEBHOOK_PUBLIC_URL must use https outside localhost")
        return url.rstrip("/")

    @field_validator("webhook_path")
    @classmethod
    def validate_webhook_path(cls, value: str) -> str:
        path = value.strip()
        if (
            not path.startswith("/")
            or path == "/"
            or "?" in path
            or "#" in path
            or any(character.isspace() for character in path)
        ):
            raise ValueError("WEBHOOK_PATH must be an absolute path starting with /")
        return path

    @field_validator("webhook_host")
    @classmethod
    def validate_webhook_host(cls, value: str) -> str:
        host = value.strip()
        if not host:
            raise ValueError("WEBHOOK_HOST must not be empty")
        return host

    @field_validator("webhook_port")
    @classmethod
    def validate_webhook_port(cls, value: int) -> int:
        if value < 1 or value > 65535:
            raise ValueError("WEBHOOK_PORT must be between 1 and 65535")
        return value

    @field_validator("webhook_secret_token")
    @classmethod
    def validate_webhook_secret_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        token = value.get_secret_value().strip()
        if not token:
            return None
        if not _WEBHOOK_SECRET_PATTERN.fullmatch(token):
            raise ValueError("WEBHOOK_SECRET_TOKEN must contain 1-256 letters, digits, _ or -")
        return SecretStr(token)

    @field_validator("db_pool_min_size", "db_pool_max_size")
    @classmethod
    def validate_pool_size(cls, value: int) -> int:
        if value < 1:
            raise ValueError("Database pool sizes must be positive")
        return value

    @field_validator("max_game_players")
    @classmethod
    def validate_max_game_players(cls, value: int) -> int:
        if value < 2:
            raise ValueError("MAX_GAME_PLAYERS must be at least two")
        return value

    @field_validator("unlimited_game_idle_timeout_seconds")
    @classmethod
    def validate_unlimited_idle_timeout(cls, value: int) -> int:
        if value < 1:
            raise ValueError("UNLIMITED_GAME_IDLE_TIMEOUT_SECONDS must be positive")
        return value

    @field_validator("game_worker_interval_seconds")
    @classmethod
    def validate_game_worker_interval(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("GAME_WORKER_INTERVAL_SECONDS must be positive")
        return value

    @field_validator("creating_card_timeout_seconds", "inbox_retention_seconds")
    @classmethod
    def validate_positive_seconds(cls, value: int) -> int:
        if value < 1:
            raise ValueError("Timeout and retention settings must be positive")
        return value

    @field_validator(
        "game_create_rate_limit_count",
        "game_create_rate_limit_window_seconds",
        "invalid_request_rate_limit_count",
        "invalid_request_rate_limit_window_seconds",
        "inbox_max_attempts",
        "outbox_max_backoff_seconds",
    )
    @classmethod
    def validate_positive_limits(cls, value: int) -> int:
        if value < 1:
            raise ValueError("Rate limit, attempt, and backoff settings must be positive")
        return value

    @field_validator(
        "polling_error_backoff_seconds",
        "inbox_retry_delay_seconds",
    )
    @classmethod
    def validate_positive_backoff(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("Backoff settings must be positive")
        return value

    @model_validator(mode="after")
    def validate_pool_bounds(self) -> Self:
        if self.db_pool_min_size > self.db_pool_max_size:
            raise ValueError("DB_POOL_MIN_SIZE must not exceed DB_POOL_MAX_SIZE")
        return self

    @model_validator(mode="after")
    def validate_transport_settings(self) -> Self:
        if self.telegram_update_mode == "webhook":
            missing: list[str] = []
            if self.webhook_public_url is None:
                missing.append("WEBHOOK_PUBLIC_URL")
            if self.webhook_secret_token is None:
                missing.append("WEBHOOK_SECRET_TOKEN")
            if missing:
                raise ValueError(f"{', '.join(missing)} required when TELEGRAM_UPDATE_MODE=webhook")
        return self

    @property
    def webhook_url(self) -> str:
        if self.webhook_public_url is None:
            return ""
        return f"{self.webhook_public_url.rstrip('/')}{self.webhook_path}"

    @property
    def secret_values(self) -> tuple[str, ...]:
        values = [self.bot_token.get_secret_value(), *super().secret_values]
        if self.webhook_secret_token is not None:
            values.append(self.webhook_secret_token.get_secret_value())
        return tuple(dict.fromkeys(value for value in values if value))


def _configuration_error(exc: ValidationError) -> ConfigurationError:
    fields: set[str] = set()
    for error in exc.errors():
        if error["loc"]:
            fields.add(str(error["loc"][0]))
            continue
        message = str(error.get("msg", ""))
        referenced = re.findall(r"\b[A-Z][A-Z0-9_]{3,}\b", message)
        if referenced:
            fields.update(name.lower() for name in referenced)
        else:
            fields.add("settings")
    return ConfigurationError(f"Invalid or missing settings: {', '.join(sorted(fields))}")


def load_database_settings() -> DatabaseSettings:
    try:
        return DatabaseSettings()
    except ValidationError as exc:
        raise _configuration_error(exc) from None


def load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        raise _configuration_error(exc) from None
