from __future__ import annotations

import asyncio
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from rps_bot.i18n import (
    DEFAULT_LANGUAGE,
    LANGUAGE_METADATA,
    N_,
    current_language,
    format_datetime_utc,
    format_number,
    language_label,
    normalize_language,
    resolve_language,
    t,
    tn,
    use_language,
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("en", "en"),
        ("EN", "en"),
        ("en-US", "en"),
        ("ru_RU", "ru"),
        (" ru ", "ru"),
        ("de", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_language(value: str | None, expected: str | None) -> None:
    assert normalize_language(value) == expected


def test_resolve_language_prefers_saved_then_client_then_default() -> None:
    assert resolve_language("ru", "en") == "ru"
    assert resolve_language(None, "ru") == "ru"
    assert resolve_language("de", "ru-RU") == "ru"
    assert resolve_language(None, "de") == DEFAULT_LANGUAGE
    assert resolve_language(None, None) == DEFAULT_LANGUAGE


def test_default_language_is_english() -> None:
    assert DEFAULT_LANGUAGE == "en"
    assert current_language() == "en"
    assert t("One winner") == "One winner"


def test_russian_translation_and_html_are_preserved() -> None:
    with use_language("ru"):
        assert t("One winner") == "Один победитель"
        assert t("🎯 Your choice is accepted · {sign}", sign="✊") == "🎯 Твой выбор принят · ✊"
        assert set(LANGUAGE_METADATA) == {"en", "ru"}
        assert language_label("ru") == "🇷🇺 Русский"


def test_english_translation_formats_named_parameters() -> None:
    with use_language("en"):
        assert (
            t("🎯 Your choice is accepted · {sign}", sign="✌️") == "🎯 Your choice is accepted · ✌️"
        )


@pytest.mark.parametrize(
    ("count", "en", "ru"),
    [
        (1, "1 player", "1 игрок"),
        (2, "2 players", "2 игрока"),
        (5, "5 players", "5 игроков"),
        (11, "11 players", "11 игроков"),
        (20, "20 players", "20 игроков"),
        (21, "21 players", "21 игрок"),
        (22, "22 players", "22 игрока"),
    ],
)
def test_plural_forms_for_english_and_russian(count: int, en: str, ru: str) -> None:
    with use_language("en"):
        assert tn("{n} player", "{n} players", count) == en
    with use_language("ru"):
        assert tn("{n} player", "{n} players", count) == ru


def test_number_and_datetime_formatting_follow_locale() -> None:
    moment = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    with use_language("en"):
        assert format_number(1234.5) == "1,234.5"
        assert format_datetime_utc(moment) == "2026-01-02T03:04:05Z"
    with use_language("ru"):
        assert format_number(1234.5) == "1\u00a0234,5"
        assert format_datetime_utc(moment) == "2026-01-02T03:04:05Z"


def test_use_language_restores_previous_locale() -> None:
    with use_language("ru"):
        assert current_language() == "ru"
        with use_language("en"):
            assert current_language() == "en"
        assert current_language() == "ru"
    assert current_language() == "en"


async def test_concurrent_tasks_keep_independent_locales() -> None:
    async def translate(language: str) -> tuple[str, str]:
        with use_language(language):
            await asyncio.sleep(0.01)
            return language, t("One winner")

    results = dict(await asyncio.gather(translate("en"), translate("ru")))

    assert results == {"en": "One winner", "ru": "Один победитель"}


def test_n_returns_message_id_without_translation() -> None:
    with use_language("ru"):
        assert N_("One winner") == "One winner"


def test_translation_catalogs_pass_repository_check() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_i18n.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "Translation check passed" in result.stdout
