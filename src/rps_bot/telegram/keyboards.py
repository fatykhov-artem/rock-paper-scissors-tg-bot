from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from rps_bot.i18n import SUPPORTED_LANGUAGES, language_label, t
from rps_bot.telegram.language_callbacks import (
    LANGUAGE_ACTION_MENU,
    LANGUAGE_ACTION_ONBOARD,
    encode_language_callback,
)
from rps_bot.telegram.ui_callbacks import (
    UI_ACTION_HELP,
    UI_ACTION_NEW,
    UI_ACTION_RULES,
    encode_ui_callback,
)

PING_CALLBACK_DATA = "ping:check"


def bot_add_url(username: str) -> str:
    return f"https://t.me/{username}?startgroup=true"


def bot_open_url(username: str) -> str:
    return f"https://t.me/{username}"


def ping_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=t("Check button"),
                    callback_data=PING_CALLBACK_DATA,
                )
            ]
        ]
    )


def language_selection_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _callback_button(
                    language_label(language),
                    encode_language_callback(LANGUAGE_ACTION_ONBOARD, language),
                )
            ]
            for language in SUPPORTED_LANGUAGES
        ]
    )


def language_menu_keyboard(current_language: str) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for language in SUPPORTED_LANGUAGES:
        marker = "✅ " if language == current_language else ""
        rows.append(
            [
                _callback_button(
                    f"{marker}{language_label(language)}",
                    encode_language_callback(LANGUAGE_ACTION_MENU, language),
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _url_button(text: str, url: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, url=url)


def _callback_button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def _rules_button() -> InlineKeyboardButton:
    return _callback_button(t("📖 Rules"), encode_ui_callback(UI_ACTION_RULES))


def _help_button() -> InlineKeyboardButton:
    return _callback_button(t("❓ Help"), encode_ui_callback(UI_ACTION_HELP))


def _create_game_button(chat_id: int, thread_id: int | None) -> InlineKeyboardButton:
    return _callback_button(
        t("🎮 Create game"),
        encode_ui_callback(UI_ACTION_NEW, chat_id=chat_id, thread_id=thread_id),
    )


def start_private_keyboard(bot_username: str | None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if bot_username:
        rows.append([_url_button(t("➕ Add to group"), bot_add_url(bot_username))])
    rows.append([_rules_button(), _help_button()])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def start_group_keyboard(
    chat_id: int,
    thread_id: int | None,
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_create_game_button(chat_id, thread_id), _rules_button()]]
    )


def help_private_keyboard(bot_username: str | None) -> InlineKeyboardMarkup:
    row: list[InlineKeyboardButton] = []
    if bot_username:
        row.append(_url_button(t("➕ Add to group"), bot_add_url(bot_username)))
    row.append(_rules_button())
    return InlineKeyboardMarkup(inline_keyboard=[row])


def help_group_keyboard(
    chat_id: int,
    thread_id: int | None,
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_create_game_button(chat_id, thread_id), _rules_button()]]
    )


def rules_private_keyboard(bot_username: str | None) -> InlineKeyboardMarkup:
    row: list[InlineKeyboardButton] = []
    if bot_username:
        row.append(_url_button(t("➕ Add to group"), bot_add_url(bot_username)))
    row.append(_help_button())
    return InlineKeyboardMarkup(inline_keyboard=[row])


def rules_group_keyboard(
    chat_id: int,
    thread_id: int | None,
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_create_game_button(chat_id, thread_id), _help_button()]]
    )


def help_fallback_keyboard(bot_username: str | None) -> InlineKeyboardMarkup | None:
    if not bot_username:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[[_url_button(t("❓ Open bot"), bot_open_url(bot_username))]]
    )
