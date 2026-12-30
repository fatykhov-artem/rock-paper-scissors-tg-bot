from __future__ import annotations

from typing import Literal, Self
from urllib.parse import quote, unquote, urlsplit

from pydantic import SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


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
    polling_timeout_seconds: int = 20
    db_pool_min_size: int = 1
    db_pool_max_size: int = 10

    @field_validator("bot_token")
    @classmethod
    def validate_bot_token(cls, value: SecretStr) -> SecretStr:
        token = value.get_secret_value().strip()
        prefix, separator, secret = token.partition(":")
        if not separator or not prefix.isdigit() or not secret:
            raise ValueError("BOT_TOKEN must be a Telegram bot token")
        return SecretStr(token)

    @field_validator("polling_timeout_seconds")
    @classmethod
    def validate_polling_timeout(cls, value: int) -> int:
        if value < 1:
            raise ValueError("POLLING_TIMEOUT_SECONDS must be positive")
        return value

    @field_validator("db_pool_min_size", "db_pool_max_size")
    @classmethod
    def validate_pool_size(cls, value: int) -> int:
        if value < 1:
            raise ValueError("Database pool sizes must be positive")
        return value

    @model_validator(mode="after")
    def validate_pool_bounds(self) -> Self:
        if self.db_pool_min_size > self.db_pool_max_size:
            raise ValueError("DB_POOL_MIN_SIZE must not exceed DB_POOL_MAX_SIZE")
        return self

    @property
    def secret_values(self) -> tuple[str, ...]:
        values = (self.bot_token.get_secret_value(), *super().secret_values)
        return tuple(dict.fromkeys(value for value in values if value))


def _configuration_error(exc: ValidationError) -> ConfigurationError:
    fields = sorted(
        {str(error["loc"][0]) if error["loc"] else "settings" for error in exc.errors()}
    )
    return ConfigurationError(f"Invalid or missing settings: {', '.join(fields)}")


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
