"""Record every warning that laddercodec issues, and sort each one by a rule.

laddercodec reports trouble as a placeholder with a warning beside it. A rung that it cannot
decode becomes an UNDECODED marker, and a comment that it cannot decode becomes
``UNDECODED comment: ...``. A value that CLICK's editor refuses stays in the instruction.
Nothing in the placeholder alone tells ClickNick that the user must hear about it.

So every call into laddercodec that reads CLICK's bytes or writes a CSV runs inside
``recording()``, and ``sort_warnings`` gives each warning a rule. A warning from laddercodec
that no rule knows counts as a rung that ClickNick cannot read.

``recording()`` changes the warning filters of the whole process, and the build worker and
the Tk thread both call laddercodec. So one lock guards each block, and each block holds
one laddercodec call. ``recording_import()`` is the same block around one call to pyrung's
importer. It also keeps the warnings that pyrung issues on the block's own thread. The Tk thread then waits for one call at most, never for a whole
save. Only ``silenced()`` holds the lock longer, for one Export Stripped Project. Warnings
are passed on under the same lock, so that no other block records them.
"""

from __future__ import annotations

import threading
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TextIO

import laddercodec
from laddercodec import (
    LegacyEncodingWarning,
    RefusedFieldWarning,
    Undecoded,
    UndecodedCommentWarning,
    UndecodedRungWarning,
)

_PACKAGE = Path(laddercodec.__file__).resolve().parent
# How laddercodec starts the warning for blank rows at the end of a rung that a CSV drops
_LOST_BLANK_ROWS = "CSV round-trip lost "
# Held across each recording() block, and while a warning is passed on
_LOCK = threading.RLock()


class Rule(Enum):
    """What ClickNick does with one laddercodec warning."""

    # CLICK holds the rung in a form an older laddercodec wrote. A save reports it as a
    # legacy encoding. Anywhere else it stays a warning.
    LEGACY = "legacy"
    # Nothing that the user needs to act on. It stays a warning.
    WARN = "warn"
    # ClickNick cannot copy the rung as it is. A save writes an UNDECODED marker in its place.
    # Inside a For loop, the save writes an empty stand-in rung.
    RUNG = "rung"
    # laddercodec cannot read the rung's comment, and its comment says so. A save keeps the
    # rung and leaves the comment out, as 0.25.0 did. Save Clipboard to CSV refuses.
    COMMENT = "comment"
    # The rung reads, but laddercodec cannot read the program's CSV back. A save reports
    # the whole program, and Review Changes pastes it whole.
    PROGRAM = "program"


@dataclass(frozen=True)
class Note:
    """One laddercodec warning, with its rule, its rung and what to tell the user."""

    warning: Warning
    rule: Rule
    # The rung's index from 0 in what laddercodec read, or None if the warning names none
    rung: int | None
    detail: str

    @property
    def reported(self) -> bool:
        """True if the user must hear about the warning before anything is copied."""
        return self.rule in (Rule.RUNG, Rule.PROGRAM)


def _from_laddercodec(record: warnings.WarningMessage) -> bool:
    module = type(record.message).__module__
    if module == "laddercodec" or module.startswith("laddercodec."):
        return True
    if record.category is not UserWarning:
        # Python's own kinds, such as DeprecationWarning from a library that laddercodec calls
        return False
    try:
        return Path(record.filename).resolve().is_relative_to(_PACKAGE)
    except (OSError, ValueError):
        return False


@contextmanager
def _recording(*, keep_own: bool) -> Iterator[tuple[list[Warning], list[Warning]]]:
    """Record the warnings in the block. Yield the laddercodec list and the own-thread list.

    If *keep_own* is set, the second list receives each UserWarning that the block's own
    thread issues and laddercodec does not. Every other warning is passed on when the block
    ends.
    """
    found: list[Warning] = []
    own: list[Warning] = []
    records: list[tuple[warnings.WarningMessage, int]] = []
    thread = threading.get_ident()

    def record(
        message: Warning | str,
        category: type[Warning],
        filename: str,
        lineno: int,
        file: TextIO | None = None,
        line: str | None = None,
    ) -> None:
        # Python calls this on the thread that issued the warning
        entry = warnings.WarningMessage(message, category, filename, lineno, file, line)
        records.append((entry, threading.get_ident()))

    with _LOCK:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("always")
                warnings.showwarning = record
                yield found, own
        finally:
            # After the block, so that a warning passed on is not recorded again
            for entry, issued_by in records:
                if _from_laddercodec(entry):
                    found.append(entry.message)
                elif keep_own and issued_by == thread and issubclass(entry.category, UserWarning):
                    own.append(entry.message)
                else:
                    warnings.warn_explicit(
                        entry.message, entry.category, entry.filename, entry.lineno
                    )


@contextmanager
def recording() -> Iterator[list[Warning]]:
    """Record each warning that laddercodec issues in the block into the list yielded.

    Warnings from anything else are passed on when the block ends. Keep the block to one
    laddercodec call, because another thread waits for it to end.
    """
    with _recording(keep_own=False) as (found, _own):
        yield found


@contextmanager
def recording_import() -> Iterator[tuple[list[Warning], list[Warning]]]:
    """Record the warnings of one call to pyrung's importer. Yield two lists.

    The first list receives each warning that laddercodec issues in the block. The second
    receives each other UserWarning that this thread issues in the block, which is pyrung's.
    A warning from another thread is passed on when the block ends. Keep the block to the
    one call, because another thread waits for it to end.
    """
    with _recording(keep_own=True) as lists:
        yield lists


@contextmanager
def silenced() -> Iterator[None]:
    """Keep every warning in the block out of Python's warning system, and so out of stderr.

    A warning is kept only for a call inside ``recording()``, on this thread or another. Another
    thread's ``recording()`` waits for the block to end. A plain warning from another thread
    during the block is lost.
    """
    # The filters belong to the whole process. If another thread enters its own
    # catch_warnings() during this block and leaves it afterwards, it puts "ignore" back for
    # the rest of the session. Only stderr loses warnings then, because recording() sets its
    # own filter.
    with _LOCK, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        yield


def _pass_on(warning: Warning) -> None:
    with _LOCK:
        warnings.warn(warning, stacklevel=3)


def pass_on(found: list[Warning]) -> None:
    """Pass on every warning in *found*, for a call whose result ClickNick only shows.

    ``_rung_summary`` in ``services/rung_diff.py`` writes CSV rows only to show a rung in the
    diff, and copies nothing.
    """
    for warning in found:
        _pass_on(warning)


def marker_detail(marker: Undecoded) -> str:
    """Say why laddercodec put an UNDECODED marker in place of a rung, with no rung number.

    The caller names the rung. If the marker also stands for every rung after it, the text
    says that those rungs are missing too.
    """
    error = marker.error.rstrip(".")
    if not marker.to_the_end:
        return f"laddercodec cannot read this rung: {error}."
    return (
        f"laddercodec cannot read this rung, and it stopped reading the program there: "
        f"{error}. The rungs after it are missing too."
    )


def _first_line(value: object) -> str:
    lines = str(value).strip().splitlines()
    return lines[0].rstrip(".") if lines else type(value).__name__


def _note(warning: Warning, *, writing: bool) -> Note:
    """Return the rule for *warning*. *writing* is True for a warning from writing a CSV."""
    if isinstance(warning, LegacyEncodingWarning):
        return Note(warning, Rule.LEGACY, warning.rung, str(warning))
    if isinstance(warning, UndecodedRungWarning):
        marker = warning.marker
        if writing:
            detail = f"laddercodec cannot write this rung to a CSV: {_first_line(marker.error)}."
        else:
            detail = marker_detail(marker)
        return Note(warning, Rule.RUNG, marker.rung, detail)
    if isinstance(warning, UndecodedCommentWarning):
        what = "part of this rung's comment" if warning.partial else "this rung's comment"
        detail = f"laddercodec cannot read {what}: {_first_line(warning.error)}."
        return Note(warning, Rule.COMMENT, warning.rung, detail)
    if isinstance(warning, RefusedFieldWarning):
        return Note(warning, Rule.PROGRAM, warning.rung, _first_line(warning.error))
    if type(warning) is UserWarning and str(warning).startswith(_LOST_BLANK_ROWS):
        # laddercodec says that the loss is cosmetic: the rung runs the same without them
        return Note(warning, Rule.WARN, None, str(warning))
    rung = getattr(warning, "rung", None)
    rung = rung if isinstance(rung, int) else None
    detail = f"laddercodec warned about this rung: {_first_line(warning)}."
    return Note(warning, Rule.RUNG if rung is not None else Rule.PROGRAM, rung, detail)


def sort_warnings(found: list[Warning], *, writing: bool = False) -> list[Note]:
    """Return a note for each laddercodec warning in *found*, in order.

    Pass on each warning whose rule is ``Rule.WARN`` at once. The caller handles the rest.
    """
    notes = [_note(warning, writing=writing) for warning in found]
    for note in notes:
        if note.rule is Rule.WARN:
            _pass_on(note.warning)
    return notes


def pass_on_legacy(notes: list[Note]) -> list[Note]:
    """Pass on each legacy-encoding warning in *notes*, and return the other notes."""
    for note in notes:
        if note.rule is Rule.LEGACY:
            _pass_on(note.warning)
    return [note for note in notes if note.rule is not Rule.LEGACY]
