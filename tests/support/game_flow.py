from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.methods import (
    AnswerCallbackQuery,
    EditMessageText,
    SendMessage,
    TelegramMethod,
)
from aiogram.types import Update

from rps_bot.application.game_service import GameService
from rps_bot.application.language_service import LanguageService
from rps_bot.infrastructure.database import Database
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.language_repository import LanguageRepository
from rps_bot.infrastructure.repository_models import GameRecord
from rps_bot.infrastructure.task_repository import OutboxRepository
from rps_bot.observability import MetricsRegistry
from rps_bot.telegram.game_delivery import GameCardPublisher
from rps_bot.telegram.rate_limits import RateLimiter
from tests.support.language import seed_russian_language
from tests.support.storage import connect_repository
from tests.support.telegram import (
    RecordingSession,
    create_test_bot_and_dispatcher,
    make_callback_update,
    make_command_update,
)

CHAT_ID = -1001234567890
THREAD_ID = 77


class SequenceFactory:
    def __init__(self, values: Iterable[str]) -> None:
        self._values = iter(values)

    def __call__(self) -> str:
        return next(self._values)


async def create_game_test_app(
    database_url: str,
    *,
    max_players: int = 20,
    inactivity_timeout_seconds: int = 86400,
    creating_timeout_seconds: int = 60,
    game_ids: Iterable[str] = ("game-1", "game-2", "game-3"),
    public_codes: Iterable[str] = ("A1B2", "C3D4", "E5F6"),
    round_ids: Iterable[str] = ("round-1", "round-2", "round-3"),
    block_edit: bool = False,
    rate_limiter: RateLimiter | None = None,
    seed_russian: bool = True,
) -> tuple[
    Database,
    GameRepository,
    GameService,
    Bot,
    Dispatcher,
    RecordingSession,
]:
    database, repository = await connect_repository(database_url)
    if seed_russian:
        await seed_russian_language(database.pool)
    service = GameService(
        repository,
        max_players=max_players,
        inactivity_timeout_seconds=inactivity_timeout_seconds,
        creating_timeout_seconds=creating_timeout_seconds,
        game_id_factory=SequenceFactory(game_ids),
        public_code_factory=SequenceFactory(public_codes),
        round_id_factory=SequenceFactory(round_ids),
    )
    language_service = LanguageService(LanguageRepository(database.pool))
    session = RecordingSession(block_edit=block_edit)
    bot, dispatcher, session = create_test_bot_and_dispatcher(
        session=session,
        game_service=service,
        language_service=language_service,
    )
    metrics = MetricsRegistry()
    limiter = rate_limiter or RateLimiter(
        game_create_limit=5,
        game_create_window_seconds=60,
        invalid_request_limit=10,
        invalid_request_window_seconds=60,
    )
    publisher = GameCardPublisher(
        bot,
        service,
        OutboxRepository(database.pool),
        metrics=metrics,
        language_service=language_service,
    )
    dispatcher["game_publisher"] = publisher
    dispatcher["metrics"] = metrics
    dispatcher["rate_limiter"] = limiter
    return database, repository, service, bot, dispatcher, session


async def feed_update(bot: Bot, dispatcher: Dispatcher, update: Update) -> None:
    bound = Update.model_validate(update.model_dump(), context={"bot": bot})
    await dispatcher.feed_update(bot, bound)


class UpdateCounter:
    def __init__(self, start: int = 100) -> None:
        self.value = start

    def next(self) -> int:
        self.value += 1
        return self.value


async def send_game_command(
    bot: Bot,
    dispatcher: Dispatcher,
    session: RecordingSession,
    counter: UpdateCounter,
    *,
    user_id: int = 1,
    name: str = "Alice",
    chat_id: int = CHAT_ID,
    thread_id: int | None = THREAD_ID,
    chat_type: str = "supergroup",
    command: str = "game",
    text: str | None = None,
    reply_to_message_id: int | None = None,
    reply_to_user_id: int | None = 42,
    reply_to_first_name: str = "Test",
    reply_to_is_bot: bool = True,
    reply_to_has_user: bool = True,
) -> list[TelegramMethod[Any]]:
    before = len(session.requests)
    update = make_command_update(
        update_id=counter.next(),
        command=command,
        text=text,
        chat_type=chat_type,
        chat_id=chat_id,
        user_id=user_id,
        first_name=name,
        last_name=None,
        message_thread_id=thread_id,
        reply_to_message_id=reply_to_message_id,
        reply_to_user_id=reply_to_user_id,
        reply_to_first_name=reply_to_first_name,
        reply_to_is_bot=reply_to_is_bot,
        reply_to_has_user=reply_to_has_user,
    )
    await feed_update(bot, dispatcher, update)
    return session.requests[before:]


async def click_game_callback(
    bot: Bot,
    dispatcher: Dispatcher,
    session: RecordingSession,
    counter: UpdateCounter,
    *,
    data: str,
    record: GameRecord | None,
    user_id: int = 1,
    name: str = "User",
    message_id: int | None = None,
    chat_id: int | None = None,
    thread_id: int | None = ...,
    chat_type: str = "supergroup",
) -> list[TelegramMethod[Any]]:
    before = len(session.requests)
    update_id = counter.next()
    if record is None:
        target_chat = CHAT_ID if chat_id is None else chat_id
        target_message = 1 if message_id is None else message_id
        target_thread = THREAD_ID if thread_id is ... else thread_id
    else:
        target_chat = record.chat_id if chat_id is None else chat_id
        target_message = record.message_id if message_id is None else message_id
        target_thread = record.thread_id if thread_id is ... else thread_id
    assert target_message is not None
    update: Update = make_callback_update(
        update_id=update_id,
        data=data,
        user_id=user_id,
        first_name=name,
        last_name=None,
        chat_id=target_chat,
        chat_type=chat_type,
        message_id=target_message,
        message_thread_id=target_thread,
        callback_id=f"cb-{update_id}",
    )
    await feed_update(bot, dispatcher, update)
    return session.requests[before:]


def answer_callback(requests: list[TelegramMethod[Any]]) -> AnswerCallbackQuery:
    answers = [item for item in requests if isinstance(item, AnswerCallbackQuery)]
    assert len(answers) == 1
    return answers[0]


def edit_messages(requests: list[TelegramMethod[Any]]) -> list[EditMessageText]:
    return [item for item in requests if isinstance(item, EditMessageText)]


def last_edit(requests: list[TelegramMethod[Any]]) -> EditMessageText | None:
    edits = edit_messages(requests)
    return edits[-1] if edits else None


def button_map(markup: object) -> dict[str, str]:
    assert markup is not None
    inline_keyboard = markup.inline_keyboard
    return {
        str(button.callback_data): str(button.text) for row in inline_keyboard for button in row
    }


def group_send_messages(requests: list[TelegramMethod[Any]]) -> list[SendMessage]:
    return [item for item in requests if isinstance(item, SendMessage) and item.chat_id == CHAT_ID]
