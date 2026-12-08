"""Compare a proposed ladder bundle with the program in CLICK, rung by rung.

Review Changes uses this comparison to decide which programs to paste, and which rungs of
each. ``clicknick-cli rung apply`` uses it to decide what to report. A bundle is laid out
like ``program_save`` output: ``main.csv`` plus ``subroutines/*.csv``. Its programs are
named the way ``list_csv_folder`` names them.

Two rungs are the same rung when their ``compare_key`` values are equal. pyrung source is
used only to show a difference.
"""

from __future__ import annotations

import ast
import difflib
import json
import os
import re
import textwrap
from collections import Counter
from collections.abc import Callable, Collection, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Literal

from laddercodec import (
    CompareContact,
    Copy,
    CsvWriteError,
    End,
    Math,
    Return,
    Rung,
    Tee,
    csv_rows,
    read_csv,
)
from pyclickplc.addresses import format_address_display
from pyclickplc.nicknames import read_csv as read_nicknames
from pyrung.click import parse_click_formula

from ..ladder.boxes import shown_keys
from ..ladder.codec_warnings import pass_on, recording
from ..ladder.drawing import CellMarks, is_box
from ..ladder.program import (
    LegacyEncoding,
    count_csv_rungs,
    empty_rung,
    is_empty_rung,
    is_marker,
    list_csv_folder,
    read_csv_comment,
    read_legacy_encodings,
    read_unread_comments,
    unreadable_copy,
)

_MAIN = "main.csv"
_SUBROUTINE_NAME_RE = re.compile(r'@subroutine\("([^"]+)"\)')
_RUNG_MARKER_RE = re.compile(r"#\s*R(\d+)\s*$")
_COMMENT_SUMMARY_LIMIT = 88
# rung_text cuts a comment that is longer than this
_RUNG_COMMENT_LIMIT = 60
# How many unchanged rungs are shown above and below each difference, like a diff's context
CONTEXT_RUNGS = 1
# A quoted text in a ladder CSV's cell, or a word that may be an address. A backslash in the
# text is an ordinary character. laddercodec doubles each quote inside the text.
_QUOTED_OR_WORD_RE = re.compile(r'"(?:""|[^"])*"|\w+')
# The same for a single Copy or a Search. laddercodec leaves each quote inside their text as
# typed, so the text runs from the first quote to the last.
_TYPED_QUOTES_RE = re.compile(r'".*"|\w+', re.DOTALL)
_TYPED_QUOTE_CALLS = ("copy(", "search(")
# What a condition cell of a ladder CSV holds when it has no condition: nothing, or a wire
_WIRES = frozenset({"", "-", "|", "T"})

# One SequenceMatcher step: (tag, CLICK start, CLICK end, proposed start, proposed end)
Opcode = tuple[str, int, int, int, int]
# The comment on an empty rung that stands in for a rung that ClickNick cannot read. If even a
# lenient read of CLICK's copy of a program fails, each of its rungs gets one of these, so the
# diff still shows how many rungs CLICK has.
_UNREAD_RUNG_COMMENT = "ClickNick cannot read this rung."
# Whether Review Changes ignores comment spacing when its window opens. ``rung apply`` reports
# differences by the same setting.
IGNORE_COMMENT_SPACING = True
# A hex constant, and its digits without leading zeros
_HEX_CONSTANT_RE = re.compile(r"0*([0-9A-F]+h)", re.IGNORECASE)
# A DH register, or a pointer into DH such as DH[DS1]
_DH_RE = re.compile(r"DH(\d+|\[.*\])", re.IGNORECASE)


# ---------------------------------------------------------------------------
# The proposal
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProposedProgram:
    """One ladder CSV of a bundle. It is read once, so the rungs compared are the rungs pasted."""

    name: str
    path: Path
    # None if the CSV could not be read. *error* says why.
    rungs: tuple[Rung, ...] | None
    rung_count: int
    description: str = ""
    error: str = ""


def load_bundle(folder: Path) -> list[ProposedProgram]:
    """Read every ladder CSV in *folder*, subroutines before main."""
    programs: list[ProposedProgram] = []
    for name, path in list_csv_folder(folder):
        description = read_csv_comment(path)
        try:
            rungs = tuple(read_csv(path))
        except Exception as exc:
            programs.append(
                ProposedProgram(name, path, None, count_csv_rungs(path), description, str(exc))
            )
        else:
            programs.append(ProposedProgram(name, path, rungs, len(rungs), description))
    return programs


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ParsedMath:
    """What Review Changes compares for a Math instruction whose formula pyrung can parse."""

    # pyrung's tree of the formula, grouped so that it gives the value that CLICK stores.
    # Its equality ignores brackets. It also compares each constant by its value, so 2
    # equals 2.0.
    formula: Hashable
    # Every token of the formula except its brackets, in order and as the Math holds it. So
    # each constant compares as the formula holds it, and 2 differs from 2.0.
    tokens: tuple[str, ...]
    dest: str
    mode: str
    oneshot: bool


@dataclass(frozen=True)
class _HexToken:
    """What Review Changes compares for an instruction whose leading hex zeros do not count."""

    kind: type
    # Each compared field, with its hex constants written without leading zeros
    fields: tuple[tuple[str, Hashable], ...]


def _without_hex_zeros(token: CompareContact | Copy, *operands: str) -> Hashable:
    """Return the key of *token* with no leading zeros in its hex constants.

    Only the fields named in *operands* are changed. If none of them is a hex constant,
    return *token* itself.
    """
    values: dict[str, Hashable] = {
        item.name: getattr(token, item.name) for item in fields(token) if item.compare
    }
    found = False
    for name in operands:
        constant = _HEX_CONSTANT_RE.fullmatch(str(values[name]))
        if constant is not None:
            found = True
            values[name] = constant[1]
    return _HexToken(type(token), tuple(values.items())) if found else token


def _condition_key(token: object) -> Hashable:
    """Return what Review Changes compares for one condition token of a rung.

    Leading zeros of a hex constant do not count in a Compare contact. A PLC was observed to
    treat ``0h`` and ``0000h`` as equal there.
    """
    if isinstance(token, Tee):
        return (Tee, _condition_key(token.contact))
    if isinstance(token, CompareContact):
        return _without_hex_zeros(token, "left", "right")
    return token


def _instruction_key(token: object) -> Hashable:
    """Return what Review Changes compares for one instruction token of a rung.

    A Math formula compares as pyrung's parse of it and as its tokens without brackets. So
    two formulas that differ only in their brackets are the same, and every other difference
    counts. If pyrung returns None or raises ValueError, the formula compares as its text.
    pyrung returns None when the value that CLICK stores could depend on an order of two
    operators that no test on a real CLICK has settled.

    Leading zeros of a hex constant do not count in a Copy into DH. A PLC was observed to
    store the same value for ``0h`` and ``0000h`` there. They do count in a Copy into any
    other destination. Every other token compares as it is.
    """
    if isinstance(token, Copy) and _DH_RE.fullmatch(token.dest):
        return _without_hex_zeros(token, "source")
    if not isinstance(token, Math):
        return token
    try:
        formula = parse_click_formula(token.expression, hex_mode=token.mode == "hex")
    except ValueError:
        return token
    if formula is None:
        return token
    # laddercodec writes the expression with one space between tokens
    tokens = tuple(word for word in token.expression.split(" ") if word not in ("(", ")"))
    return _ParsedMath(formula, tokens, token.dest, token.mode, token.oneshot)


def _comment_without_spacing(comment: str | None) -> str:
    """Return *comment* without its spacing.

    Spacing is the spaces and tabs at the start and end of each line, and the blank lines at
    the start and end of the comment. A blank line between two lines of text stays.
    """
    lines = [line.strip(" \t") for line in (comment or "").split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def compare_key(rung: Rung, *, ignore_spacing: bool = False) -> tuple[Hashable, ...]:
    """Return what Review Changes compares for *rung*.

    Two rungs are the same rung when their keys are equal. The key holds the fields that
    laddercodec's ``Rung ==`` compares: the conditions, the instructions and the comment
    text. It leaves out the comment's RTF bytes. Two differences never count. One is the
    brackets of a Math formula that pyrung can parse (``_instruction_key``). The other is the
    leading zeros of a hex constant in a Compare contact or in a Copy into DH. If
    *ignore_spacing* is set, the spacing of the comment does not count either
    (``_comment_without_spacing``).
    """
    return (
        tuple(tuple(_condition_key(token) for token in row) for row in rung.conditions),
        tuple(_instruction_key(token) for token in rung.instructions),
        _comment_without_spacing(rung.comment) if ignore_spacing else rung.comment,
    )


@dataclass(frozen=True)
class DifferenceKey:
    """Names one difference of a program by its content, not its position.

    The key stays the same when CLICK saves or the proposal is read again. A choice made
    about a difference, such as skipping it, therefore still applies when the program is
    compared again.
    """

    # The compare_key of each of CLICK's rungs and of each proposed rung in the difference
    before: tuple[Hashable, ...]
    after: tuple[Hashable, ...]
    # How many earlier differences of the program hold the same rungs. This makes the
    # same change in two places two different keys.
    occurrence: int = 0


@dataclass(frozen=True)
class PasteStep:
    """One thing to do in CLICK to turn its program into the proposed one.

    Each difference is one step. Steps run from the top of the program. When you reach a
    step, everything above it is already as it will end up, either pasted or skipped and left
    as CLICK has it. The step's rung numbers are therefore the ones CLICK shows.

    A step that replaces CLICK's rungs pastes over all of them at once, so no delete follows.
    """

    # Proposed rung numbers to copy. Empty when the step only deletes.
    rungs: tuple[int, ...] = ()
    # CLICK's rungs to select and paste over, from the first to the last
    over: tuple[int, ...] = ()
    # New rungs have nothing to paste over, so this is the CLICK rung they go in above.
    # If this is None and *over* is empty, the rungs go after the last rung.
    above: int | None = None
    # CLICK's rungs to delete, when nothing is copied
    delete: tuple[int, ...] = ()
    # Which difference of the program the step belongs to, counting from 0
    block: int = 0
    # The number of CLICK's last rung, for rungs that go after it. It follows from the rungs
    # above, so it does not make two steps different.
    last: int = field(default=0, compare=False)


@dataclass(frozen=True)
class ProgramChange:
    """How a proposed program differs from the same program in CLICK."""

    # CLICK's rungs. Empty if CLICK does not have the program.
    before: tuple[Rung, ...] = ()
    after: tuple[Rung, ...] = ()
    opcodes: tuple[Opcode, ...] = ()
    # CLICK's rungs that are in a legacy encoding or that ClickNick cannot read.
    # Each counts as a difference even if its text matches, so it is pasted again.
    legacy: tuple[LegacyEncoding, ...] = ()
    # One per difference (each opcode that is not "equal"), in order
    differences: tuple[DifferenceKey, ...] = ()
    # CLICK's rungs, numbered from 1, whose comment program_save left out because laddercodec
    # cannot read it. None stands for such a comment whose rung laddercodec did not name.
    # The rungs compare as they are, so a paste can erase the comment unseen.
    unread_comments_before: tuple[int | None, ...] = ()
    # The same for the proposed rungs, when the proposal's folder holds a record from
    # program_save. A copy of another CLICK window holds one.
    unread_comments_after: tuple[int | None, ...] = ()

    @property
    def unreadable(self) -> bool:
        """Return whether ClickNick cannot read some of CLICK's copy of the program.

        Such a program is pasted whole or not at all. ClickNick cannot tell which proposed
        rung replaces a rung that it cannot read, so no step may keep or delete that rung by
        its place in the diff.
        """
        return any(item.unreadable for item in self.legacy)

    @property
    def differs(self) -> bool:
        return self.unreadable or any(tag != "equal" for tag, *_ in self.opcodes)

    @property
    def most_rungs(self) -> int:
        """The most rungs that CLICK can hold at any step, whichever differences are pasted.

        Each difference holds CLICK's rungs or the proposed ones, so it counts as the larger
        of the two.
        """
        if not self.opcodes:
            return max(len(self.before), len(self.after))
        return sum(max(i2 - i1, j2 - j1) for _tag, i1, i2, j1, j2 in self.opcodes)

    @property
    def spacing_only(self) -> tuple[int, ...]:
        """Return the proposed rung numbers whose comment differs from CLICK's only in spacing.

        These rungs count as equal, because the comparison ignored the spacing.
        """
        return tuple(
            number
            for tag, i1, i2, j1, j2 in self.opcodes
            if tag == "equal"
            for number, before, after in zip(
                range(j1 + 1, j2 + 1), self.before[i1:i2], self.after[j1:j2], strict=True
            )
            if before.comment != after.comment
        )

    @property
    def empty_rungs(self) -> tuple[int, ...]:
        """Return the proposed rung numbers that hold no instruction, such as a stand-in."""
        return tuple(number for number, rung in enumerate(self.after, 1) if is_empty_rung(rung))

    @property
    def marker_rungs(self) -> tuple[int, ...]:
        """The proposed rung numbers, counted from 1, that hold laddercodec's UNDECODED marker."""
        return tuple(number for number, rung in enumerate(self.after, 1) if is_marker(rung))

    @property
    def changed(self) -> tuple[int, ...]:
        """Return the proposed rung numbers that CLICK lacks. These are the rungs to paste."""
        return tuple(
            number
            for tag, _i1, _i2, j1, j2 in self.opcodes
            if tag in ("insert", "replace")
            for number in range(j1 + 1, j2 + 1)
        )

    @property
    def removed(self) -> tuple[int, ...]:
        """Return the CLICK rung numbers that the proposal drops with nothing in their place."""
        return tuple(
            number
            for tag, i1, i2, _j1, _j2 in self.opcodes
            if tag == "delete"
            for number in range(i1 + 1, i2 + 1)
        )

    @property
    def dropped_unreadable(self) -> tuple[int, ...]:
        """Return CLICK's rung numbers that ClickNick cannot read and that the proposal drops.

        A rung counts if it sits in a difference that has fewer proposed rungs than CLICK
        rungs. A whole paste of the program would then delete it in CLICK. That happens when
        the proposal leaves out the rung's marker. If the marker's comment stays, the comment
        moves to the next rung and that rung differs too, so the difference replaces two of
        CLICK's rungs with one.

        A finding with no rung number is not counted, because nothing ties it to a rung. The
        count does not see a dropped rung if the same difference adds another rung in its
        place. It counts a rung whose logic the proposal holds if the same difference also
        drops a rung next to it.
        """
        unread = {item.rung for item in self.legacy if item.unreadable and item.rung}
        return tuple(
            number
            for tag, i1, i2, j1, j2 in self.opcodes
            if tag != "equal" and i2 - i1 > j2 - j1
            for number in range(i1 + 1, i2 + 1)
            if number in unread
        )

    def numbers_at(self, step: PasteStep) -> dict[int, int]:
        """Return the numbers of CLICK's rungs that *step* pastes over or deletes.

        Each key is the rung's number in CLICK's last save. Its value is the number that
        CLICK shows when the user reaches the step.
        """
        differences = [opcode for opcode in self.opcodes if opcode[0] != "equal"]
        if step.block >= len(differences):
            return {}
        _tag, i1, i2, _j1, _j2 = differences[step.block]
        return dict(zip(range(i1 + 1, i2 + 1), step.over or step.delete, strict=True))

    def unread_comments_in(self, step: PasteStep) -> tuple[tuple[int, ...], tuple[int, ...]]:
        """Return the rungs whose unread comment *step* erases, or pastes without.

        The first tuple holds CLICK's rungs that the step pastes over or deletes, numbered as
        the step numbers them. CLICK was observed to erase the comment of each rung that a
        paste replaces. The second tuple holds the proposed rungs that the step pastes. A
        record with no rung number is in neither, because no step can tell where it is.
        """
        before = set(self.unread_comments_before)
        after = set(self.unread_comments_after)
        return (
            tuple(shown for saved, shown in self.numbers_at(step).items() if saved in before),
            tuple(number for number in step.rungs if number in after),
        )

    def touches(self, selected: Iterable[int]) -> bool:
        """Return whether any of the *selected* proposed rungs is one to paste."""
        return self.unreadable or not set(selected).isdisjoint(self.changed)

    def blocks_holding(self, rungs: Iterable[int]) -> frozenset[DifferenceKey]:
        """Return the differences that paste any of the proposed *rungs*."""
        wanted = set(rungs)
        differences = (opcode for opcode in self.opcodes if opcode[0] != "equal")
        return frozenset(
            key
            for key, (_tag, _i1, _i2, j1, j2) in zip(self.differences, differences, strict=True)
            if not wanted.isdisjoint(range(j1 + 1, j2 + 1))
        )

    def merged(self, skipped: Collection[DifferenceKey] = ()) -> tuple[Rung, ...]:
        """Return the rungs that CLICK has after the paste.

        These are the proposed rungs of each difference that is not *skipped*. Everywhere
        else, in each skipped difference and in each run of equal rungs, they are CLICK's own
        rungs. Two rungs are equal when their ``compare_key`` values are equal. They can
        still differ in something that the key ignores, such as comment spacing. A whole paste
        keeps CLICK's text there.

        If ClickNick cannot read all of CLICK's copy of the program, this returns the
        proposed rungs and ignores *skipped*. Skipping could keep the UNDECODED marker or the
        empty stand-in rung that CLICK's copy holds in place of a rung that ClickNick cannot
        read.
        """
        if self.unreadable:
            return self.after
        rungs: list[Rung] = []
        block = 0
        for tag, i1, i2, j1, j2 in self.opcodes:
            if tag == "equal":
                rungs.extend(self.before[i1:i2])
                continue
            block += 1
            if self.differences[block - 1] in skipped:
                rungs.extend(self.before[i1:i2])
            else:
                rungs.extend(self.after[j1:j2])
        return tuple(rungs)

    def steps(
        self, skipped: Collection[DifferenceKey] = (), pasted: Collection[DifferenceKey] = ()
    ) -> tuple[PasteStep, ...]:
        """Return what to do in CLICK, from the top of the program down.

        A *skipped* difference stays as CLICK has it. A *pasted* difference is already in
        CLICK but not saved. Neither has steps. The rung numbers below a skipped difference
        count CLICK's rungs, and the numbers below a pasted one count the pasted rungs.

        Return no steps if ClickNick cannot read some of CLICK's copy. That program is
        pasted whole.
        """
        if self.unreadable:
            return ()

        def _size(opcode: Opcode, key: DifferenceKey | None) -> int:
            """Return how many rungs the opcode stands for in CLICK when its step comes."""
            _tag, i1, i2, j1, j2 = opcode
            return j2 - j1 if key is not None and key in pasted else i2 - i1

        keys = iter(self.differences)
        plan = [(opcode, None if opcode[0] == "equal" else next(keys)) for opcode in self.opcodes]
        steps: list[PasteStep] = []
        # How many rungs CLICK has above the current opcode when its step comes
        at = 0
        block = -1
        for index, ((tag, i1, i2, j1, j2), key) in enumerate(plan):
            if key is None:
                at += i2 - i1
                continue
            block += 1
            if key in skipped or key in pasted:
                at += _size((tag, i1, i2, j1, j2), key)
                continue
            rungs = tuple(range(j1 + 1, j2 + 1))
            if tag == "insert":
                below = sum(_size(opcode, later) for opcode, later in plan[index + 1 :])
                steps.append(
                    PasteStep(rungs, above=at + 1 if below else None, block=block, last=at)
                )
            else:
                held = tuple(range(at + 1, at + 1 + i2 - i1))
                steps.append(
                    PasteStep(rungs, over=held, block=block)
                    if rungs
                    else PasteStep(delete=held, block=block)
                )
            at += j2 - j1
        return tuple(steps)


def compare_rungs(
    before: Sequence[Rung],
    after: Sequence[Rung],
    legacy: Sequence[LegacyEncoding] = (),
    *,
    ignore_spacing: bool = False,
) -> ProgramChange:
    """Align CLICK's rungs with the proposed ones.

    A rung that only moved, because rungs were added or removed above it, counts as equal.
    Its number is not compared. *legacy* lists CLICK's rungs that are in a legacy encoding or
    that ClickNick cannot read, and a rung that it names equals no proposed rung. A *legacy*
    item with no rung number makes every rung of the program unequal. A *legacy* item
    numbered past CLICK's last rung is ignored. If *ignore_spacing* is set, comments that
    differ only in their spacing are equal (``compare_key``). The exception is a program that
    ClickNick cannot fully read in CLICK. Its whole paste writes every proposed comment
    (``ProgramChange.merged``), so its comment spacing always counts.
    """
    legacy = [item for item in legacy if item.rung is None or 1 <= item.rung <= len(before)]
    ignore_spacing = ignore_spacing and not any(item.unreadable for item in legacy)
    before_compared = [compare_key(rung, ignore_spacing=ignore_spacing) for rung in before]
    after_compared = [compare_key(rung, ignore_spacing=ignore_spacing) for rung in after]
    before_keys: list[object] = list(before_compared)
    after_keys: list[object] = list(after_compared)
    stale = {item.rung - 1 for item in legacy if item.rung is not None}
    if any(item.rung is None for item in legacy):
        stale = set(range(len(before_keys)))
    for index in stale:
        before_keys[index] = object()  # equal to nothing
    if before_keys == after_keys:
        opcodes: Sequence[Opcode] = [("equal", 0, len(before_keys), 0, len(after_keys))]
    else:
        matcher = difflib.SequenceMatcher(a=before_keys, b=after_keys, autojunk=False)
        opcodes = matcher.get_opcodes()
    differences: list[DifferenceKey] = []
    seen: dict[tuple[object, object], int] = {}
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            continue
        content = (tuple(before_compared[i1:i2]), tuple(after_compared[j1:j2]))
        occurrence = seen[content] = seen.get(content, -1) + 1
        differences.append(DifferenceKey(*content, occurrence))
    return ProgramChange(
        tuple(before), tuple(after), tuple(opcodes), tuple(legacy), tuple(differences)
    )


def carry_skipped(
    skipped: Collection[DifferenceKey], old: ProgramChange, new: ProgramChange
) -> frozenset[DifferenceKey]:
    """Return the differences of *new* that correspond to the ones *skipped* in *old*.

    A difference keeps its key when CLICK saves. The exception is a change that appears in
    several places, because its keys are numbered by occurrence. If some of those places
    were pasted, the occurrence numbers of the rest shift. This function then takes the
    first remaining occurrences, as many as were skipped, to be the skipped ones.
    """

    def _content(key: DifferenceKey) -> tuple[object, object]:
        return key.before, key.after

    if new.unreadable:
        # A program that is pasted whole has no skipped differences
        return frozenset()
    old_count: dict[tuple[object, object], int] = {}
    for key in old.differences:
        old_count[_content(key)] = old_count.get(_content(key), 0) + 1
    skipped_count: dict[tuple[object, object], int] = {}
    for key in skipped:
        skipped_count[_content(key)] = skipped_count.get(_content(key), 0) + 1
    new_count: dict[tuple[object, object], int] = {}
    for key in new.differences:
        new_count[_content(key)] = new_count.get(_content(key), 0) + 1

    carried: set[DifferenceKey] = set()
    for key in new.differences:
        content = _content(key)
        if content not in skipped_count:
            continue
        if new_count[content] >= old_count.get(content, 0):
            # None of them were pasted, so each keeps its occurrence number
            if key in skipped:
                carried.add(key)
        elif key.occurrence < skipped_count[content]:
            carried.add(key)
    return frozenset(carried)


def recompare(change: ProgramChange, *, ignore_spacing: bool) -> ProgramChange:
    """Return *change* with the same rungs compared again under *ignore_spacing*."""
    return replace(
        compare_rungs(change.before, change.after, change.legacy, ignore_spacing=ignore_spacing),
        unread_comments_before=change.unread_comments_before,
        unread_comments_after=change.unread_comments_after,
    )


@dataclass(frozen=True)
class BundleComparison:
    """How a bundle differs from the program that CLICK has."""

    # False if nothing was compared. That happens when what CLICK has is unknown, or when
    # the bundle has no main.csv.
    compared: bool = False
    # Proposed program name -> its change. In a program that CLICK lacks, every rung is new.
    # A proposed program that cannot be read has no entry, because its change is unknown.
    changes: dict[str, ProgramChange] = field(default_factory=dict)
    # Programs that CLICK has and the bundle does not: name -> change that removes all rungs.
    only_in_click: dict[str, ProgramChange] = field(default_factory=dict)
    # Names of proposed programs that CLICK does not have yet, whether readable or not.
    missing_in_click: frozenset[str] = frozenset()
    # Proposed program name -> CLICK's rungs whose comment program_save left out, as in
    # ProgramChange.unread_comments_before. It is filled even when nothing was compared,
    # because a whole copy of the program loses those comments all the same.
    unread_comments: dict[str, tuple[int | None, ...]] = field(default_factory=dict)


def _read_click_copy(
    name: str, path: Path, legacy: Mapping[str, Sequence[LegacyEncoding]]
) -> tuple[list[Rung], list[LegacyEncoding]]:
    """Return CLICK's rungs of one program, and the findings that mark some of them changed.

    If CLICK's copy cannot be read, this adds a finding for the whole program, so that the
    program is pasted again and not left out. Its rungs are then whatever a lenient read
    finds. If that read fails too, an empty rung stands in for each rung in the file.
    Either way the diff shows how many rungs CLICK has.
    """
    found = list(legacy.get(name.casefold(), ()))
    try:
        return read_csv(path), found
    except Exception as exc:
        finding = unreadable_copy(name, "", exc)
    if not any(item.rung is None and item.unreadable for item in found):
        found.append(finding)  # program_save may already have added this finding
    try:
        rungs = read_csv(path, strict=False)
    except Exception:
        rungs = [empty_rung(_UNREAD_RUNG_COMMENT) for _ in range(count_csv_rungs(path))]
    return rungs, found


def _unread_comments(csv_dir: Path) -> dict[str, list[int | None]]:
    """Return the rungs whose comment ``program_save`` left out of *csv_dir*, by program."""
    found: dict[str, list[int | None]] = {}
    for item in read_unread_comments(csv_dir):
        found.setdefault(item.file.casefold(), []).append(item.rung)
    return found


def _in_range(rungs: Sequence[int | None], count: int) -> tuple[int | None, ...]:
    """Return *rungs* without the numbers past *count*, each once and in order."""
    return tuple(dict.fromkeys(rung for rung in rungs if rung is None or 1 <= rung <= count))


def compare_bundle(
    programs: Iterable[ProposedProgram], current_dir: Path, *, ignore_spacing: bool = False
) -> BundleComparison:
    """Compare a loaded bundle with the program in CLICK.

    *current_dir* holds CLICK's program, laid out like the bundle. Names are matched
    ignoring case. A bundle without ``main.csv`` is not a program, so the result is empty
    and ``compared`` is False. Two kinds of CLICK rung count as changed. One is a rung that
    ``program_save`` found in a legacy encoding or could not read. The other is every rung
    of a program whose CLICK copy this function cannot read.

    Each change also lists the rungs whose comment ``program_save`` left out. It reads
    them from *current_dir*, and from the bundle's folder (where its ``main.csv`` is) if
    ``program_save`` wrote that folder too. A bundle without ``main.csv`` still gets
    CLICK's record (``unread_comments``). ``compare_rungs`` says what *ignore_spacing* does.
    """
    programs = list(programs)
    proposed_names = {program.name.casefold() for program in programs}
    unread_before = _unread_comments(current_dir)
    unread = {
        program.name: tuple(dict.fromkeys(unread_before[program.name.casefold()]))
        for program in programs
        if program.name.casefold() in unread_before
    }
    if _MAIN not in proposed_names:
        return BundleComparison(unread_comments=unread)
    bundle_dir = next(p.path.parent for p in programs if p.name.casefold() == _MAIN)

    legacy: dict[str, list[LegacyEncoding]] = {}
    for item in read_legacy_encodings(current_dir):
        legacy.setdefault(item.file.casefold(), []).append(item)
    unread_after = _unread_comments(bundle_dir)

    current: dict[str, Path] = {}
    only_in_click: dict[str, ProgramChange] = {}
    for name, path in list_csv_folder(current_dir):
        current[name.casefold()] = path
        if name.casefold() not in proposed_names:
            rungs, found = _read_click_copy(name, path, legacy)
            only_in_click[name] = replace(
                compare_rungs(rungs, [], found, ignore_spacing=ignore_spacing),
                unread_comments_before=_in_range(
                    unread_before.get(name.casefold(), ()), len(rungs)
                ),
            )

    changes: dict[str, ProgramChange] = {}
    for program in programs:
        if program.rungs is None:
            continue
        key = program.name.casefold()
        current_path = current.get(key)
        if current_path is None:
            before: Sequence[Rung] = []
            change = compare_rungs([], program.rungs, ignore_spacing=ignore_spacing)
        else:
            before, found = _read_click_copy(program.name, current_path, legacy)
            change = compare_rungs(before, program.rungs, found, ignore_spacing=ignore_spacing)
        changes[program.name] = replace(
            change,
            unread_comments_before=_in_range(unread_before.get(key, ()), len(before)),
            unread_comments_after=_in_range(unread_after.get(key, ()), len(program.rungs)),
        )
    missing = frozenset(
        program.name for program in programs if program.name.casefold() not in current
    )
    return BundleComparison(
        compared=True,
        changes=changes,
        only_in_click=only_in_click,
        missing_in_click=missing,
        unread_comments=unread,
    )


# ---------------------------------------------------------------------------
# Paste groups
# ---------------------------------------------------------------------------


def paste_groups(rung_numbers: Iterable[int]) -> list[list[int]]:
    """Split rung numbers into runs that paste as one block.

    >>> paste_groups([3, 5, 6, 7, 10])
    [[3], [5, 6, 7], [10]]
    """
    groups: list[list[int]] = []
    for number in sorted(set(rung_numbers)):
        if groups and number == groups[-1][-1] + 1:
            groups[-1].append(number)
        else:
            groups.append([number])
    return groups


def format_group(group: Sequence[int]) -> str:
    """Name a paste group the way ``--select`` writes it: ``r3`` or ``r5..7``."""
    if not group:
        return ""
    if len(group) == 1:
        return f"r{group[0]}"
    return f"r{group[0]}..{group[-1]}"


# ---------------------------------------------------------------------------
# pyrung source for display
# ---------------------------------------------------------------------------


def comment_summary(value: str) -> str:
    """Return the first line of a CLICK comment that is not blank or a divider.

    A longer line is cut to ``_COMMENT_SUMMARY_LIMIT`` characters, ending in "...".
    """
    for raw_line in value.splitlines():
        line = raw_line.strip().strip("#").strip()
        if not line or not line.strip("=-_* "):
            continue
        line = " ".join(line.split())
        if len(line) <= _COMMENT_SUMMARY_LIMIT:
            return line
        return line[: _COMMENT_SUMMARY_LIMIT - 3].rstrip() + "..."
    return ""


def _program_name(relative: Path, source: str) -> str | None:
    """Return the name of the bundle program that a ``src/plc`` file holds, or None."""
    if relative.suffix != ".py":
        return None
    if relative.name == "main.py":
        return _MAIN
    if relative.parent.name != "subroutines" or relative.stem == "__init__":
        return None
    title = _SUBROUTINE_NAME_RE.search(source)
    return f"subroutines/{title.group(1) if title else relative.stem}.csv"


# A source line in the exporter's manifest, as (file, line). The file is None if the manifest
# records no file.
_ManifestLine = tuple[str | None, int]


def _read_manifest(bundle_dir: Path) -> dict[str, dict[int, list[_ManifestLine]]]:
    """Return the exporter's manifest as program name -> proposed rung -> source lines.

    Return an empty dict if the manifest cannot be read.
    """
    try:
        manifest = json.loads((bundle_dir / "rung_sources.json").read_text(encoding="utf-8"))
        entries_by_name = {
            _MAIN: manifest.get("main", []),
            **{
                f"subroutines/{title}.csv".casefold(): entries
                for title, entries in manifest.get("subroutines", {}).items()
            },
        }
    except (OSError, ValueError, TypeError, AttributeError):
        return {}

    result: dict[str, dict[int, list[_ManifestLine]]] = {}
    for name, entries in entries_by_name.items():
        lines: dict[int, list[_ManifestLine]] = {}
        for entry in entries if isinstance(entries, list) else ():
            if not isinstance(entry, dict) or not isinstance(entry.get("rung"), int):
                continue
            sources = entry.get("sources", [])
            lines[entry["rung"]] = [
                (
                    source["source_file"] if isinstance(source.get("source_file"), str) else None,
                    source["source_line"],
                )
                for source in (sources if isinstance(sources, list) else ())
                if isinstance(source, dict) and isinstance(source.get("source_line"), int)
            ]
        result[name] = lines
    return result


@dataclass(frozen=True)
class BundleSources:
    """The pyrung source of a bundle's programs, which is how their rungs are shown.

    A program without source is shown as rung numbers, each with the rung's instructions
    and comment.
    """

    # Program name (casefolded) -> source text
    texts: Mapping[str, str] = field(default_factory=dict)
    # Program name (casefolded) -> rung number -> the source lines it came from.
    # Empty if each rung's ``# Rn`` marker already gives its number.
    rung_lines: Mapping[str, Mapping[int, Sequence[int]]] = field(default_factory=dict)
    # Why pyrung could not convert the bundle, for example because it rejects a nicknames.csv
    error: str = ""

    def text(self, name: str) -> str:
        return self.texts.get(name.casefold(), "")

    def lines(self, name: str) -> Mapping[int, Sequence[int]]:
        return self.rung_lines.get(name.casefold(), {})

    @classmethod
    def round_trip(cls, csv_dir: Path) -> BundleSources:
        """Generate source for a CSV bundle by converting it with pyrung.

        If pyrung cannot convert the bundle, the result has no text. The only loss is that
        the rungs cannot be shown as source. ``error`` says why, for example the line of a
        nicknames.csv that pyrung rejects.
        """
        from pyrung.click import ladder_to_pyrung_project

        nickname_csv = csv_dir / "nicknames.csv"
        try:
            files = ladder_to_pyrung_project(
                csv_dir, nickname_csv=nickname_csv if nickname_csv.exists() else None, index=True
            )
        except Exception as exc:
            return cls(error=str(exc) or type(exc).__name__)
        texts: dict[str, str] = {}
        for relative, source in files.items():
            name = _program_name(Path(relative), source)
            if name is not None:
                texts[name.casefold()] = source
        return cls(texts)

    @staticmethod
    def _in_file(recorded: str | None, path: Path, source_dir: Path) -> bool:
        """Return whether the manifest's *recorded* file is *path*, a file in *source_dir*.

        A line with no recorded file counts as being in *path*. The exporter records the
        file that defined each rung. If either file is missing, ``os.path.samefile`` raises.
        The two paths are then compared from the ``plc`` folder down, with case ignored on
        Windows.
        """
        if recorded is None:
            return True
        try:
            return os.path.samefile(recorded, path)
        except OSError:
            pass
        tail = (source_dir.name, *path.relative_to(source_dir).parts)
        recorded_parts = Path(recorded).parts
        return tuple(os.path.normcase(part) for part in recorded_parts[-len(tail) :]) == tuple(
            os.path.normcase(part) for part in tail
        )

    @classmethod
    def workspace(cls, source_dir: Path, bundle_dir: Path) -> BundleSources:
        """Read the workspace source that *bundle_dir* was just exported from.

        The exporter's manifest ties each exported rung to its source lines, so
        the text shown is the text that was edited.
        """
        texts: dict[str, str] = {}
        paths: dict[str, Path] = {}
        for path in (source_dir / "main.py", *sorted((source_dir / "subroutines").glob("*.py"))):
            try:
                source = path.read_text(encoding="utf-8")
            except OSError:
                continue
            name = _program_name(path.relative_to(source_dir), source)
            if name is not None:
                texts[name.casefold()] = source
                paths[name.casefold()] = path
        # A rung that the exporter built in another file, such as a helper module, has
        # no line in this program's text.
        rung_lines = {
            name: {
                rung: [
                    line
                    for recorded, line in entries
                    if cls._in_file(recorded, paths[name], source_dir)
                ]
                for rung, entries in by_rung.items()
            }
            for name, by_rung in _read_manifest(bundle_dir).items()
            if name in paths
        }
        return cls(texts, rung_lines)


@dataclass
class _SourceChunk:
    """The source lines of one rung in a pyrung file.

    They are a ``with rung()`` block, the ``comment()`` calls just above it, and any
    ``rung().continued()`` blocks just after it. *number* is the block's ``# Rn`` marker, or
    None if the block has no marker, as in a rung that you wrote by hand.
    """

    number: int | None
    marker_line: int
    start_line: int
    end_line: int


def _is_named_call(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name


def _rung_context_kind(node: ast.AST) -> str | None:
    if _is_named_call(node, "rung"):
        return "primary"
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "continued"
        and _is_named_call(node.func.value, "rung")
    ):
        return "continued"
    return None


def _statement_rung_number(statement: ast.stmt, lines: list[str]) -> int | None:
    """Return the number in a rung marker on any line of a statement, which may span lines."""
    end_line = statement.end_lineno or statement.lineno
    for line in lines[statement.lineno - 1 : end_line]:
        marker = _RUNG_MARKER_RE.search(line)
        if marker:
            return int(marker.group(1))
    return None


def _source_chunks(source: str) -> list[_SourceChunk]:
    """Parse generated pyrung into the chunks that show each rung.

    Return an empty list if the source does not parse. Every ``with rung()`` block that
    is not ``rung().continued()`` starts a chunk. A chunk's number comes from its ``# Rn``
    marker, if it has one. Rungs are compared by ``compare_key``, so that number is only for
    display.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    lines = source.splitlines()
    chunks: list[_SourceChunk] = []

    def _visit_body(body: list[ast.stmt]) -> None:
        pending_comments: list[ast.Expr] = []
        active: _SourceChunk | None = None
        for statement in body:
            if isinstance(statement, ast.Expr) and _is_named_call(statement.value, "comment"):
                pending_comments.append(statement)
                active = None
                continue

            kind = None
            if isinstance(statement, ast.With):
                kinds = [_rung_context_kind(item.context_expr) for item in statement.items]
                kind = next((value for value in kinds if value is not None), None)

            if kind == "primary":
                active = _SourceChunk(
                    number=_statement_rung_number(statement, lines),
                    marker_line=statement.lineno,
                    start_line=pending_comments[0].lineno if pending_comments else statement.lineno,
                    end_line=statement.end_lineno or statement.lineno,
                )
                chunks.append(active)
                pending_comments.clear()
                continue

            if kind == "continued" and active is not None:
                active.end_line = max(active.end_line, statement.end_lineno or statement.lineno)
                pending_comments.clear()
                continue

            pending_comments.clear()
            active = None
            for field_name in ("body", "orelse", "finalbody"):
                child_body = getattr(statement, field_name, None)
                if isinstance(child_body, list):
                    _visit_body(child_body)

    _visit_body(tree.body)
    return chunks


def _chunks_by_rung(
    source: str, rung_lines: Mapping[int, Sequence[int]]
) -> dict[int, tuple[_SourceChunk, ...]]:
    """Return the chunks that show each rung, by rung number.

    If *rung_lines* holds the exporter's manifest, it alone says which source belongs to
    which rung. A marker number is not used, because it is stale once a rung is added,
    moved or removed. A rung that the manifest does not resolve has no entry. Without a
    manifest, the ``# Rn`` markers give the numbers.
    """
    chunks = _source_chunks(source)
    result: dict[int, tuple[_SourceChunk, ...]] = {}
    if not rung_lines:
        for chunk in chunks:
            if chunk.number is not None:
                result.setdefault(chunk.number, (chunk,))
        return result
    for rung_number, source_lines in rung_lines.items():
        matched: list[_SourceChunk] = []
        for source_line in source_lines:
            chunk = next(
                (
                    candidate
                    for candidate in chunks
                    if candidate.marker_line <= source_line <= candidate.end_line
                ),
                None,
            )
            if chunk is not None and chunk not in matched:
                matched.append(chunk)
        if matched:
            result[rung_number] = tuple(matched)
    return result


def rung_start_lines(source: str, rung_lines: Mapping[int, Sequence[int]]) -> dict[int, int]:
    """Return the line of each rung's ``with rung()`` statement in *source*, by rung number.

    *rung_lines* is one program's part of the exporter's manifest, as ``BundleSources.lines``
    returns it. If it is empty, the ``# Rn`` markers give the numbers. A rung with no source
    line in *source* has no entry. The lines count from 1.
    """
    return {
        number: chunks[0].marker_line
        for number, chunks in _chunks_by_rung(source, rung_lines).items()
    }


# A cache from id(rung) to the rung and its CSV rows. Each press on a bar draws the same rungs
# again, and laddercodec takes about a millisecond for each rung. Each entry also holds the
# rung, so that Python cannot give its id to another rung.
_ROWS_OF: dict[int, tuple[Rung, list[list[str]]]] = {}
_ROWS_KEPT = 10_000


def _shown_rows(rung: Rung) -> list[list[str]]:
    """Return the rung's CSV rows without its comment rows, to show to the user."""
    kept = _ROWS_OF.get(id(rung))
    if kept is not None:
        return kept[1]
    # The rows are only shown, so each warning from laddercodec is passed on
    with recording() as found:
        rows = csv_rows([rung])
    pass_on(found)
    rows = [row for row in rows if row[0] != "#"]
    if not found:
        if len(_ROWS_OF) >= _ROWS_KEPT:
            _ROWS_OF.clear()
        _ROWS_OF[id(rung)] = (rung, rows)
    return rows


def _instructions_in(rows: Iterable[Sequence[str]]) -> list[str]:
    """Return the instructions in *rows*, without blanks and pins such as ``.reset()``."""
    return [row[-1] for row in rows if row[-1] and not row[-1].startswith(".")]


def click_nicknames(csv_dir: Path) -> dict[str, str]:
    """Return the nickname of each address in the ``nicknames.csv`` of CLICK's last save.

    The keys are addresses as a ladder CSV shows them (``X001``). pyrung reads the same file
    for the diff. Return no nicknames if the file is missing or cannot be read.
    """
    try:
        records = read_nicknames(csv_dir / "nicknames.csv")
    except (OSError, ValueError):
        return {}
    return {
        format_address_display(record.memory_type, record.address): record.nickname
        for record in records.values()
        if record.nickname
    }


def _named(text: str, nicknames: Mapping[str, str]) -> str:
    """Return a CSV cell with ``nickname (address)`` in place of each address in *nicknames*.

    The two ends of a range are named, and an address inside brackets is too. Quoted text
    stays as it is. So does a raw instruction, because its fields hold bytes and text.
    """
    if text.startswith("raw("):
        return text

    def _name(match: re.Match[str]) -> str:
        nickname = nicknames.get(match[0])
        return f"{nickname} ({match[0]})" if nickname else match[0]

    typed = text.startswith(_TYPED_QUOTE_CALLS)
    return (_TYPED_QUOTES_RE if typed else _QUOTED_OR_WORD_RE).sub(_name, text)


def _rung_logic(rung: Rung, nicknames: Mapping[str, str]) -> str:
    """Return the rung's conditions and instructions on one line, as ``rung_text`` shows them."""
    if is_empty_rung(rung):
        return "an empty rung"
    try:
        rows = _shown_rows(rung)
    except CsvWriteError:
        rows = []
    conditions = [
        _named(cell.removeprefix("T:"), nicknames)
        for row in rows
        for cell in row[1:-1]
        if cell not in _WIRES
    ]
    outputs = [_named(row[-1], nicknames) for row in rows if row[-1]]
    return ", ".join([*conditions, *outputs]) or "a rung that ClickNick cannot show"


def rung_text(rung: Rung, nicknames: Mapping[str, str] | None = None) -> str:
    """Return one line with all of the rung's logic and the first line of its comment.

    The line looks like ``Start (X001), ~X002, out(Motor (Y001))  # Start the pump``.
    *nicknames* holds the nickname of each address. An address without one is shown alone.

    The conditions are listed row by row. The line does not say which of them are in series
    or in parallel. No condition, instruction or pin is left out. A long comment is cut.
    """
    logic = _rung_logic(rung, nicknames or {})
    label = comment_summary(rung.comment or "")
    if len(label) > _RUNG_COMMENT_LIMIT:
        label = label[: _RUNG_COMMENT_LIMIT - 3].rstrip() + "..."
    return f"{logic}  # {label}" if label else logic


def _rung_summary(rung: Rung) -> str:
    """Return a summary of a rung that has no source: its instructions, then its comment."""
    instructions = "; ".join(_instructions_in(_shown_rows(rung)))
    label = comment_summary(rung.comment or "")
    return "".join(f"  {part}" for part in (instructions, f"# {label}" if label else "") if part)


def _render_rungs(
    rungs: Sequence[Rung],
    rung_numbers: range,
    source: str,
    chunks_by_rung: dict[int, tuple[_SourceChunk, ...]],
) -> list[str]:
    """Return the lines that show *rung_numbers*, without line endings."""
    lines = source.splitlines()
    result: list[str] = []
    emitted: set[tuple[int, int]] = set()
    for rung_number in rung_numbers:
        chunks = chunks_by_rung.get(rung_number, ())
        if not chunks:
            result.append(f"R{rung_number}{_rung_summary(rungs[rung_number - 1])}")
            continue
        for chunk in chunks:
            identity = (chunk.start_line, chunk.end_line)
            if identity in emitted:
                continue
            emitted.add(identity)
            result.extend(lines[chunk.start_line - 1 : chunk.end_line])
    return result


def _line_key(line: str) -> str:
    """Return a source line without its ``# Rn`` marker or trailing spaces.

    The marker can be stale, and it does not count the rungs as CLICK does.
    """
    return _RUNG_MARKER_RE.sub("", line).rstrip()


def _diff_lines(old: list[str], new: list[str]) -> list[tuple[str, str]]:
    """Return one difference line by line, as (prefix, line) rows.

    Lines that both sides share are context (`` ``), shown as proposed.
    """
    matcher = difflib.SequenceMatcher(
        a=[_line_key(line) for line in old], b=[_line_key(line) for line in new], autojunk=False
    )
    opcodes = matcher.get_opcodes()
    if all(tag == "equal" for tag, *_ in opcodes):
        # The rungs differ in something that their source does not show, so show them whole
        return [("-", line) for line in old] + [("+", line) for line in new]

    rows: list[tuple[str, str]] = []
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            rows.extend((" ", line) for line in new[j1:j2])
            continue
        rows.extend(("-", line) for line in old[i1:i2])
        rows.extend(("+", line) for line in new[j1:j2])
    return rows


def _respaced(change: ProgramChange) -> set[int]:
    """Return the proposed rungs whose paste changes the spacing of one of CLICK's comments.

    A comment in CLICK is matched to a proposed comment that has the same text without its
    spacing. The rungs that differ are matched by the rest of the rung first, then by place.
    If several rungs match and CLICK has more or fewer of them, a proposed rung is included
    when any of CLICK's comments has other spacing. pyrung source does not show all spacing,
    such as a blank line at the end of a comment.
    """
    before: list[tuple[int, Rung]] = []
    after: list[tuple[int, int, Rung]] = []
    for block, (tag, i1, i2, j1, j2) in enumerate(change.opcodes):
        if tag != "equal":
            before.extend((block, rung) for rung in change.before[i1:i2])
            after.extend((block, j + 1, change.after[j]) for j in range(j1, j2))

    def _same_rung(_block: int, rung: Rung) -> Hashable:
        return compare_key(rung, ignore_spacing=True)

    def _same_place(block: int, rung: Rung) -> Hashable:
        return block, _comment_without_spacing(rung.comment)

    def _same_text(_block: int, rung: Rung) -> Hashable:
        return _comment_without_spacing(rung.comment) or None

    found: set[int] = set()
    for key_of in (_same_rung, _same_place, _same_text):
        in_click: dict[Hashable, list[str]] = {}
        proposed: dict[Hashable, list[tuple[int, str]]] = {}
        for block, rung in before:
            in_click.setdefault(key_of(block, rung), []).append(rung.comment or "")
        for block, number, rung in after:
            proposed.setdefault(key_of(block, rung), []).append((number, rung.comment or ""))
        matched = {key for key in in_click.keys() & proposed.keys() if key is not None}
        for key in matched:
            old, new = in_click[key], proposed[key]
            for place, (number, comment) in enumerate(new):
                replaced = [old[place]] if len(old) == len(new) else old
                if any(other != comment for other in replaced):
                    found.add(number)
        before = [item for item in before if key_of(*item) not in matched]
        after = [item for item in after if key_of(item[0], item[2]) not in matched]
    return found


def _rung_range(first: int, count: int) -> str:
    return f"R{first}" if count == 1 else f"R{first}..{first + count - 1}"


WORKSPACE_SOURCE = "workspace"  # The diff's name for the workspace's own source


def render_diff(
    change: ProgramChange,
    name: str,
    *,
    before: BundleSources,
    after: BundleSources,
    selected: Iterable[int] | None = None,
    source: str = "proposed",
) -> str:
    """Return *change* as a diff of the pyrung source of the rungs that differ.

    A line that starts with ``-`` belongs to one of CLICK's rungs. A line that starts with
    ``+`` belongs to a proposed rung. A line that starts with a space (`` ``) is unchanged.
    ``@@`` stands for unchanged rungs that are not shown. A line that starts with a backslash
    is a note about the spacing of a rung's comment.

    Each difference has ``CONTEXT_RUNGS`` unchanged rungs shown above and below it. If you
    pass *selected*, only the differences that hold one of those proposed rungs are shown, and
    no unchanged rungs are shown. *source* names where the proposal came from in the ``+++``
    header. Return an empty text if nothing differs.
    """
    before_text = before.text(name)
    after_text = after.text(name)
    before_chunks = _chunks_by_rung(before_text, before.lines(name))
    after_chunks = _chunks_by_rung(after_text, after.lines(name))
    selected_set = None if selected is None else set(selected)
    respaced = _respaced(change)
    body: list[str] = []

    def _context(numbers: range) -> None:
        body.extend(
            f" {line}\n" for line in _render_rungs(change.after, numbers, after_text, after_chunks)
        )

    for opcode, (tag, i1, i2, j1, j2) in enumerate(change.opcodes):
        after_range = range(j1 + 1, j2 + 1)
        if tag == "equal":
            if selected_set is not None:
                continue
            # Differences and unchanged runs alternate
            count = i2 - i1
            top = min(CONTEXT_RUNGS if opcode > 0 else 0, count)
            bottom = min(CONTEXT_RUNGS if opcode < len(change.opcodes) - 1 else 0, count - top)
            hidden = count - top - bottom
            _context(range(j1 + 1, j1 + 1 + top))
            if hidden:
                in_click = _rung_range(i1 + top + 1, hidden)
                proposed = _rung_range(j1 + top + 1, hidden)
                moved = f", now {proposed}" if proposed != in_click else ""
                body.append(f"@@ {in_click} unchanged{moved} @@\n")
            _context(range(j2 - bottom + 1, j2 + 1))
            continue
        if selected_set is not None and selected_set.isdisjoint(after_range):
            continue

        old = _render_rungs(change.before, range(i1 + 1, i2 + 1), before_text, before_chunks)
        new = _render_rungs(change.after, after_range, after_text, after_chunks)
        body.extend(f"{prefix}{line}\n" for prefix, line in _diff_lines(old, new))
        # A backslash line shows a change that the pyrung source may not show
        body.extend(
            f"\\ R{number} changes the spacing of CLICK's comment\n"
            for number in after_range
            if number in respaced
        )

    if not any(line.startswith(("+", "-", "\\")) for line in body):
        return ""
    return "".join([f"--- CLICK/{name}\n", f"+++ {source}/{name}\n", *body])


# ---------------------------------------------------------------------------
# Why rungs differ
# ---------------------------------------------------------------------------


def _difference_reason(change: ProgramChange, opcode: Opcode) -> str:
    """Return the one reason why the rungs at *opcode* differ."""
    _tag, i1, i2, j1, j2 = opcode
    stale = [item for item in change.legacy if item.rung is None or i1 < item.rung <= i2]
    if i1 < i2 and any(item.unreadable for item in stale):
        return "unreadable in CLICK"
    if i1 < i2 and stale:
        return "old encoding in CLICK"
    if i2 - i1 != j2 - j1:
        return "logic"
    pairs = list(zip(change.before[i1:i2], change.after[j1:j2], strict=True))
    # The first two parts of the key are the conditions and the instructions
    if any(compare_key(before)[:2] != compare_key(after)[:2] for before, after in pairs):
        return "logic"
    if all(
        _comment_without_spacing(before.comment) == _comment_without_spacing(after.comment)
        for before, after in pairs
    ):
        return "comment spacing only"
    return "comment only"


def difference_reasons(change: ProgramChange) -> tuple[str, ...]:
    """Return one line per difference, such as ``R2..3: logic``, in order.

    The line gives the proposed rung numbers. If the difference only removes rungs, it gives
    CLICK's rung numbers.
    """
    lines: list[str] = []
    for opcode in change.opcodes:
        tag, i1, i2, j1, j2 = opcode
        if tag == "equal":
            continue
        where = (
            _rung_range(j1 + 1, j2 - j1) if j1 < j2 else f"CLICK's {_rung_range(i1 + 1, i2 - i1)}"
        )
        lines.append(f"{where}: {_difference_reason(change, opcode)}")
    if not lines and change.unreadable:
        lines.append("unreadable in CLICK")
    return tuple(lines)


def ignored_differences(change: ProgramChange) -> dict[str, tuple[int, ...]]:
    """Return the proposed rungs that differ only in what the comparison ignores.

    Each key says what differs, such as ``comment spacing only``. The rungs count as equal.
    """
    found: dict[str, list[int]] = {}
    for tag, i1, i2, j1, j2 in change.opcodes:
        if tag != "equal":
            continue
        pairs = zip(change.before[i1:i2], change.after[j1:j2], strict=True)
        for number, (before, after) in enumerate(pairs, j1 + 1):
            spacing = before.comment != after.comment
            logic = (before.conditions, before.instructions) != (
                after.conditions,
                after.instructions,
            )
            if spacing and logic:
                reason = "only comment spacing and brackets or hex zeros"
            elif spacing:
                reason = "comment spacing only"
            elif logic:
                reason = "brackets or hex zeros only"
            else:
                continue
            found.setdefault(reason, []).append(number)
    return {reason: tuple(numbers) for reason, numbers in found.items()}


# ---------------------------------------------------------------------------
# What the panes of Review Changes show
# ---------------------------------------------------------------------------

# What the step does to a rung. "goes" is a rung that a paste or delete removes from CLICK. "new"
# is a rung that the paste adds. "same" is any other rung.
RungState = Literal["goes", "new", "same"]


# One click on a bar such as "▲ 5 more" shows this many more unchanged rungs
MORE_RUNGS = 5


# Which unchanged rungs are shown: the index of their run in ``ProgramChange.opcodes``, and
# whether they are the ones "above" a difference or "below" one. Both panes show the same ones.
MorePlace = tuple[int, Literal["above", "below"]]
# How many more unchanged rungs than usual are shown at each place
Extra = Mapping[MorePlace, int]


@dataclass(frozen=True)
class MoreRungs:
    """What a click on a bar such as "▲ 5 more" does."""

    place: MorePlace
    # How many rungs the click shows
    count: int
    # Whether the click shows every rung between two differences
    between: bool = False


@dataclass(frozen=True)
class ShownRung:
    """One rung of a pane in Review Changes, or a bar that shows more rungs."""

    # The number that CLICK shows. None if CLICK has no number for it, or ClickNick does not
    # know the number.
    number: int | None
    # None for the place where the user inserts an empty rung, and for a bar
    rung: Rung | None
    state: RungState
    # The rung as pyrung source. If there is no source, its comment and then its logic on one
    # line. The panes show it as the drawn rung's tooltip.
    text: str
    # The cells and instruction rows that differ from the rung opposite it. None if the rung
    # has no rung opposite it, or if it is not part of a difference.
    marks: CellMarks | None = None
    # Which difference the rung belongs to, counting from 0. None for a rung outside one.
    block: int | None = None
    # Set if this is not a rung but a bar that shows more rungs
    more: MoreRungs | None = None


@dataclass(frozen=True)
class PaneRow:
    """The rungs that stand opposite each other in the two panes.

    An unchanged rung or a bar has one entry on each side. A difference has the rungs that go
    away on the left and the new rungs on the right, and either side can be empty.
    """

    now: tuple[ShownRung, ...] = ()
    after: tuple[ShownRung, ...] = ()


@dataclass(frozen=True)
class RungPanes:
    """The rungs of one or more differences, in CLICK before the paste and after it, row by row."""

    rows: tuple[PaneRow, ...] = ()

    @property
    def now(self) -> tuple[ShownRung, ...]:
        """The rungs of the first pane, in order."""
        return tuple(rung for row in self.rows for rung in row.now)

    @property
    def after(self) -> tuple[ShownRung, ...]:
        """The rungs of the second pane, in order."""
        return tuple(rung for row in self.rows for rung in row.after)


@dataclass(frozen=True)
class _Side:
    """One side of a comparison: its rungs, their pyrung source and their nicknames."""

    rungs: Sequence[Rung]
    lines: Sequence[str]
    chunks: Mapping[int, Sequence[_SourceChunk]]
    nicknames: Mapping[str, str]

    @classmethod
    def of(
        cls, rungs: Sequence[Rung], sources: BundleSources, name: str, names: Mapping[str, str]
    ) -> _Side:
        source = sources.text(name)
        return cls(rungs, source.splitlines(), _chunks_by_rung(source, sources.lines(name)), names)

    def shown(
        self, index: int, number: int | None, state: RungState, block: int | None = None
    ) -> ShownRung:
        """Return the rung at *index* (from 0) as CLICK's rung *number*."""
        rung = self.rungs[index]
        lines = [
            _line_key(line)
            for chunk in self.chunks.get(index + 1, ())
            for line in self.lines[chunk.start_line - 1 : chunk.end_line]
        ]
        if lines:
            text = textwrap.dedent("\n".join(lines))
        else:
            # The whole comment, because two rungs can differ in its last lines only
            comment = [f"# {line}" for line in (rung.comment or "").splitlines()]
            text = "\n".join([*comment, _rung_logic(rung, self.nicknames)])
        return ShownRung(number, rung, state, text, block=block)


def more_bar(more: MoreRungs) -> ShownRung:
    """Return the bar that shows the rungs of *more*, such as "▲ 5 more"."""
    arrow = "↕" if more.between else "▲" if more.place[1] == "above" else "▼"
    text = f"{arrow} {more.count} more"
    return ShownRung(None, None, "same", text, more=more)


def difference_markdown(
    name: str, panes: RungPanes, block: int, *, left_out: bool = False, heading: bool = True
) -> str:
    """Return the difference *block* of *panes* as markdown, for the user to paste elsewhere.

    *name* is the program's CSV, such as ``main.csv`` or ``subroutines/Fill Tank.csv``. The
    text has a heading with the program's name, one line that says what changes, and a
    diff block of pyrung code. Each line of a rung that goes away starts with "-", each line
    of a new rung with "+". The unchanged rungs that the panes show next to the difference
    are context, and their lines start with a space. If *left_out* is set, the user skipped
    the difference, and the line that says what changes says so first. Without *heading*,
    the text starts at that line, so that several differences can follow one heading.
    """
    rows = panes.rows
    inside = [
        i for i, row in enumerate(rows) if any(r.block == block for r in (*row.now, *row.after))
    ]
    if not inside:
        return ""

    def _context(places: Iterable[int]) -> list[ShownRung]:
        found = []
        for i in places:
            row = rows[i]
            if len(row.now) != 1 or row.now[0].block is not None or row.now[0].rung is None:
                break
            found.append(row.now[0])
        return found

    above = _context(range(inside[0] - 1, -1, -1))[::-1]
    below = _context(range(inside[-1] + 1, len(rows)))
    goes = [r for i in inside for r in rows[i].now if r.block == block and r.rung is not None]
    new = [r for i in inside for r in rows[i].after if r.block == block and r.rung is not None]
    lines = [
        f"{sign}{line}"
        for sign, rungs in ((" ", above), ("-", goes), ("+", new), (" ", below))
        for line in _lines(rungs)
    ]
    what = _what_changes(goes, new)
    if left_out:
        what = f"You left this difference out: {what[0].lower()}{what[1:]}"
    top = [f"## {Path(name).stem}", ""] if heading else []
    return "\n".join([*top, what, "", "```diff", *lines, "```", ""])


def _lines(rungs: Sequence[ShownRung]) -> list[str]:
    """Return every line of the pyrung code of *rungs*."""
    return [line for rung in rungs for line in rung.text.splitlines()]


def _what_changes(goes: Sequence[ShownRung], new: Sequence[ShownRung]) -> str:
    """Say in one line which rungs of CLICK go away and how many new rungs come in."""

    def _rungs(rungs: Sequence[ShownRung]) -> str:
        numbers = [r.number for r in rungs]
        if None in numbers:
            return f"{len(rungs)} rung{'s' if len(rungs) != 1 else ''}"
        if len(numbers) == 1:
            return f"rung {numbers[0]}"
        return f"rungs {numbers[0]} to {numbers[-1]}"

    count = f"{len(new)} new rung{'s' if len(new) != 1 else ''}"
    if goes and new:
        return f"Replace {_rungs(goes)} in CLICK with {count}."
    if goes:
        return f"Delete {_rungs(goes)} in CLICK."
    if None in (r.number for r in new):
        return f"Insert {count}."
    return f"Insert {count} as {_rungs(new)}."


def _unchanged(
    opcode: int,
    count: int,
    extra: Extra,
    now: Callable[[int], ShownRung],
    after: Callable[[int], ShownRung],
    *,
    below: int = 0,
    above: int = 0,
    follows: bool = True,
    precedes: bool = True,
) -> list[PaneRow]:
    """Return the rows that the panes show of a run of *count* unchanged rungs.

    *now* and *after* return the rung at a place in the run, counting from 0, as each pane
    shows it. The panes show the first *below* rungs of the run and the last *above* rungs,
    and *extra* adds to both. *follows* says that the panes show a difference before the run,
    and *precedes* that they show one after the run. A bar is the same on both sides.
    """
    down: MorePlace = (opcode, "below")
    up: MorePlace = (opcode, "above")
    top = min(below + extra.get(down, 0), count) if follows else 0
    bottom = min(above + extra.get(up, 0), count - top) if precedes else 0
    hidden = count - top - bottom
    more = min(hidden, MORE_RUNGS)
    bars = []
    if hidden and follows and precedes and hidden <= MORE_RUNGS:
        bars = [MoreRungs(down, more, between=True)]
    elif hidden:
        if follows:
            bars.append(MoreRungs(down, more))
        if precedes:
            bars.append(MoreRungs(up, more))
    places = [*range(top), None, *range(count - bottom, count)]
    rows = []
    for place in places:
        if place is None:
            rows += [PaneRow((more_bar(bar),), (more_bar(bar),)) for bar in bars]
        else:
            rows.append(PaneRow((now(place),), (after(place),)))
    return rows


def cell_marks(
    old: Rung, new: Rung, *, ignore_spacing: bool = False
) -> tuple[CellMarks, CellMarks]:
    """Return the parts of *old* and *new* that differ, cell by cell.

    The two rungs stand opposite each other in the panes. A condition cell ``(row, column)``
    is marked on both sides when its contact or wire differs. When an instruction differs, its
    row is marked on both sides. If both instructions are boxes of the same kind, only the
    values that changed are marked (``_changed_values``). A row that only one of the rungs
    has is marked whole on that side. The first is the red mark of *old*, the second the
    green mark of *new*.

    A cell differs by the rules of ``compare_key``. So brackets in a Math formula and leading
    zeros of a hex constant mark nothing. A contact or instruction that only one rung has is
    marked only in that rung (``_marked``).

    A changed comment is marked too. If *ignore_spacing* is set, a change in the comment's
    spacing does not count (``_comment_without_spacing``).
    """
    cells: tuple[set[tuple[int, int]], set[tuple[int, int]]] = (set(), set())
    rows: tuple[set[int], set[int]] = (set(), set())
    # The changed values of a box, as (row, field), on both sides
    values: set[tuple[int, str]] = set()
    sides = (old, new)
    for row in range(max(len(old.conditions), len(new.conditions))):
        held = [row < len(rung.conditions) for rung in sides]
        if not all(held):
            side = held.index(True)
            rung = sides[side]
            cells[side].update((row, column) for column in range(len(rung.conditions[row])))
            rows[side].add(row)
            continue
        before, after = old.conditions[row], new.conditions[row]
        for column in range(max(len(before), len(after))):
            pair = (_cell(before, column), _cell(after, column))
            if _condition_key(pair[0]) != _condition_key(pair[1]):
                for side, token in zip(cells, _marked(pair), strict=True):
                    if token:
                        side.add((row, column))
        pair = (_cell(old.instructions, row), _cell(new.instructions, row))
        if _instruction_key(pair[0]) == _instruction_key(pair[1]):
            continue
        changed = _changed_values(*pair)
        if changed:
            values.update((row, name) for name in changed)
        else:
            for side, token in zip(rows, _marked(pair), strict=True):
                if token:
                    side.add(row)
    comments = (old.comment or "", new.comment or "")
    if ignore_spacing:
        comments = (_comment_without_spacing(comments[0]), _comment_without_spacing(comments[1]))
    # A comment that only one rung has is marked only in that rung
    comment = (False, False)
    if comments[0] != comments[1]:
        comment = (bool(comments[0]), bool(comments[1]))
    return (
        CellMarks("goes", frozenset(cells[0]), frozenset(rows[0]), comment[0], frozenset(values)),
        CellMarks("new", frozenset(cells[1]), frozenset(rows[1]), comment[1], frozenset(values)),
    )


def _changed_values(old: object, new: object) -> frozenset[str]:
    """Return the fields whose values changed between two instructions of the same kind.

    A field counts as changed when putting the other side's value into it changes the
    instruction's ``_instruction_key``. So brackets in a Math formula and leading zeros of a
    hex constant count as no change here either.

    Return an empty set when the change cannot be marked value by value:

    - the two are not boxes of the same type;
    - a changed field is not shown as one value in both boxes (``shown_keys``), such as the
      formula of a Math or a Timer's kind;
    - no single field counts as changed.
    """
    if type(old) is not type(new) or not (is_box(old) and is_box(new)):
        return frozenset()

    def _moves_key(token: Any, name: str, value: object) -> bool:
        """Return whether setting the field *name* of *token* to *value* changes its key."""
        return _instruction_key(replace(token, **{name: value})) != _instruction_key(token)

    changed: set[str] = set()
    for item in fields(old):  # type: ignore[arg-type]
        before, after = getattr(old, item.name), getattr(new, item.name)
        if not item.compare or before == after:
            continue
        try:
            counts = _moves_key(old, item.name, after) or _moves_key(new, item.name, before)
        except (TypeError, ValueError):
            # laddercodec refused an instruction that mixes fields of the two sides
            return frozenset()
        if counts:
            changed.add(item.name)
    if not changed <= shown_keys(old) & shown_keys(new):
        return frozenset()
    return frozenset(changed)


def _cell(cells: Sequence[object], index: int) -> object:
    """Return the cell at *index*, or an empty cell past the end of *cells*."""
    return cells[index] if index < len(cells) else ""


def _empty(token: object) -> bool:
    """Return whether *token* is no contact and no instruction: nothing, or only a wire."""
    return token is None or (isinstance(token, str) and token in _WIRES)


def _marked(pair: tuple[object, object]) -> tuple[bool, bool]:
    """Return which side of two cells that differ gets a mark.

    If one side holds a contact or an instruction and the other is empty, only the side
    with something in it is marked. The empty side has nothing to mark. Otherwise both
    sides are marked.
    """
    empty = tuple(_empty(token) for token in pair)
    if any(empty) and not all(empty):
        return (not empty[0], not empty[1])
    return (True, True)


def _after(
    nicknames: Mapping[str, str] | None, after_nicknames: Mapping[str, str] | None
) -> Mapping[str, str]:
    """Return the nicknames of the second pane: *after_nicknames*, else *nicknames*."""
    if after_nicknames is not None:
        return after_nicknames
    return nicknames or {}


def _mark_cells(
    old: Sequence[ShownRung], new: Sequence[ShownRung], *, ignore_spacing: bool
) -> tuple[list[ShownRung], list[ShownRung]]:
    """Return the rungs of one difference with the cells that changed marked.

    The first rung that goes away pairs with the first new rung, the second with the second,
    and so on. A rung that has no partner gets no marks.
    """
    old, new = list(old), list(new)
    for place, (before, after) in enumerate(zip(old, new, strict=False)):
        if before.rung is None or after.rung is None:
            continue
        goes, arrives = cell_marks(before.rung, after.rung, ignore_spacing=ignore_spacing)
        old[place] = replace(before, marks=goes)
        new[place] = replace(after, marks=arrives)
    return old, new


def _difference_opcodes(change: ProgramChange) -> list[tuple[int, Opcode]]:
    """Return each difference's opcode with its index, in ``differences`` order."""
    return [(i, opcode) for i, opcode in enumerate(change.opcodes) if opcode[0] != "equal"]


def step_rungs(change: ProgramChange, block: int) -> tuple[tuple[Rung, ...], tuple[Rung, ...]]:
    """Return the rungs that the step of difference *block* can show, in CLICK and in the folder.

    They are the difference's rungs and the unchanged rungs right above and below it. The
    bars next to the difference show those unchanged rungs when the user presses them.
    """
    opcodes = change.opcodes
    index, (_tag, i1, i2, j1, j2) = _difference_opcodes(change)[block]
    if index > 0 and opcodes[index - 1][0] == "equal":
        _tag, i1, _i2, j1, _j2 = opcodes[index - 1]
    if index + 1 < len(opcodes) and opcodes[index + 1][0] == "equal":
        _tag, _i1, i2, _j1, j2 = opcodes[index + 1]
    return change.before[i1:i2], change.after[j1:j2]


def rungs_above(change: ProgramChange, block: int, skipped: Collection[DifferenceKey] = ()) -> int:
    """Return how many rungs CLICK has above the difference *block* when its step comes.

    Every difference above it is then pasted or *skipped*.
    """
    keys = iter(change.differences)
    count, seen = 0, -1
    for tag, i1, i2, j1, j2 in change.opcodes:
        key = None if tag == "equal" else next(keys)
        if key is not None:
            seen += 1
            if seen == block:
                break
        count += i2 - i1 if key is None or key in skipped else j2 - j1
    return count


def respaced_comments(
    change: ProgramChange, block: int | None, skipped: Collection[DifferenceKey] = ()
) -> list[int]:
    """Return the rungs on which a paste changes the spacing of one of CLICK's comments.

    The numbers are the ones that CLICK shows after the paste. *block* is the difference that
    is pasted, or None for a paste of the whole program.
    """
    respaced = _respaced(change)
    return [
        rungs_above(change, place, skipped) + 1 + j - j1
        for place, (_index, (_tag, _i1, _i2, j1, j2)) in enumerate(_difference_opcodes(change))
        if block in (None, place) and change.differences[place] not in skipped
        for j in range(j1, j2)
        if j + 1 in respaced
    ]


def difference_panes(
    change: ProgramChange,
    name: str,
    block: int,
    *,
    before: BundleSources,
    after: BundleSources,
    skipped: Collection[DifferenceKey] = (),
    nicknames: Mapping[str, str] | None = None,
    after_nicknames: Mapping[str, str] | None = None,
    extra: Extra | None = None,
    ignore_spacing: bool = False,
) -> RungPanes:
    """Return the panes of the difference *block* (``PasteStep.block``).

    The numbers are the ones that CLICK shows once every difference above this one is pasted
    or skipped. A skipped difference removes no rungs, and its proposed rungs have no number.
    Both panes show one unchanged rung on each side of the difference, each with the number
    that CLICK shows before or after the paste. *extra* adds more unchanged rungs to both.
    If *ignore_spacing* is set, a change in a comment's spacing is not marked.

    A rung without source names its addresses in its text: by *nicknames* in the first pane,
    and by *after_nicknames* in the second. If *after_nicknames* is None, the second pane
    uses *nicknames* too.
    """
    old = _Side.of(change.before, before, name, nicknames or {})
    new = _Side.of(change.after, after, name, _after(nicknames, after_nicknames))
    at = rungs_above(change, block, skipped)
    index, (_tag, i1, i2, j1, j2) = _difference_opcodes(change)[block]
    skip = change.differences[block] in skipped
    goes = [old.shown(i, at + 1 + i - i1, "same" if skip else "goes", block) for i in range(i1, i2)]
    arrives = [
        new.shown(j, None if skip else at + 1 + j - j1, "same" if skip else "new", block)
        for j in range(j1, j2)
    ]
    goes, arrives = _mark_cells(goes, arrives, ignore_spacing=ignore_spacing)
    now = goes
    if not goes and not skip:
        place = "insert an empty rung here"
        now = [ShownRung(None, None, "new", place, block=block)]
    # CLICK keeps its own rungs for a skipped difference, so the rungs below keep their numbers
    under_now = at + 1 + i2 - i1
    under_after = under_now if skip else at + 1 + j2 - j1
    count_above = i1 - change.opcodes[index - 1][1] if index > 0 else 0

    def _above(place: int) -> ShownRung:
        return old.shown(i1 - count_above + place, at + 1 - count_above + place, "same")

    def _below_now(place: int) -> ShownRung:
        return old.shown(i2 + place, under_now + place, "same")

    def _below_after(place: int) -> ShownRung:
        return old.shown(i2 + place, under_after + place, "same")

    # Differences and unchanged runs alternate, so the runs beside the difference are unchanged
    rows = [PaneRow(tuple(now), tuple(arrives))]
    if index > 0:
        _t, first, last, *_ = change.opcodes[index - 1]
        rows[:0] = _unchanged(
            index - 1, last - first, extra or {}, _above, _above, above=1, follows=False
        )
    if index + 1 < len(change.opcodes):
        _t, first, last, *_ = change.opcodes[index + 1]
        rows += _unchanged(
            index + 1,
            last - first,
            extra or {},
            _below_now,
            _below_after,
            below=1,
            precedes=False,
        )
    return RungPanes(tuple(rows))


def program_panes(
    change: ProgramChange,
    name: str,
    *,
    before: BundleSources,
    after: BundleSources,
    skipped: Collection[DifferenceKey] = (),
    pasted: Collection[DifferenceKey] = (),
    numbered: bool = True,
    nicknames: Mapping[str, str] | None = None,
    after_nicknames: Mapping[str, str] | None = None,
    extra: Extra | None = None,
    ignore_spacing: bool = False,
) -> RungPanes:
    """Return the panes of every difference of a program that is pasted or deleted whole.

    The first pane's numbers are the ones that CLICK shows while it holds the *pasted*
    differences. If *numbered* is False, ClickNick does not know them, and the pane has none.
    The second pane's numbers are the ones after the paste. One unchanged rung is shown on each
    side of a difference. *extra* adds more unchanged rungs to either pane. If *ignore_spacing*
    is set, a change in a comment's spacing is not marked. *nicknames* and *after_nicknames*
    work as in ``difference_panes``.
    """
    old = _Side.of(change.before, before, name, nicknames or {})
    new = _Side.of(change.after, after, name, _after(nicknames, after_nicknames))
    keys = iter(change.differences)
    rows: list[PaneRow] = []
    here = there = 0  # How many rungs CLICK has above the opcode, before and after the paste
    block = -1

    def _number(number: int) -> int | None:
        return number if numbered else None

    last = len(change.opcodes) - 1
    for opcode, (tag, i1, i2, j1, j2) in enumerate(change.opcodes):
        if tag == "equal":

            def _now(place: int, i1: int = i1, here: int = here) -> ShownRung:
                return old.shown(i1 + place, _number(here + 1 + place), "same")

            def _then(place: int, i1: int = i1, there: int = there) -> ShownRung:
                return old.shown(i1 + place, there + 1 + place, "same")

            rows += _unchanged(
                opcode,
                i2 - i1,
                extra or {},
                _now,
                _then,
                below=1,
                above=1,
                follows=opcode > 0,
                precedes=opcode < last,
            )
            here += i2 - i1
            there += i2 - i1
            continue
        block += 1
        key = next(keys)
        if key in pasted:
            rows += [
                PaneRow(
                    (new.shown(j, _number(here + 1 + j - j1), "same", block),),
                    (new.shown(j, there + 1 + j - j1, "same", block),),
                )
                for j in range(j1, j2)
            ]
            here += j2 - j1
            there += j2 - j1
        elif key in skipped:
            rows += [
                PaneRow(
                    (old.shown(i, _number(here + 1 + i - i1), "same", block),),
                    (old.shown(i, there + 1 + i - i1, "same", block),),
                )
                for i in range(i1, i2)
            ]
            here += i2 - i1
            there += i2 - i1
        else:
            goes, arrives = _mark_cells(
                [old.shown(i, _number(here + 1 + i - i1), "goes", block) for i in range(i1, i2)],
                [new.shown(j, there + 1 + j - j1, "new", block) for j in range(j1, j2)],
                ignore_spacing=ignore_spacing,
            )
            rows.append(PaneRow(tuple(goes), tuple(arrives)))
            here += i2 - i1
            there += j2 - j1
    return RungPanes(tuple(rows))


@dataclass(frozen=True)
class LostEnds:
    """Says that a paste or a delete leaves CLICK with fewer Ends or Returns than it removes."""

    word: str  # "End" or "Return"
    conditional: bool
    # The rungs that hold the ones removed, without the rungs that the paste brings back
    numbers: tuple[int, ...]
    # Whether the paste brings back none of this kind
    all_lost: bool


def _ends_of(rung: Rung) -> list[tuple[str, bool]]:
    """Return each End and Return of the rung, and whether it has a condition.

    An instruction without one has a plain wire from the left rail. If its row joins another
    row, it counts as conditional when any row has a contact.
    """
    contacts = any(cell not in _WIRES for row in rung.conditions for cell in row)
    ends = []
    for place, instruction in enumerate(rung.instructions):
        word = {End: "End", Return: "Return"}.get(type(instruction))
        if word is not None:
            row = rung.conditions[place] if place < len(rung.conditions) else ()
            plain = bool(row) and all(cell == "-" for cell in row)
            ends.append((word, contacts and not plain))
    return ends


def lost_ends(old: Sequence[tuple[int, Rung]], new: Iterable[Rung]) -> list[LostEnds]:
    """Return what Ends and Returns are gone after the *new* rungs replace the *old* ones.

    Conditional and unconditional ones are counted apart, because a program can hold both.
    CLICK was observed to replace a selected End or Return with the paste, so it is gone if
    the paste does not bring it back.
    """
    pasted = list(new)
    held = Counter(kind for _number, rung in old for kind in _ends_of(rung))
    back = Counter(kind for rung in pasted for kind in _ends_of(rung))
    lost = []
    for word, conditional in (("End", False), ("End", True), ("Return", False), ("Return", True)):
        kind = word, conditional
        if back[kind] >= held[kind]:
            continue
        same = Counter(compare_key(rung, ignore_spacing=True) for rung in pasted)
        numbers = []
        for number, rung in old:
            if kind not in _ends_of(rung):
                continue
            key = compare_key(rung, ignore_spacing=True)
            if same[key]:
                same[key] -= 1
            else:
                numbers.append(number)
        lost.append(LostEnds(word, conditional, tuple(numbers), not back[kind]))
    return lost
