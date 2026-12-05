"""Record every warning that laddercodec issues, and sort each one by a rule.

laddercodec reports trouble as a placeholder with a warning beside it. A rung that it cannot
decode becomes an UNDECODED marker, and a comment that it cannot decode becomes
``UNDECODED comment: ...``. A value that CLICK's editor refuses stays in the instruction.
Nothing in the placeholder alone tells ClickNick that the user must hear about it.

So every call into laddercodec that reads CLICK's bytes or writes a CSV runs inside
``recording()``, and ``sort_warnings`` gives each warning a rule. A warning from laddercodec
that no rule knows counts as a rung that ClickNick cannot read.

Python's warning filters belong to the whole process, and the build worker and the Tk thread
both call laddercodec. So every open block shares one change. The first block to open adds an
"always" filter and puts its own function in place of ``warnings.showwarning``. The last
block to close removes that filter, and puts the old ``showwarning`` back if the function is
still in place. It changes nothing else, so a change that another thread made to the filters
in the meantime stays. Each warning goes to the innermost open block on the thread that
issued it. A warning from a thread with no open block is passed on when the last block
closes.

This module assumes that one set of filters serves every thread. If Python runs with
``sys.flags.context_aware_warnings`` on, each thread has its own filters, and importing the
module raises RuntimeError. The flag is on by default only in free-threaded builds.

Some laddercodec calls turn warnings off for a moment. A warning that another thread issues
in that moment is lost. So only one ``recording()`` block runs at a time, and each one holds
a single laddercodec call. The Tk thread then waits for one laddercodec call at most.

``recording_import()`` wraps one call to pyrung's importer, and ``silenced()`` wraps one
Export Stripped Project. Neither waits for a ``recording()`` block, and no ``recording()``
block waits for them. So the Tk thread never waits for a build. But the importer reads the
CSVs with laddercodec, and it does not run inside ``recording()``. So while a build runs, a
warning from either thread can still be lost.
"""

from __future__ import annotations

import sys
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
# Held across each recording() block, so that two laddercodec calls never overlap
_CALL_LOCK = threading.RLock()
# Held briefly, while a block opens or closes and while a warning is routed
_STATE_LOCK = threading.RLock()
# For each thread, the record lists of the blocks open on it, innermost last
_open: dict[int, list[list[warnings.WarningMessage]]] = {}
# Warnings from threads with no open block, passed on when the last block closes
_unclaimed: list[warnings.WarningMessage] = []
# The filter that the first block adds. It is built at run time, so that no other filter is
# the same object, and the last block removes only this one.
_ALWAYS = tuple(["always", None, Warning, None, 0])
# The showwarning from before the first block opened
_saved_show = warnings.showwarning

if getattr(sys.flags, "context_aware_warnings", False):
    raise RuntimeError(
        "ClickNick cannot record laddercodec's warnings when Python keeps separate warning "
        "filters for each thread. Run ClickNick on a Python build without free threading, "
        "or start Python with -X context_aware_warnings=0."
    )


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


def _warn_again(entry: warnings.WarningMessage) -> None:
    warnings.warn_explicit(entry.message, entry.category, entry.filename, entry.lineno)


def _route(
    message: Warning | str,
    category: type[Warning],
    filename: str,
    lineno: int,
    file: TextIO | None = None,
    line: str | None = None,
) -> None:
    """Add the warning to the innermost open block of the thread that issued it.

    Python calls this function on that thread, while any block is open.
    """
    entry = warnings.WarningMessage(message, category, filename, lineno, file, line)
    with _STATE_LOCK:
        blocks = _open.get(threading.get_ident())
        if blocks:
            blocks[-1].append(entry)
            return
        if _open:
            _unclaimed.append(entry)
            return
        # Every block has closed, but code outside ClickNick put this function and the
        # "always" filter back. It does that if its own catch_warnings() opened while a block
        # was open and closed after the last block closed. Undo both now.
        _undo_changes()
    _saved_show(message, category, filename, lineno, file, line)


def _undo_changes() -> None:
    """Remove the filter that the blocks added, and put back the showwarning from before.

    Change nothing else. Another thread can have changed the filters or showwarning while a
    block was open, and its change stays.
    """
    filters = warnings.filters
    kept = [item for item in filters if item is not _ALWAYS]
    if len(kept) != len(filters):
        filters[:] = kept
        warnings._filters_mutated()
    if warnings.showwarning is _route:
        warnings.showwarning = _saved_show


@contextmanager
def _block(records: list[warnings.WarningMessage]) -> Iterator[None]:
    """Add each warning that this thread issues in the block to *records*."""
    global _saved_show
    thread = threading.get_ident()
    with _STATE_LOCK:
        if not _open:
            _undo_changes()
            warnings.filters.insert(0, _ALWAYS)
            # Without this call, Python can keep skipping a warning that it showed once
            warnings._filters_mutated()
            _saved_show = warnings.showwarning
            warnings.showwarning = _route
        _open.setdefault(thread, []).append(records)
    try:
        yield
    finally:
        with _STATE_LOCK:
            blocks = _open[thread]
            blocks.pop()
            if not blocks:
                del _open[thread]
            if not _open:
                _undo_changes()
                late = list(_unclaimed)
                _unclaimed.clear()
                for entry in late:
                    _warn_again(entry)


@contextmanager
def _recording(*, keep_own: bool) -> Iterator[tuple[list[Warning], list[Warning]]]:
    """Record the warnings of this thread in the block. Yield two lists.

    The first list receives each warning that laddercodec issues. If *keep_own* is set, the
    second list receives every other UserWarning. Every other warning is passed on when the
    block ends.
    """
    found: list[Warning] = []
    own: list[Warning] = []
    records: list[warnings.WarningMessage] = []
    try:
        with _block(records):
            yield found, own
    finally:
        # After the block, so that the block does not record a warning that it passes on
        for entry in records:
            if _from_laddercodec(entry):
                found.append(entry.message)
            elif keep_own and issubclass(entry.category, UserWarning):
                own.append(entry.message)
            else:
                _warn_again(entry)


@contextmanager
def recording() -> Iterator[list[Warning]]:
    """Record each warning that laddercodec issues on this thread in the block.

    Yield the list of those warnings. Warnings from anything else are passed on when the
    block ends. Keep the block to one laddercodec call, because the Tk thread can wait for
    it to end.
    """
    with _CALL_LOCK, _recording(keep_own=False) as (found, _own):
        yield found


@contextmanager
def recording_import() -> Iterator[tuple[list[Warning], list[Warning]]]:
    """Record the warnings of one call to pyrung's importer. Yield two lists.

    The first list receives each warning that laddercodec issues on this thread in the block.
    The second list receives each other UserWarning that this thread issues in the block.
    Those are pyrung's. Warnings from other threads do not reach either list.
    """
    with _recording(keep_own=True) as lists:
        yield lists


@contextmanager
def silenced() -> Iterator[None]:
    """Drop every warning that this thread issues in the block, so that none reaches stderr.

    A ``recording()`` block inside still records laddercodec's warnings. Warnings from other
    threads are not affected.
    """
    with _block([]):
        yield


def _pass_on(warning: Warning) -> None:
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
