from __future__ import annotations

import html
import logging
import secrets
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

from rps_bot.application.update_context import current_update_context
from rps_bot.i18n import DEFAULT_LANGUAGE, N_, format_datetime_utc, t, use_language
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.observability import log_event
from rps_bot.telegram.texts import SEPARATOR

_ERROR_ID_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


@dataclass(frozen=True, slots=True)
class ErrorSpec:
    summary: str
    next_step: str


ERROR_SPECS: dict[str, ErrorSpec] = {
    "GAME_LOAD": ErrorSpec(
        N_("Could not load the game"),
        N_("Try opening it a bit later."),
    ),
    "STATE_SAVE": ErrorSpec(
        N_("Could not confirm the change"),
        N_("Check the game state in the card."),
    ),
    "SURRENDER_DM": ErrorSpec(
        N_("Could not send the confirmation"),
        N_("Open a private chat with me, send /start, and press “Surrender” again."),
    ),
    "REMATCH_LIMIT": ErrorSpec(
        N_("Telegram temporarily limited sending"),
        N_("Wait. If sending is not confirmed, the rematch will close without a result."),
    ),
    "REMATCH_UNKNOWN": ErrorSpec(
        N_("Card sending is not confirmed"),
        N_("Check the chat. Without confirmation, the rematch will close without a result."),
    ),
    "REMATCH_SEND": ErrorSpec(
        N_("Could not send the rematch card"),
        N_("Try again a bit later."),
    ),
    "REMATCH_SAVE": ErrorSpec(
        N_("Could not save the sent card"),
        N_("Do not use the new card. Return to the previous game results."),
    ),
    "DETAILS_DM": ErrorSpec(
        N_("Could not send the list"),
        N_("Open a private chat with me, send /start, and repeat the request."),
    ),
    "CARD_RENDER": ErrorSpec(
        N_("Could not display the game"),
        N_("Check the card a bit later."),
    ),
    "UNEXPECTED": ErrorSpec(
        N_("Something went wrong"),
        N_("Check the game state. If the error repeats, save its code."),
    ),
}

STATUS_LABELS = {
    "failed": N_("error"),
    "unknown": N_("unknown"),
    "pending": N_("pending"),
}


def new_error_id() -> str:
    token = "".join(secrets.choice(_ERROR_ID_ALPHABET) for _ in range(8))
    return f"RPS-{token}"


@dataclass(frozen=True, slots=True)
class ErrorIncident:
    error_code: str
    error_id: str
    summary: str
    next_step: str
    action: str | None = None
    game_id: str | None = None
    game_code: str | None = None
    round_id: str | None = None
    round_number: int | None = None
    game_state: str | None = None
    update_id: int | None = None
    status: str = "failed"
    duration_ms: int | None = None
    exception_type: str | None = None
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC).replace(microsecond=0))


def create_incident(
    error_code: str,
    *,
    summary: str | None = None,
    next_step: str | None = None,
    action: str | None = None,
    game_id: str | None = None,
    game_code: str | None = None,
    round_id: str | None = None,
    round_number: int | None = None,
    game_state: str | None = None,
    update_id: int | None = None,
    status: str = "failed",
    duration_ms: int | None = None,
    exception: BaseException | None = None,
) -> ErrorIncident:
    spec = ERROR_SPECS.get(error_code, ERROR_SPECS["UNEXPECTED"])
    context = current_update_context()
    resolved_update_id = update_id
    if resolved_update_id is None and context is not None:
        resolved_update_id = context.update_id
    resolved_duration = duration_ms
    if resolved_duration is None and context is not None and context.started_monotonic > 0:
        resolved_duration = max(0, int((time.monotonic() - context.started_monotonic) * 1000))
    return ErrorIncident(
        error_code=error_code,
        error_id=new_error_id(),
        summary=summary if summary is not None else spec.summary,
        next_step=next_step if next_step is not None else spec.next_step,
        action=action,
        game_id=game_id,
        game_code=game_code,
        round_id=round_id,
        round_number=round_number,
        game_state=game_state,
        update_id=resolved_update_id,
        status=status,
        duration_ms=resolved_duration,
        exception_type=type(exception).__name__ if exception is not None else None,
        timestamp=datetime.now(UTC).replace(microsecond=0),
    )


def incident_for_action(
    error_code: str,
    *,
    action: str,
    record: GameRecord | None = None,
    status: str = "failed",
    exception: BaseException | None = None,
    summary: str | None = None,
    next_step: str | None = None,
) -> ErrorIncident:
    game_id: str | None = None
    game_code: str | None = None
    round_id: str | None = None
    round_number: int | None = None
    game_state: str | None = None
    if record is not None:
        game = record.game
        game_id = game.id
        game_code = record.public_code
        game_state = getattr(game.status, "value", str(game.status))
        current_round = game.current_round
        if current_round is not None:
            round_id = current_round.id
            round_number = current_round.number
    return create_incident(
        error_code,
        summary=summary,
        next_step=next_step,
        action=action,
        game_id=game_id,
        game_code=game_code,
        round_id=round_id,
        round_number=round_number,
        game_state=game_state,
        status=status,
        exception=exception,
    )


def incident_for_card_render(
    record: GameRecord,
    *,
    action: str,
    status: str = "failed",
    exception: BaseException | None = None,
    summary: str | None = None,
    next_step: str | None = None,
) -> ErrorIncident:
    return incident_for_action(
        "CARD_RENDER",
        action=action,
        record=record,
        status=status,
        exception=exception,
        summary=summary,
        next_step=next_step,
    )


def render_user_error(
    incident: ErrorIncident,
    *,
    code: str | None = None,
    round_number: int | None = None,
) -> str:
    lines = [
        t(
            "⚠️ <b>{summary}</b>",
            summary=html.escape(t(incident.summary), quote=False),
        ),
        t(
            "<i>{next_step}</i>",
            next_step=html.escape(t(incident.next_step), quote=False),
        ),
        SEPARATOR,
    ]
    resolved_code = code if code is not None else incident.game_code
    resolved_round = round_number if round_number is not None else incident.round_number
    if resolved_code:
        escaped_code = html.escape(resolved_code, quote=False)
        if resolved_round is not None:
            lines.append(
                t(
                    "🎮 <code>#{code} · Round {round}</code>",
                    code=escaped_code,
                    round=resolved_round,
                )
            )
        else:
            lines.append(t("🎮 <code>#{code}</code>", code=escaped_code))
    lines.append(
        t(
            "🔎 Error code · <code>{error_id}</code>",
            error_id=incident.error_id,
        )
    )
    return "\n".join(lines)


def render_popup_error(incident: ErrorIncident) -> str:
    return t(
        "⚠️ {summary}\n{next_step}\n🔎 {error_id}",
        summary=t(incident.summary),
        next_step=t(incident.next_step),
        error_id=incident.error_id,
    )


def render_debug_error(incident: ErrorIncident) -> str:
    lines = [
        t("🐞 Error · {error_code}", error_code=incident.error_code),
        t(incident.summary),
        SEPARATOR,
    ]
    if incident.action:
        lines.append(t("Action · {action}", action=incident.action))
    if incident.game_code:
        lines.append(t("Game · #{code}", code=incident.game_code))
    if incident.round_number is not None:
        lines.append(t("Round · {round}", round=incident.round_number))
    if incident.game_state:
        lines.append(t("State · {state}", state=incident.game_state))
    lines.append(
        t(
            "Result · {result}",
            result=t(STATUS_LABELS.get(incident.status, incident.status)),
        )
    )
    lines.append(t("UTC time · {time}", time=format_datetime_utc(incident.timestamp)))
    lines.append(t("Error code · {error_id}", error_id=incident.error_id))
    return "\n".join(lines)


def log_incident(
    logger: logging.Logger,
    incident: ErrorIncident,
    *,
    level: int = logging.ERROR,
    event_type: str = "game.action_failed",
    extra_fields: dict[str, object] | None = None,
) -> None:
    fields: dict[str, object] = {
        "error_code": incident.error_code,
        "error_id": incident.error_id,
    }
    optional_fields = {
        "action": incident.action,
        "game_id": incident.game_id,
        "game_code": incident.game_code,
        "round_id": incident.round_id,
        "round": incident.round_number,
        "game_state": incident.game_state,
        "update_id": incident.update_id,
        "status": incident.status,
        "duration_ms": incident.duration_ms,
        "exception_type": incident.exception_type,
    }
    fields.update({key: value for key, value in optional_fields.items() if value is not None})
    if extra_fields:
        fields.update({key: value for key, value in extra_fields.items() if value is not None})
    log_event(
        logger,
        level,
        event_type,
        f"{incident.error_code} {incident.error_id}",
        **fields,
    )
    if logger.isEnabledFor(logging.DEBUG):
        with use_language(DEFAULT_LANGUAGE):
            debug_view = render_debug_error(incident)
        logger.debug(
            "%s",
            debug_view,
            extra={
                "event_type": "error_debug_view",
                "error_id": incident.error_id,
            },
        )


def with_status(incident: ErrorIncident, status: str) -> ErrorIncident:
    return replace(incident, status=status)
