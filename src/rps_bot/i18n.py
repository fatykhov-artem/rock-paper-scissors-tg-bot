from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from aiogram.utils.i18n import I18n
from babel.dates import format_datetime
from babel.numbers import format_decimal

from rps_bot.language_codes import DEFAULT_LANGUAGE as DEFAULT_LANGUAGE
from rps_bot.language_codes import SUPPORTED_LANGUAGES as SUPPORTED_LANGUAGES

LOCALES_PATH = Path(__file__).resolve().parent / "locales"
LANGUAGE_METADATA: dict[str, tuple[str, str]] = {
    "en": ("🇬🇧", "English"),
    "ru": ("🇷🇺", "Русский"),
}

i18n = I18n(path=LOCALES_PATH, default_locale=DEFAULT_LANGUAGE, domain="messages")


def N_(message: str) -> str:
    """Mark a message id for extraction without translating it at import time."""
    return message


def normalize_language(value: str | None) -> str | None:
    if not value:
        return None
    normalized = value.strip().lower().replace("_", "-")
    if not normalized:
        return None
    language = normalized.split("-", maxsplit=1)[0]
    return language if language in SUPPORTED_LANGUAGES else None


def resolve_language(
    saved_language: str | None,
    telegram_language_code: str | None = None,
) -> str:
    if saved := normalize_language(saved_language):
        return saved
    if telegram := normalize_language(telegram_language_code):
        return telegram
    return DEFAULT_LANGUAGE


def current_language() -> str:
    return normalize_language(i18n.current_locale) or DEFAULT_LANGUAGE


@contextmanager
def use_language(language: str | None) -> Generator[None]:
    with i18n.use_locale(normalize_language(language) or DEFAULT_LANGUAGE):
        yield


def t(message: str, /, **params: object) -> str:
    translated = i18n.gettext(message)
    return translated.format(**params) if params else translated


def tn(singular: str, plural: str, count: int, /, **params: object) -> str:
    translated = i18n.gettext(singular, plural, count)
    return translated.format(n=count, count=count, **params)


def format_number(value: int | float) -> str:
    return format_decimal(value, locale=current_language())


def format_datetime_utc(value: datetime) -> str:
    return format_datetime(
        value.astimezone(UTC),
        format="yyyy-MM-dd'T'HH:mm:ss'Z'",
        locale=current_language(),
    )


def language_label(language: str) -> str:
    flag, native_name = LANGUAGE_METADATA[language]
    return f"{flag} {native_name}"
