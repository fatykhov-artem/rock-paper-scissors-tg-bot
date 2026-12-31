from __future__ import annotations

import asyncio
import logging

from rps_bot.application.game_service import GameService
from rps_bot.domain.enums import RoundStatus
from rps_bot.domain.errors import DomainError
from rps_bot.observability import MetricsRegistry, error_code, log_event
from rps_bot.telegram.game_delivery import GameCardPublisher

logger = logging.getLogger(__name__)


class GameDeadlineWorker:
    def __init__(
        self,
        game_service: GameService,
        publisher: GameCardPublisher,
        *,
        interval_seconds: float = 1.0,
        metrics: MetricsRegistry | None = None,
        inbox_retention_seconds: int = 86400,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        if inbox_retention_seconds < 1:
            raise ValueError("inbox_retention_seconds must be positive")
        self._service = game_service
        self._publisher = publisher
        self._interval = interval_seconds
        self._metrics = metrics or MetricsRegistry()
        self._inbox_retention_seconds = inbox_retention_seconds

    @property
    def metrics(self) -> MetricsRegistry:
        return self._metrics

    async def run(self) -> None:
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._metrics.increment("worker_errors_total")
                log_event(
                    logger,
                    logging.ERROR,
                    "worker_cycle_failed",
                    "Game deadline worker cycle failed",
                    status="error",
                    error_code=error_code(exc),
                )
            await asyncio.sleep(self._interval)

    async def run_once(self) -> int:
        processed = await self._activate_preparing_rounds()
        await self._expire_due_rounds()
        await self._expire_inactive_games()
        await self._expire_configuring_games()
        processed += await self._expire_creating_games()
        processed += await self._publisher.deliver_due_outbox()
        processed += await self._cleanup_terminal_games()
        await self._cleanup_inbox()
        await self._publish_metrics()
        return processed

    async def _activate_preparing_rounds(self) -> int:
        processed = 0
        for game_id in await self._service.list_preparing_round_game_ids():
            try:
                record = await self._publisher.recover_preparing_round(game_id)
                if (
                    record is not None
                    and record.game.current_round is not None
                    and record.game.current_round.status is RoundStatus.ACTIVE
                ):
                    processed += 1
            except Exception as exc:
                self._metrics.increment("worker_errors_total")
                log_event(
                    logger,
                    logging.ERROR,
                    "worker_item_failed",
                    f"Failed to activate preparing round for game {game_id}",
                    game_id=game_id,
                    status="error",
                    error_code=error_code(exc),
                )
        return processed

    async def _expire_due_rounds(self) -> None:
        for game_id in await self._service.list_due_round_game_ids():
            try:
                result = await self._service.expire_round(game_id)
            except DomainError:
                continue
            except Exception as exc:
                self._metrics.increment("worker_errors_total")
                log_event(
                    logger,
                    logging.ERROR,
                    "worker_item_failed",
                    f"Failed to expire round for game {game_id}",
                    game_id=game_id,
                    status="error",
                    error_code=error_code(exc),
                )
                continue
            if result.changed:
                self._metrics.increment("rounds_expired_total")
                log_event(
                    logger,
                    logging.INFO,
                    "round_expired",
                    "Round deadline expired",
                    game_id=game_id,
                    status=result.record.game.status.value,
                    error_code=None,
                )

    async def _expire_inactive_games(self) -> None:
        for game_id in await self._service.list_inactive_game_ids():
            try:
                result = await self._service.expire_inactive_game(game_id)
            except DomainError:
                continue
            except Exception as exc:
                self._metrics.increment("worker_errors_total")
                log_event(
                    logger,
                    logging.ERROR,
                    "worker_item_failed",
                    f"Failed to expire inactive game {game_id}",
                    game_id=game_id,
                    status="error",
                    error_code=error_code(exc),
                )
                continue
            if result.changed:
                self._metrics.increment("games_inactive_expired_total")
                log_event(
                    logger,
                    logging.INFO,
                    "game_expired_inactive",
                    "Untimed game expired by inactivity",
                    game_id=game_id,
                    status="expired",
                )

    async def _expire_configuring_games(self) -> None:
        for game_id in await self._service.list_expired_configuring_game_ids():
            try:
                result = await self._service.expire_configuring_game(game_id)
            except DomainError:
                continue
            except Exception as exc:
                self._metrics.increment("worker_errors_total")
                log_event(
                    logger,
                    logging.ERROR,
                    "worker_item_failed",
                    f"Failed to expire configuring game {game_id}",
                    game_id=game_id,
                    status="error",
                    error_code=error_code(exc),
                )
                continue
            if result.changed:
                self._metrics.increment("games_configuring_expired_total")
                log_event(
                    logger,
                    logging.INFO,
                    "game_expired_configuring",
                    "Abandoned configuration expired",
                    game_id=game_id,
                    status="expired",
                )

    async def _expire_creating_games(self) -> int:
        processed = 0
        for game_id in await self._service.list_expired_creating_game_ids():
            try:
                result = await self._service.expire_creating_game(game_id)
            except DomainError:
                continue
            except Exception as exc:
                self._metrics.increment("worker_errors_total")
                log_event(
                    logger,
                    logging.ERROR,
                    "worker_item_failed",
                    f"Failed to expire unconfirmed creating game {game_id}",
                    game_id=game_id,
                    status="error",
                    error_code=error_code(exc),
                )
                continue
            if result.changed:
                processed += 1
                self._metrics.increment("games_creating_expired_total")
                log_event(
                    logger,
                    logging.INFO,
                    "creating_game_expired",
                    "Unconfirmed creating game expired without result",
                    game_id=game_id,
                    status="expired",
                )
                await self._publisher.notify_uncertain_creating_failed(result.record)
        return processed

    async def _cleanup_terminal_games(self) -> int:
        processed = 0
        for game_id in await self._service.list_cleanup_ready_game_ids():
            try:
                if await self._service.cleanup_operational_data(game_id):
                    processed += 1
            except Exception as exc:
                self._metrics.increment("worker_errors_total")
                log_event(
                    logger,
                    logging.ERROR,
                    "worker_item_failed",
                    f"Failed to clean operational data for game {game_id}",
                    game_id=game_id,
                    status="error",
                    error_code=error_code(exc),
                )
        return processed

    async def _cleanup_inbox(self) -> None:
        try:
            removed = await self._service.cleanup_finished_inbox(self._inbox_retention_seconds)
        except Exception as exc:
            self._metrics.increment("database_errors_total")
            log_event(
                logger,
                logging.ERROR,
                "inbox_cleanup_failed",
                "Failed to clean finished inbox rows",
                status="error",
                error_code=error_code(exc),
            )
            return
        if removed:
            self._metrics.increment("inbox_cleaned_total", removed)

    async def _publish_metrics(self) -> None:
        try:
            gauges = await self._service.collect_metrics()
        except Exception as exc:
            self._metrics.increment("database_errors_total")
            log_event(
                logger,
                logging.ERROR,
                "metrics_collection_failed",
                "Failed to collect database metrics",
                status="error",
                error_code=error_code(exc),
            )
            return
        for name, value in gauges.items():
            self._metrics.set_gauge(name, value)
        self._metrics.increment("worker_cycles_total")
        log_event(
            logger,
            logging.INFO,
            "metrics_snapshot",
            "Game worker metrics snapshot",
            metrics=self._metrics.snapshot(),
        )
