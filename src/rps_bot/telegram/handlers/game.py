from __future__ import annotations

import html
import logging
from datetime import UTC, datetime

from aiogram import Bot, F, Router
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from rps_bot.application.game_service import GameService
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
from rps_bot.infrastructure.repository_models import (
    GameNotFound,
    GameRecord,
    InboxUpdateAlreadyProcessed,
    StorageError,
    TransitionResult,
)
from rps_bot.observability import MetricsRegistry, error_code, log_event
from rps_bot.telegram.errors import is_ambiguous_telegram_error
from rps_bot.telegram.game_callbacks import (
    ACTION_ACCEPT,
    ACTION_CANCEL,
    ACTION_CREATE,
    ACTION_DECLINE,
    ACTION_JOIN,
    ACTION_LEAVE,
    ACTION_MODE,
    ACTION_REMATCH,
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
    render_game_card,
    render_rematch_card,
    sign_label,
    surrender_confirmation_keyboard,
    surrender_confirmation_text,
)
from rps_bot.telegram.rate_limits import RateLimiter

logger = logging.getLogger(__name__)

PRIVATE_GAME_INSTRUCTION = (
    "Создать игру можно в группе или супергруппе: добавьте бота в чат и отправьте /game."
)
PRIVATE_STOP_INSTRUCTION = (
    "Остановить игру можно в группе или супергруппе: "
    "ответьте /stop на карточку игры или укажите её код."
)
PRIVATE_DUEL_INSTRUCTION = (
    "Создать дуэль можно в группе или супергруппе: "
    "ответьте /duel на сообщение пользователя, которого хотите вызвать."
)
RATE_LIMIT_CREATE_TEXT = "Слишком часто создаёте игры. Попробуйте позже."
RATE_LIMIT_INVALID_TEXT = "Слишком много некорректных запросов. Попробуйте позже."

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


async def handle_game_command(
    message: Message,
    game_service: GameService,
    rate_limiter: RateLimiter | None = None,
) -> None:
    if message.chat.type == ChatType.PRIVATE:
        await message.answer(PRIVATE_GAME_INSTRUCTION, parse_mode=ParseMode.HTML)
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
        await _send_private_notice(bot, message, RATE_LIMIT_CREATE_TEXT)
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
        message,
        game_service,
        record,
        render_game_card(record),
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
    message: Message,
    game_service: GameService,
    record: GameRecord,
    card: GameCard,
) -> None:
    try:
        sent = await message.answer(
            card.text,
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
        raise
    try:
        await game_service.confirm_card(record.game.id, sent.message_id)
    except DomainError, StorageError:
        await _cleanup_creating_game(game_service, record.game.id)
        raise


async def handle_duel_command(
    message: Message,
    game_service: GameService,
    rate_limiter: RateLimiter | None = None,
) -> None:
    if message.chat.type == ChatType.PRIVATE:
        await message.answer(PRIVATE_DUEL_INSTRUCTION, parse_mode=ParseMode.HTML)
        return
    if message.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    if message.from_user is None or message.from_user.is_bot:
        return
    bot = _message_bot(message)
    reply = message.reply_to_message
    if reply is None or reply.from_user is None:
        await _notify_invalid_command(
            bot,
            message,
            rate_limiter,
            "Ответьте /duel на сообщение пользователя, которого хотите вызвать.",
        )
        return
    target = reply.from_user
    if target.is_bot:
        await _notify_invalid_command(
            bot,
            message,
            rate_limiter,
            "Нельзя вызвать бота на дуэль.",
        )
        return
    if target.id == message.from_user.id:
        await _notify_invalid_command(
            bot,
            message,
            rate_limiter,
            "Нельзя вызвать самого себя на дуэль.",
        )
        return
    if rate_limiter is not None and not rate_limiter.allow(
        "create",
        chat_id=message.chat.id,
        user_id=message.from_user.id,
    ):
        await _send_private_notice(bot, message, RATE_LIMIT_CREATE_TEXT)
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
        message,
        game_service,
        record,
        render_game_card(record),
    )


async def _reject_invalid_callback(
    callback: CallbackQuery,
    rate_limiter: RateLimiter | None,
    text: str,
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
    await callback.answer(
        RATE_LIMIT_INVALID_TEXT if limited else text,
        show_alert=True,
    )


async def _notify_invalid_command(
    bot: Bot,
    message: Message,
    rate_limiter: RateLimiter | None,
    text: str,
) -> None:
    limited = False
    if rate_limiter is not None and message.from_user is not None:
        limited = not rate_limiter.allow(
            "invalid",
            chat_id=message.chat.id,
            user_id=message.from_user.id,
        )
    await _send_private_notice(
        bot,
        message,
        RATE_LIMIT_INVALID_TEXT if limited else text,
    )


async def handle_game_callback(
    callback: CallbackQuery,
    game_service: GameService,
    game_publisher: GameCardPublisher,
    rate_limiter: RateLimiter | None = None,
    metrics: MetricsRegistry | None = None,
) -> None:
    parsed = parse_game_callback(callback.data)
    if parsed is None or not _valid_callback(parsed):
        await _reject_invalid_callback(callback, rate_limiter, "Некорректная кнопка")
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
    if not isinstance(callback.message, Message):
        await _reject_invalid_callback(callback, rate_limiter, "Сообщение недоступно")
        return

    try:
        record = await game_service.get_game(parsed.game_id)
    except StorageError:
        await callback.answer("Не удалось загрузить игру", show_alert=True)
        return
    if record is None:
        await _reject_invalid_callback(callback, rate_limiter, "Игра не найдена")
        return

    message = callback.message
    if (
        message.chat.id != record.chat_id
        or message.message_id != record.message_id
        or message.message_thread_id != record.thread_id
    ):
        await _reject_invalid_callback(callback, rate_limiter, "Это устаревшая кнопка")
        return

    if parsed.action == ACTION_CANCEL:
        if record.game.status is GameStatus.CANCELLED:
            await callback.answer("Игра уже отменена.")
            return
        if record.game.status not in (
            GameStatus.CONFIGURING,
            GameStatus.LOBBY,
            GameStatus.DUEL_PENDING,
        ):
            await callback.answer("Отменить игру сейчас нельзя", show_alert=True)
            return
    if parsed.action == ACTION_REMATCH:
        await _handle_rematch(callback, game_service, record, rate_limiter)
        return
    if parsed.action == ACTION_STOP:
        round_number = _parse_round_value(parsed.value)
        round_ = record.game.current_round
        if record.game.status is not GameStatus.IN_PROGRESS:
            await callback.answer("Остановить можно только активную игру.", show_alert=True)
            return
        if (
            round_ is None
            or round_number != round_.number
            or round_.status is not RoundStatus.ACTIVE
        ):
            await callback.answer("Этот раунд уже завершён.", show_alert=True)
            return
    if parsed.action == ACTION_SURRENDER:
        await _request_surrender(callback, record, parsed)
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
        await callback.answer("Все места заняты.", show_alert=True)
        return
    except StaleAction:
        text = _stale_message(parsed.action, record)
        await _reject_invalid_callback(callback, rate_limiter, text)
        return
    except GameNotFound:
        await callback.answer("Игра не найдена", show_alert=True)
        return
    except StorageError as exc:
        log_event(
            logger,
            logging.ERROR,
            "game_action_failed",
            f"Failed to apply game action {parsed.action}",
            game_id=parsed.game_id,
            action=parsed.action,
            status="error",
            error_code=error_code(exc),
        )
        await callback.answer("Не удалось сохранить изменение", show_alert=True)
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
        await callback.answer(success_text)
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
        await callback.answer(unchanged_text)


async def _apply_action(
    parsed: GameCallback,
    callback: CallbackQuery,
    record: GameRecord,
    game_service: GameService,
) -> tuple[TransitionResult, str, str]:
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
        return result, "Режим выбран.", "Этот режим уже выбран."

    if action == ACTION_TIME:
        if parsed.value not in _TIMEOUT_VALUES:
            raise DomainError("unknown timeout")
        result = await game_service.select_round_timeout(
            parsed.game_id,
            user_id,
            _TIMEOUT_VALUES[parsed.value],
        )
        return result, "Время на раунд выбрано.", "Это время уже выбрано."

    if action == ACTION_CREATE and parsed.value is None:
        result = await game_service.complete_configuration(parsed.game_id, user_id)
        if record.game.game_type is GameType.DUEL:
            return result, "Вызов отправлен.", "Вызов уже отправлен."
        return result, "Игра создана. Лобби открыто.", "Лобби уже открыто."

    if action == ACTION_ACCEPT and parsed.value is None:
        result = await game_service.accept_duel(
            parsed.game_id,
            user_id,
            callback.from_user.full_name,
        )
        return result, "Вызов принят. Дуэль началась.", "Вызов уже принят."

    if action == ACTION_DECLINE and parsed.value is None:
        result = await game_service.decline_duel(parsed.game_id, user_id)
        return result, "Вызов отклонён.", "Вызов уже отклонён."

    if action == ACTION_JOIN and parsed.value is None:
        result = await game_service.join_lobby(
            parsed.game_id,
            user_id,
            callback.from_user.full_name,
        )
        return result, "Вы присоединились к игре.", "Вы уже участвуете в игре."

    if action == ACTION_LEAVE and parsed.value is None:
        result = await game_service.leave_lobby(parsed.game_id, user_id)
        return result, "Вы вышли из лобби.", "Вы не участвуете в этой игре."

    if action == ACTION_START and parsed.value is None:
        result = await game_service.start_group(parsed.game_id, user_id)
        return result, "Игра запущена.", "Игра уже запущена."

    if action == ACTION_CANCEL and parsed.value is None:
        result = await game_service.cancel_prestart_game(parsed.game_id, user_id)
        if record.game.game_type is GameType.DUEL and record.game.status is GameStatus.DUEL_PENDING:
            return result, "Вызов отозван.", "Вызов уже отозван."
        return result, "Игра отменена.", "Игра уже отменена."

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
            f"Ваш выбор принят: {sign_label(sign)}.",
            "Ваш выбор уже принят.",
        )

    if action == ACTION_STOP:
        stop_round_number = _parse_round_value(parsed.value)
        if stop_round_number is None:
            raise DomainError("unknown stop round")
        result = await game_service.stop_active_game(
            parsed.game_id,
            user_id,
            round_number=stop_round_number,
        )
        return result, "Игра остановлена.", "Игра уже завершена."

    raise DomainError("unknown game callback")


async def _request_surrender(
    callback: CallbackQuery,
    record: GameRecord,
    parsed: GameCallback,
) -> None:
    round_number = _parse_round_value(parsed.value)
    round_ = record.game.current_round
    if (
        record.game.status is not GameStatus.IN_PROGRESS
        or round_ is None
        or round_number != round_.number
        or round_.status is not RoundStatus.ACTIVE
    ):
        await callback.answer("Этот раунд уже завершён.", show_alert=True)
        return
    user_id = callback.from_user.id
    player = record.game.get_player(user_id)
    if (
        player is None
        or player.status is not PlayerStatus.ACTIVE
        or user_id not in round_.participant_ids
    ):
        await callback.answer("Вы не участвуете в этом раунде.", show_alert=True)
        return

    try:
        await _callback_bot(callback).send_message(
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
    except TelegramAPIError:
        await callback.answer(
            "Не удалось отправить подтверждение. "
            "Откройте личный чат с ботом, отправьте /start и повторите.",
            show_alert=True,
        )
        return
    await callback.answer("Подтвердите сдачу в личном чате с ботом.")


async def _handle_surrender_confirmation(
    callback: CallbackQuery,
    game_service: GameService,
    game_publisher: GameCardPublisher,
    parsed: GameCallback,
    rate_limiter: RateLimiter | None = None,
) -> None:
    if not isinstance(callback.message, Message):
        await _reject_invalid_callback(callback, rate_limiter, "Сообщение недоступно")
        return
    target = _parse_confirmation_value(parsed.value)
    if target is None:
        await _reject_invalid_callback(callback, rate_limiter, "Некорректная кнопка")
        return
    round_number, user_id = target
    if callback.from_user.id != user_id or callback.message.chat.id != user_id:
        await _reject_invalid_callback(
            callback,
            rate_limiter,
            "Это чужая или устаревшая кнопка",
        )
        return

    try:
        record = await game_service.get_game(parsed.game_id)
    except StorageError:
        await callback.answer("Не удалось загрузить игру", show_alert=True)
        return
    if record is None:
        await _reject_invalid_callback(callback, rate_limiter, "Игра не найдена")
        return

    round_ = record.game.current_round
    if (
        record.game.status is not GameStatus.IN_PROGRESS
        or round_ is None
        or round_.number != round_number
        or round_.status is not RoundStatus.ACTIVE
    ):
        await _reject_invalid_callback(callback, rate_limiter, "Это устаревшая кнопка")
        return

    if parsed.action == ACTION_SURRENDER_CANCEL:
        await callback.answer("Сдача отменена.")
        await _safe_edit_confirmation_message(callback, "Сдача отменена.")
        return

    try:
        result = await game_service.surrender(parsed.game_id, user_id, round_.id)
    except PermissionDenied:
        await callback.answer("Сдаться может только активный участник раунда.", show_alert=True)
        return
    except StaleAction:
        await callback.answer("Этот раунд уже завершён.", show_alert=True)
        return
    except StorageError:
        await callback.answer("Не удалось сохранить изменение", show_alert=True)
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
        await callback.answer("Сдача подтверждена.")
        await _safe_edit_confirmation_message(callback, "Сдача подтверждена.")
        await game_publisher.publish_after_transition(
            result.record.game.id,
            result.outbox_id,
        )
    else:
        await callback.answer("Вы уже сдались в этом раунде.")
        await _safe_edit_confirmation_message(callback, "Сдача уже подтверждена.")


async def _handle_rematch(
    callback: CallbackQuery,
    game_service: GameService,
    record: GameRecord,
    rate_limiter: RateLimiter | None = None,
) -> None:
    if callback.from_user.id != record.game.initiator_id:
        await callback.answer(
            "Реванш может запустить только инициатор игры.",
            show_alert=True,
        )
        return
    if record.game.status is not GameStatus.FINISHED:
        await callback.answer(
            "Реванш доступен только для завершённой игры.",
            show_alert=True,
        )
        return
    if rate_limiter is not None and not rate_limiter.allow(
        "create",
        chat_id=record.chat_id,
        user_id=callback.from_user.id,
    ):
        await callback.answer(RATE_LIMIT_CREATE_TEXT, show_alert=True)
        return
    try:
        new_record = await game_service.create_rematch(
            record.game.id,
            callback.from_user.id,
        )
    except InboxUpdateAlreadyProcessed:
        await callback.answer("Действие уже обработано.")
        return
    except PermissionDenied:
        await callback.answer(
            "Реванш может запустить только инициатор игры.",
            show_alert=True,
        )
        return
    except GameNotFound:
        await callback.answer("Игра не найдена", show_alert=True)
        return
    except StorageError:
        await callback.answer("Не удалось сохранить изменение", show_alert=True)
        return
    except DomainError:
        await callback.answer("Реванш сейчас недоступен.", show_alert=True)
        return

    bot = _callback_bot(callback)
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
        log_event(
            logger,
            logging.WARNING,
            "card_creation_rate_limited",
            "Telegram rate limited rematch card creation; awaiting recovery expiry",
            game_id=new_record.game.id,
            rematch_of=record.game.id,
            status="uncertain",
            retry_after=exc.retry_after,
            error_code=error_code(exc),
        )
        await callback.answer(
            "Telegram временно ограничил отправку. "
            "Игра будет закрыта без результата, если карточка не подтвердится.",
            show_alert=True,
        )
        return
    except TelegramAPIError as exc:
        if is_ambiguous_telegram_error(exc):
            log_event(
                logger,
                logging.WARNING,
                "card_creation_uncertain",
                "Rematch card creation result is uncertain; awaiting recovery expiry",
                game_id=new_record.game.id,
                rematch_of=record.game.id,
                status="uncertain",
                error_code=error_code(exc),
            )
            await callback.answer(
                "Не удалось подтвердить отправку карточки. "
                "Игра будет закрыта без результата, если карточка не подтвердится.",
                show_alert=True,
            )
            return
        await _cleanup_creating_game(game_service, new_record.game.id)
        await callback.answer(
            "Не удалось отправить карточку реванша.",
            show_alert=True,
        )
        return
    try:
        await game_service.confirm_rematch_card(
            new_record.game.id,
            callback.from_user.id,
            sent.message_id,
        )
    except DomainError, StorageError:
        await _cleanup_creating_game(game_service, new_record.game.id)
        await callback.answer(
            "Не удалось сохранить карточку реванша.",
            show_alert=True,
        )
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
    await callback.answer("Реванш создан.")


def _callback_bot(callback: CallbackQuery) -> Bot:
    bot = callback.bot
    if bot is None and isinstance(callback.message, Message):
        bot = callback.message.bot
    if bot is None:
        raise RuntimeError("callback bot context is missing")
    return bot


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
            logger.exception("Failed to edit surrender confirmation message")
    except Exception:
        logger.exception("Failed to edit surrender confirmation message")


def _valid_callback(parsed: GameCallback) -> bool:
    if parsed.action == ACTION_MODE:
        return parsed.value in {VALUE_WIN, VALUE_LOSE}
    if parsed.action == ACTION_TIME:
        return parsed.value in _TIMEOUT_VALUES
    if parsed.action == ACTION_VOTE:
        return parsed.value is not None and _parse_vote_value(parsed.value) is not None
    if parsed.action == ACTION_SURRENDER:
        return _parse_round_value(parsed.value) is not None
    if parsed.action in {ACTION_SURRENDER_CONFIRM, ACTION_SURRENDER_CANCEL}:
        return parsed.value is not None and _parse_confirmation_value(parsed.value) is not None
    if parsed.action == ACTION_STOP:
        return _parse_round_value(parsed.value) is not None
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


def _stale_message(action: str, record: GameRecord) -> str:
    if action in {
        ACTION_VOTE,
        ACTION_SURRENDER,
        ACTION_SURRENDER_CONFIRM,
        ACTION_STOP,
    }:
        return "Этот раунд уже завершён."
    if action in {ACTION_MODE, ACTION_TIME, ACTION_CREATE} and (
        record.game.status is GameStatus.CONFIGURING
    ):
        return "Время настройки истекло."
    return "Это действие устарело."


def _permission_message(action: str) -> str:
    if action == ACTION_START:
        return "Начать игру может только её инициатор."
    if action == ACTION_CANCEL:
        return "Отменить игру может только её инициатор."
    if action == ACTION_STOP:
        return "Остановить игру может только её инициатор."
    if action in {ACTION_ACCEPT, ACTION_DECLINE}:
        return "Принять или отклонить вызов может только адресат."
    if action == ACTION_REMATCH:
        return "Реванш может запустить только инициатор игры."
    if action == ACTION_LEAVE:
        return "Инициатор не может покинуть лобби. Отмените игру."
    if action in {ACTION_MODE, ACTION_TIME, ACTION_CREATE}:
        return "Настроить игру может только её инициатор."
    if action == ACTION_VOTE:
        return "Вы не участвуете в этом раунде."
    if action in {ACTION_SURRENDER, ACTION_SURRENDER_CONFIRM}:
        return "Сдаться может только активный участник раунда."
    return "Недостаточно прав для этого действия."


def _domain_message(
    action: str,
    record: GameRecord,
) -> str:
    status = record.game.status
    round_ = record.game.current_round
    if action == ACTION_VOTE:
        if status is not GameStatus.IN_PROGRESS:
            return "Игра уже завершена."
        if round_ is None or round_.status is RoundStatus.PREPARING:
            return "Раунд ещё не начался."
        if round_.status is not RoundStatus.ACTIVE:
            return "Этот раунд уже завершён."
        return "Вы уже сделали выбор. Изменить его нельзя."
    if action in {ACTION_SURRENDER, ACTION_SURRENDER_CONFIRM}:
        if status is not GameStatus.IN_PROGRESS:
            return "Игра уже завершена."
        if round_ is None or round_.status is not RoundStatus.ACTIVE:
            return "Этот раунд уже завершён."
        return "Сейчас сдаться нельзя."
    if action == ACTION_JOIN:
        if status is GameStatus.IN_PROGRESS:
            return "Игра уже запущена. Присоединиться нельзя."
        return "Присоединиться можно только к открытому лобби."
    if action == ACTION_LEAVE:
        return "Покинуть лобби можно только до старта игры."
    if action == ACTION_START:
        if status is GameStatus.IN_PROGRESS:
            return "Игра уже запущена."
        if status is not GameStatus.LOBBY:
            return "Сначала завершите настройку и создайте лобби."
        if len(record.game.players) < 2:
            return "Для запуска нужны минимум два игрока."
        return "Сейчас игру нельзя запустить."
    if action in {ACTION_ACCEPT, ACTION_DECLINE}:
        if status is GameStatus.IN_PROGRESS:
            return "Дуэль уже запущена."
        if status in (GameStatus.CANCELLED, GameStatus.FINISHED, GameStatus.EXPIRED):
            return "Вызов уже неактуален."
        return "Сейчас вызов нельзя обработать."
    if action == ACTION_REMATCH:
        if status is not GameStatus.FINISHED:
            return "Реванш доступен только для завершённой игры."
        return "Сейчас реванш нельзя запустить."
    if action in {ACTION_MODE, ACTION_TIME, ACTION_CREATE}:
        if action == ACTION_CREATE and status is GameStatus.CONFIGURING:
            return "Сначала выберите режим и время на раунд."
        if record.game.game_type is GameType.DUEL:
            return "Настройка вызова уже завершена."
        return "Настройка игры уже завершена."
    if action == ACTION_CANCEL:
        if status is GameStatus.CANCELLED:
            return "Игра уже отменена."
        if status is GameStatus.IN_PROGRESS:
            return "Отменить игру сейчас нельзя"
        return "Игру нельзя отменить в текущем состоянии."
    if action == ACTION_STOP:
        if status is GameStatus.CANCELLED:
            return "Игра уже отменена."
        if status is not GameStatus.IN_PROGRESS:
            return "Остановить можно только активную игру."
        return "Сейчас игру нельзя остановить."
    return "Действие сейчас недоступно."


async def handle_stop_command(
    message: Message,
    game_service: GameService,
    game_publisher: GameCardPublisher,
    rate_limiter: RateLimiter | None = None,
) -> None:
    if message.chat.type == ChatType.PRIVATE:
        await message.answer(PRIVATE_STOP_INSTRUCTION, parse_mode=ParseMode.HTML)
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
                "Игра не найдена.",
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
                "Ответьте /stop на карточку игры или укажите её код.",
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
                "У вас нет активных игр в этом чате.",
            )
            return
        if len(games) > 1:
            codes = ", ".join(f"#{game.public_code}" for game in games)
            await _send_private_notice(
                bot,
                message,
                "У вас несколько активных игр: "
                f"{codes}. Ответьте /stop на карточку или укажите код: /stop #XXXX.",
            )
            return
        record = await game_service.get_game(games[0].game_id)
        if record is None:
            await _notify_invalid_command(
                bot,
                message,
                rate_limiter,
                "Игра не найдена.",
            )
            return

    if record.game.initiator_id != message.from_user.id:
        await _send_private_notice(
            bot,
            message,
            "Остановить игру может только её инициатор.",
        )
        return
    if record.game.status in (GameStatus.FINISHED, GameStatus.CANCELLED, GameStatus.EXPIRED):
        await _send_private_notice(bot, message, "Игра уже завершена.")
        return

    try:
        result = await game_service.stop_game(record.game.id, message.from_user.id)
    except PermissionDenied:
        await _send_private_notice(
            bot,
            message,
            "Остановить игру может только её инициатор.",
        )
        return
    except StorageError:
        await _send_private_notice(bot, message, "Не удалось сохранить изменение.")
        return
    except DomainError:
        await _send_private_notice(
            bot,
            message,
            "Игру нельзя остановить в текущем состоянии.",
        )
        return

    if not result.changed:
        await _send_private_notice(bot, message, "Игра уже завершена.")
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
    await _send_private_notice(bot, message, f"Игра #{code} остановлена.")
    await game_publisher.publish_after_transition(record.game.id, result.outbox_id)


def _message_bot(message: Message) -> Bot:
    bot = message.bot
    if bot is None:
        raise RuntimeError("message bot context is missing")
    return bot


async def _send_private_notice(bot: Bot, message: Message, text: str) -> None:
    assert message.from_user is not None
    try:
        await bot.send_message(
            chat_id=message.from_user.id,
            text=text,
            parse_mode=ParseMode.HTML,
        )
    except TelegramRetryAfter:
        raise
    except TelegramAPIError:
        await message.reply(text, parse_mode=ParseMode.HTML)


def create_router() -> Router:
    router = Router(name="game")
    router.message.register(handle_game_command, Command("game"))
    router.message.register(handle_duel_command, Command("duel"))
    router.message.register(handle_stop_command, Command("stop"))
    router.callback_query.register(handle_game_callback, F.data.startswith("g:"))
    return router
