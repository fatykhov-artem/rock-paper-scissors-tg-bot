from __future__ import annotations

from itertools import product

import pytest

from rps_bot.domain.enums import (
    GameMode,
    ResultKind,
    RoundOutcome,
    Sign,
)
from rps_bot.domain.errors import DomainError
from rps_bot.domain.rules import PrimaryResult, RoundResolution, resolve_round

WINNING_SIGN = {
    frozenset({Sign.ROCK, Sign.SCISSORS}): Sign.ROCK,
    frozenset({Sign.SCISSORS, Sign.PAPER}): Sign.SCISSORS,
    frozenset({Sign.PAPER, Sign.ROCK}): Sign.PAPER,
}

PAIR_CASES = [
    (Sign.ROCK, Sign.SCISSORS, Sign.ROCK),
    (Sign.SCISSORS, Sign.ROCK, Sign.ROCK),
    (Sign.SCISSORS, Sign.PAPER, Sign.SCISSORS),
    (Sign.PAPER, Sign.SCISSORS, Sign.SCISSORS),
    (Sign.PAPER, Sign.ROCK, Sign.PAPER),
    (Sign.ROCK, Sign.PAPER, Sign.PAPER),
]


@pytest.mark.parametrize(
    ("mode", "first_sign", "second_sign", "winning_sign"),
    [(mode, first, second, winning) for mode in GameMode for first, second, winning in PAIR_CASES],
)
def test_two_signs_resolve_winner_and_loser_side(
    mode: GameMode,
    first_sign: Sign,
    second_sign: Sign,
    winning_sign: Sign,
) -> None:
    choices = {1: first_sign, 2: second_sign}

    resolution = resolve_round(mode, choices, choices)

    winners = {1} if first_sign is winning_sign else {2}
    losers = {2} if first_sign is winning_sign else {1}
    if mode is GameMode.WIN:
        expected_next, expected_eliminated = winners, losers
    else:
        expected_next, expected_eliminated = losers, winners

    assert resolution.outcome is RoundOutcome.DECIDED
    assert resolution.winning_sign is winning_sign
    assert resolution.eliminated == frozenset(expected_eliminated)
    assert resolution.next_candidates == frozenset()
    assert resolution.primary_result == PrimaryResult(
        user_id=next(iter(expected_next)),
        kind=ResultKind.NORMAL,
    )


@pytest.mark.parametrize(
    ("mode", "counts", "expected_next_size"),
    [
        (GameMode.WIN, {Sign.ROCK: 1, Sign.SCISSORS: 5}, 1),
        (GameMode.WIN, {Sign.ROCK: 2, Sign.SCISSORS: 3}, 2),
        (GameMode.LOSE, {Sign.ROCK: 1, Sign.SCISSORS: 5}, 5),
        (GameMode.LOSE, {Sign.ROCK: 2, Sign.SCISSORS: 3}, 3),
    ],
)
def test_sign_strength_does_not_depend_on_number_of_votes(
    mode: GameMode,
    counts: dict[Sign, int],
    expected_next_size: int,
) -> None:
    choices: dict[int, Sign] = {}
    next_user = 1
    for sign, count in counts.items():
        for _ in range(count):
            choices[next_user] = sign
            next_user += 1

    resolution = resolve_round(mode, choices, choices)

    assert resolution.winning_sign is Sign.ROCK
    if expected_next_size == 1:
        assert resolution.next_candidates == frozenset()
        assert resolution.primary_result is not None
        assert resolution.primary_result.kind is ResultKind.NORMAL
    else:
        assert len(resolution.next_candidates) == expected_next_size
        assert resolution.primary_result is None


@pytest.mark.parametrize("mode", GameMode)
@pytest.mark.parametrize("sign", Sign)
@pytest.mark.parametrize("player_count", [2, 3, 5])
def test_single_sign_is_draw(mode: GameMode, sign: Sign, player_count: int) -> None:
    choices = {user_id: sign for user_id in range(1, player_count + 1)}

    resolution = resolve_round(mode, choices, choices)

    assert resolution.outcome is RoundOutcome.DRAW
    assert resolution.winning_sign is None
    assert resolution.next_candidates == frozenset(choices)
    assert resolution.eliminated == frozenset()
    assert resolution.primary_result is None


@pytest.mark.parametrize("mode", GameMode)
@pytest.mark.parametrize(
    "signs",
    [
        (Sign.ROCK, Sign.PAPER, Sign.SCISSORS),
        (Sign.ROCK, Sign.ROCK, Sign.PAPER, Sign.SCISSORS),
        (Sign.ROCK, Sign.PAPER, Sign.PAPER, Sign.SCISSORS, Sign.SCISSORS),
    ],
)
def test_all_three_signs_are_draw(mode: GameMode, signs: tuple[Sign, ...]) -> None:
    choices = {index: sign for index, sign in enumerate(signs, start=1)}

    resolution = resolve_round(mode, choices, choices)

    assert resolution.outcome is RoundOutcome.DRAW
    assert resolution.winning_sign is None
    assert resolution.next_candidates == frozenset(choices)
    assert resolution.eliminated == frozenset()
    assert resolution.primary_result is None


def test_no_candidates_is_no_result() -> None:
    resolution = resolve_round(GameMode.WIN, [], {})

    assert resolution == RoundResolution(
        outcome=RoundOutcome.NO_RESULT,
        winning_sign=None,
        eliminated=frozenset(),
        next_candidates=frozenset(),
        primary_result=None,
    )


def test_one_candidate_in_win_is_technical_winner() -> None:
    resolution = resolve_round(GameMode.WIN, [7], {})

    assert resolution.outcome is RoundOutcome.TECHNICAL
    assert resolution.primary_result == PrimaryResult(
        user_id=7,
        kind=ResultKind.TECHNICAL,
    )
    assert resolution.next_candidates == frozenset()


def test_one_candidate_in_lose_has_no_primary_result() -> None:
    resolution = resolve_round(GameMode.LOSE, [7], {})

    assert resolution.outcome is RoundOutcome.TECHNICAL
    assert resolution.primary_result is None
    assert resolution.next_candidates == frozenset()


def test_resolve_round_is_independent_of_mapping_order() -> None:
    choices = {1: Sign.ROCK, 2: Sign.SCISSORS, 3: Sign.PAPER, 4: Sign.ROCK}
    reversed_choices = dict(reversed(list(choices.items())))

    for mode in GameMode:
        assert resolve_round(mode, choices, choices) == resolve_round(
            mode,
            reversed(choices),
            reversed_choices,
        )


def test_resolve_round_rejects_duplicate_candidate_ids() -> None:
    with pytest.raises(DomainError, match="unique"):
        resolve_round(GameMode.WIN, [1, 1], {1: Sign.ROCK})


def test_resolve_round_requires_choices_for_every_candidate() -> None:
    with pytest.raises(DomainError, match="choice"):
        resolve_round(GameMode.WIN, [1, 2], {1: Sign.ROCK})


def test_resolve_round_rejects_choice_for_non_candidate() -> None:
    with pytest.raises(DomainError, match="choice"):
        resolve_round(GameMode.WIN, [1], {1: Sign.ROCK, 2: Sign.SCISSORS})


def _expected_resolution(
    mode: GameMode,
    choices: dict[int, Sign],
) -> tuple[
    RoundOutcome,
    Sign | None,
    frozenset[int],
    frozenset[int],
    PrimaryResult | None,
]:
    distinct = set(choices.values())
    if len(distinct) in {1, 3}:
        return (
            RoundOutcome.DRAW,
            None,
            frozenset(),
            frozenset(choices),
            None,
        )

    winning_sign = WINNING_SIGN[frozenset(distinct)]
    winners = frozenset(user_id for user_id, sign in choices.items() if sign is winning_sign)
    losers = frozenset(choices) - winners
    if mode is GameMode.WIN:
        next_candidates, eliminated = winners, losers
    else:
        next_candidates, eliminated = losers, winners

    if len(next_candidates) == 1:
        return (
            RoundOutcome.DECIDED,
            winning_sign,
            eliminated,
            frozenset(),
            PrimaryResult(
                user_id=next(iter(next_candidates)),
                kind=ResultKind.NORMAL,
            ),
        )
    return (
        RoundOutcome.DECIDED,
        winning_sign,
        eliminated,
        next_candidates,
        None,
    )


@pytest.mark.parametrize("player_count", [2, 3, 4])
@pytest.mark.parametrize("mode", GameMode)
def test_exhaustive_sign_combinations_match_expected_result(
    player_count: int,
    mode: GameMode,
) -> None:
    player_ids = tuple(range(1, player_count + 1))
    for signs in product(Sign, repeat=player_count):
        choices = dict(zip(player_ids, signs, strict=True))
        expected = _expected_resolution(mode, choices)

        resolution = resolve_round(mode, choices, choices)

        assert (
            resolution.outcome,
            resolution.winning_sign,
            resolution.eliminated,
            resolution.next_candidates,
            resolution.primary_result,
        ) == expected
