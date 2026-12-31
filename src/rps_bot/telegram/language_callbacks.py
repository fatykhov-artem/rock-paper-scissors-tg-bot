from __future__ import annotations

from rps_bot.i18n import SUPPORTED_LANGUAGES, normalize_language

LANGUAGE_CALLBACK_PREFIX = "lang"
LANGUAGE_ACTION_ONBOARD = "onboard"
LANGUAGE_ACTION_MENU = "menu"


def encode_language_callback(action: str, language: str) -> str:
    normalized = normalize_language(language)
    if normalized is None:
        raise ValueError("unsupported language")
    if action not in {LANGUAGE_ACTION_ONBOARD, LANGUAGE_ACTION_MENU}:
        raise ValueError("unsupported language action")
    return f"{LANGUAGE_CALLBACK_PREFIX}:{action}:{normalized}"


def parse_language_callback(data: str | None) -> tuple[str, str] | None:
    if not data:
        return None
    parts = data.split(":")
    if len(parts) != 3 or parts[0] != LANGUAGE_CALLBACK_PREFIX:
        return None
    action, language = parts[1], parts[2]
    if action not in {LANGUAGE_ACTION_ONBOARD, LANGUAGE_ACTION_MENU}:
        return None
    if language not in SUPPORTED_LANGUAGES:
        return None
    return action, language
