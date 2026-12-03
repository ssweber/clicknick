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
from collections.abc import Collection, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

from laddercodec import (
    CompareContact,
    Copy,
    CsvWriteError,
    Math,
    Rung,
    Tee,
    csv_rows,
    read_csv,
)
from pyclickplc.addresses import format_address_display
from pyclickplc.nicknames import read_csv as read_nicknames
from pyrung.click import parse_click_formula

from ..ladder.codec_warnings import pass_on, recording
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
# rung_text leaves out conditions and cuts the comment to make them fit in this many
# characters. The instructions count with the conditions, and each one is shown.
_RUNG_LOGIC_LIMIT = 80
_RUNG_COMMENT_LIMIT = 60
# rung_text cuts the middle of a longer instruction. It keeps this many characters of the end.
_RUNG_INSTRUCTION_LIMIT = 120
_RUNG_INSTRUCTION_END = 50
# A quoted text in a ladder CSV's cell, or a word that may be an address. A backslash in the
# text is an ordinary character. laddercodec doubles each quote inside the text.
_QUOTED_OR_WORD_RE = re.compile(r'"(?:""|[^"])*"|\w+')
# The same for a single Copy or a Search. laddercodec leaves each quote inside their text as
# typed, so the text runs from the first quote to the last.
_TYPED_QUOTES_RE = re.compile(r'".*"|\w+', re.DOTALL)
_TYPED_QUOTE_CALLS = ("copy(", "search(")
# What a condition cell of a ladder CSV holds when it has no condition: nothing, or a wire
_WIRES = frozenset({"", "-", "|", "T"})
# A line splits into words, runs of spaces, and single punctuation marks
_WORD_RE = re.compile(r"\w+|\s+|[^\w\s]")
# Paired lines whose similarity ratio is below this are shown as changed whole, not word by word
_PAIRED_LINE_MIN_RATIO = 0.5
# How many unchanged rungs are shown above and below each difference, like a diff's context
CONTEXT_RUNGS = 1
# One click on a separator's arrow shows this many more unchanged rungs
EXPAND_RUNGS = 3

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
    Part of that is assumed. The section "Steps" in ``views/AGENTS.md`` lists what is assumed.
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
        the step numbers them. CLICK 4.00 was observed to erase the comment of one selected
        rung. It is assumed that a paste over several rungs erases the comment of each one. The
        second tuple holds the proposed rungs that the step pastes. A record with no rung
        number is in neither, because no step can tell where it is.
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
                steps.append(PasteStep(rungs, above=at + 1 if below else None, block=block))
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


def _shown_rows(rung: Rung) -> list[list[str]]:
    """Return the rung's CSV rows without its comment rows, to show to the user."""
    # The rows are only shown, so each warning from laddercodec is passed on
    with recording() as found:
        rows = csv_rows([rung])
    pass_on(found)
    return [row for row in rows if row[0] != "#"]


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


def _cut_instruction(text: str) -> str:
    """Return an instruction with "..." in place of its middle if it is very long."""
    if len(text) <= _RUNG_INSTRUCTION_LIMIT:
        return text
    start = _RUNG_INSTRUCTION_LIMIT - _RUNG_INSTRUCTION_END - len("...")
    return f"{text[:start]}...{text[-_RUNG_INSTRUCTION_END:]}"


def _cut_conditions(conditions: Sequence[str], room: int) -> list[str]:
    """Return the first *conditions* that fit in *room* characters, then "..." if some do not."""
    shown = list(conditions)
    while shown and len(", ".join(shown)) > room:
        shown.pop()
    return shown if len(shown) == len(conditions) else [*shown, "..."]


def rung_text(rung: Rung, nicknames: Mapping[str, str] | None = None) -> str:
    """Return one line that a user can recognise the rung by.

    The line holds the rung's conditions and instructions, and then the first line of its
    comment: ``Start (X001), ~X002, out(Motor (Y001))  # Start the pump``. *nicknames* holds
    the nickname of each address. An address without one is shown alone.

    The conditions are listed row by row. The line does not say which of them are in series
    or in parallel. If the rung is long, the line leaves out its last conditions. It shows every
    instruction, and it cuts the middle of a very long one.
    """
    names = nicknames or {}
    if is_empty_rung(rung):
        logic = "an empty rung"
    else:
        try:
            rows = _shown_rows(rung)
        except CsvWriteError:
            rows = []
        conditions = [
            _named(cell.removeprefix("T:"), names)
            for row in rows
            for cell in row[1:-1]
            if cell not in _WIRES
        ]
        instructions = [_cut_instruction(_named(text, names)) for text in _instructions_in(rows)]
        room = _RUNG_LOGIC_LIMIT - len(", ".join(["", *instructions]))
        logic = ", ".join([*_cut_conditions(conditions, room), *instructions])
        logic = logic or "a rung that ClickNick cannot show"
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


# Column ranges (start, end) of one shown line
Spans = tuple[tuple[int, int], ...]


def _line_key(line: str) -> str:
    """Return a source line without its ``# Rn`` marker or trailing spaces, for comparison.

    The marker only numbers the rung, so a rung that moved still compares equal.
    """
    return _RUNG_MARKER_RE.sub("", line).rstrip()


def _changed_words(old: str, new: str) -> tuple[Spans, Spans]:
    """Return where two paired lines differ, word by word, as column ranges in each.

    Return empty ranges if the lines have too little in common for the words to mean
    anything. The whole line is then the change.
    """
    old_words = _WORD_RE.findall(old)
    new_words = _WORD_RE.findall(new)
    matcher = difflib.SequenceMatcher(a=old_words, b=new_words, autojunk=False)
    if matcher.ratio() < _PAIRED_LINE_MIN_RATIO:
        return (), ()

    def _columns(words: list[str]) -> list[int]:
        columns = [0]
        for word in words:
            columns.append(columns[-1] + len(word))
        return columns

    old_columns, new_columns = _columns(old_words), _columns(new_words)
    old_spans: list[tuple[int, int]] = []
    new_spans: list[tuple[int, int]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if i1 < i2:
            old_spans.append((old_columns[i1], old_columns[i2]))
        if j1 < j2:
            new_spans.append((new_columns[j1], new_columns[j2]))
    return tuple(old_spans), tuple(new_spans)


def _diff_lines(old: list[str], new: list[str]) -> list[tuple[str, str, Spans]]:
    """Return one difference line by line, as (prefix, line, changed words) rows.

    Lines that both sides share are context (`` ``), shown as proposed. When a run of
    removed lines meets a run of added lines of the same length, the lines are paired and
    their changed words are picked out.
    """
    matcher = difflib.SequenceMatcher(
        a=[_line_key(line) for line in old], b=[_line_key(line) for line in new], autojunk=False
    )
    opcodes = matcher.get_opcodes()
    if all(tag == "equal" for tag, *_ in opcodes):
        # The rungs differ in something that their source does not show, so show them whole
        return [("-", line, ()) for line in old] + [("+", line, ()) for line in new]

    rows: list[tuple[str, str, Spans]] = []
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            rows.extend((" ", line, ()) for line in new[j1:j2])
            continue
        removed, added = old[i1:i2], new[j1:j2]
        removed_words: list[Spans] = [()] * len(removed)
        added_words: list[Spans] = [()] * len(added)
        if len(removed) == len(added):
            for pair, (old_line, new_line) in enumerate(zip(removed, added, strict=True)):
                # _line_key cuts only the end of a line, so a column of the compared text is
                # the same column of the line
                removed_words[pair], added_words[pair] = _changed_words(
                    _line_key(old_line), _line_key(new_line)
                )
        rows.extend(("-", line, spans) for line, spans in zip(removed, removed_words, strict=True))
        rows.extend(("+", line, spans) for line, spans in zip(added, added_words, strict=True))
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


@dataclass(frozen=True)
class Gap:
    """A run of unchanged rungs, some of which are hidden.

    The rungs next to a difference are shown. One separator line stands for the rest, and
    the separator's arrows show more of them.
    """

    # The run's index in ``ProgramChange.opcodes``, and its key in ``render_diff``'s *shown*
    opcode: int
    # Number of rungs shown at its top (below the difference above) and at its bottom
    shown: tuple[int, int]
    hidden: int
    # Whether a difference is shown above it / below it
    follows: bool
    precedes: bool

    @property
    def arrows(self) -> str:
        """Return the separator's arrows.

        ``↓`` shows more rungs below the difference above. ``↑`` shows more rungs above the
        difference below. ``↕`` shows all the hidden rungs."""
        if self.follows and self.precedes:
            return "↕" if self.hidden <= EXPAND_RUNGS else "↓↑"
        return "↓" if self.follows else "↑"

    def expand(self, arrow: str) -> tuple[int, int]:
        """Return what *shown* becomes when *arrow* is clicked."""
        top, bottom = self.shown
        more = self.hidden if arrow == "↕" else min(EXPAND_RUNGS, self.hidden)
        return (top, bottom + more) if arrow == "↑" else (top + more, bottom)


@dataclass(frozen=True)
class RenderedDiff:
    """A program's change as text.

    A line that starts with ``-`` belongs to one of CLICK's rungs. A line that starts with
    ``+`` belongs to a proposed rung. A line that starts with a space (`` ``) is unchanged,
    either in a changed rung or in the unchanged rungs shown around it. ``@@`` stands for
    unchanged rungs that are not shown. A line that starts with a backslash is a note about the
    spacing of a rung's comment.
    """

    lines: tuple[str, ...] = ()
    # Proposed rung number -> index in *lines* where the block holding it starts
    starts: Mapping[int, int] = field(default_factory=dict)
    # Index in *lines* where each difference shown starts, in order. Unless rungs were
    # selected, these are all the program's differences, in ``PasteStep.block`` order.
    # A block starts with the unchanged rungs shown above it.
    blocks: tuple[int, ...] = ()
    # Line range (start, end) of each difference shown, in *blocks* order, without the
    # unchanged rungs shown above it. A click in the gutter picks this range.
    changed: tuple[tuple[int, int], ...] = ()
    # Index in *lines* -> column ranges of the words that changed on that line
    # (columns count the line's prefix). Lines without an entry changed whole.
    words: Mapping[int, Spans] = field(default_factory=dict)
    # Index in *lines* of each ``@@`` separator -> the unchanged rungs it stands in for
    gaps: Mapping[int, Gap] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return "".join(self.lines)


WORKSPACE_SOURCE = "workspace"  # The diff's name for the workspace's own source


def render_diff(
    change: ProgramChange,
    name: str,
    *,
    before: BundleSources,
    after: BundleSources,
    selected: Iterable[int] | None = None,
    shown: Mapping[int, tuple[int, int]] | None = None,
    source: str = "proposed",
) -> RenderedDiff:
    """Render *change* as the pyrung source of the rungs that differ.

    Each difference has ``CONTEXT_RUNGS`` unchanged rungs shown above and below it.
    *shown* maps a ``Gap.opcode`` to a ``Gap.shown``, to show more rungs of that run. If you
    pass *selected*, only the blocks that hold one of those proposed rungs are shown, and no
    unchanged rungs are shown. *source* names where the proposal came from in the ``+++`` header.
    Return an empty diff if nothing differs.
    """
    before_text = before.text(name)
    after_text = after.text(name)
    before_chunks = _chunks_by_rung(before_text, before.lines(name))
    after_chunks = _chunks_by_rung(after_text, after.lines(name))
    selected_set = None if selected is None else set(selected)
    shown = shown or {}
    respaced = _respaced(change)

    body: list[str] = []
    starts: dict[int, int] = {}
    blocks: list[int] = []
    changed: list[tuple[int, int]] = []
    words: dict[int, Spans] = {}
    gaps: dict[int, Gap] = {}
    # Where the unchanged rungs shown above the next difference start
    lead: int | None = None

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
            follows, precedes = opcode > 0, opcode < len(change.opcodes) - 1
            count = i2 - i1
            top, bottom = shown.get(
                opcode, (CONTEXT_RUNGS if follows else 0, CONTEXT_RUNGS if precedes else 0)
            )
            top = min(top, count)
            bottom = min(bottom, count - top)
            hidden = count - top - bottom
            _context(range(j1 + 1, j1 + 1 + top))
            if hidden:
                in_click = _rung_range(i1 + top + 1, hidden)
                proposed = _rung_range(j1 + top + 1, hidden)
                moved = f", now {proposed}" if proposed != in_click else ""
                gaps[len(body)] = Gap(opcode, (top, bottom), hidden, follows, precedes)
                body.append(f"@@ {in_click} unchanged{moved} @@\n")
            lead = len(body)
            _context(range(j2 - bottom + 1, j2 + 1))
            continue
        if selected_set is not None and selected_set.isdisjoint(after_range):
            continue

        start = len(body) if lead is None else lead
        lead = None
        blocks.append(start)
        old = _render_rungs(change.before, range(i1 + 1, i2 + 1), before_text, before_chunks)
        new = _render_rungs(change.after, after_range, after_text, after_chunks)
        first = len(body)
        for prefix, line, spans in _diff_lines(old, new):
            if spans:
                # Shift the columns past the prefix
                words[len(body)] = tuple((begin + 1, end + 1) for begin, end in spans)
            body.append(f"{prefix}{line}\n")
        # A backslash line shows a change that the pyrung source may not show
        body.extend(
            f"\\ R{number} changes the spacing of CLICK's comment\n"
            for number in after_range
            if number in respaced
        )
        changed.append((first, len(body)))
        if tag != "delete":
            starts.update(dict.fromkeys(after_range, start))

    if not any(line.startswith(("+", "-", "\\")) for line in body):
        return RenderedDiff()
    header = (f"--- CLICK/{name}\n", f"+++ {source}/{name}\n")
    return RenderedDiff(
        (*header, *body),
        {number: index + len(header) for number, index in starts.items()},
        tuple(index + len(header) for index in blocks),
        tuple((start + len(header), end + len(header)) for start, end in changed),
        {index + len(header): spans for index, spans in words.items()},
        {index + len(header): gap for index, gap in gaps.items()},
    )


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
