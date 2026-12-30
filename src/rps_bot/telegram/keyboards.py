from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

PING_CALLBACK_DATA = "ping:check"


def ping_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Проверить связь",
                    callback_data=PING_CALLBACK_DATA,
                )
            ]
        ]
    )
