"""Compare the rungs that the user copied in CLICK with the rungs that a Review Changes step names.

Review Changes asks the user to select rungs in CLICK and press Ctrl+C before a paste or a
delete. This module says whether that copy is the step's selection. It never imports tkinter.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from enum import Enum

from laddercodec import End, Return, Rung

from ..ladder.program import CopiedRungs, is_empty_rung
from .rung_diff import compare_key


class Outcome(Enum):
    """What the check found."""

    # The copy is the step's rungs, and CLICK has that run of rungs in one place only
    MATCH = "match"
    # The copy has the content of the step's rungs, but CLICK has the same run elsewhere too
    SAME_ELSEWHERE = "same_elsewhere"
    # The copy holds the rungs that the step pastes, so CLICK may already hold the paste
    PASTED = "pasted"
    DIFFERS = "differs"
    # ClickNick cannot read a copied rung, or the copy holds no rungs
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class CopyCheck:
    """The result of a check of a copy against a step."""

    outcome: Outcome
    # How many rungs the copy holds
    count: int = 0
    # The first and last number of the rungs that the copy is, if CLICK has them in one place
    at: tuple[int, int] | None = None
    # How many places in the program hold the copied rungs, one after another
    places: int = 0
    # For SAME_ELSEWHERE, the first number of each other place
    elsewhere: tuple[int, ...] = ()
    # The End and Return instructions that the copy holds and the step's rungs do not, as
    # ("End", number). The number is None if the copy is not one place in the program.
    ends: tuple[tuple[str, int | None], ...] = ()
    # True if the copy is one rung that holds logic, for a step that wants an empty rung
    has_logic: bool = False


def _key(rung: Rung, *, ignore_spacing: bool, logic_only: bool) -> tuple[Hashable, ...]:
    key = compare_key(rung, ignore_spacing=ignore_spacing)
    return key[:2] if logic_only else key


def _same(copied: CopiedRungs, rungs: Sequence[Rung], *, ignore_spacing: bool) -> bool:
    """Return whether the copied rungs are *rungs*, one for one.

    A copied rung whose comment laddercodec could not read compares by its logic only.
    ``program_save`` left that comment out of CLICK's save, so there is nothing to compare
    it with.
    """
    if len(copied.rungs) != len(rungs):
        return False
    return all(
        _key(mine, ignore_spacing=ignore_spacing, logic_only=index in copied.unread_comments)
        == _key(theirs, ignore_spacing=ignore_spacing, logic_only=index in copied.unread_comments)
        for index, (mine, theirs) in enumerate(zip(copied.rungs, rungs, strict=True))
    )


def _places(copied: CopiedRungs, held: Sequence[Rung], *, ignore_spacing: bool) -> list[int]:
    """Return the first number of each run of rungs in *held* that equals the copy."""
    count = len(copied.rungs)
    return [
        start + 1
        for start in range(len(held) - count + 1)
        if _same(copied, held[start : start + count], ignore_spacing=ignore_spacing)
    ]


def _end_words(rungs: Sequence[Rung]) -> list[str]:
    """Return "End" or "Return" for each such instruction in *rungs*, in order."""
    return [
        "End" if isinstance(token, End) else "Return"
        for rung in rungs
        for token in rung.instructions
        if isinstance(token, (End, Return))
    ]


def _is_blank(rung: Rung) -> bool:
    """Return whether *rung* is an empty rung, with no instruction and no comment."""
    return is_empty_rung(rung) and not (rung.comment or "").strip()


def check_copy(
    copied: CopiedRungs | None,
    held: Sequence[Rung],
    selected: Sequence[int],
    new: Sequence[Rung],
    *,
    ignore_spacing: bool,
) -> CopyCheck:
    """Compare *copied* with the rungs that a step tells the user to select.

    *held* is the program as CLICK holds it when the user reaches the step. *selected* holds
    the numbers in *held* of the rungs that the step pastes over or deletes. It is empty for
    a step that adds rungs, which pastes over one new empty rung. *new* holds the rungs that
    the step pastes, and is empty for a delete. Rungs compare by ``compare_key``, under the
    window's *ignore_spacing* setting.
    """
    if copied is None or not copied.rungs:
        return CopyCheck(Outcome.UNKNOWN)
    count = len(copied.rungs)
    places = _places(copied, held, ignore_spacing=ignore_spacing)
    at = (places[0], places[0] + count - 1) if len(places) == 1 else None
    if not selected:
        if count == 1 and _is_blank(copied.rungs[0]):
            return CopyCheck(Outcome.MATCH, count, at, len(places))
    else:
        wanted = [held[number - 1] for number in selected if number <= len(held)]
        if len(wanted) == len(selected) and _same(copied, wanted, ignore_spacing=ignore_spacing):
            others = tuple(place for place in places if place != selected[0])
            if others:
                return CopyCheck(
                    Outcome.SAME_ELSEWHERE, count, None, len(places), elsewhere=others
                )
            return CopyCheck(Outcome.MATCH, count, at, len(places))
    if new and _same(copied, new, ignore_spacing=ignore_spacing):
        return CopyCheck(Outcome.PASTED, count, at, len(places))
    step_ends = _end_words([held[number - 1] for number in selected if number <= len(held)])
    ends: list[tuple[str, int | None]] = []
    for index, rung in enumerate(copied.rungs):
        for word in _end_words([rung]):
            if word in step_ends:
                step_ends.remove(word)
            else:
                ends.append((word, at[0] + index if at else None))
    has_logic = not selected and count == 1
    return CopyCheck(Outcome.DIFFERS, count, at, len(places), ends=tuple(ends), has_logic=has_logic)
