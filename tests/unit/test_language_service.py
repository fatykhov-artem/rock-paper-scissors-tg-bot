from __future__ import annotations

import pytest

from tests.support.language import create_memory_language_service


async def test_user_and_chat_languages_are_stored_separately() -> None:
    service, repository = create_memory_language_service()

    assert await service.set_user_language(7, "ru-RU") == "ru"
    assert await service.set_chat_language(-1001, "EN") == "en"

    assert await service.get_user_language(7) == "ru"
    assert await service.get_chat_language(-1001) == "en"
    assert await service.resolve_user_language(7, fallback="en") == "ru"
    assert await service.resolve_chat_language(-1001, fallback="ru") == "en"
    assert await service.resolve_user_language(8, fallback="ru") == "ru"
    assert repository.users == {7: "ru"}
    assert repository.chats == {-1001: "en"}


@pytest.mark.parametrize("language", ["de", "", "   "])
async def test_unsupported_language_is_rejected(language: str) -> None:
    service, _ = create_memory_language_service()

    with pytest.raises(ValueError, match="unsupported language"):
        await service.set_user_language(7, language)
    with pytest.raises(ValueError, match="unsupported language"):
        await service.set_chat_language(-1001, language)


async def test_ensure_chat_language_priority_and_no_overwrite() -> None:
    service, repository = create_memory_language_service()
    repository.users[7] = "ru"

    added = await service.ensure_chat_language(
        -1001,
        adder_id=7,
        telegram_language_code="en",
    )
    assert added == "ru"
    assert repository.chats == {-1001: "ru"}

    kept = await service.ensure_chat_language(
        -1001,
        adder_id=8,
        telegram_language_code="en",
    )
    assert kept == "ru"
    assert repository.chats == {-1001: "ru"}


async def test_ensure_chat_language_uses_client_then_english() -> None:
    service, repository = create_memory_language_service()

    assert (
        await service.ensure_chat_language(
            -1001,
            adder_id=7,
            telegram_language_code="ru",
        )
        == "ru"
    )
    assert (
        await service.ensure_chat_language(
            -1002,
            adder_id=7,
            telegram_language_code="en",
        )
        == "en"
    )
    assert (
        await service.ensure_chat_language(
            -1003,
            adder_id=7,
            telegram_language_code="de",
        )
        == "en"
    )
    assert repository.chats == {-1001: "ru", -1002: "en", -1003: "en"}


async def test_ensure_chat_language_handles_missing_adder() -> None:
    service, repository = create_memory_language_service()

    assert (
        await service.ensure_chat_language(
            -1001,
            adder_id=None,
            telegram_language_code=None,
        )
        == "en"
    )
    assert repository.chats == {-1001: "en"}
