"""Pure round resolution rules independent of persistence and time."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from rps_bot.domain.enums import (
    GameMode,
    ResultKind,
    RoundOutcome,
    Sign,
)
from rps_bot.domain.errors import DomainError


@dataclass(frozen=True, slots=True)
class PrimaryResult:
    user_id: int
    kind: ResultKind


@dataclass(frozen=True, slots=True)
class RoundResolution:
    outcome: RoundOutcome
    winning_sign: Sign | None
    eliminated: frozenset[int]
    next_candidates: frozenset[int]
    primary_result: PrimaryResult | None


def _winning_sign(signs: set[Sign]) -> Sign:
    if signs == {Sign.ROCK, Sign.SCISSORS}:
        return Sign.ROCK
    if signs == {Sign.SCISSORS, Sign.PAPER}:
        return Sign.SCISSORS
    if signs == {Sign.PAPER, Sign.ROCK}:
        return Sign.PAPER
    raise DomainError("a two-sign set must contain exactly two signs")


def resolve_round(
    mode: GameMode,
    candidate_ids: Iterable[int],
    choices: Mapping[int, Sign],
) -> RoundResolution:
    candidates_list = list(candidate_ids)
    candidates = frozenset(candidates_list)
    if len(candidates) != len(candidates_list):
        raise DomainError("candidate IDs must be unique")
    if not set(choices).issubset(candidates):
        raise DomainError("choices must belong only to candidates")

    if not candidates:
        return RoundResolution(
            outcome=RoundOutcome.NO_RESULT,
            winning_sign=None,
            eliminated=frozenset(),
            next_candidates=frozenset(),
            primary_result=None,
        )

    if len(candidates) == 1:
        candidate_id = next(iter(candidates))
        if mode is GameMode.WIN:
            return RoundResolution(
                outcome=RoundOutcome.TECHNICAL,
                winning_sign=None,
                eliminated=frozenset(),
                next_candidates=frozenset(),
                primary_result=PrimaryResult(
                    user_id=candidate_id,
                    kind=ResultKind.TECHNICAL,
                ),
            )
        return RoundResolution(
            outcome=RoundOutcome.TECHNICAL,
            winning_sign=None,
            eliminated=frozenset(),
            next_candidates=frozenset(),
            primary_result=None,
        )

    if set(choices) != candidates:
        raise DomainError("every candidate must have exactly one choice")

    signs = set(choices.values())
    if len(signs) == 1 or len(signs) == 3:
        return RoundResolution(
            outcome=RoundOutcome.DRAW,
            winning_sign=None,
            eliminated=frozenset(),
            next_candidates=candidates,
            primary_result=None,
        )

    winning_sign = _winning_sign(signs)
    winners = frozenset(user_id for user_id, sign in choices.items() if sign is winning_sign)
    losers = candidates - winners

    if mode is GameMode.WIN:
        next_candidates, eliminated = winners, losers
    else:
        next_candidates, eliminated = losers, winners

    if len(next_candidates) == 1:
        return RoundResolution(
            outcome=RoundOutcome.DECIDED,
            winning_sign=winning_sign,
            eliminated=eliminated,
            next_candidates=frozenset(),
            primary_result=PrimaryResult(
                user_id=next(iter(next_candidates)),
                kind=ResultKind.NORMAL,
            ),
        )

    return RoundResolution(
        outcome=RoundOutcome.DECIDED,
        winning_sign=winning_sign,
        eliminated=eliminated,
        next_candidates=next_candidates,
        primary_result=None,
    )
