from __future__ import annotations

import asyncio
import logging
import time
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.types import Update
from pydantic import ValidationError

from rps_bot.application.update_context import (
    UpdateContext,
    reset_current_update_context,
    set_current_update_context,
)
from rps_bot.infrastructure.repository_models import InboxItem
from rps_bot.infrastructure.task_repository import InboxRepository
from rps_bot.observability import MetricsRegistry, error_code, log_event

logger = logging.getLogger(__name__)


class DurablePollingLoop:
    """Persists Telegram batches in PostgreSQL before advancing the offset."""

    def __init__(
        self,
        bot: Bot,
        dispatcher: Dispatcher,
        inbox: InboxRepository,
        metrics: MetricsRegistry,
        *,
        polling_timeout_seconds: int = 20,
        error_backoff_seconds: float = 5.0,
        inbox_retry_delay_seconds: float = 5.0,
        inbox_max_attempts: int = 5,
        limit: int = 100,
        shutdown_handler_timeout_seconds: float = 20.0,
    ) -> None:
        if shutdown_handler_timeout_seconds <= 0:
            raise ValueError("shutdown_handler_timeout_seconds must be positive")
        self._bot = bot
        self._dispatcher = dispatcher
        self._inbox = inbox
        self._metrics = metrics
        self._polling_timeout = polling_timeout_seconds
        self._error_backoff = error_backoff_seconds
        self._inbox_retry_delay = inbox_retry_delay_seconds
        self._inbox_max_attempts = inbox_max_attempts
        self._limit = limit
        self._shutdown_handler_timeout = shutdown_handler_timeout_seconds
        self._offset: int | None = None
        self._stop_requested = False
        self._stop_event = asyncio.Event()
        self._retry_at: dict[int, float] = {}
        self._inflight_task: asyncio.Task[object] | None = None
        self._database_error_pending = False

    def request_stop(self) -> None:
        self._stop_requested = True
        self._stop_event.set()

    async def run(self) -> None:
        try:
            while not self._stop_requested:
                try:
                    await self._run_cycle()
                except asyncio.CancelledError:
                    raise
                except TelegramRetryAfter as exc:
                    self._metrics.increment("telegram_429_total")
                    log_event(
                        logger,
                        logging.WARNING,
                        "telegram_rate_limited",
                        "Telegram rate limited polling; pausing",
                        retry_after=exc.retry_after,
                        status="retry",
                        error_code=error_code(exc),
                    )
                    await self._sleep_interruptible(exc.retry_after)
                except TelegramAPIError as exc:
                    self._metrics.increment("telegram_api_errors_total")
                    log_event(
                        logger,
                        logging.ERROR,
                        "polling_error",
                        "Telegram polling failed",
                        status="error",
                        error_code=error_code(exc),
                    )
                    await self._sleep_interruptible(self._error_backoff)
                except Exception as exc:
                    self._metrics.increment("database_errors_total")
                    self._database_error_pending = True
                    log_event(
                        logger,
                        logging.ERROR,
                        "polling_database_error",
                        "Polling database operation failed",
                        status="error",
                        error_code=error_code(exc),
                    )
                    await self._sleep_interruptible(self._error_backoff)
                else:
                    if self._database_error_pending:
                        self._database_error_pending = False
                        self._metrics.increment("database_reconnected_total")
                        log_event(
                            logger,
                            logging.INFO,
                            "database_reconnected",
                            "Polling recovered after database error",
                            status="ok",
                        )
        except asyncio.CancelledError:
            await self._wait_inflight()
            raise

    async def _run_cycle(self) -> None:
        pending = await self._inbox.list_pending(self._limit)
        ready = self._ready_pending(pending)
        if await self._drain_ready(ready):
            return

        if pending:
            await self._wait_for_pending_retry(pending)
            return

        updates = await self._fetch_updates()
        if updates:
            await self._persist_updates(updates)

    def _ready_pending(self, pending: list[InboxItem]) -> list[InboxItem]:
        self._prepare_restored_retries(pending)
        now = time.monotonic()
        return [item for item in pending if self._retry_at.get(item.update_id, now) <= now]

    async def _drain_ready(self, ready: list[InboxItem]) -> bool:
        if not ready:
            return False
        for item in ready:
            if self._stop_requested:
                return True
            await self._process_item(item)
        return True

    def _prepare_restored_retries(self, pending: list[InboxItem]) -> None:
        now = time.monotonic()
        for item in pending:
            if item.update_id not in self._retry_at and item.attempts > 0:
                self._retry_at[item.update_id] = now + self._retry_delay_for(item.attempts)

    def _retry_delay_for(self, attempts: int) -> float:
        exponent = max(attempts - 1, 0)
        return float(
            min(
                self._inbox_retry_delay * (2**exponent),
                max(self._inbox_retry_delay * 60, 300.0),
            )
        )

    async def _wait_for_pending_retry(self, pending: list[InboxItem]) -> None:
        now = time.monotonic()
        earliest = min(
            (self._retry_at.get(item.update_id, now) for item in pending),
            default=now,
        )
        await self._sleep_interruptible(max(0.0, earliest - now))

    async def _sleep_interruptible(self, seconds: float) -> None:
        if seconds <= 0 or self._stop_requested:
            return
        with suppress(TimeoutError):
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)

    async def _fetch_updates(self) -> list[Update]:
        fetch_task = asyncio.create_task(
            self._bot.get_updates(
                offset=self._offset,
                limit=self._limit,
                timeout=self._polling_timeout,
            )
        )
        stop_task = asyncio.create_task(self._stop_event.wait())
        try:
            done, _ = await asyncio.wait(
                {fetch_task, stop_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if fetch_task in done:
                stop_task.cancel()
                with suppress(asyncio.CancelledError):
                    await stop_task
                return await fetch_task
            fetch_task.cancel()
            with suppress(asyncio.CancelledError):
                await fetch_task
            self._stop_requested = True
            return []
        except asyncio.CancelledError:
            fetch_task.cancel()
            stop_task.cancel()
            for task in (fetch_task, stop_task):
                with suppress(Exception, asyncio.CancelledError):
                    await task
            raise

    async def _persist_updates(self, updates: list[Update]) -> None:
        max_update_id = max(update.update_id for update in updates)
        items = [(update.update_id, update.model_dump(mode="json")) for update in updates]
        inserted = await self._inbox.enqueue_batch(items)
        self._offset = max_update_id + 1
        self._metrics.increment("updates_received_total", len(updates))
        duplicates = len(updates) - inserted
        if duplicates:
            self._metrics.increment("updates_duplicate_total", duplicates)
        log_event(
            logger,
            logging.INFO,
            "updates_persisted",
            "Persisted Telegram update batch",
            update_count=len(updates),
            persisted_count=inserted,
            duplicate_count=duplicates,
            status="persisted",
        )

    async def _process_item(self, item: InboxItem) -> None:
        if self._stop_requested:
            return
        try:
            update = Update.model_validate(item.payload, context={"bot": self._bot})
        except ValidationError as exc:
            self._metrics.increment("updates_failed_total")
            self._metrics.increment("updates_dead_lettered_total")
            with suppress(Exception):
                await self._inbox.record_failure(item.update_id, max_attempts=1)
            self._retry_at.pop(item.update_id, None)
            log_event(
                logger,
                logging.ERROR,
                "update_invalid",
                "Stored update payload is invalid",
                update_id=item.update_id,
                status="failed",
                error_code=error_code(exc),
            )
            return

        context = UpdateContext(
            update_id=item.update_id,
            received_at=item.received_at,
            started_monotonic=time.monotonic(),
        )
        token = set_current_update_context(context)
        failure: BaseException | None = None
        try:
            await self._run_handler(update, context)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            failure = exc
        finally:
            reset_current_update_context(token)
        failure = context.failure or failure
        if failure is not None:
            await self._handle_handler_failure(item, failure)
            return

        await self._inbox.mark_processed(item.update_id)
        self._retry_at.pop(item.update_id, None)
        duration = time.monotonic() - context.started_monotonic
        self._metrics.increment("updates_processed_total")
        self._metrics.observe("update_processing_duration_seconds", duration)
        log_event(
            logger,
            logging.INFO,
            "update_processed",
            "Telegram update processed",
            update_id=item.update_id,
            status="processed",
            duration_seconds=round(duration, 6),
        )

    async def _handle_handler_failure(
        self,
        item: InboxItem,
        failure: BaseException,
    ) -> None:
        self._metrics.increment("updates_failed_total")
        rate_limit = failure if isinstance(failure, TelegramRetryAfter) else None
        if rate_limit is not None:
            self._metrics.increment("telegram_429_total")
        status, attempts = await self._inbox.record_failure(
            item.update_id,
            max_attempts=self._inbox_max_attempts,
        )
        if status == "processed":
            self._retry_at.pop(item.update_id, None)
            log_event(
                logger,
                logging.WARNING,
                "update_failed_after_commit",
                "Update failed after its state change was committed",
                update_id=item.update_id,
                status="processed",
                error_code=error_code(failure),
            )
            return
        if status == "failed":
            self._retry_at.pop(item.update_id, None)
            self._metrics.increment("updates_dead_lettered_total")
            log_event(
                logger,
                logging.ERROR,
                "update_dead_lettered",
                "Telegram update failed permanently after retries",
                update_id=item.update_id,
                status="failed",
                attempts=attempts,
                error_code=error_code(failure),
            )
            return
        if rate_limit is not None:
            delay = float(max(rate_limit.retry_after, 0))
        else:
            delay = self._retry_delay_for(attempts)
        self._retry_at[item.update_id] = time.monotonic() + delay
        log_event(
            logger,
            logging.WARNING,
            "update_retry_scheduled",
            "Telegram update failed; retry scheduled",
            update_id=item.update_id,
            status="pending",
            attempts=attempts,
            retry_delay_seconds=delay,
            retry_after=rate_limit.retry_after if rate_limit is not None else None,
            error_code=error_code(failure),
        )

    async def _wait_for_task_bounded(
        self,
        task: asyncio.Task[object],
        context: UpdateContext | None = None,
    ) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._shutdown_handler_timeout
        while not task.done():
            remaining = deadline - loop.time()
            if remaining <= 0:
                task.cancel()
                with suppress(Exception, asyncio.CancelledError):
                    await task
                self._metrics.increment("shutdown_handler_timeouts_total")
                log_event(
                    logger,
                    logging.WARNING,
                    "handler_shutdown_timeout",
                    "In-flight handler exceeded graceful shutdown timeout",
                    update_id=context.update_id if context is not None else None,
                    status="timeout",
                )
                return True
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=remaining)
            except asyncio.CancelledError:
                if task.done():
                    self._record_task_failure(task, context)
                    return False
                continue
            except TimeoutError:
                if task.done():
                    self._record_task_failure(task, context)
                    return False
                continue
            except Exception as exc:
                if context is not None and context.failure is None:
                    context.failure = exc
                return False
        return False

    @staticmethod
    def _record_task_failure(
        task: asyncio.Task[object],
        context: UpdateContext | None,
    ) -> None:
        if context is None or context.failure is not None:
            return
        if task.cancelled():
            context.failure = asyncio.CancelledError("handler cancelled")
            return
        task_error = task.exception()
        if task_error is not None:
            context.failure = task_error

    async def _run_handler(self, update: Update, context: UpdateContext) -> None:
        handler_task = asyncio.create_task(self._dispatcher.feed_update(self._bot, update))
        self._inflight_task = handler_task
        stop_wait = asyncio.create_task(self._stop_event.wait())
        try:
            while not handler_task.done() and not self._stop_requested:
                done, _ = await asyncio.wait(
                    {handler_task, stop_wait},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if handler_task in done or stop_wait in done:
                    break
            if handler_task.done():
                await handler_task
            else:
                timed_out = await self._wait_for_task_bounded(handler_task, context)
                if timed_out and context.failure is None:
                    context.failure = TimeoutError("in-flight handler exceeded shutdown timeout")
        except asyncio.CancelledError:
            self._stop_requested = True
            self._stop_event.set()
            await self._wait_for_task_bounded(handler_task, context)
            if handler_task.done() and not handler_task.cancelled():
                task_error = handler_task.exception()
                if task_error is not None and context.failure is None:
                    context.failure = task_error
            raise
        finally:
            stop_wait.cancel()
            with suppress(Exception, asyncio.CancelledError):
                await stop_wait
            if self._inflight_task is handler_task:
                self._inflight_task = None

    async def _wait_inflight(self) -> None:
        task = self._inflight_task
        if task is None or task.done():
            return
        await self._wait_for_task_bounded(task)


class DurableWebhookInboxLoop(DurablePollingLoop):
    """Drains inbox updates saved by webhook requests without calling getUpdates."""

    def __init__(
        self,
        bot: Bot,
        dispatcher: Dispatcher,
        inbox: InboxRepository,
        metrics: MetricsRegistry,
        *,
        error_backoff_seconds: float = 5.0,
        inbox_retry_delay_seconds: float = 5.0,
        inbox_max_attempts: int = 5,
        limit: int = 100,
        shutdown_handler_timeout_seconds: float = 20.0,
        idle_poll_interval_seconds: float = 1.0,
    ) -> None:
        if idle_poll_interval_seconds <= 0:
            raise ValueError("idle_poll_interval_seconds must be positive")
        super().__init__(
            bot,
            dispatcher,
            inbox,
            metrics,
            polling_timeout_seconds=1,
            error_backoff_seconds=error_backoff_seconds,
            inbox_retry_delay_seconds=inbox_retry_delay_seconds,
            inbox_max_attempts=inbox_max_attempts,
            limit=limit,
            shutdown_handler_timeout_seconds=shutdown_handler_timeout_seconds,
        )
        self._wake_event = asyncio.Event()
        self._idle_poll_interval = idle_poll_interval_seconds

    def notify(self) -> None:
        self._wake_event.set()

    async def _run_cycle(self) -> None:
        self._wake_event.clear()
        pending = await self._inbox.list_pending(self._limit)
        if await self._drain_ready(self._ready_pending(pending)):
            return
        timeout = self._idle_poll_interval
        if pending:
            now = time.monotonic()
            earliest = min(
                (self._retry_at.get(item.update_id, now) for item in pending),
                default=now,
            )
            timeout = max(0.0, min(earliest - now, self._idle_poll_interval))
        await self._wait_for_work(wait_seconds=timeout)

    async def _wait_for_work(self, *, wait_seconds: float) -> None:
        if self._stop_requested:
            return
        wake_task = asyncio.create_task(self._wake_event.wait())
        stop_task = asyncio.create_task(self._stop_event.wait())
        try:
            await asyncio.wait(
                {wake_task, stop_task},
                timeout=wait_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
        except asyncio.CancelledError:
            raise
        finally:
            for task in (wake_task, stop_task):
                task.cancel()
                with suppress(Exception, asyncio.CancelledError):
                    await task
