from __future__ import annotations

import json
import logging

import pytest
from aiohttp.test_utils import TestClient, TestServer

from rps_bot.observability import MetricsRegistry
from rps_bot.telegram.webhook import (
    MAX_WEBHOOK_BODY_BYTES,
    WEBHOOK_SECRET_HEADER,
    build_webhook_app,
)
from tests.support.telegram import (
    RecordingSession,
    create_test_bot_and_dispatcher,
    make_command_update,
)

WEBHOOK_PATH = "/telegram/webhook"
SECRET = "test-secret-token"
RAW_PAYLOAD_MARKER = "RAW_UPDATE_PAYLOAD_MARKER"


class FakeInbox:
    def __init__(self) -> None:
        self.items: dict[int, dict[str, object]] = {}
        self.fail_with: Exception | None = None

    async def enqueue(self, update_id: int, payload: dict[str, object]) -> bool:
        if self.fail_with is not None:
            raise self.fail_with
        if update_id in self.items:
            return False
        self.items[update_id] = payload
        return True


class FakeProcessor:
    def __init__(self) -> None:
        self.notifications = 0

    def notify(self) -> None:
        self.notifications += 1


def _valid_update(*, marker: str | None = None) -> dict[str, object]:
    update = make_command_update(
        update_id=800,
        command="start",
        chat_type="private",
        chat_id=1001,
        first_name=marker or "Alice",
    )
    return update.model_dump(mode="json")


async def _make_client(
    *,
    inbox: FakeInbox | None = None,
    processor: FakeProcessor | None = None,
    metrics: MetricsRegistry | None = None,
    secret: str = SECRET,
    webhook_path: str = WEBHOOK_PATH,
) -> tuple[TestClient, FakeInbox, FakeProcessor, MetricsRegistry]:
    inbox = inbox or FakeInbox()
    processor = processor or FakeProcessor()
    metrics = metrics or MetricsRegistry()
    bot, _, _ = create_test_bot_and_dispatcher(session=RecordingSession())
    app = build_webhook_app(
        bot=bot,
        inbox=inbox,  # type: ignore[arg-type]
        metrics=metrics,
        processor=processor,  # type: ignore[arg-type]
        secret_token=secret,
        webhook_path=webhook_path,
    )
    client = TestClient(TestServer(app))
    await client.start_server()
    return client, inbox, processor, metrics


async def test_valid_webhook_persists_update_before_acknowledging() -> None:
    client, inbox, processor, metrics = await _make_client()
    try:
        response = await client.post(
            WEBHOOK_PATH,
            data=json.dumps(_valid_update()),
            headers={WEBHOOK_SECRET_HEADER: SECRET},
        )
        assert response.status == 200
        assert inbox.items.keys() == {800}
        assert inbox.items[800]["update_id"] == 800
        assert processor.notifications == 1
        assert metrics.snapshot()["counters"]["updates_received_total"] == 1
    finally:
        await client.close()


async def test_duplicate_webhook_update_is_acknowledged_without_reprocessing() -> None:
    client, inbox, processor, metrics = await _make_client()
    try:
        payload = json.dumps(_valid_update())
        headers = {WEBHOOK_SECRET_HEADER: SECRET}
        first = await client.post(WEBHOOK_PATH, data=payload, headers=headers)
        second = await client.post(WEBHOOK_PATH, data=payload, headers=headers)
        assert first.status == 200
        assert second.status == 200
        assert len(inbox.items) == 1
        counters = metrics.snapshot()["counters"]
        assert counters["updates_received_total"] == 2
        assert counters["updates_duplicate_total"] == 1
        assert processor.notifications == 2
    finally:
        await client.close()


@pytest.mark.parametrize("headers", [{}, {WEBHOOK_SECRET_HEADER: "wrong"}])
async def test_webhook_rejects_missing_or_invalid_secret(
    headers: dict[str, str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="rps_bot.telegram.webhook")
    client, inbox, processor, metrics = await _make_client()
    try:
        response = await client.post(
            WEBHOOK_PATH,
            data=json.dumps(_valid_update()),
            headers=headers,
        )
        assert response.status == 401
        assert inbox.items == {}
        assert processor.notifications == 0
        assert metrics.snapshot()["counters"]["webhook_unauthorized_total"] == 1
        assert SECRET not in caplog.text
        assert "wrong" not in caplog.text
        assert caplog.records
    finally:
        await client.close()


@pytest.mark.parametrize(
    "body",
    [
        f"{{not-json {RAW_PAYLOAD_MARKER}".encode(),
        json.dumps([RAW_PAYLOAD_MARKER]).encode(),
        json.dumps({"update_id": "x", "marker": RAW_PAYLOAD_MARKER}).encode(),
        json.dumps({"update_id": 1, "message": {"bad": True, "text": RAW_PAYLOAD_MARKER}}).encode(),
    ],
)
async def test_webhook_rejects_malformed_requests_without_persisting(
    body: bytes,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="rps_bot.telegram.webhook")
    client, inbox, processor, _ = await _make_client()
    try:
        response = await client.post(
            WEBHOOK_PATH,
            data=body,
            headers={WEBHOOK_SECRET_HEADER: SECRET},
        )
        assert response.status == 400
        assert inbox.items == {}
        assert processor.notifications == 0
        assert RAW_PAYLOAD_MARKER not in caplog.text
        assert SECRET not in caplog.text
        assert caplog.records
    finally:
        await client.close()


async def test_webhook_returns_server_error_when_persistence_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR, logger="rps_bot.telegram.webhook")
    inbox = FakeInbox()
    inbox.fail_with = RuntimeError("database unavailable")
    client, _, processor, metrics = await _make_client(inbox=inbox)
    try:
        response = await client.post(
            WEBHOOK_PATH,
            data=json.dumps(_valid_update(marker=RAW_PAYLOAD_MARKER)),
            headers={WEBHOOK_SECRET_HEADER: SECRET},
        )
        assert response.status == 500
        assert inbox.items == {}
        assert processor.notifications == 0
        assert metrics.snapshot()["counters"]["database_errors_total"] == 1
        assert "webhook_persist_failed" in caplog.text or any(
            getattr(record, "event_type", None) == "webhook_persist_failed"
            for record in caplog.records
        )
        assert RAW_PAYLOAD_MARKER not in caplog.text
        assert SECRET not in caplog.text
    finally:
        await client.close()


async def test_webhook_rejects_oversized_body_without_persisting() -> None:
    client, inbox, processor, _ = await _make_client()
    try:
        response = await client.post(
            WEBHOOK_PATH,
            data=b" " * (MAX_WEBHOOK_BODY_BYTES + 1),
            headers={WEBHOOK_SECRET_HEADER: SECRET},
        )
        assert response.status == 413
        assert inbox.items == {}
        assert processor.notifications == 0
    finally:
        await client.close()


async def test_webhook_only_accepts_post_on_configured_path() -> None:
    client, inbox, processor, _ = await _make_client()
    try:
        wrong_path = await client.post(
            "/other",
            data=json.dumps(_valid_update()),
            headers={WEBHOOK_SECRET_HEADER: SECRET},
        )
        wrong_method = await client.get(
            WEBHOOK_PATH,
            headers={WEBHOOK_SECRET_HEADER: SECRET},
        )
        assert wrong_path.status == 404
        assert wrong_method.status == 405
        assert inbox.items == {}
        assert processor.notifications == 0
    finally:
        await client.close()
