from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import (
    AnswerCallbackQuery,
    DeleteWebhook,
    EditMessageReplyMarkup,
    EditMessageText,
    GetChatMember,
    GetMe,
    GetUpdates,
    GetWebhookInfo,
    SendMessage,
    SetMyCommands,
    SetWebhook,
    TelegramMethod,
)
from aiogram.types import (
    BotFullInfo,
    Chat,
    ChatMemberAdministrator,
    ChatMemberMember,
    Message,
    Update,
    User,
    WebhookInfo,
)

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
        block_edit: bool = False,
    ) -> None:
        super().__init__()
        self.requests: list[TelegramMethod[Any]] = []
        self.closed = False
        self.get_updates_started = asyncio.Event()
        self.set_webhook_called = asyncio.Event()
        self.webhook_info_url = ""
        self.delete_webhook_result = True
        self.delete_webhook_failures: list[Exception] = []
        self.get_webhook_info_failures: list[Exception] = []
        self.send_started = asyncio.Event()
        self.release_send = asyncio.Event()
        self.edit_started = asyncio.Event()
        self.release_edit = asyncio.Event()
        self._pending_updates = list(pending_updates or [])
        self._block_send = block_send
        self._block_edit = block_edit
        self._next_message_id = 1000
        self.message_ids: list[int] = []
        self.admin_users: set[tuple[int, int]] = set()
        self.edit_failures: list[Exception] = []
        self.send_failures: list[Exception] = []
        self.get_updates_failures: list[Exception] = []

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
            if self.get_updates_failures:
                raise self.get_updates_failures.pop(0)
            if self._pending_updates:
                pending = self._pending_updates
                self._pending_updates = []
                return [
                    Update.model_validate(update.model_dump(), context={"bot": bot})
                    for update in pending
                ]
            await asyncio.Event().wait()
        if isinstance(method, SendMessage):
            if self.send_failures:
                raise self.send_failures.pop(0)
            if self._block_send:
                self.send_started.set()
                await self.release_send.wait()
            self._next_message_id += 1
            self.message_ids.append(self._next_message_id)
            return self._message(
                message_id=self._next_message_id,
                chat_id=method.chat_id,
                text=method.text,
            )
        if isinstance(method, EditMessageText):
            if self.edit_failures:
                raise self.edit_failures.pop(0)
            if self._block_edit:
                self.edit_started.set()
                await self.release_edit.wait()
            return self._message(
                message_id=method.message_id or 1,
                chat_id=method.chat_id or TEST_CHAT_ID,
                text=method.text,
            )
        if isinstance(method, EditMessageReplyMarkup):
            return self._message(
                message_id=method.message_id or 1,
                chat_id=method.chat_id or TEST_CHAT_ID,
                text=None,
            )
        if isinstance(method, GetChatMember):
            user = User(id=method.user_id, is_bot=False, first_name="User")
            if (method.chat_id, method.user_id) in self.admin_users:
                return ChatMemberAdministrator.model_construct(
                    status="administrator",
                    user=user,
                    can_be_edited=False,
                    is_anonymous=False,
                    can_manage_chat=True,
                    can_delete_messages=True,
                    can_manage_video_chats=True,
                    can_restrict_members=True,
                    can_promote_members=False,
                    can_change_info=False,
                    can_invite_users=True,
                    can_post_stories=False,
                    can_edit_stories=False,
                    can_delete_stories=False,
                    can_post_messages=True,
                    can_edit_messages=True,
                    can_pin_messages=True,
                    can_manage_topics=True,
                    can_manage_direct_messages=False,
                )
            return ChatMemberMember.model_construct(status="member", user=user)
        if isinstance(method, SetMyCommands):
            return True
        if isinstance(method, GetWebhookInfo):
            if self.get_webhook_info_failures:
                raise self.get_webhook_info_failures.pop(0)
            return WebhookInfo(
                url=self.webhook_info_url,
                has_custom_certificate=False,
                pending_update_count=0,
            )
        if isinstance(method, SetWebhook):
            self.webhook_info_url = method.url
            self.set_webhook_called.set()
            return True
        if isinstance(method, DeleteWebhook):
            if self.delete_webhook_failures:
                raise self.delete_webhook_failures.pop(0)
            if self.delete_webhook_result:
                self.webhook_info_url = ""
            return self.delete_webhook_result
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
    game_service: object | None = None,
    language_service: object | None = None,
) -> tuple[Bot, Dispatcher, RecordingSession]:
    session = session or RecordingSession()
    bot = Bot(token=TEST_BOT_TOKEN, session=session)
    return bot, create_dispatcher(game_service, language_service), session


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
    user_id: int = TEST_USER_ID,
    message_id: int | None = None,
    message_thread_id: int | None = None,
    reply_to_message_id: int | None = None,
    reply_to_user_id: int | None = 42,
    reply_to_first_name: str = "Test",
    reply_to_username: str = "test_bot",
    reply_to_is_bot: bool = True,
    reply_to_has_user: bool = True,
    language_code: str | None = None,
) -> Update:
    message_text = text or f"/{command}"
    chat: dict[str, Any] = {"id": chat_id, "type": chat_type}
    if chat_type != "private":
        chat["title"] = "Test <Group>"

    sender: dict[str, Any] = {
        "id": user_id,
        "is_bot": False,
        "first_name": first_name,
        "last_name": last_name,
    }
    if language_code is not None:
        sender["language_code"] = language_code
    message: dict[str, Any] = {
        "message_id": message_id if message_id is not None else 50 + update_id,
        "date": int(datetime.now(UTC).timestamp()),
        "chat": chat,
        "from": sender,
        "text": message_text,
    }
    if message_thread_id is not None:
        message["message_thread_id"] = message_thread_id
        message["is_topic_message"] = True
    if reply_to_message_id is not None:
        reply: dict[str, Any] = {
            "message_id": reply_to_message_id,
            "date": int(datetime.now(UTC).timestamp()),
            "chat": chat,
            "text": "Game card",
        }
        if reply_to_has_user:
            target: dict[str, Any] = {
                "id": reply_to_user_id,
                "is_bot": reply_to_is_bot,
                "first_name": reply_to_first_name,
            }
            if reply_to_is_bot and reply_to_username:
                target["username"] = reply_to_username
            reply["from"] = target
        message["reply_to_message"] = reply
    payload: dict[str, Any] = {"update_id": update_id, "message": message}
    if with_command_entity:
        payload["message"]["entities"] = [
            {
                "type": "bot_command",
                "offset": 0,
                "length": len(message_text.split(maxsplit=1)[0]),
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
    user_id: int = TEST_USER_ID,
    chat_id: int = -1001234567890,
    chat_type: str = "supergroup",
    message_id: int = 777,
    message_thread_id: int | None = None,
    callback_id: str = "callback-1",
    language_code: str | None = None,
) -> Update:
    sender: dict[str, Any] = {
        "id": user_id,
        "is_bot": False,
        "first_name": first_name,
        "last_name": last_name,
    }
    if language_code is not None:
        sender["language_code"] = language_code
    callback_query: dict[str, Any] = {
        "id": callback_id,
        "from": sender,
        "chat_instance": "test-chat-instance",
        "data": data,
    }
    if include_message:
        message: dict[str, Any] = {
            "message_id": message_id,
            "date": int(datetime.now(UTC).timestamp()),
            "chat": {"id": chat_id, "type": chat_type, "title": "Group"},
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
        if message_thread_id is not None:
            message["message_thread_id"] = message_thread_id
            message["is_topic_message"] = True
        callback_query["message"] = message
    return Update.model_validate(
        {
            "update_id": update_id,
            "callback_query": callback_query,
        }
    )


def make_my_chat_member_update(
    *,
    update_id: int = 900,
    chat_id: int = -1001,
    chat_type: str = "group",
    actor_id: int = TEST_USER_ID,
    old_status: str = "left",
    new_status: str = "member",
    language_code: str | None = None,
) -> Update:
    actor: dict[str, Any] = {
        "id": actor_id,
        "is_bot": False,
        "first_name": "Adder",
    }
    if language_code is not None:
        actor["language_code"] = language_code
    bot_user = {
        "id": 42,
        "is_bot": True,
        "first_name": "Test",
        "username": "test_bot",
    }

    def chat_member(status: str) -> dict[str, Any]:
        member: dict[str, Any] = {"status": status, "user": bot_user}
        if status == "kicked":
            member["until_date"] = 0
        return member

    return Update.model_validate(
        {
            "update_id": update_id,
            "my_chat_member": {
                "chat": {"id": chat_id, "type": chat_type, "title": "Group"},
                "from": actor,
                "date": int(datetime.now(UTC).timestamp()),
                "old_chat_member": chat_member(old_status),
                "new_chat_member": chat_member(new_status),
            },
        }
    )
