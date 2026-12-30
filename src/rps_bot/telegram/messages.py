from __future__ import annotations

import html

from aiogram.types import User


def sender_name(user: User | None) -> str:
    if user is None:
        return "участник"
    return html.escape(user.full_name, quote=False)


def build_start_text(user: User | None) -> str:
    name = sender_name(user)
    return (
        f"Привет, {name}!\n\n"
        "Это бот для игры «Камень, ножницы, бумага» в Telegram-группах. "
        "Сейчас доступны служебные команды; игровые сценарии появятся на следующих этапах.\n\n"
        "Команды: /help, /ping"
    )


def build_help_text() -> str:
    return (
        "<b>Справка</b>\n\n"
        "/start — приветствие и меню\n"
        "/help — эта справка\n"
        "/ping — проверка работы бота и inline-кнопки\n\n"
        "Команды работают в личных чатах, группах и супергруппах."
    )


def build_ping_text() -> str:
    return (
        "🏓 <b>Pong!</b>\n"
        "Бот отвечает. Нажмите кнопку ниже: ответ на нажатие увидит только тот, кто нажал."
    )


def build_ping_callback_text(user: User | None) -> str:
    name = sender_name(user)
    return (
        "✅ <b>Проверка завершена</b>\n"
        f"{name}, inline-кнопка работает. Команду /ping можно вызвать снова."
    )
