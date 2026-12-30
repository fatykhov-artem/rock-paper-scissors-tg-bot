from __future__ import annotations

from aiogram import F, Router
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message

from rps_bot.telegram.keyboards import PING_CALLBACK_DATA
from rps_bot.telegram.messages import build_ping_callback_text


async def handle_ping_callback(callback: CallbackQuery) -> None:
    if not isinstance(callback.message, Message):
        await callback.answer("Сообщение недоступно", show_alert=True)
        return

    try:
        await callback.message.edit_text(
            build_ping_callback_text(callback.from_user),
            parse_mode=ParseMode.HTML,
            reply_markup=None,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise

    await callback.answer("Проверка пройдена")


def create_router() -> Router:
    router = Router(name="callbacks")
    router.callback_query.register(handle_ping_callback, F.data == PING_CALLBACK_DATA)
    return router
