"""Check whether CLICK's last save holds the rungs that ``rung apply`` staged.

A build deletes ``csv_output/`` after each CLICK save. So ``rung apply`` keeps its export in
memory as a ``StagedExport``, and ``check_staged`` compares that with CLICK's save.

The check never counts a staged rung that CLICK does not have. It may count too few. Say that
apply staged S rungs, and that D rungs of the same programs now match no rung in CLICK. Even if
all D of them were staged, the other S - D staged rungs do match. So the count is S - D. The
check does not use the positions that the rungs had at ``rung apply``.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from laddercodec import Rung

from ..ladder.program import (
    LEGACY_ENCODINGS_FILE,
    UNREAD_COMMENTS_FILE,
    is_marker,
    is_stand_in,
    read_legacy_encodings,
    read_unread_comments,
)
from .rung_diff import (
    IGNORE_COMMENT_SPACING,
    BundleComparison,
    ProgramChange,
    ProposedProgram,
    compare_bundle,
)

# A rung's number in the export or in CLICK, counted from 1, and the rung
NumberedRung = tuple[int, Rung]


@dataclass(frozen=True)
class StagedExport:
    """The export that the last ``rung apply`` compared with CLICK's program."""

    programs: tuple[ProposedProgram, ...]
    # Program name -> the numbers of the exported rungs that CLICK lacked
    changed: Mapping[str, tuple[int, ...]]
    # The programs that differed, or that CLICK lacked
    touched: frozenset[str]
    # Whether the export changes or removes a rung of CLICK's, or has a CSV that ClickNick could
    # not read. A CSV that cannot be read may change rungs.
    has_changes: bool
    # The programs that only CLICK had, as casefolded names
    only_in_click: frozenset[str]
    # SavedProgram.save_count at rung apply
    save_count: int
    staged_at: datetime

    @classmethod
    def of(
        cls,
        programs: Iterable[ProposedProgram],
        comparison: BundleComparison,
        *,
        save_count: int,
        staged_at: datetime,
    ) -> StagedExport:
        programs = tuple(programs)
        changes = comparison.changes
        return cls(
            programs,
            {name: change.changed for name, change in changes.items() if change.changed},
            frozenset(name for name, change in changes.items() if change.differs)
            | comparison.missing_in_click,
            any(change.changed or change.removed for change in changes.values())
            or any(program.rungs is None for program in programs),
            frozenset(name.casefold() for name in comparison.only_in_click),
            save_count,
            staged_at,
        )

    @property
    def rung_count(self) -> int:
        """The number of staged rungs."""
        return sum(map(len, self.changed.values()))


@dataclass(frozen=True)
class ProgramCheck:
    """How one exported program compares with CLICK's last save."""

    name: str
    # Exported rungs that CLICK does not have
    missing: tuple[NumberedRung, ...] = ()
    # Exported rungs that CLICK may have. ClickNick cannot read all of CLICK's copy.
    unsure: tuple[NumberedRung, ...] = ()
    # CLICK's rungs that the export does not have
    extra: tuple[NumberedRung, ...] = ()
    # What ClickNick cannot read
    doubts: tuple[str, ...] = ()
    # What ClickNick cannot read, and that does not matter for the rungs that apply staged
    notes: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not (self.missing or self.unsure or self.extra or self.doubts)


@dataclass(frozen=True)
class StagedCheck:
    """What CLICK's last save holds of a ``StagedExport``."""

    staged: int
    # How many staged rungs are in CLICK. It can be too low, and never too high.
    present: int
    programs: tuple[ProgramCheck, ...]
    # Programs that only CLICK has, and those of them that it did not have at rung apply.
    # They do not change the count or *ok*.
    only_in_click: tuple[str, ...]
    new_in_click: frozenset[str]
    # Whether ClickNick could not read an exported CSV. Its rungs are not in *staged*.
    export_unreadable: bool

    @property
    def ok(self) -> bool:
        return self.present == self.staged and all(item.ok for item in self.programs)


def _damaged(path: Path, entries: Sequence[object]) -> bool:
    """Return whether *path* exists and holds more or other data than *entries*.

    *entries* is what the file's reader returned. The reader skips what it cannot read.
    """
    if not path.exists():
        return False
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return not isinstance(payload, list) or len(payload) != len(entries)


class _Doubts:
    """What ClickNick could not read in CLICK's save."""

    def __init__(self, csv_dir: Path) -> None:
        legacy = read_legacy_encodings(csv_dir)
        comments = read_unread_comments(csv_dir)
        self._damaged = _damaged(csv_dir / LEGACY_ENCODINGS_FILE, legacy) or _damaged(
            csv_dir / UNREAD_COMMENTS_FILE, comments
        )
        self._rungs = [item for item in legacy if item.unreadable]
        self._comments = comments

    def of(
        self, name: str, change: ProgramChange, *, touched: bool
    ) -> tuple[set[int], tuple[str, ...], tuple[str, ...]]:
        """Return the numbers of CLICK's rungs that do not count, the reasons, and the notes.

        A record that names no rung, or a rung that CLICK does not have, puts every rung of the
        program in doubt. If *touched* is False, rung apply did not change the program. An unread
        comment is then only a note.
        """
        every = set(range(1, len(change.before) + 1))
        if self._damaged:
            return every, ("ClickNick cannot read its list of CLICK's unreadable rungs",), ()
        key = name.casefold()
        numbers: set[int | None] = {
            item.rung for item in self._rungs if item.file.casefold() == key
        }
        numbers.update(item.rung for item in change.legacy if item.unreadable)
        numbers.update(
            number
            for number, rung in enumerate(change.before, 1)
            if is_marker(rung) or is_stand_in(rung)
        )
        comments: set[int | None] = {
            item.rung for item in self._comments if item.file.casefold() == key
        }
        found: set[int] = set()
        reasons: list[str] = []
        notes: list[str] = []
        for unread, one, some, counts in (
            (numbers, "CLICK's R{}", "some of CLICK's rungs", True),
            (comments, "the comment of CLICK's R{}", "some of CLICK's comments", touched),
        ):
            if not unread:
                continue
            known = sorted(number for number in unread if number in every)
            if len(known) == len(unread):
                lines = [f"ClickNick cannot read {one.format(number)}" for number in known]
            else:
                known = sorted(every)
                lines = [f"ClickNick cannot read {some}"]
            if counts:
                found.update(known)
                reasons += lines
            else:
                notes += lines
        return found, tuple(reasons), tuple(notes)


def _check_program(
    name: str, change: ProgramChange, doubts: _Doubts, *, touched: bool
) -> ProgramCheck:
    uncounted, reasons, notes = doubts.of(name, change, touched=touched)
    unmatched: list[NumberedRung] = []
    extra: list[NumberedRung] = []
    for tag, i1, i2, j1, j2 in change.opcodes:
        if tag == "equal":
            unmatched.extend(
                (j + 1, change.after[j])
                for i, j in zip(range(i1, i2), range(j1, j2), strict=True)
                if i + 1 in uncounted
            )
            continue
        unmatched.extend((j + 1, change.after[j]) for j in range(j1, j2))
        extra.extend((i + 1, change.before[i]) for i in range(i1, i2) if i + 1 not in uncounted)
    return ProgramCheck(
        name,
        missing=() if reasons or notes else tuple(unmatched),
        unsure=tuple(unmatched) if reasons or notes else (),
        extra=tuple(extra),
        doubts=reasons,
        notes=notes,
    )


def check_staged(staged: StagedExport, csv_dir: Path) -> StagedCheck:
    """Compare *staged* with CLICK's last save, whose ladder CSVs are in *csv_dir*."""
    comparison = compare_bundle(staged.programs, csv_dir, ignore_spacing=IGNORE_COMMENT_SPACING)
    doubts = _Doubts(csv_dir)
    checks: list[ProgramCheck] = []
    export_unreadable = False
    unmatched = 0
    for program in staged.programs:
        change = comparison.changes.get(program.name)
        if change is None:
            export_unreadable = True
            reason = f"ClickNick could not read the exported CSV: {program.error}"
            checks.append(ProgramCheck(program.name, doubts=(reason,)))
            continue
        # A program that CLICK lacks has nothing to doubt
        lacks = program.name in comparison.missing_in_click
        check = (
            ProgramCheck(program.name, missing=tuple(enumerate(change.after, 1)))
            if lacks
            else _check_program(
                program.name, change, doubts, touched=program.name in staged.touched
            )
        )
        if lacks and not change.after:
            check = ProgramCheck(program.name, doubts=("CLICK does not have this program",))
        checks.append(check)
        if program.name in staged.changed:
            unmatched += len(check.missing) + len(check.unsure)
    only = tuple(sorted(comparison.only_in_click))
    return StagedCheck(
        staged.rung_count,
        max(0, staged.rung_count - unmatched),
        tuple(checks),
        only,
        frozenset(name for name in only if name.casefold() not in staged.only_in_click),
        export_unreadable,
    )
