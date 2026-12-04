"""Compare the rungs that the user copied in CLICK with the rungs that a Review Changes step names.

Review Changes asks the user to select rungs in CLICK and press Ctrl+C before a paste or a
delete. This module says whether that copy is the step's selection. It never imports tkinter.
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum

from laddercodec import End, Return, Rung

from ..ladder.program import CopiedRungs, is_empty_rung
from .rung_diff import compare_key


class Outcome(Enum):
    """What the check found."""

    # The copy can only be the step's rungs: CLICK holds those rungs in one place, in one
    # program. For a step that adds rungs, the copy is one empty rung, and CLICK holds no
    # other empty rung. ClickNick knows the rungs of every program in CLICK.
    MATCH = "match"
    # The copy has the content of the step's rungs, but it can come from another place too.
    # CLICK holds the same rungs there, or ClickNick does not know a program's rungs.
    SAME_ELSEWHERE = "same_elsewhere"
    # The copy holds the rungs that the step pastes, and CLICK holds them nowhere else. So
    # CLICK may already hold the paste. ClickNick knows the rungs of every program in CLICK.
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
    # The first and last number of the rungs that the copy is, if the programs that ClickNick
    # knows hold them in one place only. A program in "unknown" may still hold them.
    at: tuple[int, int] | None = None
    # How many places in the program hold the copied rungs, one after another
    places: int = 0
    # The first number of each place in the step's program that holds the copied rungs. For
    # SAME_ELSEWHERE, it leaves out the place that the step selects.
    elsewhere: tuple[int, ...] = ()
    # The other programs that hold the copied rungs, one after another
    programs: tuple[str, ...] = ()
    # The other programs whose rungs in CLICK ClickNick does not know. Any of them may hold
    # the copied rungs.
    unknown: tuple[str, ...] = ()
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
    others: Mapping[str, Sequence[Rung] | None] | None = None,
) -> CopyCheck:
    """Compare *copied* with the rungs that a step tells the user to select.

    *held* is the step's program as CLICK holds it when the user reaches the step. *others*
    holds every other program in CLICK, by name, as CLICK holds it then. A program is None if
    ClickNick does not know its rungs. *selected* holds the numbers in *held* of the rungs
    that the step pastes over or deletes. It is empty for a step that adds rungs, which
    pastes over one new empty rung. *new* holds the rungs that the step pastes, and is empty
    for a delete. Rungs compare by ``compare_key``, under the window's *ignore_spacing*
    setting.

    The result is MATCH or PASTED only if the copy can come from no other rungs in CLICK. So
    a program whose rungs ClickNick does not know rules both out.
    """
    if copied is None or not copied.rungs:
        return CopyCheck(Outcome.UNKNOWN)
    count = len(copied.rungs)
    places = _places(copied, held, ignore_spacing=ignore_spacing)
    known = {name: rungs for name, rungs in (others or {}).items() if rungs is not None}
    unknown = tuple(name for name, rungs in (others or {}).items() if rungs is None)
    programs = tuple(
        name
        for name, rungs in known.items()
        if _places(copied, rungs, ignore_spacing=ignore_spacing)
    )
    # Where the copy came from, if one place in the known programs holds it. A program whose
    # rungs ClickNick does not know leaves the place unsure, and the message says so.
    at = (places[0], places[0] + count - 1) if len(places) == 1 and not programs else None

    def unsure(here: Sequence[int]) -> CopyCheck:
        """The copy has the step's content, but it can come from *here* or another program."""
        return CopyCheck(
            Outcome.SAME_ELSEWHERE,
            count,
            None,
            len(places),
            elsewhere=tuple(here),
            programs=programs,
            unknown=unknown,
        )

    if not selected:
        if count == 1 and _is_blank(copied.rungs[0]):
            if places or programs or unknown:
                # CLICK may hold another empty rung, so the copy can be that one
                return unsure(places)
            return CopyCheck(Outcome.MATCH, count)
    else:
        wanted = [held[number - 1] for number in selected if number <= len(held)]
        if len(wanted) == len(selected) and _same(copied, wanted, ignore_spacing=ignore_spacing):
            here = [place for place in places if place != selected[0]]
            if here or programs or unknown:
                return unsure(here)
            return CopyCheck(Outcome.MATCH, count, at, len(places))
    pasted = not (places or programs or unknown)
    if new and pasted and _same(copied, new, ignore_spacing=ignore_spacing):
        return CopyCheck(Outcome.PASTED, count)
    step_ends = _end_words([held[number - 1] for number in selected if number <= len(held)])
    ends: list[tuple[str, int | None]] = []
    for index, rung in enumerate(copied.rungs):
        for word in _end_words([rung]):
            if word in step_ends:
                step_ends.remove(word)
            else:
                ends.append((word, at[0] + index if at else None))
    has_logic = not selected and count == 1
    return CopyCheck(
        Outcome.DIFFERS,
        count,
        at,
        len(places),
        elsewhere=tuple(places),
        programs=programs,
        unknown=unknown,
        ends=tuple(ends),
        has_logic=has_logic,
    )
