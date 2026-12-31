from __future__ import annotations

import logging
import re

import pytest

from rps_bot.i18n import use_language
from rps_bot.telegram.error_reporting import (
    ERROR_SPECS,
    create_incident,
    log_incident,
    render_debug_error,
    render_popup_error,
    render_user_error,
)


@pytest.fixture(autouse=True)
def _russian_locale():
    with use_language("ru"):
        yield


def test_error_id_format_is_unique() -> None:
    first = create_incident("UNEXPECTED")
    second = create_incident("UNEXPECTED")
    assert re.fullmatch(r"RPS-[A-Z2-9]{8}", first.error_id)
    assert first.error_id != second.error_id


def test_user_error_template_includes_context_only_when_known() -> None:
    incident = create_incident(
        "STATE_SAVE",
        action="submit_choice",
        game_code="A1B2",
        round_number=2,
        game_state="IN_PROGRESS",
        status="unknown",
        exception=TimeoutError("secret timeout text"),
    )

    html_text = render_user_error(incident)
    assert html_text == (
        "⚠️ <b>Не удалось подтвердить изменение</b>\n"
        "<i>Проверь состояние игры в карточке.</i>\n"
        "⋯⋯⋯⋯⋯⋯⋯⋯⋯⋯\n"
        "🎮 <code>#A1B2 · Раунд 2</code>\n"
        f"🔎 Код ошибки · <code>{incident.error_id}</code>"
    )
    assert "secret timeout text" not in html_text

    no_round = render_user_error(create_incident("GAME_LOAD", game_code="A1B2"))
    assert "🎮 <code>#A1B2</code>" in no_round
    assert "Раунд" not in no_round

    no_game = render_user_error(create_incident("UNEXPECTED"))
    assert "🎮" not in no_game
    assert "🔎 Код ошибки" in no_game


def test_popup_and_debug_templates_use_same_error_id() -> None:
    incident = create_incident(
        "STATE_SAVE",
        summary="Не удалось подтвердить ход",
        next_step="Проверь свой статус в карточке игры.",
        action="submit_choice",
        game_code="A1B2",
        round_number=2,
        game_state="IN_PROGRESS",
        status="unknown",
        exception=TimeoutError("secret timeout text"),
    )

    popup = render_popup_error(incident)
    assert popup == (
        "⚠️ Не удалось подтвердить ход\n"
        "Проверь свой статус в карточке игры.\n"
        f"🔎 {incident.error_id}"
    )
    assert "<b>" not in popup

    debug = render_debug_error(incident)
    assert debug.startswith("🐞 Ошибка · STATE_SAVE\nНе удалось подтвердить ход\n")
    assert "Действие · submit_choice" in debug
    assert "Игра · #A1B2" in debug
    assert "Раунд · 2" in debug
    assert "Состояние · IN_PROGRESS" in debug
    assert "Результат · неизвестен" in debug
    assert "Время UTC · " in debug
    assert f"Код ошибки · {incident.error_id}" in debug
    assert "secret timeout text" not in debug

    minimal = render_debug_error(create_incident("UNEXPECTED", status="failed"))
    assert "Действие" not in minimal
    assert "Игра" not in minimal
    assert "Раунд" not in minimal
    assert "Результат · ошибка" in minimal


def test_structured_log_links_error_id_and_redacts_exception_text(caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="rps_bot.test.errors")
    logger = logging.getLogger("rps_bot.test.errors")
    incident = create_incident(
        "STATE_SAVE",
        action="submit_choice",
        game_id="g_example",
        game_code="A1B2",
        round_id="r_example",
        round_number=2,
        game_state="IN_PROGRESS",
        status="unknown",
        exception=TimeoutError("secret timeout text"),
    )

    log_incident(logger, incident)

    error_record = next(
        record
        for record in caplog.records
        if getattr(record, "event_type", None) == "game.action_failed"
    )
    assert error_record.error_code == "STATE_SAVE"  # type: ignore[attr-defined]
    assert error_record.error_id == incident.error_id  # type: ignore[attr-defined]
    assert error_record.action == "submit_choice"  # type: ignore[attr-defined]
    assert error_record.game_id == "g_example"  # type: ignore[attr-defined]
    assert error_record.game_code == "A1B2"  # type: ignore[attr-defined]
    assert error_record.round_id == "r_example"  # type: ignore[attr-defined]
    assert error_record.round == 2  # type: ignore[attr-defined]
    assert error_record.game_state == "IN_PROGRESS"  # type: ignore[attr-defined]
    assert error_record.status == "unknown"  # type: ignore[attr-defined]
    assert error_record.exception_type == "TimeoutError"  # type: ignore[attr-defined]
    assert "secret timeout text" not in caplog.text
    debug_records = [
        record
        for record in caplog.records
        if getattr(record, "event_type", None) == "error_debug_view"
    ]
    assert debug_records
    debug_message = debug_records[0].getMessage()
    assert incident.error_id in debug_message
    assert debug_message.startswith("🐞 Error · STATE_SAVE")
    assert "Could not confirm the change" in debug_message
    assert "Ошибка" not in debug_message


def test_failure_catalog_covers_required_codes() -> None:
    assert set(ERROR_SPECS) == {
        "GAME_LOAD",
        "STATE_SAVE",
        "SURRENDER_DM",
        "REMATCH_LIMIT",
        "REMATCH_UNKNOWN",
        "REMATCH_SEND",
        "REMATCH_SAVE",
        "DETAILS_DM",
        "CARD_RENDER",
        "UNEXPECTED",
    }
    assert ERROR_SPECS["GAME_LOAD"].summary == "Could not load the game"
    assert ERROR_SPECS["DETAILS_DM"].next_step == (
        "Open a private chat with me, send /start, and repeat the request."
    )
    assert ERROR_SPECS["CARD_RENDER"].summary == "Could not display the game"
    assert ERROR_SPECS["UNEXPECTED"].summary == "Something went wrong"
