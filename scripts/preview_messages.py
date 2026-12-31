from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from aiogram.types import User

from rps_bot.domain.enums import (
    FinishReason,
    GameMode,
    GameType,
    ResultKind,
    Sign,
)
from rps_bot.domain.models import create_duel_game, create_group_game
from rps_bot.i18n import LANGUAGE_METADATA, N_, SUPPORTED_LANGUAGES, t, use_language
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.telegram import texts
from rps_bot.telegram.error_reporting import (
    ERROR_SPECS,
    create_incident,
    render_debug_error,
    render_popup_error,
    render_user_error,
)
from rps_bot.telegram.game_views import (
    render_details_page,
    render_game_card,
    surrender_confirmation_keyboard,
    surrender_confirmation_text,
)
from rps_bot.telegram.keyboards import (
    help_fallback_keyboard,
    help_group_keyboard,
    help_private_keyboard,
    language_menu_keyboard,
    language_selection_keyboard,
    ping_keyboard,
    rules_group_keyboard,
    rules_private_keyboard,
    start_group_keyboard,
    start_private_keyboard,
)
from rps_bot.telegram.messages import (
    build_help_text,
    build_ping_callback_text,
    build_ping_text,
    build_rules_text,
    build_start_group_text,
    build_start_private_text,
)

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "BOT_MESSAGES_V2_PREVIEW.md"
PREVIEW_BOT_USERNAME = "preview_bot"
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
SAMPLE_TEXT_ARGS: dict[str, tuple[object, ...]] = {
    "STOP_MULTIPLE": ("#A1B2, #C3D4", "A1B2"),
    "STOP_STOPPED": ("A1B2",),
}


def at(*, seconds: int = 0, minutes: int = 0, hours: int = 0) -> datetime:
    return T0 + timedelta(seconds=seconds, minutes=minutes, hours=hours)


def record(
    game,
    *,
    code: str = "A1B2",
    names: dict[int, str] | None = None,
    rounds_count: int | None = None,
    invited_display_name: str | None = None,
) -> GameRecord:
    return GameRecord(
        game=game,
        public_code=code,
        chat_id=-1001234567890,
        thread_id=77,
        message_id=55,
        display_names=names or {},
        rounds_count=len(game.rounds) if rounds_count is None else rounds_count,
        invited_display_name=invited_display_name,
    )


def group_lobby(
    *,
    players: tuple[int, ...] = (1, 2),
    max_players: int = 20,
    mode: GameMode = GameMode.WIN,
    timeout: int | None = 30,
    game_id: str = "preview-game",
    configure: bool = True,
):
    game = create_group_game(
        game_id=game_id,
        initiator_id=players[0],
        max_players=max_players,
        inactivity_timeout_seconds=86400,
        now=T0,
    ).confirm_card(T0)
    if configure:
        game = game.configure_game(players[0], mode, timeout, T0)
        for player_id in players[1:]:
            game = game.join_lobby(player_id, T0)
    return game


def group_active(
    players: tuple[int, ...] = (1, 2),
    *,
    mode: GameMode = GameMode.WIN,
    timeout: int | None = 30,
    max_players: int = 20,
    game_id: str = "preview-game",
    activate: bool = True,
):
    game = group_lobby(
        players=players,
        max_players=max_players,
        mode=mode,
        timeout=timeout,
        game_id=game_id,
    )
    game = game.start_group(players[0], "round-1", T0)
    if activate:
        game = game.activate_round("round-1", T0)
    return game


def duel_pending(*, mode: GameMode = GameMode.WIN, timeout: int | None = 30):
    game = create_duel_game(
        game_id="preview-duel",
        initiator_id=1,
        invited_user_id=2,
        inactivity_timeout_seconds=86400,
        now=T0,
    ).confirm_card(T0)
    return game.configure_game(1, mode, timeout, T0)


def render_markup(markup) -> str:
    if markup is None or not markup.inline_keyboard:
        return "_No buttons._"
    lines = []
    for row in markup.inline_keyboard:
        parts = []
        for button in row:
            action = button.callback_data or button.url or ""
            parts.append(f"[{button.text}] ({action})")
        lines.append(" ".join(parts))
    return "\n".join(lines)


def section(out: list[str], title: str, text: str, markup=None) -> None:
    out.append(f"### {title}\n")
    out.append("```html\n" + text + "\n```\n")
    out.append("```text\n" + render_markup(markup) + "\n```\n")


def add_card(out: list[str], title: str, card) -> None:
    section(out, title, card.text, card.reply_markup)


def build_locale_preview(locale: str) -> str:
    with use_language(locale):
        flag, native_name = LANGUAGE_METADATA[locale]
        out: list[str] = [
            f"# RPS v2 message preview — {flag} {native_name} (`{locale}`)\n",
            "Generated from the actual implementation in `src/rps_bot/telegram`, "
            "without demo prefixes or a Telegram token. Text in parentheses is the "
            "button `callback_data` or URL.\n",
        ]
        user = User(id=1, is_bot=False, first_name="Alex")
        out.append("## 1. Commands and navigation\n")
        section(
            out,
            "/start · private chat · first run language selection",
            texts.LANGUAGE_SELECTION_TEXT(),
            language_selection_keyboard(),
        )
        section(
            out,
            "/start · private chat",
            build_start_private_text(user, 20),
            start_private_keyboard(PREVIEW_BOT_USERNAME),
        )
        section(
            out,
            "/start · private chat without a name",
            build_start_private_text(None, 20),
            start_private_keyboard(PREVIEW_BOT_USERNAME),
        )
        section(
            out,
            "/start · group",
            build_start_group_text(),
            start_group_keyboard(-1001234567890, 77),
        )
        section(
            out,
            "/help · private chat",
            build_help_text(),
            help_private_keyboard(PREVIEW_BOT_USERNAME),
        )
        section(
            out,
            "/help · group (private message or public fallback)",
            build_help_text(),
            help_group_keyboard(-1001234567890, 77),
        )
        section(
            out,
            "/help · public instruction when private chat is unavailable",
            texts.HELP_GROUP_FALLBACK_TEXT(),
            help_fallback_keyboard(PREVIEW_BOT_USERNAME),
        )
        section(
            out,
            "/rules · private chat",
            build_rules_text(),
            rules_private_keyboard(PREVIEW_BOT_USERNAME),
        )
        section(
            out,
            "/rules · group",
            build_rules_text(),
            rules_group_keyboard(-1001234567890, 77),
        )
        section(out, "/ping", build_ping_text(), ping_keyboard())
        section(out, "Ping button result", build_ping_callback_text(), None)
        section(out, "Unknown command", texts.UNKNOWN_COMMAND_TEXT(), None)
        section(out, "/game · private chat", texts.PRIVATE_GAME_INSTRUCTION(), None)
        section(out, "/duel · private chat", texts.PRIVATE_DUEL_INSTRUCTION(), None)
        section(out, "/stop · private chat", texts.PRIVATE_STOP_INSTRUCTION(), None)
        section(
            out,
            "/language · private chat",
            texts.LANGUAGE_MENU_PRIVATE(),
            language_menu_keyboard(locale),
        )
        section(
            out,
            "/language · group (administrator)",
            texts.LANGUAGE_MENU_GROUP(),
            language_menu_keyboard(locale),
        )
        section(out, "Language updated", texts.LANGUAGE_UPDATED(), None)
        section(out, "Group language denied", texts.LANGUAGE_ADMIN_ONLY(), None)
        section(out, "Unsupported language", texts.LANGUAGE_UNSUPPORTED(), None)

        out.append("## 2. Game and duel setup\n")
        names = {1: "Alex"}
        config_default = record(
            create_group_game(
                game_id="preview-config",
                initiator_id=1,
                max_players=20,
                inactivity_timeout_seconds=86400,
                now=T0,
            ).confirm_card(T0),
            names=names,
        )
        add_card(out, "/game · main screen (WIN, 30 sec)", render_game_card(config_default))
        config_changed = record(
            config_default.game.select_mode(1, GameMode.LOSE, T0).select_round_timeout(1, 60, T0),
            names=names,
        )
        add_card(out, "/game · main screen (LOSE, 1 min)", render_game_card(config_changed))
        add_card(out, "Mode selection", render_game_card(config_default, screen="mode"))
        add_card(out, "Time selection", render_game_card(config_default, screen="time"))
        duel_config_game = create_duel_game(
            game_id="preview-duel-config",
            initiator_id=1,
            invited_user_id=2,
            inactivity_timeout_seconds=86400,
            now=T0,
        ).confirm_card(T0)
        duel_config = record(
            duel_config_game,
            names=names,
            invited_display_name="Anna",
        )
        add_card(out, "/duel · setup", render_game_card(duel_config))
        add_card(
            out,
            "Mode selection from duel setup",
            render_game_card(duel_config, screen="mode"),
        )
        pending = record(
            duel_pending(mode=GameMode.LOSE, timeout=60),
            code="D1D2",
            names=names,
            invited_display_name="Anna",
        )
        add_card(out, "Duel invitation", render_game_card(pending))

        out.append("## 3. Lobby\n")
        lobby_small = record(
            group_lobby(players=(1, 2, 3), max_players=5),
            names={1: "Alex", 2: "Anna", 3: "Max"},
        )
        add_card(out, "Lobby · 1–5 players", render_game_card(lobby_small))
        lobby_full = record(
            group_lobby(players=(1, 2, 3), max_players=3),
            names={1: "Alex", 2: "Anna", 3: "Max"},
        )
        add_card(out, "Lobby · full", render_game_card(lobby_full))
        lobby_medium = record(
            group_lobby(players=tuple(range(1, 7)), max_players=20),
            names={index: f"Player {index}" for index in range(1, 7)},
        )
        add_card(out, "Lobby · 6–10 players", render_game_card(lobby_medium))
        lobby_large = record(
            group_lobby(players=tuple(range(1, 12)), max_players=20),
            names={index: f"Player {index}" for index in range(1, 12)},
        )
        add_card(out, "Lobby · 11+ players (names hidden)", render_game_card(lobby_large))
        long_names = {index: "VeryLongName" * 8 for index in range(1, 4)}
        lobby_long = record(
            group_lobby(players=(1, 2, 3), max_players=20),
            names=long_names,
        )
        add_card(out, "Lobby · long names", render_game_card(lobby_long))
        lobby_duplicate = record(
            group_lobby(players=(1, 2, 300), max_players=20),
            names={1: "Alex", 2: "Alex"},
        )
        add_card(
            out,
            "Lobby · duplicate and missing names",
            render_game_card(lobby_duplicate),
        )

        out.append("## 4. Rounds\n")
        active = group_active(players=(1, 2))
        preparing = group_active(players=(1, 2), activate=False)
        add_card(
            out,
            "Round · preparing",
            render_game_card(record(preparing, names={1: "Alex", 2: "Anna"})),
        )
        add_card(
            out,
            "Round · active, 2 players",
            render_game_card(record(active, names={1: "Alex", 2: "Anna"})),
        )
        voted = active.vote(1, "round-1", Sign.ROCK, at(seconds=1))
        add_card(
            out,
            "Round · one player has chosen",
            render_game_card(record(voted, names={1: "Alex", 2: "Anna"})),
        )
        forfeit_active = (
            group_active(players=(1, 2, 3))
            .vote(3, "round-1", Sign.PAPER, at(seconds=1))
            .surrender(3, "round-1", at(seconds=2))
        )
        add_card(
            out,
            "Round · active surrender without revealing the sign",
            render_game_card(record(forfeit_active, names={1: "Alex", 2: "Anna", 3: "Max"})),
        )
        medium_active = group_active(players=tuple(range(1, 7)))
        add_card(
            out,
            "Round · 6–10 players",
            render_game_card(
                record(
                    medium_active,
                    names={index: f"Player {index}" for index in range(1, 7)},
                )
            ),
        )
        large_active = group_active(players=tuple(range(1, 12)))
        add_card(
            out,
            "Round · 11+ players",
            render_game_card(
                record(
                    large_active,
                    names={index: f"Player {index}" for index in range(1, 12)},
                )
            ),
        )
        small_closed = group_active(players=(1, 2, 3))
        for user_id, sign in ((1, Sign.ROCK), (2, Sign.ROCK), (3, Sign.SCISSORS)):
            small_closed = small_closed.vote(
                user_id,
                "round-1",
                sign,
                at(seconds=1),
                next_round_id="round-2",
            )
        small_closed = small_closed.activate_round("round-2", at(seconds=2))
        add_card(
            out,
            "Round 2 · previous round history",
            render_game_card(record(small_closed, names={1: "Alex", 2: "Anna", 3: "Max"})),
        )
        draw_same = group_active(players=(1, 2, 3))
        for user_id in (1, 2, 3):
            draw_same = draw_same.vote(
                user_id,
                "round-1",
                Sign.ROCK,
                at(seconds=1),
                next_round_id="round-2",
            )
        draw_same = draw_same.activate_round("round-2", at(seconds=2))
        add_card(
            out,
            "Round 2 · draw with the same sign",
            render_game_card(record(draw_same, names={1: "Alex", 2: "Anna", 3: "Max"})),
        )
        draw_three = group_active(players=(1, 2, 3))
        for user_id, sign in ((1, Sign.ROCK), (2, Sign.SCISSORS), (3, Sign.PAPER)):
            draw_three = draw_three.vote(
                user_id,
                "round-1",
                sign,
                at(seconds=1),
                next_round_id="round-2",
            )
        draw_three = draw_three.activate_round("round-2", at(seconds=2))
        add_card(
            out,
            "Round 2 · draw with all three signs",
            render_game_card(record(draw_three, names={1: "Alex", 2: "Anna", 3: "Max"})),
        )

        out.append("## 5. Surrender, results, and closing\n")
        surrender_record = record(active, names={1: "Alex", 2: "Anna"})
        section(
            out,
            "Private surrender confirmation",
            surrender_confirmation_text(surrender_record, 1),
            surrender_confirmation_keyboard(surrender_record, 1, 1),
        )
        finished_win = (
            group_active(players=(1, 2))
            .vote(1, "round-1", Sign.ROCK, at(seconds=1))
            .vote(2, "round-1", Sign.SCISSORS, at(seconds=2))
        )
        finished_win_record = record(finished_win, names={1: "Alex", 2: "Anna"})
        add_card(out, "Final · WIN", render_game_card(finished_win_record))
        technical_win = group_active(players=(1, 2)).surrender(2, "round-1", at(seconds=1))
        add_card(
            out,
            "Final · technical win",
            render_game_card(record(technical_win, names={1: "Alex", 2: "Anna"})),
        )
        lose_group = (
            group_active(players=(1, 2), mode=GameMode.LOSE)
            .vote(1, "round-1", Sign.ROCK, at(seconds=1))
            .vote(2, "round-1", Sign.SCISSORS, at(seconds=2))
        )
        add_card(
            out,
            "Final · LOSE (group)",
            render_game_card(record(lose_group, names={1: "Alex", 2: "Anna"})),
        )
        duel_lose_tech = replace(
            finished_win,
            game_type=GameType.DUEL,
            mode=GameMode.LOSE,
            result_user_id=2,
            result_kind=ResultKind.TECHNICAL,
        )
        add_card(
            out,
            "Final · technical LOSE duel outcome",
            render_game_card(record(duel_lose_tech, names={1: "Alex", 2: "Anna"})),
        )
        no_result_win = replace(
            finished_win,
            result_user_id=None,
            result_kind=None,
            finish_reason=FinishReason.NO_ELIGIBLE_PLAYERS,
        )
        add_card(
            out,
            "Final · no result (WIN)",
            render_game_card(record(no_result_win, names={1: "Alex", 2: "Anna"})),
        )
        timed_out = group_active(players=(1, 2), mode=GameMode.LOSE).expire_round(
            at(seconds=31), next_round_id="round-2"
        )
        add_card(
            out,
            "Final · time expired for everyone",
            render_game_card(record(timed_out, names={1: "Alex", 2: "Anna"})),
        )
        cancel_group = (
            create_group_game(
                game_id="preview",
                initiator_id=1,
                max_players=20,
                inactivity_timeout_seconds=86400,
                now=T0,
            )
            .confirm_card(T0)
            .cancel(1, T0)
        )
        add_card(
            out,
            "Closing · setup/lobby cancelled",
            render_game_card(record(cancel_group)),
        )
        withdrawn = replace(
            duel_pending().cancel(1, T0),
            finish_reason=FinishReason.INVITATION_WITHDRAWN,
        )
        add_card(out, "Closing · invitation withdrawn", render_game_card(record(withdrawn)))
        declined = duel_pending().decline_duel(2, T0)
        add_card(out, "Closing · challenge declined", render_game_card(record(declined)))
        stopped = replace(
            group_active(players=(1, 2)).cancel(1, T0),
            finish_reason=FinishReason.STOPPED_BY_INITIATOR,
        )
        add_card(out, "Closing · game stopped", render_game_card(record(stopped)))
        expired_inactive = group_active(players=(1, 2), timeout=None).expire_inactive(at(hours=24))
        add_card(
            out,
            "Closing · 24 hours without activity",
            render_game_card(record(expired_inactive)),
        )
        expired_creating = create_group_game(
            game_id="preview",
            initiator_id=1,
            max_players=20,
            inactivity_timeout_seconds=86400,
            now=T0,
        ).expire_creating(at(seconds=60))
        add_card(
            out,
            "Closing · card creation unconfirmed",
            render_game_card(record(expired_creating)),
        )

        out.append("## 6. Personal lists\n")
        roster_record = record(
            group_lobby(players=tuple(range(1, 13)), max_players=20),
            names={index: f"Player {index}" for index in range(1, 13)},
        )
        for page_number in (1, 2):
            page = render_details_page(
                roster_record, kind="roster", round_number=None, page=page_number
            )
            if page is not None:
                add_card(out, f"Players · page {page_number}/{page.pages}", page.card)
        current_record = record(
            group_active(players=tuple(range(1, 12))),
            names={index: f"Player {index}" for index in range(1, 12)},
        )
        for page_number in (1, 2):
            page = render_details_page(
                current_record,
                kind="current",
                round_number=1,
                page=page_number,
            )
            if page is not None:
                add_card(
                    out,
                    f"Current round · page {page_number}/{page.pages}",
                    page.card,
                )
        round_record = record(
            finished_win,
            names={1: "Alex", 2: "Anna"},
            rounds_count=1,
        )
        page = render_details_page(round_record, kind="round", round_number=1, page=1)
        if page is not None:
            add_card(out, f"Round results · page 1/{page.pages}", page.card)
        page = render_details_page(round_record, kind="final", round_number=None, page=1)
        if page is not None:
            add_card(out, f"Game summary · page 1/{page.pages}", page.card)

        out.append("## 7. Error template\n")
        sample = replace(
            create_incident(
                "STATE_SAVE",
                summary=N_("Could not confirm the move"),
                next_step=N_("Check your status in the game card."),
                action="submit_choice",
                game_code="A1B2",
                round_number=2,
                game_state="IN_PROGRESS",
                status="unknown",
                exception=TimeoutError("preview"),
            ),
            error_id="RPS-7K4M2Q9D",
            timestamp=datetime(2026, 12, 31, 6, 45, 12, tzinfo=UTC),
        )
        out.append("### Error · private message or command reply\n")
        out.append("```html\n" + render_user_error(sample) + "\n```\n")
        game_only = replace(sample, round_number=None)
        out.append("### Error · without round number\n")
        out.append("```html\n" + render_user_error(game_only) + "\n```\n")
        no_game = replace(sample, game_code=None, round_number=None)
        out.append("### Error · before game creation\n")
        out.append("```html\n" + render_user_error(no_game) + "\n```\n")
        creation = replace(
            sample,
            error_code="CARD_RENDER",
            summary=N_("Game not created"),
            next_step=N_("Could not confirm the card was sent. Start a new game with /game."),
            action="initial_card_send",
            round_number=None,
            status="unknown",
        )
        out.append("### Error · card creation unconfirmed\n")
        out.append("```html\n" + render_user_error(creation) + "\n```\n")
        out.append("### Error · popup warning\n")
        out.append("```text\n" + render_popup_error(sample) + "\n```\n")
        out.append("### Error · debug view\n")
        out.append("```text\n" + render_debug_error(sample) + "\n```\n")
        out.append("### Error · structured log record\n")
        log_sample = {
            "timestamp": "2026-12-31T06:45:12Z",
            "level": "ERROR",
            "event_type": "game.action_failed",
            "error_code": "STATE_SAVE",
            "error_id": "RPS-7K4M2Q9D",
            "action": "submit_choice",
            "game_id": "g_example",
            "game_code": "A1B2",
            "round_id": "r_example",
            "round": 2,
            "game_state": "IN_PROGRESS",
            "update_id": 12345,
            "status": "unknown",
            "duration_ms": 143,
            "exception_type": "TimeoutError",
        }
        out.append("```json\n" + json.dumps(log_sample, ensure_ascii=False, indent=2) + "\n```\n")
        out.append("### Error catalog\n")
        out.append("| Code | Summary | Next step |")
        out.append("| --- | --- | --- |")
        for code, spec in ERROR_SPECS.items():
            out.append(f"| {code} | {t(spec.summary)} | {t(spec.next_step)} |")
        out.append("")

        out.append("## 8. Short replies and notifications\n")
        out.append("| Function | Text |")
        out.append("| --- | --- |")
        for name in sorted(dir(texts)):
            if not name.isupper():
                continue
            builder = getattr(texts, name)
            if not callable(builder):
                continue
            args = SAMPLE_TEXT_ARGS.get(
                name,
                (f"✊ {t('Rock')}",) if name == "VOTE_ACCEPTED" else (),
            )
            value = builder(*args)
            out.append(f"| `{name}` | {value} |")
        out.append("")
        return "\n".join(out)


def build_preview() -> str:
    parts = [
        "# RPS v2 user message and keyboard preview\n",
        "Generated from the actual implementation for all supported locales "
        f"({', '.join(SUPPORTED_LANGUAGES)}) without a Telegram token. "
        "Never contains real secrets.\n",
    ]
    for locale in SUPPORTED_LANGUAGES:
        parts.append(build_locale_preview(locale))
    return "\n".join(parts)


if __name__ == "__main__":
    content = build_preview()
    OUTPUT.write_text(content, encoding="utf-8")
    print(f"Preview written to {OUTPUT}")
