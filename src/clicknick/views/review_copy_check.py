"""The Ctrl+C check of Review Changes: notice a copy in CLICK, and say what the check found."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence

from ..ladder.clipboard import clipboard_sequence, holds_click_rungs, holds_own_copy
from ..services.copy_check import CopyCheck, Outcome
from ..services.review_strip import key, rung

# How often the watch reads the clipboard's change count while a step waits
_INTERVAL_MS = 200


class CopyWatch:
    """Calls *on_copy* once for each copy that puts CLICK's rungs on the clipboard.

    It runs only between ``start`` and ``stop``. It reads the count that Windows adds 1 to at
    each change of the clipboard (``clipboard_sequence``). When the count changes, it asks
    whether the clipboard holds CLICK's format (``holds_click_rungs``). Neither call opens
    the clipboard. A copy of anything else is never read. Nor is a copy that ClickNick made
    (``holds_own_copy``).
    """

    def __init__(self, widget: tk.Misc, on_copy: Callable[[], None]):
        self._widget = widget
        self._on_copy = on_copy
        self._timer = ""
        self._seen = 0

    @property
    def running(self) -> bool:
        return bool(self._timer)

    def start(self) -> None:
        """Start to watch. A copy made before this call is never checked."""
        if self._timer:
            return
        self._seen = clipboard_sequence()
        self._timer = self._widget.after(_INTERVAL_MS, self._tick)

    def stop(self) -> None:
        if self._timer:
            self._widget.after_cancel(self._timer)
            self._timer = ""

    def _tick(self) -> None:
        # Set the next tick first, so that an error in on_copy does not stop the watch.
        # on_copy can also stop the watch, and that cancels this tick.
        self._timer = self._widget.after(_INTERVAL_MS, self._tick)
        now = clipboard_sequence()
        if now == self._seen:
            return
        self._seen = now
        # A copy that ClickNick made is not the user's copy in CLICK
        if holds_click_rungs() and not holds_own_copy():
            self._on_copy()


def _first_up(text: str) -> str:
    """Return *text* with its first letter in upper case and the rest as it is."""
    return text[:1].upper() + text[1:]


def _count(count: int) -> str:
    return "one rung" if count == 1 else f"{count} rungs"


def named(first: int, last: int) -> str:
    """Name CLICK's rungs *first* to *last*, with each number in a box."""
    if first == last:
        return f"rung {rung(first)}"
    return f"rungs {rung(first)} to {rung(last)}"


def _joined(parts: Sequence[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def _runs(numbers: Sequence[int]) -> str:
    """Name *numbers*, which hold one or two runs of rungs, as ``rung 18 and rung 22``."""
    runs: list[list[int]] = []
    for number in numbers:
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    return _joined([named(run[0], run[-1]) for run in runs])


def _where(check: CopyCheck, selected: Sequence[int], verb: str, program: str) -> list[str]:
    """Say where the copied rungs are in the program, against the step's rungs *selected*."""
    first, last = selected[0], selected[-1]
    step = f"This step {verb} {named(first, last)}."
    if check.at is None:
        return [f"The copied rungs are not {named(first, last)}.", *_found(check, program)]
    low, high = check.at
    sentences = [f"You selected {named(low, high)}."]
    wanted = set(range(first, last + 1))
    got = set(range(low, high + 1))
    if got > wanted:
        extra = sorted(got - wanted)
        part = "is not part" if len(extra) == 1 else "are not part"
        sentences += [
            f"That is {_count(len(extra))} too many.",
            f"{_first_up(_runs(extra))} {part} of this step.",
        ]
    elif got < wanted:
        missing = sorted(wanted - got)
        sentences += [
            f"That is {_count(len(missing))} too few.",
            f"This step also {verb} {_runs(missing)}.",
        ]
    else:
        sentences.append(step)
    return sentences + _not_known(check)


def _not_known(check: CopyCheck) -> list[str]:
    """Name the programs whose rungs in CLICK ClickNick does not know."""
    if not check.unknown:
        return []
    return [
        f"ClickNick does not know the rungs of {_joined(check.unknown)} in CLICK. The copy may "
        "come from there."
    ]


def _found(check: CopyCheck, program: str) -> list[str]:
    """Say where CLICK holds the copied rungs, when ClickNick cannot tell which ones they are."""
    sentences = []
    if check.places == 1:
        first = check.elsewhere[0]
        sentences.append(
            f"{program} has the same rungs at {named(first, first + check.count - 1)}."
        )
    elif check.places:
        sentences.append(f"{program} has the same rungs in {check.places} places.")
    if check.programs:
        has = "has" if len(check.programs) == 1 else "have"
        too = " too" if check.places else ""
        sentences.append(f"{_joined(check.programs)} {has} the same rungs{too}.")
    if not sentences:
        where = "any program that it knows" if check.unknown else "any program in CLICK"
        sentences.append(f"ClickNick does not find them in {where}.")
    return sentences + _not_known(check)


def _ends(check: CopyCheck) -> list[str]:
    sentences = []
    for word, number in check.ends:
        article = "an" if word == "End" else "a"
        where = f"Rung {rung(number)}" if number is not None else "The copy"
        sentences.append(f"{where} holds {article} {word} instruction.")
    return sentences


def differs_text(
    check: CopyCheck, selected: Sequence[int], *, verb: str, program: str, empty: int
) -> str:
    """Say what the user copied, when the copy is not what the step needs.

    *selected* holds the rungs that the step pastes over or deletes, and is empty for a step
    that pastes over a new empty rung. *verb* says what the step does to them, such as
    ``replaces``. *empty* is the number of that new empty rung.
    """
    if not selected:
        if check.has_logic:
            what = (
                f"You copied {named(*check.at)}. It is not empty."
                if check.at
                else "You copied a rung that is not empty."
            )
        else:
            what = f"You copied {_count(check.count)}. This step needs one new empty rung."
        again = f"Select the new empty rung {rung(empty)} and press {key('Ctrl+C')} again."
        sentences = [what, *(_not_known(check) if check.at else [])]
    else:
        sentences = _where(check, selected, verb, program)
        again = f"Select {named(selected[0], selected[-1])} and press {key('Ctrl+C')} again."
    sentences += _ends(check)
    return " ".join(
        [
            "The selection does not match.",
            *sentences,
            "The clipboard holds what you copied in CLICK.",
            again,
        ]
    )


def _same_elsewhere(
    check: CopyCheck, selected: Sequence[int], program: str, empty: int, unsure: str
) -> str:
    """Say that the copy has the right content, but ClickNick cannot tell where it came from."""
    # The other places in the step's program. They can all be in other programs instead.
    places = _joined([rung(number) for number in check.elsewhere]) if check.elsewhere else ""
    at = "rung" if len(check.elsewhere) == 1 else "rungs"
    # "has" when CLICK holds the same rungs elsewhere, "may have" when only a program
    # that ClickNick does not know leaves it unsure
    has = "has" if check.elsewhere or check.programs else "may have"
    if not selected:
        sentences = [f"Selection is an empty rung, but CLICK {has} other empty rungs too."]
        if check.elsewhere:
            sentences.append(f"{program} also has an empty rung at {at} {places}.")
        target = f"the new empty rung {rung(empty)}"
    else:
        sentences = [f"The content matches, but CLICK {has} the same rungs in another place too."]
        if check.elsewhere:
            sentences.append(f"{program} also has them at {at} {places}.")
        target = named(selected[0], selected[-1])
    if check.programs:
        also = "has" if len(check.programs) == 1 else "have"
        sentences.append(f"{_joined(check.programs)} also {also} them.")
    sentences += _not_known(check)
    sentences += [f"Check that you selected {target} in {program}.", unsure]
    return " ".join(sentences)


def short_check_text(check: CopyCheck, selected: Sequence[int], *, empty: int = 0) -> str:
    """Return one short line that says what the check found, for the toolbar row.

    It is empty after a match, because the step's title then stays in view. *selected* and
    *empty* are as for ``check_text``.
    """
    target = named(selected[0], selected[-1]) if selected else f"the new empty rung {rung(empty)}"
    if check.outcome is Outcome.MATCH:
        return ""
    if check.outcome is Outcome.PASTED:
        return "You copied the new rungs. CLICK may already hold the paste."
    if check.outcome is Outcome.UNKNOWN:
        return "ClickNick cannot read this copy. Check the selection by eye."
    if check.outcome is Outcome.SAME_ELSEWHERE:
        if check.elsewhere:
            places = _joined([rung(number) for number in check.elsewhere])
            also = (
                f"Same rungs also at {'rung' if len(check.elsewhere) == 1 else 'rungs'} {places}."
            )
        elif check.programs:
            also = f"Same rungs also in {_joined(check.programs)}."
        else:
            also = "The same rungs may be in another program."
        return f"{also} Check that you selected {target}."
    if not selected:
        what = "a rung that is not empty" if check.has_logic else _count(check.count)
        return f"You copied {what}. Select {target}."
    if check.at is None:
        return f"The copy is not {target}. Select {target}."
    low, high = check.at
    got, wanted = high - low + 1, selected[-1] - selected[0] + 1
    if got > wanted and low <= selected[0] and high >= selected[-1]:
        how = f": {_count(got - wanted)} too many"
    elif got < wanted and low >= selected[0] and high <= selected[-1]:
        how = f": {_count(wanted - got)} too few"
    else:
        how = ""
    # A program whose rungs ClickNick does not know may hold the copy instead
    copied = "You may have copied" if check.unknown else "You copied"
    return f"{copied} {named(low, high)}{how}. Select {target}."


def check_text(
    check: CopyCheck,
    selected: Sequence[int],
    *,
    verb: str,
    program: str,
    empty: int = 0,
    then: str,
    unsure: str,
    by_eye: str,
) -> str:
    """Return the card's message after the check of a copy in CLICK.

    Each of these is one or more whole sentences:

    - *then* says what to do after a match, such as ``Press ⟦Delete⟧.``
    - *unsure* says what to do once the user has checked the rung numbers by eye, when CLICK
      holds the same rungs in another place too. It starts with "Then".
    - *by_eye* says how to go on without the check, when ClickNick cannot read the copy.
    """
    if check.outcome is Outcome.MATCH:
        if not selected:
            return f"Selection is an empty rung. Check that it is rung {rung(empty)}. {then}"
        return f"Selection matches {named(selected[0], selected[-1])}. {then}"
    if check.outcome is Outcome.SAME_ELSEWHERE:
        return _same_elsewhere(check, selected, program, empty, unsure)
    if check.outcome is Outcome.PASTED:
        return (
            "You copied the rungs that this step pastes, and CLICK has them nowhere else. So "
            "CLICK may already hold the paste. Do not paste again. If the new rungs are in CLICK, "
            'click "Next".'
        )
    if check.outcome is Outcome.UNKNOWN:
        return (
            "ClickNick cannot read a rung that you copied, so it cannot check the selection. "
            f"The clipboard holds what you copied in CLICK. {by_eye}"
        )
    return differs_text(check, selected, verb=verb, program=program, empty=empty)
