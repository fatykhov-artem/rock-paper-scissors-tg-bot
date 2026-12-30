from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import (
    AnswerCallbackQuery,
    EditMessageText,
    GetMe,
    GetUpdates,
    SendMessage,
    TelegramMethod,
)
from aiogram.types import BotFullInfo, Chat, Message, Update

from rps_bot.telegram.router import create_dispatcher

TEST_BOT_TOKEN = "42:TEST_TOKEN"
TEST_USER_ID = 7
TEST_CHAT_ID = 1001


class RecordingSession(BaseSession):
    """In-memory Telegram Bot API double that records outgoing method calls."""

    def __init__(
        self,
        *,
        pending_updates: list[Update] | None = None,
        block_send: bool = False,
    ) -> None:
        super().__init__()
        self.requests: list[TelegramMethod[Any]] = []
        self.closed = False
        self.get_updates_started = asyncio.Event()
        self.send_started = asyncio.Event()
        self.release_send = asyncio.Event()
        self._pending_updates = list(pending_updates or [])
        self._block_send = block_send
        self._next_message_id = 1000

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,
    ) -> Any:
        del timeout
        self.requests.append(method)

        if isinstance(method, GetMe):
            return BotFullInfo(
                id=42,
                is_bot=True,
                first_name="Test",
                can_join_groups=True,
                can_read_all_group_messages=False,
                supports_guest_queries=False,
                supports_inline_queries=False,
                needs_inline_query_location=False,
                can_connect_to_business=False,
                has_main_web_app=False,
                has_topics_enabled=False,
                allows_users_to_create_topics=False,
                has_topic_sidebar=False,
                can_manage_bots=False,
                supports_join_request_queries=False,
                username="test_bot",
                active_usernames=["test_bot", "alt_test_bot"],
            )
        if isinstance(method, GetUpdates):
            self.get_updates_started.set()
            if self._pending_updates:
                pending = self._pending_updates
                self._pending_updates = []
                return [
                    Update.model_validate(update.model_dump(), context={"bot": bot})
                    for update in pending
                ]
            await asyncio.Event().wait()
        if isinstance(method, SendMessage):
            if self._block_send:
                self.send_started.set()
                await self.release_send.wait()
            self._next_message_id += 1
            return self._message(
                message_id=self._next_message_id,
                chat_id=method.chat_id,
                text=method.text,
            )
        if isinstance(method, EditMessageText):
            return self._message(
                message_id=method.message_id or 1,
                chat_id=method.chat_id or TEST_CHAT_ID,
                text=method.text,
            )
        if isinstance(method, AnswerCallbackQuery):
            return True
        raise AssertionError(f"Unexpected Telegram method: {type(method).__name__}")

    async def stream_content(
        self,
        url: str,
        headers: dict[str, Any] | None = None,
        timeout: int = 30,
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ) -> AsyncGenerator[bytes]:
        del url, headers, timeout, chunk_size, raise_for_status
        if False:
            yield b""

    async def close(self) -> None:
        self.closed = True

    @staticmethod
    def _message(message_id: int, chat_id: int, text: str | None) -> Message:
        return Message(
            message_id=message_id,
            date=datetime.now(UTC),
            chat=Chat(id=chat_id, type="private"),
            text=text,
        )


def create_test_bot_and_dispatcher(
    session: RecordingSession | None = None,
) -> tuple[Bot, Dispatcher, RecordingSession]:
    session = session or RecordingSession()
    bot = Bot(token=TEST_BOT_TOKEN, session=session)
    return bot, create_dispatcher(), session


def make_command_update(
    *,
    update_id: int,
    command: str,
    chat_type: str,
    chat_id: int,
    text: str | None = None,
    first_name: str = "Alice",
    last_name: str | None = "<Admin>",
    with_command_entity: bool = True,
) -> Update:
    message_text = text or f"/{command}"
    chat: dict[str, Any] = {"id": chat_id, "type": chat_type}
    if chat_type != "private":
        chat["title"] = "Test <Group>"

    payload: dict[str, Any] = {
        "update_id": update_id,
        "message": {
            "message_id": 50 + update_id,
            "date": int(datetime.now(UTC).timestamp()),
            "chat": chat,
            "from": {
                "id": TEST_USER_ID,
                "is_bot": False,
                "first_name": first_name,
                "last_name": last_name,
            },
            "text": message_text,
        },
    }
    if with_command_entity:
        payload["message"]["entities"] = [
            {
                "type": "bot_command",
                "offset": 0,
                "length": len(message_text),
            }
        ]
    return Update.model_validate(payload)


def make_callback_update(
    *,
    update_id: int = 100,
    data: str = "ping:check",
    first_name: str = "Alice",
    last_name: str | None = "<Admin>",
    include_message: bool = True,
) -> Update:
    callback_query: dict[str, Any] = {
        "id": "callback-1",
        "from": {
            "id": TEST_USER_ID,
            "is_bot": False,
            "first_name": first_name,
            "last_name": last_name,
        },
        "chat_instance": "test-chat-instance",
        "data": data,
    }
    if include_message:
        callback_query["message"] = {
            "message_id": 777,
            "date": int(datetime.now(UTC).timestamp()),
            "chat": {"id": -1001234567890, "type": "supergroup", "title": "Group"},
            "text": "Ping",
            "reply_markup": {
                "inline_keyboard": [
                    [
                        {
                            "text": "Check",
                            "callback_data": "ping:check",
                        }
                    ]
                ]
            },
        }
    return Update.model_validate(
        {
            "update_id": update_id,
            "callback_query": callback_query,
        }
    )
