from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from datetime import datetime, timedelta

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter

from rps_bot.application.game_service import GameService
from rps_bot.application.language_service import LanguageService
from rps_bot.domain.enums import GameStatus, GameType, RoundStatus
from rps_bot.i18n import DEFAULT_LANGUAGE, N_, current_language, use_language
from rps_bot.infrastructure.repository_models import GameRecord, OutboxItem
from rps_bot.infrastructure.task_repository import OutboxRepository
from rps_bot.observability import MetricsRegistry, error_code, log_event
from rps_bot.telegram.error_reporting import (
    incident_for_card_render,
    log_incident,
    render_user_error,
)
from rps_bot.telegram.game_views import render_game_card

logger = logging.getLogger(__name__)

_RETRY_MAX_SECONDS = 60


def _backoff_seconds(attempts: int, max_seconds: int = _RETRY_MAX_SECONDS) -> int:
    return int(min(2 ** max(attempts + 1, 1), max_seconds))


async def edit_game_card(
    bot: Bot,
    record: GameRecord,
    language_service: LanguageService | None = None,
) -> bool:
    if record.message_id is None:
        return False
    language = (
        await language_service.resolve_chat_language(
            record.chat_id,
            fallback=DEFAULT_LANGUAGE,
        )
        if language_service is not None
        else current_language()
    )
    with use_language(language):
        card = render_game_card(record)
    try:
        await bot.edit_message_text(
            chat_id=record.chat_id,
            message_id=record.message_id,
            text=card.text,
            parse_mode=ParseMode.HTML,
            reply_markup=card.reply_markup,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise
    return True


class GameCardPublisher:
    def __init__(
        self,
        bot: Bot,
        game_service: GameService,
        outbox_repository: OutboxRepository,
        *,
        metrics: MetricsRegistry | None = None,
        max_backoff_seconds: int = _RETRY_MAX_SECONDS,
        language_service: LanguageService | None = None,
    ) -> None:
        self._bot = bot
        self._service = game_service
        self._outbox = outbox_repository
        self._metrics = metrics
        self._max_backoff = max_backoff_seconds
        self._language_service = language_service
        self._locks: dict[str, asyncio.Lock] = {}
        self._logger = logger

    def _lock_for(self, game_id: str) -> asyncio.Lock:
        return self._locks.setdefault(game_id, asyncio.Lock())

    def _backoff(self, attempts: int) -> int:
        return _backoff_seconds(attempts, self._max_backoff)

    def _observe(self, name: str, value: float) -> None:
        if self._metrics is not None:
            self._metrics.observe(name, value)

    def _increment(self, name: str, amount: float = 1.0) -> None:
        if self._metrics is not None:
            self._metrics.increment(name, amount)

    async def _edit_record(self, record: GameRecord) -> bool:
        started = time.monotonic()
        try:
            return await edit_game_card(
                self._bot,
                record,
                language_service=self._language_service,
            )
        finally:
            self._observe("card_edit_duration_seconds", time.monotonic() - started)

    async def _observe_delivery_delay(self, created_at: datetime) -> None:
        try:
            now = await self._service.server_now()
        except Exception:
            return
        self._observe("card_delivery_delay_seconds", max(0.0, (now - created_at).total_seconds()))

    async def _publish_latest_locked(self, game_id: str) -> GameRecord | None:
        record = await self._service.get_game(game_id)
        if record is None:
            return None
        if record.message_id is None:
            return record
        if (
            record.game.status is GameStatus.IN_PROGRESS
            and record.game.current_round is not None
            and record.game.current_round.status is RoundStatus.PREPARING
        ):
            if not await self._edit_record(record):
                return record
            activated = await self._service.ensure_round_active(game_id)
            latest = await self._service.get_game(game_id) or activated.record
            latest_round = latest.game.current_round
            if latest.game.status is not GameStatus.IN_PROGRESS or (
                latest_round is not None and latest_round.status is RoundStatus.ACTIVE
            ):
                await self._edit_record(latest)
            return latest
        await self._edit_record(record)
        return record

    async def publish_latest(self, game_id: str) -> GameRecord | None:
        async with self._lock_for(game_id):
            return await self._publish_latest_locked(game_id)

    async def _reschedule_for_game(
        self,
        game_id: str,
        delay_seconds: int,
    ) -> None:
        try:
            retry_at = await self._service.server_now() + timedelta(seconds=delay_seconds)
            await self._outbox.reschedule_pending_for_game(game_id, retry_at)
        except Exception as exc:
            self._increment("database_errors_total")
            log_event(
                logger,
                logging.ERROR,
                "card_reschedule_failed",
                "Failed to reschedule card delivery",
                game_id=game_id,
                status="error",
                error_code=error_code(exc),
            )

    async def _schedule_recovery_retry(
        self,
        game_id: str,
        expected_version: int,
        delay_seconds: int,
    ) -> None:
        try:
            retry_at = await self._service.server_now() + timedelta(seconds=delay_seconds)
            await self._outbox.reschedule_or_enqueue_for_game(
                game_id,
                retry_at,
                "card.update",
                expected_version,
                {},
            )
        except Exception as exc:
            self._increment("database_errors_total")
            log_event(
                logger,
                logging.ERROR,
                "card_recovery_schedule_failed",
                "Failed to schedule card recovery",
                game_id=game_id,
                status="error",
                error_code=error_code(exc),
            )

    def _log_rate_limit(self, game_id: str, retry_after: int) -> None:
        self._increment("telegram_429_total")
        log_event(
            logger,
            logging.WARNING,
            "telegram_rate_limited",
            f"Telegram rate limited card update for game {game_id}; retry after {retry_after}",
            game_id=game_id,
            retry_after=retry_after,
            status="retry",
        )

    def _log_delivery_failure(self, game_id: str, exc: BaseException) -> None:
        self._increment("card_delivery_failures_total")
        log_event(
            logger,
            logging.ERROR,
            "card_delivery_failed",
            f"Failed to update card for game {game_id}; delivery will be retried",
            game_id=game_id,
            status="retry",
            error_code=error_code(exc),
        )

    async def publish_after_transition(
        self,
        game_id: str,
        outbox_id: int | None = None,
    ) -> GameRecord | None:
        async with self._lock_for(game_id):
            item: OutboxItem | None = None
            if outbox_id is not None:
                item = await self._outbox.get(outbox_id)
                if item is not None:
                    if item.status != "pending":
                        return await self._service.get_game(game_id)
                    now = await self._service.server_now()
                    if item.next_attempt_at > now:
                        return None
            try:
                record = await self._publish_latest_locked(game_id)
            except TelegramRetryAfter as exc:
                self._log_rate_limit(game_id, exc.retry_after)
                if outbox_id is not None:
                    await self._reschedule_for_game(game_id, exc.retry_after)
                return None
            except Exception as exc:
                self._log_delivery_failure(game_id, exc)
                if outbox_id is not None:
                    await self._reschedule_for_game(game_id, self._backoff(0))
                return None
            if record is not None and outbox_id is not None and record.message_id is not None:
                await self._outbox.mark_pending_sent(outbox_id)
                self._increment("card_updates_delivered_total")
                if item is not None:
                    await self._observe_delivery_delay(item.created_at)
                log_event(
                    logger,
                    logging.INFO,
                    "card_delivered",
                    "Game card refreshed",
                    game_id=game_id,
                    status="sent",
                    outbox_id=outbox_id,
                )
            return record

    async def recover_preparing_round(self, game_id: str) -> GameRecord | None:
        async with self._lock_for(game_id):
            record = await self._service.get_game(game_id)
            if record is None:
                return None
            if not (
                record.game.status is GameStatus.IN_PROGRESS
                and record.game.current_round is not None
                and record.game.current_round.status is RoundStatus.PREPARING
            ):
                return record
            if await self._outbox.has_pending(game_id):
                return record
            try:
                return await self._publish_latest_locked(game_id)
            except TelegramRetryAfter as exc:
                self._log_rate_limit(game_id, exc.retry_after)
                await self._schedule_recovery_retry(
                    game_id,
                    record.version,
                    exc.retry_after,
                )
                return None
            except Exception as exc:
                self._log_delivery_failure(game_id, exc)
                await self._schedule_recovery_retry(
                    game_id,
                    record.version,
                    self._backoff(0),
                )
                return None

    async def notify_uncertain_creating_failed(self, record: GameRecord) -> None:
        chat_language = (
            await self._language_service.resolve_chat_language(
                record.chat_id,
                fallback=DEFAULT_LANGUAGE,
            )
            if self._language_service is not None
            else current_language()
        )
        user_language = (
            await self._language_service.resolve_user_language(
                record.game.initiator_id,
                fallback=chat_language,
            )
            if self._language_service is not None
            else chat_language
        )
        with use_language(user_language):
            reason = (
                N_("Could not confirm the card was sent. Reply /duel to your opponent's message.")
                if record.game.game_type is GameType.DUEL
                else N_("Could not confirm the card was sent. Start a new game with /game.")
            )
            incident = incident_for_card_render(
                record,
                action="initial_card_send",
                status="unknown",
                summary=N_("Game not created"),
                next_step=reason,
            )
            log_incident(self._logger, incident, event_type="card.creation_failed")
            text = render_user_error(incident, code=record.public_code)
        try:
            await self._bot.send_message(
                chat_id=record.game.initiator_id,
                text=text,
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            self._increment("telegram_notification_failures_total")
            log_event(
                logger,
                logging.WARNING,
                "card_creation_notice_failed",
                "Failed to notify initiator about unconfirmed card",
                game_id=record.game.id,
                status="failed",
                error_code=error_code(exc),
            )
        else:
            log_event(
                logger,
                logging.INFO,
                "card_creation_expired_notified",
                "Initiator notified about unconfirmed card expiry",
                game_id=record.game.id,
                status="notified",
            )

    async def _deliver_due_group(
        self,
        game_id: str,
        group: list[OutboxItem],
    ) -> int:
        async with self._lock_for(game_id):
            if await self._outbox.has_pending_future(game_id):
                return 0
            try:
                record = await self._publish_latest_locked(game_id)
            except TelegramRetryAfter as exc:
                self._log_rate_limit(game_id, exc.retry_after)
                await self._reschedule_for_game(game_id, exc.retry_after)
                return 0
            except Exception as exc:
                self._log_delivery_failure(game_id, exc)
                max_attempts = max((item.attempts for item in group), default=0)
                await self._reschedule_for_game(
                    game_id,
                    self._backoff(max_attempts),
                )
                return 0
            if record is None or record.message_id is None:
                return 0
            for item in group:
                await self._outbox.mark_pending_sent(item.id)
            self._increment("card_updates_delivered_total", len(group))
            oldest = min(item.created_at for item in group)
            await self._observe_delivery_delay(oldest)
            log_event(
                logger,
                logging.INFO,
                "card_delivered",
                "Game card refreshed from outbox",
                game_id=game_id,
                status="sent",
                outbox_count=len(group),
            )
            return len(group)

    async def deliver_due_outbox(self, limit: int = 100) -> int:
        items = await self._outbox.list_due_pending(limit)
        grouped: dict[str, list[OutboxItem]] = defaultdict(list)
        for item in items:
            grouped[item.game_id].append(item)

        delivered = 0
        for game_id, group in grouped.items():
            delivered += await self._deliver_due_group(game_id, group)
        return delivered
