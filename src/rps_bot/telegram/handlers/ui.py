from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.enums import ChatType, ParseMode
from aiogram.types import CallbackQuery, Message

from rps_bot.application.game_service import GameService
from rps_bot.application.language_service import LanguageService
from rps_bot.i18n import current_language, use_language
from rps_bot.telegram import texts
from rps_bot.telegram.error_reporting import create_incident, log_incident, render_popup_error
from rps_bot.telegram.handlers.common import (
    answer_user,
    callback_bot,
    resolve_user_language,
)
from rps_bot.telegram.handlers.game import start_group_game_from_user
from rps_bot.telegram.handlers.navigation import bot_usernames, send_help, send_rules
from rps_bot.telegram.messages import build_unknown_command_text
from rps_bot.telegram.rate_limits import RateLimiter
from rps_bot.telegram.ui_callbacks import (
    UI_ACTION_HELP,
    UI_ACTION_NEW,
    UI_ACTION_RULES,
    parse_ui_callback,
)

logger = logging.getLogger(__name__)


async def handle_ui_callback(
    callback: CallbackQuery,
    game_service: GameService,
    rate_limiter: RateLimiter | None = None,
    language_service: LanguageService | None = None,
) -> None:
    parsed = parse_ui_callback(callback.data)
    if parsed is None:
        await answer_user(
            callback,
            language_service,
            texts.INVALID_BUTTON,
            show_alert=True,
        )
        return
    message = callback.message
    if not isinstance(message, Message):
        await answer_user(
            callback,
            language_service,
            texts.MESSAGE_UNAVAILABLE,
            show_alert=True,
        )
        return
    if parsed.action == UI_ACTION_NEW:
        target_chat = parsed.chat_id if parsed.chat_id is not None else message.chat.id
        target_thread = (
            parsed.thread_id if parsed.chat_id is not None else message.message_thread_id
        )
        if target_chat == callback.from_user.id:
            await answer_user(
                callback,
                language_service,
                texts.ACTION_UNAVAILABLE,
                show_alert=True,
            )
            return
        try:
            await start_group_game_from_user(
                callback_bot(callback),
                chat_id=target_chat,
                thread_id=target_thread,
                user_id=callback.from_user.id,
                display_name=callback.from_user.full_name,
                game_service=game_service,
                rate_limiter=rate_limiter,
                language_service=language_service,
            )
        except Exception as exc:
            language = await resolve_user_language(
                language_service,
                callback.from_user.id,
                fallback=current_language(),
            )
            with use_language(language):
                incident = create_incident(
                    "UNEXPECTED",
                    action="create_game_button",
                    status="failed",
                    exception=exc,
                )
                log_incident(logger, incident, event_type="game.action_failed")
                popup = render_popup_error(incident)
            await callback.answer(popup, show_alert=True)
            return
        await callback.answer()
        return
    if parsed.action == UI_ACTION_RULES:
        await send_rules(
            message.bot,
            chat_type=message.chat.type,
            chat_id=message.chat.id,
            thread_id=message.message_thread_id,
            language_service=language_service,
        )
        await callback.answer()
        return
    if parsed.action == UI_ACTION_HELP:
        await send_help(
            message.bot,
            chat_type=message.chat.type,
            chat_id=message.chat.id,
            thread_id=message.message_thread_id,
            user_id=callback.from_user.id,
            language_service=language_service,
        )
        await callback.answer()
        return


async def handle_unknown_command(message: Message) -> None:
    text = message.text or ""
    if not text.startswith("/"):
        return
    if message.from_user is None or message.from_user.is_bot:
        return
    if not await _is_addressed_to_bot(message):
        return
    await message.answer(build_unknown_command_text(), parse_mode=ParseMode.HTML)


async def _is_addressed_to_bot(message: Message) -> bool:
    if message.chat.type not in (
        ChatType.PRIVATE,
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    ):
        return False
    first_token = (message.text or "").split(maxsplit=1)[0]
    if "@" in first_token:
        username = first_token.rsplit("@", 1)[1].lower()
        if not username:
            return False
        usernames = await bot_usernames(message.bot)
        return username in usernames
    return message.chat.type == ChatType.PRIVATE


def create_router() -> Router:
    router = Router(name="ui")
    router.callback_query.register(handle_ui_callback, F.data.startswith("ui:"))
    router.message.register(handle_unknown_command, F.text.startswith("/"))
    return router
