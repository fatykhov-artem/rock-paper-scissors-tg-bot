from __future__ import annotations

import html
import logging
from collections.abc import Callable
from datetime import UTC, datetime

from aiogram import Bot, F, Router
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from rps_bot.application.game_service import GameService
from rps_bot.application.language_service import LanguageService
from rps_bot.application.update_context import current_update_context
from rps_bot.domain.enums import (
    GameMode,
    GameStatus,
    GameType,
    PlayerStatus,
    RoundStatus,
    Sign,
)
from rps_bot.domain.errors import (
    CapacityExceeded,
    DomainError,
    PermissionDenied,
    StaleAction,
)
from rps_bot.i18n import N_, current_language, use_language
from rps_bot.infrastructure.repository_models import (
    GameNotFound,
    GameRecord,
    InboxUpdateAlreadyProcessed,
    StorageError,
    TransitionResult,
)
from rps_bot.observability import MetricsRegistry, error_code, log_event
from rps_bot.telegram import texts
from rps_bot.telegram.error_reporting import (
    ErrorIncident,
    create_incident,
    incident_for_action,
    incident_for_card_render,
    log_incident,
    render_popup_error,
    render_user_error,
)
from rps_bot.telegram.errors import is_ambiguous_telegram_error
from rps_bot.telegram.game_callbacks import (
    ACTION_ACCEPT,
    ACTION_CANCEL,
    ACTION_CREATE,
    ACTION_DECLINE,
    ACTION_DETAILS,
    ACTION_DETAILS_CLOSE,
    ACTION_JOIN,
    ACTION_LEAVE,
    ACTION_MODE,
    ACTION_REMATCH,
    ACTION_SCREEN,
    ACTION_START,
    ACTION_STOP,
    ACTION_SURRENDER,
    ACTION_SURRENDER_CANCEL,
    ACTION_SURRENDER_CONFIRM,
    ACTION_TIME,
    ACTION_VOTE,
    VALUE_LOSE,
    VALUE_TIMEOUT_30,
    VALUE_TIMEOUT_60,
    VALUE_TIMEOUT_UNLIMITED,
    VALUE_WIN,
    GameCallback,
    parse_game_callback,
)
from rps_bot.telegram.game_delivery import GameCardPublisher
from rps_bot.telegram.game_views import (
    GameCard,
    render_details_page,
    render_game_card,
    render_rematch_card,
    sign_label,
    surrender_confirmation_keyboard,
    surrender_confirmation_text,
)
from rps_bot.telegram.handlers.common import (
    answer_user,
    callback_bot,
    resolve_chat_language,
    resolve_user_language,
    send_private_localized,
)
from rps_bot.telegram.rate_limits import RateLimiter

logger = logging.getLogger(__name__)

_TIMEOUT_VALUES: dict[str, int | None] = {
    VALUE_TIMEOUT_30: 30,
    VALUE_TIMEOUT_60: 60,
    VALUE_TIMEOUT_UNLIMITED: None,
}
_SIGN_VALUES: dict[str, Sign] = {
    Sign.ROCK.value: Sign.ROCK,
    Sign.SCISSORS.value: Sign.SCISSORS,
    Sign.PAPER.value: Sign.PAPER,
}
_SCREEN_VALUES = {"main", "mode", "time"}
_DETAILS_KINDS = {"roster", "current", "round", "final"}


async def start_group_game_from_user(
    bot: Bot,
    *,
    chat_id: int,
    thread_id: int | None,
    user_id: int,
    display_name: str,
    game_service: GameService,
    rate_limiter: RateLimiter | None = None,
    language_service: LanguageService | None = None,
) -> GameRecord | None:
    if rate_limiter is not None and not rate_limiter.allow(
        "create",
        chat_id=chat_id,
        user_id=user_id,
    ):
        await send_private_localized(
            bot,
            user_id=user_id,
            language_service=language_service,
            builder=texts.RATE_LIMIT_CREATE_TEXT,
            fallback=current_language(),
        )
        return None
    try:
        record = await game_service.create_group_game(
            chat_id=chat_id,
            thread_id=thread_id,
            initiator_id=user_id,
            display_name=display_name,
        )
    except InboxUpdateAlreadyProcessed:
        return None
    log_event(
        logger,
        logging.INFO,
        "game_created",
        "Group game created",
        game_id=record.game.id,
        chat_id=chat_id,
        game_type=record.game.game_type.value,
        status="creating",
    )
    group_language = await resolve_chat_language(
        language_service,
        chat_id,
    )
    with use_language(group_language):
        card = render_game_card(record)
    await _send_and_confirm_initial_card(
        bot,
        chat_id,
        thread_id,
        game_service,
        record,
        card,
        language_service=language_service,
    )
    return record


async def handle_game_command(
    message: Message,
    game_service: GameService,
    rate_limiter: RateLimiter | None = None,
    language_service: LanguageService | None = None,
) -> None:
    if message.chat.type == ChatType.PRIVATE:
        await message.answer(texts.PRIVATE_GAME_INSTRUCTION(), parse_mode=ParseMode.HTML)
        return
    if message.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    if message.from_user is None or message.from_user.is_bot:
        return
    bot = _message_bot(message)
    if rate_limiter is not None and not rate_limiter.allow(
        "create",
        chat_id=message.chat.id,
        user_id=message.from_user.id,
    ):
        await _send_private_notice(
            bot,
            message,
            texts.RATE_LIMIT_CREATE_TEXT,
            language_service=language_service,
        )
        return

    try:
        record = await game_service.create_group_game(
            chat_id=message.chat.id,
            thread_id=message.message_thread_id,
            initiator_id=message.from_user.id,
            display_name=message.from_user.full_name,
        )
    except InboxUpdateAlreadyProcessed:
        return
    log_event(
        logger,
        logging.INFO,
        "game_created",
        "Group game created",
        game_id=record.game.id,
        chat_id=message.chat.id,
        game_type=record.game.game_type.value,
        status="creating",
    )
    await _send_and_confirm_initial_card(
        bot,
        message.chat.id,
        message.message_thread_id,
        game_service,
        record,
        render_game_card(record),
        language_service=language_service,
    )


async def _cleanup_creating_game(game_service: GameService, game_id: str) -> None:
    try:
        await game_service.delete_creating_game(game_id)
    except Exception as exc:
        log_event(
            logger,
            logging.ERROR,
            "creating_game_cleanup_failed",
            f"Failed to clean up creating game {game_id}",
            game_id=game_id,
            status="error",
            error_code=error_code(exc),
        )


async def _send_and_confirm_initial_card(
    bot: Bot,
    chat_id: int,
    thread_id: int | None,
    game_service: GameService,
    record: GameRecord,
    card: GameCard,
    *,
    language_service: LanguageService | None = None,
) -> None:
    try:
        sent = await bot.send_message(
            chat_id=chat_id,
            message_thread_id=thread_id,
            text=card.text,
            parse_mode=ParseMode.HTML,
            reply_markup=card.reply_markup,
        )
    except TelegramRetryAfter as exc:
        log_event(
            logger,
            logging.WARNING,
            "card_creation_rate_limited",
            "Telegram rate limited initial card creation; awaiting recovery expiry",
            game_id=record.game.id,
            status="uncertain",
            retry_after=exc.retry_after,
            error_code=error_code(exc),
        )
        return
    except TelegramAPIError as exc:
        if is_ambiguous_telegram_error(exc):
            log_event(
                logger,
                logging.WARNING,
                "card_creation_uncertain",
                "Card creation result is uncertain; awaiting recovery expiry",
                game_id=record.game.id,
                status="uncertain",
                error_code=error_code(exc),
            )
            return
        await _cleanup_creating_game(game_service, record.game.id)
        await _notify_initial_card_failure(
            bot,
            record,
            exc=exc,
            language_service=language_service,
            error_code="CARD_RENDER",
            action="create_game_card",
            event_type="card.creation_failed",
        )
        return
    try:
        await game_service.confirm_card(record.game.id, sent.message_id)
    except (DomainError, StorageError) as exc:
        await _cleanup_creating_game(game_service, record.game.id)
        await _notify_initial_card_failure(
            bot,
            record,
            exc=exc,
            language_service=language_service,
            error_code="STATE_SAVE",
            action="confirm_initial_card",
            event_type="card.confirm_failed",
        )
        return


async def _notify_initial_card_failure(
    bot: Bot,
    record: GameRecord,
    *,
    exc: BaseException,
    language_service: LanguageService | None,
    error_code: str,
    action: str,
    event_type: str,
) -> None:
    language = await resolve_user_language(
        language_service,
        record.game.initiator_id,
        fallback=current_language(),
    )
    with use_language(language):
        if error_code == "CARD_RENDER":
            incident = incident_for_card_render(
                record,
                action=action,
                status="failed",
                exception=exc,
                summary=N_("Game not created"),
                next_step=_creation_failed_reason(record.game.game_type),
            )
        else:
            incident = incident_for_action(
                error_code,
                action=action,
                record=record,
                status="unknown",
                exception=exc,
            )
        log_incident(logger, incident, event_type=event_type)
        text = render_user_error(incident, code=record.public_code)
    await _send_private_notice_to_user(bot, record.game.initiator_id, text)


def _creation_failed_reason(game_type: GameType) -> str:
    if game_type is GameType.DUEL:
        return N_("Could not confirm the card was sent. Reply /duel to your opponent's message.")
    return N_("Could not confirm the card was sent. Start a new game with /game.")


async def handle_duel_command(
    message: Message,
    game_service: GameService,
    rate_limiter: RateLimiter | None = None,
    language_service: LanguageService | None = None,
) -> None:
    if message.chat.type == ChatType.PRIVATE:
        await message.answer(texts.PRIVATE_DUEL_INSTRUCTION(), parse_mode=ParseMode.HTML)
        return
    if message.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    if message.from_user is None or message.from_user.is_bot:
        return
    bot = _message_bot(message)
    reply = message.reply_to_message
    if reply is None:
        await _notify_invalid_command(
            bot,
            message,
            rate_limiter,
            texts.DUEL_NEED_REPLY,
            language_service=language_service,
        )
        return
    if reply.from_user is None:
        await _notify_invalid_command(
            bot,
            message,
            rate_limiter,
            texts.DUEL_AUTHOR_UNKNOWN,
            language_service=language_service,
        )
        return
    target = reply.from_user
    if target.is_bot:
        await _notify_invalid_command(
            bot,
            message,
            rate_limiter,
            texts.DUEL_CANT_BOT,
            language_service=language_service,
        )
        return
    if target.id == message.from_user.id:
        await _notify_invalid_command(
            bot,
            message,
            rate_limiter,
            texts.DUEL_CANT_SELF,
            language_service=language_service,
        )
        return
    if rate_limiter is not None and not rate_limiter.allow(
        "create",
        chat_id=message.chat.id,
        user_id=message.from_user.id,
    ):
        await _send_private_notice(
            bot,
            message,
            texts.RATE_LIMIT_CREATE_TEXT,
            language_service=language_service,
        )
        return

    try:
        record = await game_service.create_duel_game(
            chat_id=message.chat.id,
            thread_id=message.message_thread_id,
            initiator_id=message.from_user.id,
            invited_user_id=target.id,
            initiator_name=message.from_user.full_name,
            invited_name=target.full_name,
            invited_is_bot=target.is_bot,
        )
    except InboxUpdateAlreadyProcessed:
        return
    log_event(
        logger,
        logging.INFO,
        "game_created",
        "Duel game created",
        game_id=record.game.id,
        chat_id=message.chat.id,
        game_type=record.game.game_type.value,
        status="creating",
    )
    await _send_and_confirm_initial_card(
        bot,
        message.chat.id,
        message.message_thread_id,
        game_service,
        record,
        render_game_card(record),
        language_service=language_service,
    )


async def _reject_invalid_callback(
    callback: CallbackQuery,
    rate_limiter: RateLimiter | None,
    text: str | Callable[[], str],
) -> None:
    limited = False
    if rate_limiter is not None:
        chat_id = (
            callback.message.chat.id
            if isinstance(callback.message, Message)
            else callback.from_user.id
        )
        limited = not rate_limiter.allow(
            "invalid",
            chat_id=chat_id,
            user_id=callback.from_user.id,
        )
    message = texts.RATE_LIMIT_INVALID_TEXT() if limited else (text() if callable(text) else text)
    await callback.answer(message, show_alert=True)


async def _notify_invalid_command(
    bot: Bot,
    message: Message,
    rate_limiter: RateLimiter | None,
    text: str | Callable[[], str],
    *,
    language_service: LanguageService | None = None,
) -> None:
    limited = False
    if rate_limiter is not None and message.from_user is not None:
        limited = not rate_limiter.allow(
            "invalid",
            chat_id=message.chat.id,
            user_id=message.from_user.id,
        )
    builder = texts.RATE_LIMIT_INVALID_TEXT if limited else text
    await _send_private_notice(
        bot,
        message,
        builder,
        language_service=language_service,
    )


async def handle_game_callback(
    callback: CallbackQuery,
    game_service: GameService,
    game_publisher: GameCardPublisher,
    rate_limiter: RateLimiter | None = None,
    metrics: MetricsRegistry | None = None,
    language_service: LanguageService | None = None,
) -> None:
    parsed = parse_game_callback(callback.data)
    if parsed is None or not _valid_callback(parsed):
        await _reject_invalid_callback(callback, rate_limiter, texts.INVALID_BUTTON())
        return
    if parsed.action in {ACTION_SURRENDER_CONFIRM, ACTION_SURRENDER_CANCEL}:
        await _handle_surrender_confirmation(
            callback,
            game_service,
            game_publisher,
            parsed,
            rate_limiter,
        )
        return
    if parsed.action in {ACTION_DETAILS, ACTION_DETAILS_CLOSE}:
        if not isinstance(callback.message, Message):
            await _reject_invalid_callback(callback, rate_limiter, texts.MESSAGE_UNAVAILABLE())
            return
        await _handle_details_callback(
            callback,
            game_service,
            parsed,
            rate_limiter,
            language_service=language_service,
        )
        return
    if not isinstance(callback.message, Message):
        await _reject_invalid_callback(callback, rate_limiter, texts.MESSAGE_UNAVAILABLE())
        return

    try:
        record = await game_service.get_game(parsed.game_id)
    except StorageError as exc:
        incident = create_incident(
            "GAME_LOAD",
            action="load_game",
            game_id=parsed.game_id,
            status="failed",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.load_failed")
        await callback.answer(render_popup_error(incident), show_alert=True)
        return
    if record is None:
        await _reject_invalid_callback(callback, rate_limiter, texts.GAME_NOT_FOUND_CALLBACK())
        return

    message = callback.message
    if (
        message.chat.id != record.chat_id
        or message.message_id != record.message_id
        or message.message_thread_id != record.thread_id
    ):
        await _reject_invalid_callback(callback, rate_limiter, texts.STALE_BUTTON())
        return

    if parsed.action == ACTION_SCREEN:
        await _handle_config_screen(
            callback,
            game_service,
            record,
            parsed,
            rate_limiter,
            language_service=language_service,
        )
        return
    if parsed.action == ACTION_CANCEL:
        if record.game.status is GameStatus.CANCELLED:
            await callback.answer(texts.GAME_ALREADY_CANCELLED())
            return
        if record.game.status not in (
            GameStatus.CONFIGURING,
            GameStatus.LOBBY,
            GameStatus.DUEL_PENDING,
        ):
            await callback.answer(texts.CANNOT_CANCEL_NOW(), show_alert=True)
            return
    if parsed.action == ACTION_REMATCH:
        await _handle_rematch(
            callback,
            game_service,
            record,
            rate_limiter,
            language_service=language_service,
        )
        return
    if parsed.action == ACTION_STOP:
        round_number = _parse_round_value(parsed.value)
        round_ = record.game.current_round
        if record.game.status is not GameStatus.IN_PROGRESS:
            await callback.answer(texts.STOP_ONLY_ACTIVE(), show_alert=True)
            return
        if round_ is None or round_number != round_.number:
            await callback.answer(texts.ROUND_ALREADY_FINISHED(), show_alert=True)
            return
        if round_.status not in (RoundStatus.PREPARING, RoundStatus.ACTIVE):
            await callback.answer(texts.ROUND_ALREADY_FINISHED(), show_alert=True)
            return
    if parsed.action == ACTION_SURRENDER:
        await _request_surrender(callback, record, parsed, rate_limiter)
        return

    try:
        result, success_text, unchanged_text = await _apply_action(
            parsed,
            callback,
            record,
            game_service,
        )
    except PermissionDenied:
        await callback.answer(_permission_message(parsed.action), show_alert=True)
        return
    except CapacityExceeded:
        await callback.answer(texts.LOBBY_FULL(), show_alert=True)
        return
    except StaleAction:
        text = _stale_message(parsed.action, record)
        await _reject_invalid_callback(callback, rate_limiter, text)
        return
    except GameNotFound as exc:
        incident = create_incident(
            "GAME_LOAD",
            action=parsed.action,
            game_id=parsed.game_id,
            game_code=record.public_code,
            game_state=record.game.status.value,
            status="failed",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.action_failed")
        await callback.answer(texts.GAME_NOT_FOUND_CALLBACK(), show_alert=True)
        return
    except StorageError as exc:
        incident = _state_save_incident(
            parsed.action,
            record,
            status="unknown",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.action_failed")
        await callback.answer(render_popup_error(incident), show_alert=True)
        return
    except DomainError:
        try:
            latest = await game_service.get_game(parsed.game_id) or record
        except StorageError:
            latest = record
        await callback.answer(
            _domain_message(parsed.action, latest),
            show_alert=True,
        )
        return

    if result.changed:
        if success_text is not None:
            await callback.answer(success_text)
        else:
            await callback.answer()
        self_context = current_update_context()
        update_id = self_context.update_id if self_context is not None else None
        log_event(
            logger,
            logging.INFO,
            "game_action_accepted",
            f"Game action {parsed.action} accepted",
            game_id=result.record.game.id,
            action=parsed.action,
            update_id=update_id,
            chat_id=result.record.chat_id,
            status="accepted",
        )
        if (
            parsed.action == ACTION_VOTE
            and metrics is not None
            and self_context is not None
            and self_context.received_at is not None
        ):
            delay = max(
                0.0,
                (datetime.now(UTC) - self_context.received_at).total_seconds(),
            )
            metrics.observe("vote_acceptance_latency_seconds", delay)
        await game_publisher.publish_after_transition(
            result.record.game.id,
            result.outbox_id,
        )
    else:
        if (
            parsed.action in {ACTION_MODE, ACTION_TIME}
            and result.record.game.status is GameStatus.CONFIGURING
        ):
            group_language = await resolve_chat_language(
                language_service,
                result.record.chat_id,
            )
            with use_language(group_language):
                card = render_game_card(result.record)
            try:
                await callback.message.edit_text(
                    card.text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=card.reply_markup,
                )
            except TelegramBadRequest as exc:
                if "message is not modified" not in str(exc).lower():
                    logger.warning("Failed to refresh configuration screen")
        if unchanged_text is not None:
            await callback.answer(unchanged_text)
        else:
            await callback.answer()


def _state_save_incident(
    action: str,
    record: GameRecord,
    *,
    status: str,
    exception: BaseException,
) -> ErrorIncident:
    if action == ACTION_VOTE:
        return incident_for_action(
            "STATE_SAVE",
            action=action,
            record=record,
            status=status,
            exception=exception,
            summary=N_("Could not confirm the move"),
            next_step=N_("Check your status in the game card."),
        )
    return incident_for_action(
        "STATE_SAVE",
        action=action,
        record=record,
        status=status,
        exception=exception,
    )


async def _handle_config_screen(
    callback: CallbackQuery,
    game_service: GameService,
    record: GameRecord,
    parsed: GameCallback,
    rate_limiter: RateLimiter | None,
    *,
    language_service: LanguageService | None = None,
) -> None:
    if parsed.value not in _SCREEN_VALUES:
        await _reject_invalid_callback(callback, rate_limiter, texts.INVALID_BUTTON())
        return
    if callback.from_user.id != record.game.initiator_id:
        await callback.answer(texts.PERM_CONFIG(), show_alert=True)
        return
    if record.game.status is not GameStatus.CONFIGURING:
        text = (
            texts.CONFIG_FINISHED_DUEL()
            if record.game.game_type is GameType.DUEL
            else texts.CONFIG_FINISHED_GROUP()
        )
        await _reject_invalid_callback(callback, rate_limiter, text)
        return
    try:
        now = await game_service.server_now()
    except StorageError as exc:
        incident = create_incident(
            "GAME_LOAD",
            action=ACTION_SCREEN,
            game_id=record.game.id,
            game_code=record.public_code,
            game_state=record.game.status.value,
            status="failed",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.load_failed")
        await callback.answer(render_popup_error(incident), show_alert=True)
        return
    base = record.game.last_activity_at or record.game.created_at
    if (now - base).total_seconds() >= record.game.configuring_timeout_seconds:
        await _reject_invalid_callback(
            callback,
            rate_limiter,
            _config_expired_message(record),
        )
        return
    group_language = await resolve_chat_language(
        language_service,
        record.chat_id,
    )
    with use_language(group_language):
        card = render_game_card(record, screen=parsed.value)
    if not isinstance(callback.message, Message):
        await _reject_invalid_callback(callback, rate_limiter, texts.MESSAGE_UNAVAILABLE())
        return
    try:
        await callback.message.edit_text(
            card.text,
            parse_mode=ParseMode.HTML,
            reply_markup=card.reply_markup,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            incident = incident_for_action(
                "CARD_RENDER",
                action=ACTION_SCREEN,
                record=record,
                status="failed",
                exception=exc,
            )
            log_incident(logger, incident, event_type="card.render_failed")
            await callback.answer(render_popup_error(incident), show_alert=True)
            return
    except Exception as exc:
        incident = incident_for_action(
            "CARD_RENDER",
            action=ACTION_SCREEN,
            record=record,
            status="failed",
            exception=exc,
        )
        log_incident(logger, incident, event_type="card.render_failed")
        await callback.answer(render_popup_error(incident), show_alert=True)
        return
    await callback.answer()


async def _apply_action(
    parsed: GameCallback,
    callback: CallbackQuery,
    record: GameRecord,
    game_service: GameService,
) -> tuple[TransitionResult, str | None, str | None]:
    user_id = callback.from_user.id
    action = parsed.action

    if action == ACTION_MODE:
        if parsed.value == VALUE_WIN:
            mode = GameMode.WIN
        elif parsed.value == VALUE_LOSE:
            mode = GameMode.LOSE
        else:
            raise DomainError("unknown mode")
        result = await game_service.select_mode(parsed.game_id, user_id, mode)
        return result, None, None

    if action == ACTION_TIME:
        if parsed.value not in _TIMEOUT_VALUES:
            raise DomainError("unknown timeout")
        result = await game_service.select_round_timeout(
            parsed.game_id,
            user_id,
            _TIMEOUT_VALUES[parsed.value],
        )
        return result, None, None

    if action == ACTION_CREATE and parsed.value is None:
        result = await game_service.complete_configuration(parsed.game_id, user_id)
        if record.game.game_type is GameType.DUEL:
            return result, None, texts.INVITE_ALREADY_SENT()
        return result, None, texts.LOBBY_ALREADY_OPEN()

    if action == ACTION_ACCEPT and parsed.value is None:
        result = await game_service.accept_duel(
            parsed.game_id,
            user_id,
            callback.from_user.full_name,
        )
        return result, texts.INVITE_ACCEPTED(), texts.INVITE_ALREADY_ACCEPTED()

    if action == ACTION_DECLINE and parsed.value is None:
        result = await game_service.decline_duel(parsed.game_id, user_id)
        return result, None, texts.INVITE_ALREADY_DECLINED()

    if action == ACTION_JOIN and parsed.value is None:
        result = await game_service.join_lobby(
            parsed.game_id,
            user_id,
            callback.from_user.full_name,
        )
        return result, texts.JOINED(), texts.ALREADY_IN()

    if action == ACTION_LEAVE and parsed.value is None:
        result = await game_service.leave_lobby(parsed.game_id, user_id)
        return result, texts.LEFT_LOBBY(), texts.NOT_IN_GAME()

    if action == ACTION_START and parsed.value is None:
        result = await game_service.start_group(parsed.game_id, user_id)
        return result, None, texts.GAME_ALREADY_STARTED()

    if action == ACTION_CANCEL and parsed.value is None:
        result = await game_service.cancel_prestart_game(parsed.game_id, user_id)
        if record.game.game_type is GameType.DUEL and record.game.status is GameStatus.DUEL_PENDING:
            return result, None, texts.INVITE_ALREADY_WITHDRAWN()
        return result, None, texts.GAME_ALREADY_CANCELLED()

    if action == ACTION_VOTE and parsed.value is not None:
        vote_value = _parse_vote_value(parsed.value)
        if vote_value is None:
            raise DomainError("unknown vote")
        round_number, sign = vote_value
        round_ = record.game.current_round
        if round_ is None or round_.number != round_number:
            raise StaleAction("round is no longer current")
        result = await game_service.vote(
            parsed.game_id,
            user_id,
            round_.id,
            sign,
        )
        return (
            result,
            texts.VOTE_ACCEPTED(sign_label(sign)),
            texts.VOTE_ALREADY(),
        )

    if action == ACTION_STOP:
        stop_round_number = _parse_round_value(parsed.value)
        if stop_round_number is None:
            raise DomainError("unknown stop round")
        current_round = record.game.current_round
        active_round_number = (
            None
            if current_round is not None
            and current_round.number == stop_round_number
            and current_round.status is RoundStatus.PREPARING
            else stop_round_number
        )
        result = await game_service.stop_active_game(
            parsed.game_id,
            user_id,
            round_number=active_round_number,
        )
        return result, None, texts.GAME_ALREADY_FINISHED()

    raise DomainError("unknown game callback")


async def _request_surrender(
    callback: CallbackQuery,
    record: GameRecord,
    parsed: GameCallback,
    rate_limiter: RateLimiter | None,
) -> None:
    round_number = _parse_round_value(parsed.value)
    round_ = record.game.current_round
    if (
        record.game.status is not GameStatus.IN_PROGRESS
        or round_ is None
        or round_number != round_.number
    ):
        await callback.answer(texts.ROUND_ALREADY_FINISHED(), show_alert=True)
        return
    if round_.status is RoundStatus.PREPARING:
        await callback.answer(texts.ROUND_NOT_STARTED(), show_alert=True)
        return
    if round_.status is not RoundStatus.ACTIVE:
        await callback.answer(texts.ROUND_ALREADY_FINISHED(), show_alert=True)
        return
    user_id = callback.from_user.id
    player = record.game.get_player(user_id)
    if (
        player is None
        or player.status is not PlayerStatus.ACTIVE
        or user_id not in round_.participant_ids
    ):
        await callback.answer(texts.NOT_IN_ROUND(), show_alert=True)
        return

    try:
        await callback_bot(callback).send_message(
            chat_id=user_id,
            text=surrender_confirmation_text(record, round_.number),
            parse_mode=ParseMode.HTML,
            reply_markup=surrender_confirmation_keyboard(
                record,
                round_.number,
                user_id,
            ),
        )
    except TelegramRetryAfter:
        raise
    except TelegramAPIError as exc:
        incident = incident_for_action(
            "SURRENDER_DM",
            action=ACTION_SURRENDER,
            record=record,
            status="failed",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.action_failed")
        await callback.answer(render_popup_error(incident), show_alert=True)
        return
    await callback.answer(texts.SURRENDER_CONFIRM_IN_DM())


async def _handle_surrender_confirmation(
    callback: CallbackQuery,
    game_service: GameService,
    game_publisher: GameCardPublisher,
    parsed: GameCallback,
    rate_limiter: RateLimiter | None = None,
) -> None:
    if not isinstance(callback.message, Message):
        await _reject_invalid_callback(callback, rate_limiter, texts.MESSAGE_UNAVAILABLE())
        return
    target = _parse_confirmation_value(parsed.value)
    if target is None:
        await _reject_invalid_callback(callback, rate_limiter, texts.INVALID_BUTTON())
        return
    round_number, user_id = target
    if callback.from_user.id != user_id or callback.message.chat.id != user_id:
        await _reject_invalid_callback(
            callback,
            rate_limiter,
            texts.FOREIGN_STALE_BUTTON(),
        )
        return

    try:
        record = await game_service.get_game(parsed.game_id)
    except StorageError as exc:
        incident = create_incident(
            "GAME_LOAD",
            action=parsed.action,
            game_id=parsed.game_id,
            status="failed",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.load_failed")
        await callback.answer(render_popup_error(incident), show_alert=True)
        return
    if record is None:
        await _reject_invalid_callback(callback, rate_limiter, texts.GAME_NOT_FOUND_CALLBACK())
        return

    round_ = record.game.current_round
    if (
        record.game.status is not GameStatus.IN_PROGRESS
        or round_ is None
        or round_.number != round_number
        or round_.status is not RoundStatus.ACTIVE
    ):
        await callback.answer(texts.ROUND_ALREADY_FINISHED(), show_alert=True)
        return

    code = html.escape(record.public_code, quote=False)
    if parsed.action == ACTION_SURRENDER_CANCEL:
        await callback.answer(texts.SURRENDER_CANCELLED())
        await _safe_edit_confirmation_message(
            callback,
            f"{texts.SURRENDER_CANCELLED()}\n<code>#{code}</code>",
        )
        return

    try:
        result = await game_service.surrender(parsed.game_id, user_id, round_.id)
    except PermissionDenied:
        await callback.answer(texts.SURRENDER_ONLY_PARTICIPANT(), show_alert=True)
        return
    except StaleAction:
        await callback.answer(texts.ROUND_ALREADY_FINISHED(), show_alert=True)
        return
    except StorageError as exc:
        incident = _state_save_incident(
            ACTION_SURRENDER_CONFIRM,
            record,
            status="unknown",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.action_failed")
        await callback.answer(render_popup_error(incident), show_alert=True)
        return
    except DomainError:
        try:
            latest = await game_service.get_game(parsed.game_id) or record
        except StorageError:
            latest = record
        await callback.answer(
            _domain_message(ACTION_SURRENDER_CONFIRM, latest),
            show_alert=True,
        )
        return

    if result.changed:
        await callback.answer(texts.SURRENDER_CONFIRMED())
        await _safe_edit_confirmation_message(
            callback,
            f"{texts.SURRENDER_CONFIRMED()}\n<code>#{code}</code>",
        )
        await game_publisher.publish_after_transition(
            result.record.game.id,
            result.outbox_id,
        )
    else:
        await callback.answer(texts.SURRENDER_ALREADY())
        await _safe_edit_confirmation_message(
            callback,
            texts.SURRENDER_ALREADY_CONFIRMED(),
        )


async def _handle_rematch(
    callback: CallbackQuery,
    game_service: GameService,
    record: GameRecord,
    rate_limiter: RateLimiter | None = None,
    *,
    language_service: LanguageService | None = None,
) -> None:
    if callback.from_user.id != record.game.initiator_id:
        await callback.answer(
            texts.REMATCH_ONLY_INITIATOR(),
            show_alert=True,
        )
        return
    if record.game.status is not GameStatus.FINISHED:
        await callback.answer(
            texts.REMATCH_ONLY_FINISHED(),
            show_alert=True,
        )
        return
    if rate_limiter is not None and not rate_limiter.allow(
        "create",
        chat_id=record.chat_id,
        user_id=callback.from_user.id,
    ):
        await callback.answer(texts.RATE_LIMIT_CREATE_TEXT(), show_alert=True)
        return
    try:
        new_record = await game_service.create_rematch(
            record.game.id,
            callback.from_user.id,
        )
    except InboxUpdateAlreadyProcessed:
        await callback.answer(texts.ACTION_PROCESSED())
        return
    except PermissionDenied:
        await callback.answer(
            texts.REMATCH_ONLY_INITIATOR(),
            show_alert=True,
        )
        return
    except GameNotFound as exc:
        incident = create_incident(
            "GAME_LOAD",
            action=ACTION_REMATCH,
            game_id=record.game.id,
            game_code=record.public_code,
            game_state=record.game.status.value,
            status="failed",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.action_failed")
        await callback.answer(texts.GAME_NOT_FOUND_CALLBACK(), show_alert=True)
        return
    except StorageError as exc:
        incident = incident_for_action(
            "STATE_SAVE",
            action=ACTION_REMATCH,
            record=record,
            status="unknown",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.action_failed")
        await callback.answer(render_popup_error(incident), show_alert=True)
        return
    except DomainError:
        await callback.answer(texts.REMATCH_CANNOT_NOW(), show_alert=True)
        return

    bot = callback_bot(callback)
    group_language = await resolve_chat_language(
        language_service,
        record.chat_id,
    )
    with use_language(group_language):
        card = render_rematch_card(new_record)
    try:
        sent = await bot.send_message(
            chat_id=new_record.chat_id,
            message_thread_id=new_record.thread_id,
            text=card.text,
            parse_mode=ParseMode.HTML,
            reply_markup=card.reply_markup,
        )
    except TelegramRetryAfter as exc:
        incident = incident_for_action(
            "REMATCH_LIMIT",
            action=ACTION_REMATCH,
            record=new_record,
            status="pending",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.action_failed")
        await callback.answer(render_popup_error(incident), show_alert=True)
        return
    except TelegramAPIError as exc:
        if is_ambiguous_telegram_error(exc):
            incident = incident_for_action(
                "REMATCH_UNKNOWN",
                action=ACTION_REMATCH,
                record=new_record,
                status="unknown",
                exception=exc,
            )
            log_incident(logger, incident, event_type="game.action_failed")
            await callback.answer(render_popup_error(incident), show_alert=True)
            return
        incident = incident_for_action(
            "REMATCH_SEND",
            action=ACTION_REMATCH,
            record=new_record,
            status="failed",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.action_failed")
        await _cleanup_creating_game(game_service, new_record.game.id)
        await callback.answer(render_popup_error(incident), show_alert=True)
        return
    try:
        await game_service.confirm_rematch_card(
            new_record.game.id,
            callback.from_user.id,
            sent.message_id,
        )
    except (DomainError, StorageError) as exc:
        incident = incident_for_action(
            "REMATCH_SAVE",
            action=ACTION_REMATCH,
            record=new_record,
            status="unknown",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.action_failed")
        await _cleanup_creating_game(game_service, new_record.game.id)
        await callback.answer(render_popup_error(incident), show_alert=True)
        return
    log_event(
        logger,
        logging.INFO,
        "game_created",
        "Rematch game created",
        game_id=new_record.game.id,
        rematch_of=record.game.id,
        chat_id=record.chat_id,
        game_type=new_record.game.game_type.value,
        status="ready",
    )
    await callback.answer(texts.REMATCH_CREATED())


async def _handle_details_callback(
    callback: CallbackQuery,
    game_service: GameService,
    parsed: GameCallback,
    rate_limiter: RateLimiter | None,
    *,
    language_service: LanguageService | None = None,
) -> None:
    message = callback.message
    if not isinstance(message, Message):
        await _reject_invalid_callback(callback, rate_limiter, texts.MESSAGE_UNAVAILABLE())
        return
    if parsed.action == ACTION_DETAILS_CLOSE:
        try:
            await message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                logger.warning("Failed to close personal details message")
        except TelegramAPIError:
            logger.warning("Failed to close personal details message")
        await callback.answer()
        return
    request = _parse_details_value(parsed.value)
    if request is None:
        await _reject_invalid_callback(callback, rate_limiter, texts.INVALID_BUTTON())
        return
    kind, round_number, page = request
    try:
        record = await game_service.get_game(parsed.game_id)
    except StorageError as exc:
        incident = create_incident(
            "GAME_LOAD",
            action=ACTION_DETAILS,
            game_id=parsed.game_id,
            status="failed",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.load_failed")
        await callback.answer(render_popup_error(incident), show_alert=True)
        return
    if record is None:
        await _reject_invalid_callback(callback, rate_limiter, texts.GAME_NOT_FOUND_CALLBACK())
        return

    is_private_message = message.chat.type == ChatType.PRIVATE or (
        message.chat.id == callback.from_user.id
    )
    if not is_private_message and (
        message.chat.id != record.chat_id
        or message.message_id != record.message_id
        or message.message_thread_id != record.thread_id
    ):
        await _reject_invalid_callback(callback, rate_limiter, texts.STALE_BUTTON())
        return
    game_language = await resolve_chat_language(
        language_service,
        record.chat_id,
    )
    details_language = await resolve_user_language(
        language_service,
        callback.from_user.id,
        fallback=game_language,
    )
    with use_language(details_language):
        details = render_details_page(
            record,
            kind=kind,
            round_number=round_number,
            page=page,
        )
    if details is None:
        await answer_user(
            callback,
            language_service,
            texts.DETAILS_SNAPSHOT_UNAVAILABLE,
            fallback=game_language,
            show_alert=True,
        )
        return
    try:
        if is_private_message:
            try:
                await message.edit_text(
                    details.card.text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=details.card.reply_markup,
                )
            except TelegramBadRequest as exc:
                if "message is not modified" not in str(exc).lower():
                    raise
        else:
            await callback_bot(callback).send_message(
                chat_id=callback.from_user.id,
                text=details.card.text,
                parse_mode=ParseMode.HTML,
                reply_markup=details.card.reply_markup,
            )
    except TelegramForbiddenError, TelegramBadRequest:
        await answer_user(
            callback,
            language_service,
            texts.DETAILS_DM_UNAVAILABLE,
            fallback=game_language,
            show_alert=True,
        )
        return
    except TelegramAPIError as exc:
        incident = incident_for_action(
            "DETAILS_DM",
            action=ACTION_DETAILS,
            record=record,
            status="unknown" if is_ambiguous_telegram_error(exc) else "failed",
            exception=exc,
        )
        log_incident(logger, incident, event_type="game.action_failed")
        await callback.answer(render_popup_error(incident), show_alert=True)
        return
    await callback.answer()


async def _safe_edit_confirmation_message(
    callback: CallbackQuery,
    text: str,
) -> None:
    if not isinstance(callback.message, Message):
        return
    try:
        await callback.message.edit_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=None,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            logger.warning("Failed to edit surrender confirmation message")
    except Exception:
        logger.warning("Failed to edit surrender confirmation message")


def _valid_callback(parsed: GameCallback) -> bool:
    if parsed.action == ACTION_MODE:
        return parsed.value in {VALUE_WIN, VALUE_LOSE}
    if parsed.action == ACTION_TIME:
        return parsed.value in _TIMEOUT_VALUES
    if parsed.action == ACTION_SCREEN:
        return parsed.value in _SCREEN_VALUES
    if parsed.action == ACTION_VOTE:
        return parsed.value is not None and _parse_vote_value(parsed.value) is not None
    if parsed.action == ACTION_SURRENDER:
        return _parse_round_value(parsed.value) is not None
    if parsed.action in {ACTION_SURRENDER_CONFIRM, ACTION_SURRENDER_CANCEL}:
        return parsed.value is not None and _parse_confirmation_value(parsed.value) is not None
    if parsed.action == ACTION_STOP:
        return _parse_round_value(parsed.value) is not None
    if parsed.action == ACTION_DETAILS:
        return parsed.value is not None and _parse_details_value(parsed.value) is not None
    if parsed.action == ACTION_DETAILS_CLOSE:
        return parsed.value is None
    if parsed.action in {
        ACTION_CREATE,
        ACTION_JOIN,
        ACTION_LEAVE,
        ACTION_START,
        ACTION_CANCEL,
        ACTION_ACCEPT,
        ACTION_DECLINE,
        ACTION_REMATCH,
    }:
        return parsed.value is None
    return False


def _parse_round_value(value: str | None) -> int | None:
    if value is None or not value.isdigit():
        return None
    number = int(value)
    return number if number >= 1 else None


def _parse_vote_value(value: str) -> tuple[int, Sign] | None:
    if "." not in value:
        return None
    round_text, sign_text = value.split(".", 1)
    round_number = _parse_round_value(round_text)
    sign = _SIGN_VALUES.get(sign_text)
    if round_number is None or sign is None:
        return None
    return round_number, sign


def _parse_confirmation_value(value: str | None) -> tuple[int, int] | None:
    if value is None or "." not in value:
        return None
    round_text, user_text = value.split(".", 1)
    round_number = _parse_round_value(round_text)
    if round_number is None or not user_text.isdigit():
        return None
    user_id = int(user_text)
    if user_id < 1:
        return None
    return round_number, user_id


def _parse_details_value(value: str | None) -> tuple[str, int | None, int] | None:
    if value is None:
        return None
    parts = value.split(".")
    if len(parts) != 3:
        return None
    kind, round_text, page_text = parts
    if kind not in _DETAILS_KINDS:
        return None
    if not round_text.isdigit() or not page_text.isdigit():
        return None
    round_number = int(round_text)
    page = int(page_text)
    if page < 1 or round_number < 0:
        return None
    if kind in {"current", "round"} and round_number < 1:
        return None
    return kind, (round_number if round_number > 0 else None), page


def _config_expired_message(record: GameRecord) -> str:
    if record.game.game_type is GameType.DUEL:
        return texts.CONFIG_TIME_EXPIRED_DUEL()
    return texts.CONFIG_TIME_EXPIRED_GROUP()


def _stale_message(action: str, record: GameRecord) -> str:
    if action in {
        ACTION_VOTE,
        ACTION_SURRENDER,
        ACTION_SURRENDER_CONFIRM,
        ACTION_STOP,
    }:
        return texts.ROUND_ALREADY_FINISHED()
    if action in {ACTION_MODE, ACTION_TIME, ACTION_CREATE, ACTION_SCREEN} and (
        record.game.status is GameStatus.CONFIGURING
    ):
        return _config_expired_message(record)
    return texts.ACTION_STALE()


def _permission_message(action: str) -> str:
    if action == ACTION_START:
        return texts.PERM_START()
    if action == ACTION_CANCEL:
        return texts.PERM_CANCEL()
    if action == ACTION_STOP:
        return texts.PERM_STOP()
    if action in {ACTION_ACCEPT, ACTION_DECLINE}:
        return texts.INVITE_ONLY_INVITED()
    if action == ACTION_REMATCH:
        return texts.REMATCH_ONLY_INITIATOR()
    if action == ACTION_LEAVE:
        return texts.LEAVE_INITIATOR()
    if action in {ACTION_MODE, ACTION_TIME, ACTION_CREATE, ACTION_SCREEN}:
        return texts.PERM_CONFIG()
    if action == ACTION_VOTE:
        return texts.NOT_IN_ROUND()
    if action in {ACTION_SURRENDER, ACTION_SURRENDER_CONFIRM}:
        return texts.SURRENDER_ONLY_PARTICIPANT()
    return texts.PERM_DEFAULT()


def _config_finished_message(record: GameRecord) -> str:
    if record.game.game_type is GameType.DUEL:
        return texts.DUEL_CONFIG_FINISHED()
    return texts.CONFIG_FINISHED_GROUP()


def _domain_message(
    action: str,
    record: GameRecord,
) -> str:
    status = record.game.status
    round_ = record.game.current_round
    if action == ACTION_VOTE:
        if status is not GameStatus.IN_PROGRESS:
            return texts.GAME_ALREADY_FINISHED()
        if round_ is None or round_.status is RoundStatus.PREPARING:
            return texts.ROUND_NOT_STARTED()
        if round_.status is not RoundStatus.ACTIVE:
            return texts.ROUND_ALREADY_FINISHED()
        return texts.VOTE_LOCKED()
    if action in {ACTION_SURRENDER, ACTION_SURRENDER_CONFIRM}:
        if status is not GameStatus.IN_PROGRESS:
            return texts.GAME_ALREADY_FINISHED()
        if round_ is None or round_.status is not RoundStatus.ACTIVE:
            return texts.ROUND_ALREADY_FINISHED()
        return texts.CANNOT_SURRENDER_NOW()
    if action == ACTION_JOIN:
        if status is GameStatus.IN_PROGRESS:
            return texts.GAME_STARTED_CANT_JOIN()
        return texts.JOIN_ONLY_OPEN_LOBBY()
    if action == ACTION_LEAVE:
        return texts.LEAVE_ONLY_BEFORE_START()
    if action == ACTION_START:
        if status is GameStatus.IN_PROGRESS:
            return texts.GAME_ALREADY_STARTED()
        if status is not GameStatus.LOBBY:
            return texts.FINISH_SETUP_FIRST()
        if len(record.game.players) < 2:
            return texts.NEED_TWO_PLAYERS()
        return texts.CANNOT_START_NOW()
    if action in {ACTION_ACCEPT, ACTION_DECLINE}:
        if status is GameStatus.IN_PROGRESS:
            return texts.DUEL_ALREADY_STARTED()
        if status in (GameStatus.CANCELLED, GameStatus.FINISHED, GameStatus.EXPIRED):
            return texts.INVITE_NOT_ACTIVE()
        return texts.CANNOT_HANDLE_INVITE()
    if action == ACTION_REMATCH:
        if status is not GameStatus.FINISHED:
            return texts.REMATCH_ONLY_FINISHED()
        return texts.REMATCH_CANNOT_NOW()
    if action in {ACTION_MODE, ACTION_TIME, ACTION_CREATE, ACTION_SCREEN}:
        if action == ACTION_CREATE and status is GameStatus.CONFIGURING:
            return texts.CORRUPT_CONFIG()
        return _config_finished_message(record)
    if action == ACTION_CANCEL:
        if status is GameStatus.CANCELLED:
            return texts.GAME_ALREADY_CANCELLED()
        return texts.CANNOT_CANCEL_NOW()
    if action == ACTION_STOP:
        if status is GameStatus.CANCELLED:
            return texts.GAME_ALREADY_CANCELLED()
        if status is not GameStatus.IN_PROGRESS:
            return texts.STOP_ONLY_ACTIVE()
        return texts.CANNOT_STOP_NOW()
    return texts.ACTION_UNAVAILABLE()


async def handle_stop_command(
    message: Message,
    game_service: GameService,
    game_publisher: GameCardPublisher,
    rate_limiter: RateLimiter | None = None,
    language_service: LanguageService | None = None,
) -> None:
    if message.chat.type == ChatType.PRIVATE:
        await message.answer(texts.PRIVATE_STOP_INSTRUCTION(), parse_mode=ParseMode.HTML)
        return
    if message.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    if message.from_user is None or message.from_user.is_bot:
        return
    bot = _message_bot(message)

    parts = (message.text or "").strip().split(maxsplit=1)
    argument = parts[1].strip() if len(parts) > 1 else None
    record: GameRecord | None = None

    if argument:
        code = argument.lstrip("#")
        record = await game_service.get_by_public_code(code)
        if record is None:
            record = await game_service.get_game(code)
        if record is not None and (
            record.chat_id != message.chat.id or record.thread_id != message.message_thread_id
        ):
            record = None
        if record is None:
            await _notify_invalid_command(
                bot,
                message,
                rate_limiter,
                texts.STOP_GAME_NOT_FOUND,
                language_service=language_service,
            )
            return
    elif message.reply_to_message is not None:
        record = await game_service.get_by_card(
            message.chat.id,
            message.reply_to_message.message_id,
        )
        if record is not None and record.thread_id != message.message_thread_id:
            record = None
        if record is None:
            await _notify_invalid_command(
                bot,
                message,
                rate_limiter,
                texts.STOP_REPLY_OR_CODE,
                language_service=language_service,
            )
            return
    else:
        games = await game_service.list_stoppable_games(
            message.chat.id,
            message.message_thread_id,
            message.from_user.id,
        )
        if not games:
            await _notify_invalid_command(
                bot,
                message,
                rate_limiter,
                texts.STOP_NO_ACTIVE,
                language_service=language_service,
            )
            return
        if len(games) > 1:
            codes = ", ".join(f"#{game.public_code}" for game in games)
            example_code = games[0].public_code

            def build_stop_multiple() -> str:
                return texts.STOP_MULTIPLE(codes, example_code)

            await _send_private_notice(
                bot,
                message,
                build_stop_multiple,
                language_service=language_service,
            )
            return
        record = await game_service.get_game(games[0].game_id)
        if record is None:
            await _notify_invalid_command(
                bot,
                message,
                rate_limiter,
                texts.STOP_GAME_NOT_FOUND,
                language_service=language_service,
            )
            return

    if record.game.initiator_id != message.from_user.id:
        await _send_private_notice(
            bot,
            message,
            texts.PERM_STOP,
            language_service=language_service,
        )
        return
    if record.game.status in (GameStatus.FINISHED, GameStatus.CANCELLED, GameStatus.EXPIRED):
        await _send_private_notice(
            bot,
            message,
            texts.GAME_ALREADY_FINISHED,
            language_service=language_service,
        )
        return

    try:
        result = await game_service.stop_game(record.game.id, message.from_user.id)
    except PermissionDenied:
        await _send_private_notice(
            bot,
            message,
            texts.PERM_STOP,
            language_service=language_service,
        )
        return
    except StorageError as exc:
        user_language = await resolve_user_language(
            language_service,
            message.from_user.id,
            fallback=current_language(),
        )
        with use_language(user_language):
            incident = incident_for_action(
                "STATE_SAVE",
                action="stop",
                record=record,
                status="unknown",
                exception=exc,
                summary=N_("Could not confirm the stop"),
                next_step=N_("Check whether the game is still running."),
            )
            log_incident(logger, incident, event_type="game.action_failed")
            error_text = render_user_error(
                incident,
                code=record.public_code,
                round_number=(
                    record.game.current_round.number
                    if record.game.current_round is not None
                    else None
                ),
            )
        await _send_private_notice(
            bot,
            message,
            _constant_builder(error_text),
            language_service=language_service,
        )
        return
    except DomainError:
        await _send_private_notice(
            bot,
            message,
            texts.CANNOT_STOP_NOW,
            language_service=language_service,
        )
        return

    if not result.changed:
        await _send_private_notice(
            bot,
            message,
            texts.GAME_ALREADY_FINISHED,
            language_service=language_service,
        )
        return
    context = current_update_context()
    log_event(
        logger,
        logging.INFO,
        "game_action_accepted",
        "Game stopped by initiator",
        game_id=record.game.id,
        action=ACTION_STOP,
        update_id=context.update_id if context is not None else None,
        chat_id=message.chat.id,
        status="accepted",
    )
    code = html.escape(record.public_code, quote=False)

    def build_stopped() -> str:
        return texts.STOP_STOPPED(code)

    await _send_private_notice(
        bot,
        message,
        build_stopped,
        language_service=language_service,
    )
    await game_publisher.publish_after_transition(record.game.id, result.outbox_id)


def _message_bot(message: Message) -> Bot:
    bot = message.bot
    if bot is None:
        raise RuntimeError("message bot context is missing")
    return bot


def _constant_builder(text: str) -> Callable[[], str]:
    return lambda: text


async def _send_private_notice_to_user(bot: Bot, user_id: int, text: str) -> bool:
    try:
        await bot.send_message(
            chat_id=user_id,
            text=text,
            parse_mode=ParseMode.HTML,
        )
    except TelegramRetryAfter:
        raise
    except TelegramAPIError:
        return False
    return True


async def _send_private_notice(
    bot: Bot,
    message: Message,
    builder: str | Callable[[], str],
    *,
    language_service: LanguageService | None = None,
) -> None:
    assert message.from_user is not None
    await send_private_localized(
        bot,
        user_id=message.from_user.id,
        language_service=language_service,
        builder=builder if callable(builder) else (lambda: builder),
        reply_message=message,
        fallback=current_language(),
    )


def create_router() -> Router:
    router = Router(name="game")
    router.message.register(handle_game_command, Command("game"))
    router.message.register(handle_duel_command, Command("duel"))
    router.message.register(handle_stop_command, Command("stop"))
    router.callback_query.register(handle_game_callback, F.data.startswith("g:"))
    return router
