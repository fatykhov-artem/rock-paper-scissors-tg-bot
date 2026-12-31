from __future__ import annotations

import pytest
from aiogram.methods import EditMessageText, SendMessage

from rps_bot.application.language_service import LanguageService
from rps_bot.domain.enums import GameMode
from rps_bot.infrastructure.language_repository import LanguageRepository
from rps_bot.telegram.game_callbacks import (
    ACTION_MODE,
    ACTION_SCREEN,
    VALUE_LOSE,
    encode_game_callback,
)
from tests.support.game_flow import (
    CHAT_ID,
    THREAD_ID,
    UpdateCounter,
    answer_callback,
    click_game_callback,
    create_game_test_app,
    feed_update,
    last_edit,
    send_game_command,
)
from tests.support.storage import connect_repository
from tests.support.telegram import (
    make_callback_update,
    make_command_update,
    make_my_chat_member_update,
)


@pytest.mark.integration
async def test_language_preferences_persist_across_connections(migrated_database: str) -> None:
    database, _ = await connect_repository(migrated_database)
    try:
        service = LanguageService(LanguageRepository(database.pool))
        await service.set_user_language(7, "ru")
        await service.set_chat_language(-1001, "en")
    finally:
        await database.close()

    database, _ = await connect_repository(migrated_database)
    try:
        service = LanguageService(LanguageRepository(database.pool))
        assert await service.get_user_language(7) == "ru"
        assert await service.get_chat_language(-1001) == "en"
        assert (
            await service.ensure_chat_language(
                -1001,
                adder_id=7,
                telegram_language_code="ru",
            )
            == "en"
        )
        assert (
            await service.ensure_chat_language(
                -1002,
                adder_id=7,
                telegram_language_code="en",
            )
            == "ru"
        )
    finally:
        await database.close()


@pytest.mark.integration
async def test_my_chat_member_persists_group_language_through_dispatcher(
    migrated_database: str,
) -> None:
    database, _, _, bot, dispatcher, _ = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        seed_russian=False,
    )
    try:
        language_service = LanguageService(LanguageRepository(database.pool))
        await language_service.set_user_language(1, "ru")
        first_add = make_my_chat_member_update(
            update_id=50,
            chat_id=-100555,
            actor_id=1,
            old_status="left",
            new_status="member",
            language_code="en",
        )
        readd = make_my_chat_member_update(
            update_id=51,
            chat_id=-100555,
            actor_id=2,
            old_status="kicked",
            new_status="member",
            language_code="en",
        )

        await feed_update(bot, dispatcher, first_add)
        await feed_update(bot, dispatcher, readd)

        assert await language_service.get_chat_language(-100555) == "ru"
    finally:
        await database.close()


@pytest.mark.integration
async def test_group_cards_use_group_language_and_personal_replies_use_user_language(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        seed_russian=False,
    )
    counter = UpdateCounter()
    try:
        language_service = LanguageService(LanguageRepository(database.pool))
        await language_service.set_chat_language(CHAT_ID, "ru")
        await language_service.set_user_language(1, "en")
        await language_service.set_user_language(2, "en")

        requests = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            user_id=1,
            name="Alice",
        )
        group_card = next(
            item for item in requests if isinstance(item, SendMessage) and item.chat_id == CHAT_ID
        )
        assert "🎮 <b>Новая игра</b>" in (group_card.text or "")
        assert group_card.reply_markup is not None
        record = await repository.get("game-1")
        assert record is not None

        foreign = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_MODE, "game-1", VALUE_LOSE),
            record=record,
            user_id=2,
            name="Bob",
        )
        assert answer_callback(foreign).text == "Only the game creator can change settings."
        assert last_edit(foreign) is None

        mode_screen = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_SCREEN, "game-1", "mode"),
            record=record,
            user_id=1,
            name="Alice",
        )
        mode_edit = last_edit(mode_screen)
        assert mode_edit is not None
        assert "🎯 <b>Кого ищем?</b>" in (mode_edit.text or "")
        assert mode_edit.chat_id == CHAT_ID

        private_requests = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            user_id=1,
            name="Alice",
            chat_id=1,
            thread_id=None,
            chat_type="private",
            command="game",
            text="/game",
        )
        private_reply = next(
            item for item in private_requests if isinstance(item, SendMessage) and item.chat_id == 1
        )
        assert private_reply.text == "🎮 Add me to a group and send /game there"
    finally:
        await database.close()


@pytest.mark.integration
async def test_group_game_public_card_falls_back_to_english_without_chat_preference(
    migrated_database: str,
) -> None:
    database, repository, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        seed_russian=False,
    )
    counter = UpdateCounter()
    try:
        language_service = LanguageService(LanguageRepository(database.pool))
        await language_service.set_user_language(1, "ru")

        requests = await send_game_command(
            bot,
            dispatcher,
            session,
            counter,
            user_id=1,
            name="Alice",
        )
        group_card = next(
            item for item in requests if isinstance(item, SendMessage) and item.chat_id == CHAT_ID
        )
        assert "🎮 <b>New game</b>" in (group_card.text or "")
        assert "Новая игра" not in (group_card.text or "")
        record = await repository.get("game-1")
        assert record is not None

        mode_screen = await click_game_callback(
            bot,
            dispatcher,
            session,
            counter,
            data=encode_game_callback(ACTION_SCREEN, "game-1", "mode"),
            record=record,
            user_id=1,
            name="Alice",
        )
        mode_edit = last_edit(mode_screen)
        assert mode_edit is not None
        assert "🎯 <b>Who are we looking for?</b>" in (mode_edit.text or "")
        assert "Кого ищем" not in (mode_edit.text or "")
    finally:
        await database.close()


@pytest.mark.integration
async def test_language_change_keeps_game_state_and_deadlines_and_updates_next_card(
    migrated_database: str,
) -> None:
    database, repository, service, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        max_players=3,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        round_ids=("round-1", "round-2"),
        seed_russian=False,
    )
    try:
        language_service = LanguageService(LanguageRepository(database.pool))
        await language_service.set_chat_language(CHAT_ID, "ru")
        await language_service.set_user_language(1, "en")
        session.admin_users.add((CHAT_ID, 1))
        await service.create_group_game(
            chat_id=CHAT_ID,
            thread_id=THREAD_ID,
            initiator_id=1,
            display_name="Alice",
        )
        await service.confirm_card("game-1", 777)
        await service.select_mode("game-1", 1, GameMode.WIN)
        await service.select_round_timeout("game-1", 1, 30)
        await service.complete_configuration("game-1", 1)
        await service.join_lobby("game-1", 2, "Bob")
        await service.start_group("game-1", 1)
        await service.ensure_round_active("game-1")
        before = await repository.get("game-1")
        assert before is not None

        async def deadline() -> object:
            async with database.pool.acquire() as conn:
                return await conn.fetchval(
                    "SELECT deadline_at FROM rounds WHERE game_id = 'game-1' AND id = 'round-1'"
                )

        before_deadline = await deadline()
        update = make_callback_update(
            update_id=60,
            data="lang:menu:en",
            user_id=1,
            chat_id=CHAT_ID,
            chat_type="supergroup",
            message_id=777,
            callback_id="cb-change-language",
        )
        await feed_update(bot, dispatcher, update)

        after = await repository.get("game-1")
        assert after is not None
        assert after.version == before.version
        assert after.game == before.game
        assert await deadline() == before_deadline
        assert await language_service.get_chat_language(CHAT_ID) == "en"

        before_requests = len(session.requests)
        await dispatcher["game_publisher"].publish_latest("game-1")
        edits = [
            item
            for item in session.requests[before_requests:]
            if isinstance(item, EditMessageText) and item.chat_id == CHAT_ID
        ]
        assert edits
        assert "🎮 <b>Round 1</b>" in (edits[-1].text or "")
    finally:
        await database.close()


@pytest.mark.integration
async def test_private_start_onboarding_and_group_start_after_language_change(
    migrated_database: str,
) -> None:
    database, _, _, bot, dispatcher, session = await create_game_test_app(
        migrated_database,
        game_ids=("game-1",),
        public_codes=("A1B2",),
        seed_russian=False,
    )
    try:
        start = make_command_update(
            update_id=70,
            command="start",
            chat_type="private",
            chat_id=1,
            user_id=1,
            first_name="Alice",
            last_name=None,
        )
        await feed_update(bot, dispatcher, start)
        onboarding = next(item for item in session.requests if isinstance(item, SendMessage))
        assert onboarding.chat_id == 1
        assert onboarding.text == (
            "🌍 <b>Welcome to Rock Paper Scissors!</b>\n\n"
            "<i>Choose your language to get started.</i>"
        )

        choose = make_callback_update(
            update_id=71,
            data="lang:onboard:ru",
            user_id=1,
            chat_type="private",
            chat_id=1,
            callback_id="cb-onboard",
        )
        await feed_update(bot, dispatcher, choose)
        edits = [item for item in session.requests if isinstance(item, EditMessageText)]
        assert edits
        assert "🎮 <b>Камень, ножницы, бумага!</b>" in (edits[-1].text or "")

        before = len(session.requests)
        repeated = make_command_update(
            update_id=72,
            command="start",
            chat_type="private",
            chat_id=1,
            user_id=1,
            first_name="Alice",
            last_name=None,
        )
        await feed_update(bot, dispatcher, repeated)
        sends = [
            item
            for item in session.requests[before:]
            if isinstance(item, SendMessage) and item.chat_id == 1
        ]
        assert len(sends) == 1
        assert "🎮 <b>Камень, ножницы, бумага!</b>" in (sends[0].text or "")
        assert "Выбери язык" not in (sends[0].text or "")
    finally:
        await database.close()
