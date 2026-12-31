from __future__ import annotations

import hmac
import logging
from typing import TYPE_CHECKING, Any

from aiogram import Bot
from aiogram.types import Update
from aiohttp import web
from pydantic import ValidationError

from rps_bot.observability import MetricsRegistry, error_code, log_event

if TYPE_CHECKING:
    from rps_bot.infrastructure.task_repository import InboxRepository
    from rps_bot.telegram.polling import DurableWebhookInboxLoop

logger = logging.getLogger(__name__)

WEBHOOK_SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"
MAX_WEBHOOK_BODY_BYTES = 1_048_576
WEBHOOK_ALLOWED_UPDATES = ("message", "callback_query", "my_chat_member")


class WebhookEndpoint:
    def __init__(
        self,
        *,
        bot: Bot,
        inbox: InboxRepository,
        metrics: MetricsRegistry,
        processor: DurableWebhookInboxLoop,
        secret_token: str,
    ) -> None:
        self._bot = bot
        self._inbox = inbox
        self._metrics = metrics
        self._processor = processor
        self._secret_token = secret_token.encode("ascii")

    async def handle(self, request: web.Request) -> web.Response:
        provided = request.headers.get(WEBHOOK_SECRET_HEADER)
        if provided is None or not hmac.compare_digest(
            provided.encode("utf-8"),
            self._secret_token,
        ):
            self._metrics.increment("webhook_unauthorized_total")
            log_event(
                logger,
                logging.WARNING,
                "webhook_unauthorized",
                "Rejected webhook request with invalid secret token",
                status="rejected",
            )
            return web.Response(status=401, text="unauthorized")

        try:
            payload: Any = await request.json()
        except ValueError, UnicodeDecodeError:
            self._metrics.increment("webhook_invalid_total")
            log_event(
                logger,
                logging.WARNING,
                "webhook_invalid_request",
                "Rejected webhook request with invalid JSON",
                status="failed",
            )
            return web.Response(status=400, text="invalid request")
        if not isinstance(payload, dict):
            self._metrics.increment("webhook_invalid_total")
            log_event(
                logger,
                logging.WARNING,
                "webhook_invalid_request",
                "Rejected webhook request with non-object payload",
                status="failed",
            )
            return web.Response(status=400, text="invalid request")

        try:
            update = Update.model_validate(payload, context={"bot": self._bot})
        except ValidationError as exc:
            self._metrics.increment("webhook_invalid_total")
            log_event(
                logger,
                logging.WARNING,
                "webhook_invalid_update",
                "Rejected malformed webhook update",
                status="failed",
                error_code=error_code(exc),
            )
            return web.Response(status=400, text="invalid update")

        try:
            inserted = await self._inbox.enqueue(
                update.update_id,
                update.model_dump(mode="json"),
            )
        except Exception as exc:
            self._metrics.increment("database_errors_total")
            log_event(
                logger,
                logging.ERROR,
                "webhook_persist_failed",
                "Failed to persist webhook update",
                update_id=update.update_id,
                status="error",
                error_code=error_code(exc),
            )
            return web.Response(status=500, text="storage error")

        self._metrics.increment("updates_received_total")
        if inserted:
            log_event(
                logger,
                logging.INFO,
                "update_persisted",
                "Persisted webhook update",
                update_id=update.update_id,
                status="persisted",
            )
        else:
            self._metrics.increment("updates_duplicate_total")
            log_event(
                logger,
                logging.INFO,
                "webhook_update_duplicate",
                "Ignored duplicate webhook update",
                update_id=update.update_id,
                status="duplicate",
            )
        self._processor.notify()
        return web.Response(status=200, text="ok")


def build_webhook_app(
    *,
    bot: Bot,
    inbox: InboxRepository,
    metrics: MetricsRegistry,
    processor: DurableWebhookInboxLoop,
    secret_token: str,
    webhook_path: str,
) -> web.Application:
    app = web.Application(client_max_size=MAX_WEBHOOK_BODY_BYTES)
    endpoint = WebhookEndpoint(
        bot=bot,
        inbox=inbox,
        metrics=metrics,
        processor=processor,
        secret_token=secret_token,
    )
    app.router.add_post(webhook_path, endpoint.handle)
    return app


async def start_webhook_server(
    app: web.Application,
    *,
    host: str,
    port: int,
) -> web.AppRunner:
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host=host, port=port)
    try:
        await site.start()
    except Exception:
        await runner.cleanup()
        raise
    return runner
