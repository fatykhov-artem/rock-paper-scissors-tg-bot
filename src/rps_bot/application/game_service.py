from __future__ import annotations

import secrets
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

from rps_bot.application.update_context import consume_inbox_update_id
from rps_bot.domain.enums import (
    FinishReason,
    GameMode,
    GameStatus,
    GameType,
    RoundStatus,
    Sign,
)
from rps_bot.domain.errors import DomainError, StaleAction
from rps_bot.domain.models import Game
from rps_bot.domain.models import create_duel_game as new_duel_game
from rps_bot.domain.models import create_group_game as new_group_game
from rps_bot.infrastructure.game_repository import GameRepository
from rps_bot.infrastructure.repository_models import (
    GameAlreadyExists,
    GameNotFound,
    GameRecord,
    GameReference,
    OutboxMessage,
    StorageError,
    TransitionResult,
)

_PUBLIC_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CARD_OUTBOX = OutboxMessage("card.update", {})


def _new_game_id() -> str:
    return uuid4().hex


def _new_public_code() -> str:
    return "".join(secrets.choice(_PUBLIC_CODE_ALPHABET) for _ in range(4))


def _new_round_id() -> str:
    return uuid4().hex


def _with_new_game_defaults(game: Game) -> Game:
    return replace(
        game,
        mode=GameMode.WIN,
        round_timeout_seconds=30,
        round_timeout_selected=True,
    )


class GameService:
    def __init__(
        self,
        repository: GameRepository,
        *,
        max_players: int,
        inactivity_timeout_seconds: int,
        configuring_timeout_seconds: int = 60,
        creating_timeout_seconds: int = 60,
        game_id_factory: Callable[[], str] = _new_game_id,
        public_code_factory: Callable[[], str] = _new_public_code,
        round_id_factory: Callable[[], str] = _new_round_id,
    ) -> None:
        if max_players < 2:
            raise ValueError("max_players must be at least two")
        if inactivity_timeout_seconds < 1:
            raise ValueError("inactivity_timeout_seconds must be positive")
        if configuring_timeout_seconds < 1:
            raise ValueError("configuring_timeout_seconds must be positive")
        if creating_timeout_seconds < 1:
            raise ValueError("creating_timeout_seconds must be positive")
        self._repository = repository
        self._max_players = max_players
        self._inactivity_timeout_seconds = inactivity_timeout_seconds
        self._configuring_timeout_seconds = configuring_timeout_seconds
        self._creating_timeout_seconds = creating_timeout_seconds
        self._game_id_factory = game_id_factory
        self._public_code_factory = public_code_factory
        self._round_id_factory = round_id_factory

    async def get_game(self, game_id: str) -> GameRecord | None:
        return await self._repository.get(game_id)

    async def server_now(self) -> datetime:
        return await self._repository.server_now()

    async def get_by_card(self, chat_id: int, message_id: int) -> GameRecord | None:
        return await self._repository.get_by_card(chat_id, message_id)

    async def get_by_public_code(self, public_code: str) -> GameRecord | None:
        return await self._repository.get_by_public_code(public_code)

    async def list_stoppable_games(
        self,
        chat_id: int,
        thread_id: int | None,
        initiator_id: int,
    ) -> list[GameReference]:
        return await self._repository.list_stoppable_games(
            chat_id,
            thread_id,
            initiator_id,
        )

    def _take_inbox_update_id(self) -> int | None:
        return consume_inbox_update_id()

    async def _apply_transition(
        self,
        game_id: str,
        transition: Callable[[Game, datetime], Game],
        *,
        outbox: OutboxMessage | None = None,
        display_names: Mapping[int, str] | None = None,
        message_id: int | None = None,
    ) -> TransitionResult:
        return await self._repository.apply_transition(
            game_id,
            transition,
            inbox_update_id=self._take_inbox_update_id(),
            outbox=outbox,
            display_names=display_names,
            message_id=message_id,
        )

    async def _create_with_retry(
        self,
        factory: Callable[[str, str], GameRecord],
    ) -> GameRecord:
        inbox_update_id = self._take_inbox_update_id()
        for _ in range(20):
            record = factory(self._game_id_factory(), self._public_code_factory())
            try:
                return await self._repository.create(
                    record,
                    inbox_update_id=inbox_update_id,
                )
            except GameAlreadyExists:
                continue
        raise StorageError("could not allocate unique game identifiers")

    async def create_group_game(
        self,
        *,
        chat_id: int,
        thread_id: int | None,
        initiator_id: int,
        display_name: str,
    ) -> GameRecord:
        now = await self._repository.server_now()

        def build(game_id: str, public_code: str) -> GameRecord:
            game = _with_new_game_defaults(
                new_group_game(
                    game_id=game_id,
                    initiator_id=initiator_id,
                    max_players=self._max_players,
                    inactivity_timeout_seconds=self._inactivity_timeout_seconds,
                    configuring_timeout_seconds=self._configuring_timeout_seconds,
                    creating_timeout_seconds=self._creating_timeout_seconds,
                    now=now,
                )
            )
            return GameRecord(
                game=game,
                public_code=public_code,
                chat_id=chat_id,
                thread_id=thread_id,
                display_names={initiator_id: display_name},
            )

        return await self._create_with_retry(build)

    async def create_duel_game(
        self,
        *,
        chat_id: int,
        thread_id: int | None,
        initiator_id: int,
        invited_user_id: int,
        initiator_name: str,
        invited_name: str,
        invited_is_bot: bool = False,
    ) -> GameRecord:
        now = await self._repository.server_now()
        names = {initiator_id: initiator_name}

        def build(game_id: str, public_code: str) -> GameRecord:
            game = _with_new_game_defaults(
                new_duel_game(
                    game_id=game_id,
                    initiator_id=initiator_id,
                    invited_user_id=invited_user_id,
                    inactivity_timeout_seconds=self._inactivity_timeout_seconds,
                    configuring_timeout_seconds=self._configuring_timeout_seconds,
                    creating_timeout_seconds=self._creating_timeout_seconds,
                    now=now,
                    invited_is_bot=invited_is_bot,
                )
            )
            return GameRecord(
                game=game,
                public_code=public_code,
                chat_id=chat_id,
                thread_id=thread_id,
                display_names=names,
                invited_display_name=invited_name or None,
            )

        return await self._create_with_retry(build)

    async def confirm_card(self, game_id: str, message_id: int) -> TransitionResult:
        return await self._apply_transition(
            game_id,
            lambda game, now: game.confirm_card(now),
            message_id=message_id,
        )

    async def select_mode(
        self,
        game_id: str,
        actor_id: int,
        mode: GameMode,
    ) -> TransitionResult:
        return await self._apply_transition(
            game_id,
            lambda game, now: game.select_mode(actor_id, mode, now),
            outbox=_CARD_OUTBOX,
        )

    async def select_round_timeout(
        self,
        game_id: str,
        actor_id: int,
        round_timeout_seconds: int | None,
    ) -> TransitionResult:
        return await self._apply_transition(
            game_id,
            lambda game, now: game.select_round_timeout(
                actor_id,
                round_timeout_seconds,
                now,
            ),
            outbox=_CARD_OUTBOX,
        )

    async def complete_configuration(
        self,
        game_id: str,
        actor_id: int,
    ) -> TransitionResult:
        def transition(game: Game, now: datetime) -> Game:
            if game.status is GameStatus.CONFIGURING:
                if game.mode is None:
                    game = replace(game, mode=GameMode.WIN)
                if not game.round_timeout_selected:
                    game = replace(
                        game,
                        round_timeout_seconds=30,
                        round_timeout_selected=True,
                    )
            return game.complete_configuration(actor_id, now)

        return await self._apply_transition(
            game_id,
            transition,
            outbox=_CARD_OUTBOX,
        )

    async def join_lobby(
        self,
        game_id: str,
        user_id: int,
        display_name: str,
    ) -> TransitionResult:
        return await self._apply_transition(
            game_id,
            lambda game, now: game.join_lobby(user_id, now),
            display_names={user_id: display_name},
            outbox=_CARD_OUTBOX,
        )

    async def leave_lobby(
        self,
        game_id: str,
        user_id: int,
    ) -> TransitionResult:
        return await self._apply_transition(
            game_id,
            lambda game, now: game.leave_lobby(user_id),
            outbox=_CARD_OUTBOX,
        )

    async def start_group(
        self,
        game_id: str,
        actor_id: int,
    ) -> TransitionResult:
        round_id = self._round_id_factory()
        return await self._apply_transition(
            game_id,
            lambda game, now: game.start_group(actor_id, round_id, now),
            outbox=_CARD_OUTBOX,
        )

    async def accept_duel(
        self,
        game_id: str,
        actor_id: int,
        display_name: str | None = None,
    ) -> TransitionResult:
        round_id = self._round_id_factory()
        display_names = {actor_id: display_name} if display_name else None
        return await self._apply_transition(
            game_id,
            lambda game, now: game.accept_duel(actor_id, round_id, now),
            display_names=display_names,
            outbox=_CARD_OUTBOX,
        )

    async def decline_duel(
        self,
        game_id: str,
        actor_id: int,
    ) -> TransitionResult:
        return await self._apply_transition(
            game_id,
            lambda game, now: game.decline_duel(actor_id, now),
            outbox=_CARD_OUTBOX,
        )

    async def cancel_prestart_game(
        self,
        game_id: str,
        actor_id: int,
    ) -> TransitionResult:
        def transition(game: Game, now: datetime) -> Game:
            if game.status not in (
                GameStatus.CONFIGURING,
                GameStatus.LOBBY,
                GameStatus.DUEL_PENDING,
            ):
                raise DomainError("only a pre-start game can be cancelled")
            cancelled = game.cancel(actor_id, now)
            if game.game_type is GameType.DUEL and game.status is GameStatus.DUEL_PENDING:
                return replace(
                    cancelled,
                    finish_reason=FinishReason.INVITATION_WITHDRAWN,
                )
            return cancelled

        return await self._apply_transition(
            game_id,
            transition,
            outbox=_CARD_OUTBOX,
        )

    async def ensure_round_active(self, game_id: str) -> TransitionResult:
        def transition(game: Game, now: datetime) -> Game:
            if game.status is not GameStatus.IN_PROGRESS:
                return game
            round_ = game.current_round
            if round_ is None or round_.status is not RoundStatus.PREPARING:
                return game
            return game.activate_round(round_.id, now)

        return await self._apply_transition(game_id, transition)

    async def vote(
        self,
        game_id: str,
        user_id: int,
        round_id: str,
        sign: Sign,
    ) -> TransitionResult:
        next_round_id = self._round_id_factory()
        return await self._apply_transition(
            game_id,
            lambda game, now: game.vote(
                user_id,
                round_id,
                sign,
                now,
                next_round_id=next_round_id,
            ),
            outbox=_CARD_OUTBOX,
        )

    async def surrender(
        self,
        game_id: str,
        user_id: int,
        round_id: str,
    ) -> TransitionResult:
        next_round_id = self._round_id_factory()
        return await self._apply_transition(
            game_id,
            lambda game, now: game.surrender(
                user_id,
                round_id,
                now,
                next_round_id=next_round_id,
            ),
            outbox=_CARD_OUTBOX,
        )

    async def expire_round(self, game_id: str) -> TransitionResult:
        next_round_id = self._round_id_factory()
        return await self._apply_transition(
            game_id,
            lambda game, now: game.expire_round(
                now,
                next_round_id=next_round_id,
            ),
            outbox=_CARD_OUTBOX,
        )

    async def expire_inactive_game(self, game_id: str) -> TransitionResult:
        return await self._apply_transition(
            game_id,
            lambda game, now: game.expire_inactive(now),
            outbox=_CARD_OUTBOX,
        )

    async def expire_configuring_game(self, game_id: str) -> TransitionResult:
        return await self._apply_transition(
            game_id,
            lambda game, now: game.expire_configuring(now),
            outbox=_CARD_OUTBOX,
        )

    async def expire_creating_game(self, game_id: str) -> TransitionResult:
        return await self._apply_transition(
            game_id,
            lambda game, now: game.expire_creating(now),
        )

    async def stop_active_game(
        self,
        game_id: str,
        actor_id: int,
        *,
        round_number: int | None = None,
    ) -> TransitionResult:
        def transition(game: Game, now: datetime) -> Game:
            if game.status is not GameStatus.IN_PROGRESS:
                raise DomainError("only an active game can be stopped")
            round_ = game.current_round
            if round_number is not None and (
                round_ is None
                or round_.number != round_number
                or round_.status is not RoundStatus.ACTIVE
            ):
                raise StaleAction("round is no longer current")
            return replace(
                game.cancel(actor_id, now),
                finish_reason=FinishReason.STOPPED_BY_INITIATOR,
            )

        return await self._apply_transition(
            game_id,
            transition,
            outbox=_CARD_OUTBOX,
        )

    async def stop_game(
        self,
        game_id: str,
        actor_id: int,
    ) -> TransitionResult:
        def transition(game: Game, now: datetime) -> Game:
            if game.status not in (
                GameStatus.CONFIGURING,
                GameStatus.LOBBY,
                GameStatus.DUEL_PENDING,
                GameStatus.IN_PROGRESS,
            ):
                raise DomainError("only an unfinished game can be stopped")
            return replace(
                game.cancel(actor_id, now),
                finish_reason=FinishReason.STOPPED_BY_INITIATOR,
            )

        return await self._apply_transition(
            game_id,
            transition,
            outbox=_CARD_OUTBOX,
        )

    async def confirm_rematch_card(
        self,
        game_id: str,
        actor_id: int,
        message_id: int,
    ) -> TransitionResult:
        return await self._apply_transition(
            game_id,
            lambda game, now: game.confirm_rematch_card(actor_id, now),
            message_id=message_id,
        )

    async def delete_creating_game(self, game_id: str) -> bool:
        return await self._repository.delete_creating_game(game_id)

    async def create_rematch(self, game_id: str, actor_id: int) -> GameRecord:
        old = await self._repository.get(game_id)
        if old is None:
            raise GameNotFound(f"game {game_id} not found")
        mode, timeout = old.game.rematch_config(actor_id)
        now = await self._repository.server_now()
        initiator_name = old.display_names.get(old.game.initiator_id, "")

        if old.game.game_type is GameType.GROUP:

            def build_group(game_id: str, public_code: str) -> GameRecord:
                game = new_group_game(
                    game_id=game_id,
                    initiator_id=old.game.initiator_id,
                    max_players=self._max_players,
                    inactivity_timeout_seconds=self._inactivity_timeout_seconds,
                    configuring_timeout_seconds=self._configuring_timeout_seconds,
                    creating_timeout_seconds=self._creating_timeout_seconds,
                    now=now,
                )
                game = replace(
                    game,
                    mode=mode,
                    round_timeout_seconds=timeout,
                    round_timeout_selected=True,
                )
                return GameRecord(
                    game=game,
                    public_code=public_code,
                    chat_id=old.chat_id,
                    thread_id=old.thread_id,
                    display_names=(
                        {old.game.initiator_id: initiator_name} if initiator_name else {}
                    ),
                    rematch_of=old.game.id,
                )

            return await self._create_with_retry(build_group)

        opponent_id = old.game.invited_user_id
        if opponent_id is None:
            others = [
                player.user_id
                for player in old.game.players
                if player.user_id != old.game.initiator_id
            ]
            opponent_id = others[0] if others else None
        if opponent_id is None or opponent_id == old.game.initiator_id:
            raise DomainError("duel opponent is missing for rematch")
        opponent_name = old.display_names.get(opponent_id) or (old.invited_display_name or "")
        duel_names = {old.game.initiator_id: initiator_name} if initiator_name else {}

        def build_duel(game_id: str, public_code: str) -> GameRecord:
            game = new_duel_game(
                game_id=game_id,
                initiator_id=old.game.initiator_id,
                invited_user_id=opponent_id,
                inactivity_timeout_seconds=self._inactivity_timeout_seconds,
                configuring_timeout_seconds=self._configuring_timeout_seconds,
                creating_timeout_seconds=self._creating_timeout_seconds,
                now=now,
            )
            game = replace(
                game,
                mode=mode,
                round_timeout_seconds=timeout,
                round_timeout_selected=True,
            )
            return GameRecord(
                game=game,
                public_code=public_code,
                chat_id=old.chat_id,
                thread_id=old.thread_id,
                display_names=duel_names,
                rematch_of=old.game.id,
                invited_display_name=opponent_name or None,
            )

        return await self._create_with_retry(build_duel)

    async def list_preparing_round_game_ids(self) -> list[str]:
        return await self._repository.list_preparing_round_game_ids()

    async def list_due_round_game_ids(self) -> list[str]:
        return await self._repository.list_due_round_game_ids()

    async def list_inactive_game_ids(self) -> list[str]:
        return await self._repository.list_inactive_game_ids()

    async def list_expired_configuring_game_ids(self) -> list[str]:
        return await self._repository.list_expired_configuring_game_ids()

    async def list_expired_creating_game_ids(self) -> list[str]:
        return await self._repository.list_expired_creating_game_ids()

    async def list_cleanup_ready_game_ids(self, limit: int = 100) -> list[str]:
        return await self._repository.list_cleanup_ready_game_ids(limit)

    async def cleanup_operational_data(self, game_id: str) -> bool:
        return await self._repository.cleanup_operational_data(game_id)

    async def collect_metrics(self) -> dict[str, float]:
        return await self._repository.collect_metrics()

    async def cleanup_finished_inbox(self, retention_seconds: int) -> int:
        return await self._repository.cleanup_finished_inbox(retention_seconds)

    async def require_game(self, game_id: str) -> GameRecord:
        record = await self._repository.get(game_id)
        if record is None:
            raise GameNotFound(f"game {game_id} not found")
        return record
