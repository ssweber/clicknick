"""Service functions for ladder program operations.

Pure logic — no print(), no input(), no sys.exit().
Returns structured data; callers decide presentation.
"""

from __future__ import annotations

import csv
import dataclasses
import json
import re
import tempfile
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from laddercodec import (
    CSV_HEADER,
    Call,
    Coil,
    CompareContact,
    ConditionToken,
    Contact,
    CsvWriteError,
    EncodeError,
    ForLoop,
    InstructionToken,
    Next,
    Program,
    Project,
    RawInstruction,
    Rung,
    Tee,
    Timer,
    Undecoded,
    UndecodedRungWarning,
    UndecodedStop,
    UnknownCondition,
    UnknownInstruction,
    csv_rows,
    decode,
    decode_program,
    encode,
    find_v4_only,
    marker_rung,
    read_csv,
    replace,
    write_bundle,
    write_csv,
)
from pyclickplc.addresses import format_address_display, get_addr_key, parse_address

from ..utils.click_temp import scr_files
from ..utils.mdb_operations import ensure_addresses_exist
from .codec_warnings import (
    Note,
    Rule,
    marker_detail,
    pass_on,
    pass_on_legacy,
    recording,
    sort_warnings,
)

if TYPE_CHECKING:
    from laddercodec import Program

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ADDRESS_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z]{1,3}\d{1,5})(?![A-Za-z0-9_])")
ADDRESS_RANGE_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z]{1,3}\d{1,5})\s*\.\.\s*([A-Za-z]{1,3}\d{1,5})(?![A-Za-z0-9_])"
)
_WINDOWS_UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*]')
# The marker field of a ladder CSV row that starts a rung: R, or R and its number
_RUNG_MARKER_RE = re.compile(r"R[0-9]*")
# The condition columns A to AE. The header row starts with the marker column and ends with AF.
CONDITION_COLUMNS = CSV_HEADER[1:-1]
# How laddercodec ends the message of an error that it raised at a place in a CSV
_CSV_LOCATION_RE = re.compile(r" \(at .*?, line [0-9]+.*\)$")
# How a CsvWriteError message starts: the rung's place in the list that it was given, from 1
_ROWS_INDEX_RE = re.compile(r"^Rung [0-9]+:? *")

# Written beside a CSV bundle when CLICK holds rungs in a form an older laddercodec wrote
LEGACY_ENCODINGS_FILE = "legacy_encodings.json"
# Written beside a CSV bundle when program_save leaves out a rung comment that laddercodec
# cannot read
UNREAD_COMMENTS_FILE = "unread_comments.json"
# First line of the comment on the empty rung that program_save writes for a rung that it
# cannot copy as it is, when the rung is inside a For loop or holds a next(). Earlier releases
# of ClickNick wrote it for every such rung, so a folder that they saved can hold it anywhere.
# prepare_rungs_load refuses to copy such a rung, so pasting it cannot replace the real one.
STAND_IN_COMMENT = (
    "ClickNick cannot copy this rung from CLICK as it is. This empty rung stands in for it."
)
# Workspaces saved before the wording changed start the comment in one of these ways
_OLD_STAND_IN_COMMENTS = (
    "ClickNick cannot read this rung from CLICK. This empty rung stands in for it.",
    "ClickNick could not read this rung from CLICK. This empty rung stands in for it.",
)
# The end of a finding's detail that already tells the user what to do
_SYNTAX_CHECK_FIX = "Run Syntax Check in CLICK, then save the project."
# How laddercodec starts the comment of a rung whose comment it cannot read
_UNDECODED_COMMENT = "UNDECODED comment: "


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass
class ProgramInfo:
    """Metadata about a decoded Scr*.tmp program."""

    source: str
    name: str
    prog_idx: int
    rung_count: int


@dataclass(frozen=True)
class LegacyEncoding:
    """A rung that CLICK holds in a form an older laddercodec wrote.

    The rung must be pasted again. Either CLICK runs it differently from how its CSV text
    reads, or (if *unreadable* is set) laddercodec cannot read one of its instructions.
    """

    # The bundle names the program main.csv or subroutines/<stem>.csv
    file: str
    program: str
    # CLICK numbers rungs from 1. None means the decoder could not say which rung.
    rung: int | None
    instruction: str
    token: str
    # What CLICK runs instead, e.g. "it is stored as 16-bit and CLICK runs it as 4464."
    detail: str
    # With a rung number, the bundle holds laddercodec's UNDECODED marker in its place. Inside
    # a For loop, it holds an empty rung (STAND_IN_COMMENT). With no rung number, laddercodec
    # cannot read the program's CSV back, so it is pasted whole.
    unreadable: bool = False


@dataclass(frozen=True)
class UnreadComment:
    """A rung comment that laddercodec cannot read, so ``program_save`` left it out of the CSV.

    The CSV holds the rung's logic with no comment. The rung compares equal to a proposed
    rung with the same logic and no comment. So Review Changes reads these records to ask
    before a paste that erases the comment in CLICK.
    """

    # The bundle names the program main.csv or subroutines/<stem>.csv
    file: str
    program: str
    # CLICK numbers rungs from 1. None means that laddercodec did not say which rung holds
    # the comment.
    rung: int | None


@dataclass
class SaveResult:
    """Result of program_save(): decoded Scr*.tmp files into a CSV bundle."""

    main_csv: Path
    subroutine_csvs: list[Path]
    programs: list[ProgramInfo]
    total_rungs: int
    # Also written to LEGACY_ENCODINGS_FILE beside the CSVs
    legacy_encodings: list[LegacyEncoding] = field(default_factory=list)
    # Also written to UNREAD_COMMENTS_FILE beside the CSVs
    unread_comments: list[UnreadComment] = field(default_factory=list)


@dataclass
class PrepareResult:
    """Result of preparing a ladder payload plus MDB provisioning info."""

    payload: bytes
    rung_count: int
    addresses: list[str]
    addresses_inserted: int
    mdb_path: Path | None
    mdb_error: str | None


@dataclass(frozen=True)
class MissingRung:
    """A rung that ``program_save_stripped`` left out of the copy."""

    program: str
    # 1 is the main program. A subroutine can have the main program's name.
    prog_idx: int
    # CLICK numbers rungs from 1. None means that laddercodec did not say which rung.
    rung: int | None
    # True if every rung after this one in the program is missing too
    to_the_end: bool = False
    # What stands in its place in the copy. None means nothing.
    place: Literal["marker", "empty"] | None = None
    # True if ClickNick can read the rung, but it may hold text that laddercodec cannot remove
    private: bool = False

    def __str__(self) -> str:
        """Return the rung's number, without its program."""
        text = "a rung with no known number" if self.rung is None else str(self.rung)
        if self.place is None:
            text += " (nothing is in its place)"
        return f"{text} and every rung after it" if self.to_the_end else text


@dataclass(frozen=True)
class StrippedSave:
    """Result of program_save_stripped()."""

    missing: tuple[MissingRung, ...]
    # The subroutines' names in CLICK. The first is Sub1 in the copy, the second is Sub2.
    subroutines: tuple[str, ...]
    # What laddercodec warned about a whole program. Each line can hold private names.
    doubts: tuple[str, ...] = ()
    # The rungs that CLICK holds in an older form, and what CLICK runs. Each line can hold
    # private names.
    older: tuple[str, ...] = ()


class NeedsClickV4Error(ValueError):
    """Raised when the rungs use CLICK v4 instructions but the target CLICK is older."""


class UnreadableRungError(ValueError):
    """Raised when decoded rungs hold an instruction that laddercodec cannot read."""


# ---------------------------------------------------------------------------
# CLICK version
# ---------------------------------------------------------------------------

_V4_ONLY_LISTED = 5


def check_click_version(rungs: list[Rung], *, click_v4: bool, first_rung: int = 1) -> None:
    """Raise NeedsClickV4Error if *rungs* need CLICK v4 and the target is older.

    An older CLICK accepts some v4 rungs on paste without complaint and silently changes
    them. CLICK 3.92's Fill dialog refuses a hex digit into TXT, and nobody has tested a paste
    of that Fill there. So this raises before anything reaches the clipboard. *first_rung*
    numbers the rungs in the message.
    """
    if click_v4:
        return
    found = find_v4_only(rungs)
    if not found:
        return
    lines = [f"  rung {first_rung + index}: {ins.to_csv()}" for index, ins in found]
    if len(lines) > _V4_ONLY_LISTED:
        lines[_V4_ONLY_LISTED:] = [f"  ...and {len(lines) - _V4_ONLY_LISTED} more"]
    raise NeedsClickV4Error(
        "These rungs need CLICK v4. The CLICK window runs an older version, and it may "
        "refuse them, or change them on paste without a warning. Paste them into CLICK v4 "
        "instead:\n" + "\n".join(lines)
    )


# ---------------------------------------------------------------------------
# Address extraction
# ---------------------------------------------------------------------------


def _extract_operand_candidates(token: ConditionToken | InstructionToken) -> list[str]:
    def _append(value: str | None, *, address_only: bool = False) -> None:
        if not value:
            return
        candidate = value.strip().upper()
        if not candidate:
            return
        if address_only and not ADDRESS_TOKEN_RE.fullmatch(candidate):
            return
        out.append(candidate)

    out: list[str] = []

    if isinstance(token, Tee):  # A contact with a wire down from its cell
        token = token.contact
    if isinstance(token, Undecoded):
        # The marker's text is laddercodec's reason. The reason may name an address that no
        # instruction reads.
        return out
    if isinstance(token, Contact):
        _append(token.operand)
        return out
    if isinstance(token, Coil):
        _append(token.operand)
        _append(token.range_end)
        return out
    if isinstance(token, CompareContact):
        _append(token.left)
        _append(token.right)
        return out
    if isinstance(token, Timer):
        _append(token.done)
        _append(token.accumulator)
        _append(token.preset, address_only=True)
        return out

    if isinstance(token, str):
        text = token.strip().upper()
    elif hasattr(token, "to_csv"):
        text = token.to_csv().upper()
    else:
        return []
    if not text:
        return []
    for match in ADDRESS_RANGE_RE.finditer(text):
        _append(match.group(1))
        _append(match.group(2))
    for match in ADDRESS_TOKEN_RE.finditer(text):
        _append(match.group(1))
    return list(dict.fromkeys(out))


def extract_addresses_from_rungs(rungs: list[Rung]) -> list[str]:
    """Parse operand addresses from already-parsed rung objects."""
    seen_keys: set[int] = set()
    parsed: list[str] = []
    for rung in rungs:
        for conditions, af in zip(rung.conditions, rung.instructions, strict=True):
            for token in [*conditions, af]:
                for candidate in _extract_operand_candidates(token):
                    try:
                        memory_type, address = parse_address(candidate)
                    except ValueError:
                        continue
                    addr_key = get_addr_key(memory_type, address)
                    if addr_key in seen_keys:
                        continue
                    seen_keys.add(addr_key)
                    parsed.append(format_address_display(memory_type, address))
    return parsed


def extract_addresses_from_csv(path: Path, *, best_effort: bool = False) -> list[str]:
    """Parse operand addresses from a CSV file (single or multi-rung)."""
    rungs = read_csv(path, strict=not best_effort)
    return extract_addresses_from_rungs(rungs)


def extract_addresses_from_bin(data: bytes) -> list[str]:
    """Parse operand addresses from a clipboard-format binary payload."""
    return extract_addresses_from_rungs(decode(data))


def _provision_mdb_addresses(
    addresses: list[str], *, mdb_path: Path | None = None
) -> tuple[int, Path | None, str | None]:
    """Insert missing addresses into the MDB when one is available."""
    addresses_inserted = 0
    mdb_error = None

    if addresses and mdb_path:
        try:
            result = ensure_addresses_exist(str(mdb_path), addresses)
            addresses_inserted = result.get("inserted_count", 0)
        except (FileNotFoundError, RuntimeError) as exc:
            mdb_error = str(exc)

    return addresses_inserted, (mdb_path if not mdb_error else None), mdb_error


# ---------------------------------------------------------------------------
# CSV description helpers
# ---------------------------------------------------------------------------


def _collapse_cols(cols: list[str], all_col_names: tuple[str, ...]) -> str:
    """Collapse column lists into ranges: A+C..AE or just A+C."""
    if not cols:
        return ""
    name_to_idx = {name: i for i, name in enumerate(all_col_names)}
    indices = [name_to_idx[c] for c in cols]

    runs: list[list[int]] = []
    for idx in indices:
        if runs and idx == runs[-1][-1] + 1:
            runs[-1].append(idx)
        else:
            runs.append([idx])

    parts: list[str] = []
    for run in runs:
        if len(run) >= 3:
            parts.append(f"{all_col_names[run[0]]}..{all_col_names[run[-1]]}")
        else:
            parts.extend(all_col_names[i] for i in run)
    return "+".join(parts)


def _describe_row_wires(conditions: list[str], col_names: tuple[str, ...]) -> str:
    """Describe wire tokens on a single row, e.g. '-:A+C..AE T:B' or 'full'."""
    by_token: dict[str, list[str]] = {}
    for i, tok in enumerate(conditions):
        if tok in ("-", "|", "T"):
            by_token.setdefault(tok, []).append(col_names[i])

    if not by_token:
        return ""

    dash_cols = by_token.get("-", [])
    if len(dash_cols) == len(col_names):
        return "full"

    parts: list[str] = []
    for tok in ("-", "T", "|"):
        cols = by_token.get(tok, [])
        if not cols:
            continue
        col_str = _collapse_cols(cols, col_names)
        parts.append(f"{tok}:{col_str}")
    return " ".join(parts)


def _describe_single_rung(
    condition_rows: list[list[str]],
    af_tokens: list[str],
    comment: str | None,
    col_names: tuple[str, ...],
) -> str:
    """Return a human-readable summary of a single rung's shape."""
    logical_rows = len(condition_rows)
    parts: list[str] = []
    parts.append(f"{logical_rows} row{'s' if logical_rows > 1 else ''}")

    if comment is not None:
        if len(comment) > 40:
            parts.append(f"comment ({len(comment)} chars)")
        else:
            parts.append(f'comment "{comment}"')

    raw_descs: list[tuple[int, str]] = []
    for i, conditions in enumerate(condition_rows):
        wire_desc = _describe_row_wires(conditions, col_names)
        af = af_tokens[i] if i < len(af_tokens) else ""
        if af and wire_desc:
            raw_descs.append((i, f"{wire_desc} AF={af}"))
        elif af:
            raw_descs.append((i, f"AF={af}"))
        elif wire_desc:
            raw_descs.append((i, wire_desc))

    row_descs: list[str] = []
    j = 0
    while j < len(raw_descs):
        start_idx, desc = raw_descs[j]
        end_idx = start_idx
        while (
            j + 1 < len(raw_descs)
            and raw_descs[j + 1][1] == desc
            and raw_descs[j + 1][0] == end_idx + 1
        ):
            j += 1
            end_idx = raw_descs[j][0]
        if end_idx > start_idx:
            row_descs.append(f"[{start_idx}..{end_idx}] {desc}")
        else:
            row_descs.append(f"[{start_idx}] {desc}")
        j += 1
    if row_descs:
        parts.append("; ".join(row_descs))

    return ", ".join(parts)


def describe_csv(csv_path: Path, *, best_effort: bool = False) -> str:
    """Return a human-readable summary of a CSV fixture's shape."""
    rungs = read_csv(csv_path, strict=not best_effort)
    if not rungs:
        return "0 rungs"
    if len(rungs) > 1:
        rung_descs = [
            _describe_single_rung(r.conditions, r.instructions, r.comment, CONDITION_COLUMNS)
            for r in rungs
        ]
        return f"{len(rungs)} rungs: " + " | ".join(rung_descs)

    r = rungs[0]
    return _describe_single_rung(r.conditions, r.instructions, r.comment, CONDITION_COLUMNS)


# ---------------------------------------------------------------------------
# Encoding / decoding
# ---------------------------------------------------------------------------


def _instruction_name(raw: bytes) -> str:
    """Return the name of the instruction that an ``UnknownCondition`` holds, e.g. "Compare".

    A Scr*.tmp stores only the name, in ASCII. The clipboard stores the whole instruction,
    which starts with its name in UTF-16, ended by a null.
    """
    end = next((i for i in range(0, len(raw) - 1, 2) if raw[i : i + 2] == b"\0\0"), None)
    try:
        name = raw[:end].decode("utf-16-le") if end is not None else raw.decode("ascii")
    except UnicodeDecodeError:
        return "instruction"
    return name if name.isidentifier() else "instruction"


def _unreadable_instructions(rung: Rung) -> list[str]:
    """Return the name of each instruction of *rung* that laddercodec cannot read, once each."""
    # A Tee is a contact with a wire down from its cell
    cells = [
        cell.contact if isinstance(cell, Tee) else cell for row in rung.conditions for cell in row
    ]
    names = (
        _instruction_name(cell.raw)
        for cell in [*cells, *rung.instructions]
        if isinstance(cell, (UnknownCondition, UnknownInstruction))
    )
    return list(dict.fromkeys(names))


def _unreadable_detail(name: str) -> str:
    return f"ClickNick cannot read this {name}."


def _rung_problems(rung: Rung, *, stop: UndecodedStop = "end") -> list[tuple[str, str]]:
    """Return why the CSV cannot hold *rung* as CLICK holds it, as (instruction, detail) pairs.

    The instruction is empty when the reason is about the whole rung. Return an empty list
    if the CSV holds the rung as it is. These are the reasons:

    - The rung holds an instruction that laddercodec cannot read.
    - The rung is an UNDECODED marker, which laddercodec decodes for a rung it cannot read.
    - ``csv_rows`` refuses to write the rung, or warns about it (``codec_warnings``). It
      warns when it writes a marker in place of the rung.
    - ``csv_rows`` writes the rung as more than one rung. CLICK's Syntax Check would split it.
      A paste, or a save before Syntax Check, keeps the rung whole in CLICK. So the CSV
      would hold more rungs than CLICK, and each rung after it would get the wrong number.
    """
    names = _unreadable_instructions(rung)
    if names:
        return [(name, _unreadable_detail(name)) for name in names]
    for af in rung.instructions:
        if isinstance(af, Undecoded):
            return [("", marker_detail(af))]
    try:
        with recording() as found:
            rows = csv_rows([rung], stop=stop)
    except CsvWriteError as exc:
        reason = _ROWS_INDEX_RE.sub("", str(exc)).rstrip(".")
        return [("", f"laddercodec cannot write this rung to a CSV: {reason}.")]
    noted = pass_on_legacy(sort_warnings(found, writing=True))
    if any(note.reported for note in noted):
        return [("", note.detail) for note in noted if note.reported]
    starts = sum(1 for row in rows if row and row[0] == "R")
    if starts > 1:
        return [
            (
                "",
                f"CLICK's Syntax Check splits this rung into {starts} rungs. {_SYNTAX_CHECK_FIX}",
            )
        ]
    return []


def _decode_clipboard(data: bytes) -> tuple[list[Rung], list[Note]]:
    """Decode clipboard bytes, and return the notes that the user must hear about.

    A legacy encoding stays a warning, because a clipboard copy has no record to list it in.
    """
    with recording() as found:
        rungs = decode(data)
    return rungs, pass_on_legacy(sort_warnings(found))


def _clipboard_problems(rungs: list[Rung], notes: list[Note]) -> list[str]:
    """Return a line for each reason in *notes*, and for each marker rung in *rungs*.

    A comment that laddercodec cannot read is a reason too, because the CSV would hold
    laddercodec's note in place of the comment. So is a comment that laddercodec reads only
    in part. The CSV would hold U+FFFD in place of the text that laddercodec cannot read.
    """
    lines = []
    for note in notes:
        if not (note.reported or note.rule is Rule.COMMENT):
            continue
        where = "a copied rung" if note.rung is None else f"copied rung {note.rung + 1}"
        lines.append(f"  {where}: {note.detail}")
    for number, rung in enumerate(rungs, start=1):
        lines.extend(
            f"  copied rung {number}: {marker_detail(af)}"
            for af in rung.instructions
            if isinstance(af, Undecoded)
        )
    return list(dict.fromkeys(lines))


@dataclass(frozen=True)
class CopiedRungs:
    """The rungs that a copy in CLICK put on the clipboard, as ClickNick reads them."""

    rungs: tuple[Rung, ...]
    # The index from 0 of each rung whose comment laddercodec could not read
    unread_comments: frozenset[int] = frozenset()


def decode_copied(data: bytes) -> CopiedRungs | None:
    """Decode the rungs that CLICK copied, to compare them with rungs that ClickNick knows.

    Return None if ClickNick cannot compare one of the rungs. That happens when laddercodec
    raises or cannot read a rung, when the CSV cannot hold a rung (``_rung_problems``), and
    when a rung holds a ``RawInstruction``. laddercodec keeps an instruction as raw bytes when
    it cannot read its value, such as a Math that CLICK stored in nickname view. Those bytes
    differ from the bytes of the same instruction in CLICK's save.
    """
    try:
        rungs, notes = _decode_clipboard(data)
    except Exception:
        return None
    if any(note.reported for note in notes):
        return None
    for rung in rungs:
        cells = [*(cell for row in rung.conditions for cell in row), *rung.instructions]
        if any(isinstance(cell, RawInstruction) for cell in cells) or _rung_problems(rung):
            return None
    unread = frozenset(
        note.rung for note in notes if note.rule is Rule.COMMENT and note.rung is not None
    )
    if any(note.rule is Rule.COMMENT and note.rung is None for note in notes):
        # laddercodec did not say which rung, so no comment of the copy counts
        unread = frozenset(range(len(rungs)))
    return CopiedRungs(tuple(rungs), unread)


def decode_to_csv(data: bytes, path: Path) -> None:
    """Decode clipboard/program bytes and write canonical CSV.

    Raise UnreadableRungError, before writing anything, if laddercodec warns about a rung
    that the user must hear about (``codec_warnings``), or if the CSV cannot hold a rung as
    CLICK holds it (``_rung_problems``).
    """
    rungs, notes = _decode_clipboard(data)
    found = _clipboard_problems(rungs, notes)
    found.extend(
        f"  copied rung {number}, {name}: {detail}" if name else f"  copied rung {number}: {detail}"
        for number, rung in enumerate(rungs, start=1)
        for name, detail in _rung_problems(rung)
    )
    found = list(dict.fromkeys(found))
    if found:
        raise UnreadableRungError(
            "ClickNick cannot read these rungs, so it wrote no CSV:\n"
            + "\n".join(found)
            + "\nFix them in CLICK and copy them again."
        )
    with recording() as written:
        write_csv(path, rungs, index=True)
    late = [note for note in pass_on_legacy(sort_warnings(written, writing=True)) if note.reported]
    if late:
        path.unlink(missing_ok=True)
        raise UnreadableRungError(
            "ClickNick cannot write these rungs to a CSV, so it wrote none:\n"
            + "\n".join(f"  {note.detail}" for note in late)
        )


# ---------------------------------------------------------------------------
# Filename utilities
# ---------------------------------------------------------------------------


def program_stem(name: str) -> str:
    """Return the stem of the CSV that ``program_save`` writes for CLICK's program *name*.

    The stem keeps the name's case and drops what Windows refuses in a file name. If two
    programs get the same stem, ``program_save`` adds `` (2)`` to the second one.
    """
    stem = _WINDOWS_UNSAFE_FILENAME_RE.sub("", name.strip())
    stem = re.sub(r" {2,}", " ", stem)
    stem = stem.rstrip(" .")
    return stem or "Untitled"


def _dedupe_filename_stem(stem: str, used_stems: set[str]) -> str:
    """Return a unique filename stem using a Windows-style ``(N)`` suffix."""
    candidate = stem
    next_suffix = 2
    while candidate.casefold() in used_stems:
        candidate = f"{stem} ({next_suffix})"
        next_suffix += 1
    used_stems.add(candidate.casefold())
    return candidate


# ---------------------------------------------------------------------------
# Core operations
# ---------------------------------------------------------------------------


def _decode_scr(data: bytes) -> tuple[Program, list[Note]]:
    """Decode one Scr*.tmp, with a note for each warning that laddercodec issues."""
    with recording() as found:
        prog = decode_program(data)
    return prog, sort_warnings(found)


def _legacy_encoding(file: str, prog: Program, warning: Warning) -> LegacyEncoding:
    """Return a LegacyEncoding for *warning*, naming its rung the way CLICK and the bundle do."""
    rung = getattr(warning, "rung", None)
    return LegacyEncoding(
        file=file,
        program=str(getattr(warning, "program", None) or prog.name),
        rung=rung + 1 if isinstance(rung, int) else None,
        instruction=str(getattr(warning, "instruction", "")),
        token=str(getattr(warning, "token", "")),
        detail=str(getattr(warning, "detail", "")),
    )


def _program_findings(file: str, prog: Program, notes: Sequence[Note]) -> list[LegacyEncoding]:
    """Return a finding for each legacy encoding that laddercodec warned about in *prog*."""
    return [
        _legacy_encoding(file, prog, note.warning) for note in notes if note.rule is Rule.LEGACY
    ]


def empty_rung(comment: str) -> Rung:
    """Return a one-row rung with no instructions, holding only *comment*."""
    return Rung(
        conditions=[[""] * len(CONDITION_COLUMNS)],
        instructions=[""],
        comment=comment,
    )


def is_empty_rung(rung: Rung) -> bool:
    """Return True if *rung* holds only wires and no instruction, as a stand-in does."""
    return all(isinstance(cell, str) for row in rung.conditions for cell in row) and all(
        token in ("", "NOP") for token in rung.instructions
    )


def is_marker(rung: Rung) -> bool:
    """Return True if *rung* holds the UNDECODED marker that laddercodec writes for a rung that
    it cannot decode.
    """
    return any(isinstance(af, Undecoded) for af in rung.instructions)


def _stand_in(rung: Rung, problems: Sequence[tuple[str, str]]) -> Rung:
    """Return an empty rung that says which rung it replaces, so the rung numbers below it stay."""
    names = [name for name, _detail in problems if name]
    if names:
        why = f"ClickNick cannot read its {', '.join(names)}. Paste it again."
    else:
        why = " ".join(detail for _name, detail in problems)
    lines = [STAND_IN_COMMENT, why]
    comment = rung.comment or ""
    if is_marker(rung):
        # laddercodec's first line, the marker's headline, repeats the reason
        comment = comment.split("\n", 1)[1] if "\n" in comment else ""
    if comment:
        lines += ["", comment]
    return empty_rung("\n".join(lines))


def _marker(
    rung: Rung, index: int, problems: Sequence[tuple[str, str]], *, stop: UndecodedStop
) -> Rung:
    """Return laddercodec's UNDECODED marker rung in place of *rung*.

    *index* counts the rung from 0 in its program, as laddercodec does. If the decoder already
    made *rung* a marker, return *rung* as it is. Otherwise the marker's reason is the details
    of *problems*. The marker rung's comment is laddercodec's headline, then the rung's own
    comment.
    """
    if is_marker(rung):
        return rung
    error = " ".join(" ".join(detail for _name, detail in problems).split())
    return marker_rung(Undecoded(error, index, stop=stop), rung.comment)


def _opens_loop(rung: Rung) -> bool:
    return any(isinstance(af, ForLoop) for af in rung.instructions)


def _closes_loop(rung: Rung) -> bool:
    return any(isinstance(af, Next) for af in rung.instructions)


def _replace_unreadable(
    file: str, prog: Program, notes: Sequence[Note], *, stop: UndecodedStop
) -> tuple[list[Rung], list[LegacyEncoding], list[UnreadComment]]:
    """Return *prog*'s rungs, with a marker or a stand-in for each rung that the CSV cannot hold.

    A rung that the CSV cannot hold gets an empty stand-in (``_stand_in``) if it is inside a
    For loop, or if it holds a ``next()``. Any other such rung gets a marker (``_marker``).
    pyrung reads the loops from the rungs that this returns. So a ``for()`` or a ``next()``
    opens or closes a loop here only if this returns its rung unchanged.

    Also return a finding for each reason. A reason comes from a note about the rung
    (``Rule.RUNG``), or from ``_rung_problems``. A note about the whole program
    (``Rule.PROGRAM``) leaves the rungs as they are. It gives a finding with no rung number,
    and Review Changes pastes that program whole.

    A rung whose comment laddercodec cannot read (``Rule.COMMENT``) keeps its logic, and
    loses its comment, with no finding. 0.25.0 did the same. A comment that laddercodec reads
    only in part is left out too. The third list records each comment that is left out. If
    the note names no rung, the record has no rung number either. Such a note also gives a
    finding for the whole program.
    """
    noted: dict[int, list[tuple[str, str]]] = {}
    comments: set[int] = set()
    found: list[LegacyEncoding] = []
    unnamed: list[UnreadComment] = []
    for note in notes:
        known = note.rung is not None and 0 <= note.rung < len(prog.rungs)
        if note.rule is Rule.RUNG and known:
            noted.setdefault(note.rung, []).append(("", note.detail))
        elif note.rule is Rule.COMMENT and known:
            comments.add(note.rung)
        elif note.reported or note.rule is Rule.COMMENT:
            found.append(_whole_program(file, prog.name, note.detail))
            if note.rule is Rule.COMMENT:
                unnamed.append(UnreadComment(file, prog.name, None))
    rungs: list[Rung] = []
    # How many of pyrung's For loops are open at this rung
    depth = 0
    for index, rung in enumerate(prog.rungs):
        if index in comments:
            rung = replace(rung, comment=None)
        problems = list(dict.fromkeys([*noted.get(index, []), *_rung_problems(rung, stop=stop)]))
        if not problems:
            rungs.append(rung)
            if _opens_loop(rung):
                depth += 1
            elif _closes_loop(rung):
                depth = max(depth - 1, 0)
            continue
        if depth or _closes_loop(rung):
            # pyrung refuses a marker inside a For loop, so one such rung would fail the whole
            # workspace build. pyrung's roadmap plans a marker that stops the scan only when a
            # scan reaches it. pyrung could then accept the marker inside a loop.
            # The stand-in for a next() closes no loop. So pyrung's loop goes on past it, and
            # each later rung that the CSV cannot hold gets a stand-in until a next() that this
            # writes closes the loop.
            rungs.append(_stand_in(rung, problems))
        else:
            # A for() that the CSV cannot hold gets a marker here too. pyrung accepts a next()
            # with no for() above it only when a marker stands above that next(). It reads
            # that next() as a placeholder, and the Program ends at the marker. With a
            # stand-in, pyrung would refuse that next() unless a marker stood above it
            # earlier in the program.
            rungs.append(_marker(rung, index, problems, stop=stop))
        found.extend(
            LegacyEncoding(file, prog.name, index + 1, name, "", detail, unreadable=True)
            for name, detail in problems
        )
    unread = [UnreadComment(file, prog.name, index + 1) for index in sorted(comments)]
    return rungs, found, [*unread, *unnamed]


def is_stand_in(rung: Rung) -> bool:
    """Return True if *rung* is the empty rung that program_save wrote for an unreadable rung.

    program_save writes one only inside a For loop, or in place of a ``next()``. Folders that
    earlier releases of ClickNick saved hold one in place of every unreadable rung.
    """
    first = (rung.comment or "").split("\n", 1)[0]
    return first in (STAND_IN_COMMENT, *_OLD_STAND_IN_COMMENTS) and is_empty_rung(rung)


def stand_in_findings(csv_dir: Path) -> list[LegacyEncoding]:
    """Return the unreadable-rung findings in *csv_dir* whose rung the CSV holds as a stand-in.

    Each finding names a rung that ``program_save`` could not read. The program's CSV holds
    an empty stand-in rung (``is_stand_in``) in its place, or laddercodec's UNDECODED marker.
    If the CSV cannot be read, or has no rung at that number, nothing shows which one it
    holds. Such a finding is returned too.
    """
    found = [
        item for item in read_legacy_encodings(csv_dir) if item.unreadable and item.rung is not None
    ]
    programs: dict[str, list[Rung] | None] = {}
    stand_ins: list[LegacyEncoding] = []
    for item in found:
        if item.file not in programs:
            try:
                # program_save already recorded what laddercodec warns about in this CSV
                with recording():
                    programs[item.file] = read_csv(csv_dir / item.file, strict=False)
            except Exception:
                programs[item.file] = None
        rungs = programs[item.file]
        assert item.rung is not None
        if rungs is None or not 1 <= item.rung <= len(rungs) or is_stand_in(rungs[item.rung - 1]):
            stand_ins.append(item)
    return stand_ins


def unreadable_copy(file: str, program: str, exc: Exception) -> LegacyEncoding:
    """Return a finding that laddercodec cannot read a whole CSV. *exc* says why.

    The finding leaves out laddercodec's location in the CSV. It names a file that the
    build wrote and may since have removed.
    """
    lines = str(exc).strip().splitlines()
    reason = lines[0] if lines else type(exc).__name__
    if getattr(exc, "location", None) is not None:
        reason = _CSV_LOCATION_RE.sub("", reason)
    return _whole_program(file, program, reason)


def _whole_program(file: str, program: str, reason: str) -> LegacyEncoding:
    """Return a finding that the whole program must be pasted again, because of *reason*."""
    detail = f"ClickNick cannot read CLICK's copy of this program. {reason}"
    return LegacyEncoding(file, program, None, "", "", detail, unreadable=True)


def _read_back(path: Path, file: str, program: str) -> list[LegacyEncoding]:
    """Return a finding if laddercodec cannot read the CSV just written at *path*.

    pyrung reads CSVs on its own, so the build would not notice. Review Changes would
    notice, and then it pastes the whole program again.
    """
    try:
        with recording() as found:
            read_csv(path)
    except OSError:
        return []  # Nothing to say about its text
    except Exception as exc:
        return [unreadable_copy(file, program, exc)]
    notes = pass_on_legacy(sort_warnings(found))
    return [_whole_program(file, program, note.detail) for note in notes if note.reported]


def _write_program(
    path: Path,
    file: str,
    prog: Program,
    rungs: list[Rung],
    found: Sequence[LegacyEncoding],
    *,
    index: bool,
    stop: UndecodedStop,
) -> list[LegacyEncoding]:
    """Write *rungs* to *path*, and return a finding if laddercodec warns or cannot read it back.

    ``_replace_unreadable`` already put a marker or a stand-in in place of each rung that
    laddercodec warns about. So a warning here is one that it did not see, and the whole
    program is reported.
    *found* holds the findings for the program so far. If one of them reports the whole
    program, a finding from the read-back would only say so again.
    """
    with recording() as warned:
        write_csv(path, rungs, index=index, stop=stop)
    notes = pass_on_legacy(sort_warnings(warned, writing=True))
    written = [_whole_program(file, prog.name, note.detail) for note in notes if note.reported]
    if written or any(item.rung is None and item.unreadable for item in found):
        return written
    return _read_back(path, file, prog.name)


def write_unread_comments(csv_dir: Path, comments: Sequence[UnreadComment]) -> None:
    """Record *comments* beside the bundle in *csv_dir*, or remove the record if there are none."""
    path = csv_dir / UNREAD_COMMENTS_FILE
    if not comments:
        path.unlink(missing_ok=True)
        return
    text = json.dumps([asdict(item) for item in comments], indent=2)
    path.write_text(text + "\n", encoding="utf-8")


def read_unread_comments(csv_dir: Path) -> tuple[UnreadComment, ...]:
    """Read the comments that ``program_save`` left out of *csv_dir*'s bundle.

    Return an empty tuple if it left none out, or if the record cannot be read.
    """
    try:
        payload = json.loads((csv_dir / UNREAD_COMMENTS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    found: list[UnreadComment] = []
    for item in payload if isinstance(payload, list) else ():
        try:
            entry = UnreadComment(**item)
        except TypeError:
            continue
        if isinstance(entry.file, str) and (entry.rung is None or isinstance(entry.rung, int)):
            found.append(entry)
    return tuple(found)


def write_legacy_encodings(csv_dir: Path, found: Sequence[LegacyEncoding]) -> None:
    """Record *found* beside the bundle in *csv_dir*, or remove the record if *found* is empty."""
    path = csv_dir / LEGACY_ENCODINGS_FILE
    if not found:
        path.unlink(missing_ok=True)
        return
    entries = [asdict(item) for item in found]
    for entry in entries:
        if not entry["unreadable"]:
            del entry["unreadable"]  # A legacy entry keeps the six keys it always had
    text = json.dumps(entries, indent=2)
    path.write_text(text + "\n", encoding="utf-8")


def stand_in_fix(found: Sequence[LegacyEncoding], *, one: bool) -> str:
    """Return the sentence that tells the user what to do about the unreadable rungs in *found*.

    Return an empty string if the detail of every finding says what to do. *one* is True
    if *found* is about one rung.
    """
    told = sum(item.detail.endswith(_SYNTAX_CHECK_FIX) for item in found)
    if told == len(found):
        return ""
    if not told:
        paste = paste_again(one=one, which="in the list", own_copy=True, save=False)
        return f"{paste} Or fix {'it' if one else 'them'} in CLICK."
    if one:
        lead = "Where a line does not say what to do, "
        return f"{paste_again(one=True, lead=lead, own_copy=True, save=False)} Or fix it in CLICK."
    # Only the rungs whose line gives no fix need the paste
    paste = paste_again(
        one=False, which="whose line does not say what to do", own_copy=True, save=False
    )
    return f"{paste} Or fix the rung in CLICK."


def compare_lists_in_red(*, one: bool) -> str:
    """Return the sentence that says where Review Changes lists unreadable rungs in red.

    A list of rungs in a box or in the Simulator may be cut. Ladder > Compare with > Folder
    asks for a folder of ladder CSVs, and opens Review Changes on it. The folder is the
    user's own copy of the program. *one* is True for a text about one rung.
    """
    them = "it" if one else "them"
    return f"Ladder > Compare with > Folder on your own copy lists {them} in red."


def paste_again(
    *,
    one: bool,
    lead: str = "",
    which: str = "that ClickNick cannot read",
    own_copy: bool = False,
    save: bool = True,
) -> str:
    """Return the sentences that tell the user to select a rung in CLICK and paste it again.

    The paste replaces CLICK's rung with the same rung. The text names the steps in the
    order that the user takes them. The click on the rung's number comes first, because a
    paste replaces a rung in CLICK only when the rung is selected. A click on the rung's
    number selects it. With only the cursor in the rung's logic, CLICK inserts the paste
    above the rung and keeps the rung. CLICK 4.00 was observed to do both.

    *one* is False for a text about several rungs. *lead* starts the first sentence, such
    as ``"To include the rest, "`` or ``"Or "``. *which* says which rungs a text about
    several rungs means. If *own_copy* is True, the text says that the paste comes from the
    user's own copy of the program. If *save* is True, the text ends with the save in CLICK.
    """
    source = " from your own copy of the program" if own_copy else ""
    if one:
        steps = (
            "click that rung's number in CLICK to select the rung. "
            f"Then paste the rung again{source}"
        )
        end = " and save." if save else "."
    else:
        # The rung list sits sentences away, so the text names the rungs again
        steps = (
            f"do this in CLICK for each rung {which}: click its number to select the rung, "
            f"and paste the rung again{source}"
        )
        end = ". Then save." if save else "."
    text = f"{lead}{steps}{end}"
    return text[0].upper() + text[1:]


def select_rungs(first: int, last: int | None = None) -> str:
    """Say how to select CLICK's rungs *first* to *last*, when that is more than one rung.

    The text follows "In CLICK, ". *last* is None for every rung down to the end of the
    program. A click on a rung's number selects the rung, and each Shift+Down adds the next
    rung. If the user only clicks into the rung's logic, the first Shift+Down selects only
    that rung.
    """
    until = "the last rung" if last is None else f"rung {last}"
    return f"click rung {first}'s number and press Shift+Down until {until} is shaded too"


def delete_rungs(first: int, last: int | None = None) -> str:
    """Say how to select and delete CLICK's rungs *first* to *last*.

    The text follows "In CLICK, ". *last* is None for every rung down to the end of the
    program. Delete in CLICK acts on the selection. With only the cursor in a rung's logic,
    Delete removes one instruction.
    """
    if last == first:
        return f"click rung {first}'s number and press Delete"
    return f"{select_rungs(first, last)}. Press Delete"


def delete_subroutine(which: str) -> str:
    """Say how to delete a subroutine in CLICK.

    The text follows "In CLICK, ". *which* names the subroutine, such as
    ``"subroutine Fill"`` or ``"the subroutine"``. The user makes sure that the main
    program no longer calls the subroutine. Then the user right-clicks the subroutine in
    CLICK's list of programs and clicks Delete in the menu. A user of CLICK gave these
    steps. No one has checked what CLICK does when the main program still calls the
    subroutine.
    """
    return (
        f"make sure that the main program no longer calls {which}. After that, right-click "
        f"{which} in the list of programs and click Delete"
    )


def clear_before_paste() -> str:
    """Return the sentences that say how to delete a program's rungs before a paste of all of it.

    A paste in CLICK replaces only the selected rungs. CLICK keeps the program's other
    rungs. After a delete of every rung, a paste adds exactly the pasted rungs. CLICK 4.00
    was observed to do this.
    """
    return (
        "To paste a program again, first delete all its rungs. "
        f"In CLICK, {delete_rungs(1)}. Then paste the program."
    )


def describe_legacy_encoding(item: LegacyEncoding, *, program: bool = True) -> str:
    """Say which rung holds a legacy encoding and what CLICK runs instead.

    ``Main Program rung 12, Math H70000: it is stored as 16-bit and CLICK runs
    it as 4464.`` Without *program*, the line starts at ``rung 12``.
    """
    what = " ".join(part for part in (item.instruction, item.token) if part)
    if item.rung is None and not what:
        # A finding about the whole copy, such as a CSV Review Changes cannot read
        return f"{item.program or item.file}: {item.detail}" if program else item.detail
    where = "an unknown rung" if item.rung is None else f"rung {item.rung}"
    if program:
        where = f"{item.program or item.file} {where}"
    return f"{where}, {what}: {item.detail}" if what else f"{where}: {item.detail}"


def read_legacy_encodings(csv_dir: Path) -> tuple[LegacyEncoding, ...]:
    """Read the legacy encodings that ``program_save`` recorded beside *csv_dir*'s bundle.

    Return an empty tuple if it found none, or if the record cannot be read.
    """
    try:
        payload = json.loads((csv_dir / LEGACY_ENCODINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    found: list[LegacyEncoding] = []
    for item in payload if isinstance(payload, list) else ():
        try:
            entry = LegacyEncoding(**item)
        except TypeError:
            continue
        if (
            isinstance(entry.file, str)
            and (entry.rung is None or isinstance(entry.rung, int))
            and isinstance(entry.unreadable, bool)
        ):
            found.append(entry)
    return tuple(found)


def _decode_programs(scr_folder: Path) -> list[tuple[str, Program, list[Note]]]:
    """Decode each Scr*.tmp, and return (file name, program, notes) sorted by ``prog_idx``.

    Raise FileNotFoundError if *scr_folder* has no Scr*.tmp files.
    """
    paths = scr_files(scr_folder)
    if not paths:
        raise FileNotFoundError(f"No Scr*.tmp files found in {scr_folder}")
    saved = [(path.name, *_decode_scr(path.read_bytes())) for path in paths]
    return sorted(saved, key=lambda item: item[1].prog_idx)


def _main_program(
    scr_folder: Path, saved: Sequence[tuple[str, Program, list[Note]]]
) -> tuple[Program, list[Note]]:
    """Return the main program in *saved* and its notes, or raise ValueError if it has none."""
    for _source, prog, notes in saved:
        if prog.prog_idx == 1:
            return prog, notes
    raise ValueError(f"None of the Scr*.tmp files in {scr_folder} holds the main program.")


def program_save(
    scr_folder: Path, output: Path | None = None, *, index: bool = False
) -> SaveResult:
    """Decode all Scr*.tmp files into a CSV bundle.

    Writes main.csv for prog_idx 1 and subroutines/{name}.csv for prog_idx 2+.
    Output defaults to *scr_folder* unless *output* is given. Rungs held in a
    legacy encoding are listed in LEGACY_ENCODINGS_FILE beside the CSVs, and a
    save that finds none removes that file. A rung laddercodec cannot read is
    listed there too. Its CSV holds laddercodec's UNDECODED marker in its place, so
    every other rung keeps CLICK's number. Inside a For loop, the CSV holds an empty
    rung (STAND_IN_COMMENT) in place of the marker. A CSV that laddercodec cannot read
    back is listed there too. Each rung comment that laddercodec cannot read is left out
    of its CSV and listed in UNREAD_COMMENTS_FILE beside the CSVs. A save that leaves out
    none removes that file.

    Raises FileNotFoundError if no Scr*.tmp files found.
    Raises ValueError if no main program (prog_idx=1) found.
    """
    saved = _decode_programs(scr_folder)
    main_prog, main_notes = _main_program(scr_folder, saved)
    sub_progs = [(prog, notes) for _source, prog, notes in saved if prog.prog_idx > 1]
    infos = [
        ProgramInfo(
            source=source,
            name=prog.name,
            prog_idx=prog.prog_idx,
            rung_count=len(prog.rungs),
        )
        for source, prog, _notes in saved
    ]

    dest = output or scr_folder
    dest.mkdir(parents=True, exist_ok=True)
    main_csv = dest / "main.csv"
    legacy_encodings = _program_findings("main.csv", main_prog, main_notes)
    main_rungs, unreadable, unread_comments = _replace_unreadable(
        "main.csv", main_prog, main_notes, stop="end"
    )
    legacy_encodings.extend(unreadable)
    legacy_encodings.extend(
        _write_program(
            main_csv, "main.csv", main_prog, main_rungs, unreadable, index=index, stop="end"
        )
    )

    subroutine_csvs: list[Path] = []
    if sub_progs:
        sub_dir = dest / "subroutines"
        sub_dir.mkdir(exist_ok=True)
        used_stems: set[str] = set()
        for prog, notes in sub_progs:
            stem = _dedupe_filename_stem(program_stem(prog.name), used_stems)
            csv_path = sub_dir / f"{stem}.csv"
            file = f"subroutines/{stem}.csv"
            legacy_encodings.extend(_program_findings(file, prog, notes))
            # In a subroutine, an UNDECODED marker returns to the caller
            rungs, unreadable, left_out = _replace_unreadable(file, prog, notes, stop="return")
            legacy_encodings.extend(unreadable)
            unread_comments.extend(left_out)
            legacy_encodings.extend(
                _write_program(csv_path, file, prog, rungs, unreadable, index=index, stop="return")
            )
            subroutine_csvs.append(csv_path)

    write_legacy_encodings(dest, legacy_encodings)
    write_unread_comments(dest, unread_comments)
    total_rungs = sum(len(prog.rungs) for _source, prog, _notes in saved)

    return SaveResult(
        main_csv=main_csv,
        subroutine_csvs=subroutine_csvs,
        programs=infos,
        total_rungs=total_rungs,
        legacy_encodings=legacy_encodings,
        unread_comments=unread_comments,
    )


def _to_the_end(rung: Rung | None, notes: Sequence[Note]) -> bool:
    """Return True if a marker in *rung* or in *notes* also stands for every later rung."""
    markers = [af for af in rung.instructions if isinstance(af, Undecoded)] if rung else []
    markers += [
        note.warning.marker for note in notes if isinstance(note.warning, UndecodedRungWarning)
    ]
    return any(marker.to_the_end for marker in markers)


def _doubts(notes: Sequence[Note], program: str = "") -> list[str]:
    """Return a line for each of *notes* that is about a whole program."""
    lines = []
    for note in notes:
        if note.rule is Rule.PROGRAM:
            rung = "" if note.rung is None else f"rung {note.rung + 1}"
            where = " of ".join(part for part in (rung, program) if part)
            lines.append(f"{where}: {note.detail}" if where else note.detail)
    return lines


def _name_key(name: str) -> str:
    """Return the text that is equal for two names that CLICK holds as one subroutine name.

    CLICK ignores the case of A-Z, and only of A-Z.
    """
    return re.sub("[A-Z]", lambda match: match[0].lower(), name.strip())


def _refuse_missing_subroutines(
    main: Program, left_out: set[int], subroutines: Sequence[Program]
) -> None:
    """Raise ValueError if *main* calls a subroutine that is not in *subroutines*.

    The function skips each rung whose index, from 0, is in *left_out*. The copy lacks it.
    pyrung refuses such a Call too, but its message has the name that the copy uses. pyrung
    accepts such a Call in a subroutine, so this function does not look there.
    """
    known = {_name_key(prog.name) for prog in subroutines}
    for index, rung in enumerate(main.rungs):
        for af in () if index in left_out else rung.instructions:
            if isinstance(af, Call) and _name_key(str(af.subroutine)) not in known:
                raise ValueError(
                    f"Rung {index + 1} of {main.name} calls the subroutine {af.subroutine}, which "
                    "is not in the project. In CLICK, add that subroutine or delete the Call, "
                    "then save. Then export again."
                )


def _strip_refusal(error: Exception) -> str:
    """Return laddercodec's message for *error*, followed by what to do in CLICK.

    laddercodec refuses the name of a subroutine, or a rung that the CSV cannot hold.
    """
    return (
        f"{error}\n\nClickNick cannot write the copy. In CLICK, save the project under another "
        "name, so that your own project stays as it is. In that new project, change the "
        "subroutine name that the message gives, or delete the rung that it gives. Then save in "
        "CLICK and export again."
    )


def _write_stripped(folder: Path, project: Project) -> list[Note]:
    """Write *project* to *folder*, stripped. Return a note for each laddercodec warning."""
    try:
        with recording() as warned:
            write_bundle(folder, project, index=True, strip="mark")
    except OSError:
        raise
    except Exception as exc:
        raise ValueError(_strip_refusal(exc)) from exc
    return sort_warnings(warned, writing=True)


def _refused(notes: Sequence[Note]) -> list[int]:
    """Return the index of each rung that laddercodec could write but not strip."""
    # Of the warnings from a write, only the ones about such a rung have a text of their own
    return [
        note.rung
        for note in notes
        if isinstance(note.warning, UndecodedRungWarning)
        and note.warning.text is not None
        and note.rung is not None
    ]


def _refused_rungs(prog: Program, folder: Path) -> list[Note]:
    """Return the notes of a trial write of *prog*, about the rungs that cannot be stripped.

    laddercodec finds these rungs only as it writes. The trial holds *prog* alone, because the
    warning does not name its program. It goes to a temporary folder in *folder*.
    """
    if prog.prog_idx == 1:
        project = Project(main=prog, subroutines=[])
    else:
        # An error's message then names the subroutine
        project = Project(main=Program("Main Program", 1, []), subroutines=[prog])
    with tempfile.TemporaryDirectory(dir=folder) as trial:
        notes = _write_stripped(Path(trial), project)
    return [note for note in notes if _refused([note])]


@dataclass(frozen=True)
class _StrippedProgram:
    """A program for the copy, and what the copy lacks of it."""

    program: Program
    missing: list[MissingRung]
    # The index, from 0, of each rung that laddercodec still has to make a marker
    refused: list[int]


def _stripped_program(
    prog: Program, notes: Sequence[Note], folder: Path, *, stop: UndecodedStop
) -> _StrippedProgram:
    """Return *prog* with no rung comments, and the rungs that the copy lacks.

    The copy lacks a rung that ClickNick cannot read, and a rung that may hold private text that
    laddercodec cannot remove. Inside a For loop, and in place of a ``next()``, such a rung
    becomes an empty rung. Elsewhere it becomes a marker. ``write_bundle(strip="mark")`` makes
    the marker of a rung that it cannot strip, so that rung stays in the program here. It gives
    every other marker a fixed reason. *folder* must exist.
    """
    plain = dataclasses.replace(prog, rungs=[replace(rung, comment=None) for rung in prog.rungs])
    # Comments are removed, so a note about one does not matter. ``_doubts`` reports a note
    # about the whole program.
    about_rungs = [note for note in notes if note.rule is Rule.RUNG]
    # The file name goes only into the findings, which are not written
    rungs, found, _unread = _replace_unreadable("", plain, about_rungs, stop=stop)
    unread = {item.rung - 1 for item in found if item.rung is not None}
    refusals = _refused_rungs(dataclasses.replace(plain, rungs=rungs), folder)
    # A for() or next() that cannot be stripped opens or closes no loop, so find the loops again
    rungs, _found, _unread = _replace_unreadable("", plain, [*about_rungs, *refusals], stop=stop)
    markers = {index for index, rung in enumerate(rungs) if is_marker(rung)}
    refused = [index for index in _refused(refusals) if index in markers]
    for index in refused:
        # laddercodec's own marker names the instruction
        rungs[index] = plain.rungs[index]
    missing: list[MissingRung] = []
    for index in sorted(unread.union(_refused(refusals))):
        # Inside a For loop, the stand-in holds no marker. The decoded rung still does.
        own = [note for note in about_rungs if note.rung == index]
        ends = _to_the_end(plain.rungs[index], own)
        place = "marker" if index in markers else "empty"
        private = index not in unread
        missing.append(MissingRung(prog.name, prog.prog_idx, index + 1, ends, place, private))
    # A rung that laddercodec warned about, but that is not among the program's rungs
    noted = {note.rung for note in about_rungs if note.rung is not None}
    for index in sorted(noted - set(range(len(rungs)))):
        own = [note for note in about_rungs if note.rung == index]
        ends = _to_the_end(None, own)
        missing.append(MissingRung(prog.name, prog.prog_idx, index + 1, ends))
    missing.extend(
        MissingRung(prog.name, prog.prog_idx, None, _to_the_end(None, [note]))
        for note in about_rungs
        if note.rung is None
    )
    return _StrippedProgram(dataclasses.replace(plain, rungs=rungs), missing, refused)


def program_save_stripped(scr_folder: Path, output: Path) -> StrippedSave:
    """Decode all Scr*.tmp files into a CSV bundle with no comments and no subroutine names.

    The subroutines become Sub1, Sub2 and so on. ``write_bundle(strip="mark")`` decides what
    stays of the text inside an instruction, and which rungs it cannot strip. The copy lacks
    those rungs. LEGACY_ENCODINGS_FILE and UNREAD_COMMENTS_FILE name the programs, so this
    function writes neither.

    Raise what ``program_save`` raises for a folder with no program. Raise ValueError for a
    Call in the main program to a subroutine that is not there, and for an error that
    ``write_bundle`` raises. OSError is not changed.

    Warnings and error messages can hold private names. Call this inside ``silenced()``.
    """
    saved = _decode_programs(scr_folder)
    main_prog, main_notes = _main_program(scr_folder, saved)
    output.mkdir(parents=True, exist_ok=True)
    main = _stripped_program(main_prog, main_notes, output, stop="end")
    subroutines = [
        _stripped_program(prog, notes, output, stop="return")
        for _source, prog, notes in saved
        if prog.prog_idx > 1
    ]
    programs = [sub.program for sub in subroutines]
    names = tuple(prog.name for prog in programs)
    missing = [item for stripped in (main, *subroutines) for item in stripped.missing]
    _refuse_missing_subroutines(main.program, set(main.refused), programs)
    doubts = [line for _source, prog, notes in saved for line in _doubts(notes, prog.name)]
    written = _write_stripped(output, Project(main=main.program, subroutines=programs))
    doubts.extend(_doubts(written))
    expected = [index for stripped in (main, *subroutines) for index in stripped.refused]
    if [note.rung for note in written if note.rule is Rule.RUNG] != expected:
        # Either laddercodec wrote a marker for a rung that *missing* does not list, or it
        # wrote no marker for a rung that *expected* lists
        raise CsvWriteError(
            "laddercodec could not write one of the rungs. Please report this with "
            "Help > Report Issue."
        )
    lost = {(item.prog_idx, item.rung) for item in missing}
    older: list[str] = []
    for _source, prog, notes in saved:
        lines = [
            describe_legacy_encoding(item)
            for item in _program_findings("", prog, notes)
            if item.rung is None or (prog.prog_idx, item.rung) not in lost
        ]
        # Two programs can have the same name, so a line of one can equal a line of the other
        older.extend(dict.fromkeys(lines))
    return StrippedSave(tuple(missing), names, tuple(dict.fromkeys(doubts)), tuple(older))


def _encode_refusal(rungs: list[Rung], *, first_rung: int) -> ValueError | None:
    """Return the error to raise when laddercodec's ``encode()`` refuses *rungs*.

    The error names the first rung that ``encode()`` refuses when it encodes that rung alone,
    numbered from *first_rung*. laddercodec's own message names no rung, or names the rung's
    place in the list that it was given. A comment outside ASCII can make ``encode()`` refuse a
    rung, because CLICK stores each such character in 4 to 16 bytes of its 1400-byte limit. If
    ``encode()`` accepts each rung alone, return None.
    """
    for number, rung in enumerate(rungs, start=first_rung):
        try:
            with recording():
                encode(rung)
        except EncodeError as refused:
            return ValueError(f"Rung {number} cannot be copied into CLICK. {refused}")
    return None


def prepare_rungs_load(
    rungs: list[Rung],
    *,
    click_v4: bool,
    mdb_path: Path | None = None,
    show_nicknames: bool = False,
    first_rung: int = 1,
) -> PrepareResult:
    """Encode parsed rungs and provision every referenced MDB address.

    Raise NeedsClickV4Error, before touching the MDB, if the rungs need a newer CLICK than
    the target (*click_v4*). Raise UnreadableRungError for a stand-in rung, because pasting
    it would replace the rung in CLICK with an empty one. Also raise it for laddercodec's
    UNDECODED marker rung, because CLICK cannot hold the marker. Raise it for a comment that
    starts with laddercodec's ``UNDECODED comment:`` line, because a paste would put that
    line in CLICK in place of the comment. Raise ValueError if there are no rungs, because
    there is nothing to paste. Also raise ValueError if laddercodec cannot encode a rung,
    such as one whose comment is too long. The message names the rung.
    """
    if not rungs:
        raise ValueError("there are no rungs to copy")
    stand_ins = [number for number, rung in enumerate(rungs, start=first_rung) if is_stand_in(rung)]
    if stand_ins:
        numbers = ", ".join(str(number) for number in stand_ins)
        one = len(stand_ins) == 1
        if one:
            what = f"Rung {numbers} is an empty rung that stands in for a rung"
        else:
            what = f"Rungs {numbers} are empty rungs that stand in for rungs"
        paste = paste_again(one=one, own_copy=True, save=False)
        fix = f"Or fix {'it' if one else 'them'} in CLICK."
        raise UnreadableRungError(f"{what} ClickNick cannot read from CLICK. {paste} {fix}")
    marked = [
        (number, af)
        for number, rung in enumerate(rungs, start=first_rung)
        for af in rung.instructions
        if isinstance(af, Undecoded)
    ]
    if marked:
        numbers = ", ".join(str(number) for number, _af in marked)
        # The text does not offer to remove the marker. A paste of the program without the
        # rung would delete the rung in CLICK.
        one = len(marked) == 1
        if one:
            head = f"Rung {numbers} is an UNDECODED marker. CLICK cannot hold a marker."
            fix = "Write the rung's logic in place of its marker."
        else:
            head = f"Rungs {numbers} are UNDECODED markers. CLICK cannot hold a marker."
            fix = "Write each rung's logic in place of its marker."
        lines = [f"  rung {number}: {marker_detail(af)}" for number, af in marked]
        raise UnreadableRungError(
            "\n".join(
                [
                    head,
                    *lines,
                    f"{fix} {paste_again(one=one, lead='Or ')}",
                ]
            )
        )
    noted = [
        number
        for number, rung in enumerate(rungs, start=first_rung)
        if (rung.comment or "").startswith(_UNDECODED_COMMENT)
    ]
    if noted:
        numbers = ", ".join(str(number) for number in noted)
        if len(noted) == 1:
            head = f"Rung {numbers} has a comment that starts with laddercodec's"
        else:
            head = f"Rungs {numbers} have comments that start with laddercodec's"
        raise UnreadableRungError(
            f'{head} "{_UNDECODED_COMMENT.strip()}" line. laddercodec could not read the comment'
            " that CLICK held there. Delete that line, or put back the comment."
        )
    check_click_version(rungs, click_v4=click_v4, first_rung=first_rung)
    try:
        with recording() as found:
            payload = (
                encode(rungs, show_nicknames=show_nicknames)
                if len(rungs) > 1
                else encode(rungs[0], show_nicknames=show_nicknames)
            )
    except EncodeError as exc:
        refusal = _encode_refusal(rungs, first_rung=first_rung)
        if refusal is None:
            raise
        raise refusal from exc
    notes = [note for note in pass_on_legacy(sort_warnings(found)) if note.reported]
    if notes:
        lines = [
            f"  rung {note.rung + first_rung}: {note.detail}"
            if note.rung is not None
            else f"  {note.detail}"
            for note in notes
        ]
        raise UnreadableRungError(
            "ClickNick cannot copy these rungs into CLICK as they are:\n" + "\n".join(lines)
        )

    addresses = extract_addresses_from_rungs(rungs)
    addresses_inserted, resolved_mdb_path, mdb_error = _provision_mdb_addresses(
        addresses,
        mdb_path=mdb_path,
    )

    return PrepareResult(
        payload=payload,
        rung_count=len(rungs),
        addresses=addresses,
        addresses_inserted=addresses_inserted,
        mdb_path=resolved_mdb_path,
        mdb_error=mdb_error,
    )


def prepare_csv_load(
    csv_path: Path,
    *,
    click_v4: bool,
    mdb_path: Path | None = None,
    best_effort: bool = False,
    show_nicknames: bool = False,
) -> PrepareResult:
    """Encode a CSV file and provision MDB addresses.

    Does NOT copy to clipboard — the caller handles that so it can choose
    the owner HWND (GUI passes its tracked Click window, CLI auto-detects).
    """
    rungs = read_csv(csv_path, strict=not best_effort)
    return prepare_rungs_load(
        rungs,
        click_v4=click_v4,
        mdb_path=mdb_path,
        show_nicknames=show_nicknames,
    )


def prepare_bin_load(data: bytes, *, click_v4: bool, mdb_path: Path | None = None) -> PrepareResult:
    """Decode a binary payload and provision MDB addresses.

    Raise ValueError if laddercodec decodes a rung as an UNDECODED marker. Then the rung's
    operands are not known, and ClickNick cannot add them to the MDB. The payload is CLICK's
    own bytes, so every other warning from laddercodec is passed on, and the load goes on.
    """
    rungs, notes = _decode_clipboard(data)
    found = _clipboard_problems(rungs, [])
    if found:
        raise ValueError(found[0].strip().removeprefix("copied "))
    pass_on([note.warning for note in notes if note.rule is not Rule.WARN])
    check_click_version(rungs, click_v4=click_v4)
    addresses = extract_addresses_from_rungs(rungs)
    addresses_inserted, resolved_mdb_path, mdb_error = _provision_mdb_addresses(
        addresses,
        mdb_path=mdb_path,
    )

    return PrepareResult(
        payload=data,
        rung_count=len(rungs),
        addresses=addresses,
        addresses_inserted=addresses_inserted,
        mdb_path=resolved_mdb_path,
        mdb_error=mdb_error,
    )


def list_csv_folder(folder: Path) -> list[tuple[str, Path]]:
    """List CSV files in a folder for guided paste.

    Excludes ``nicknames.csv``.  ``subroutines/*.csv`` come first (sorted),
    then main-level CSVs such as ``main.csv`` (sorted), so the subroutines
    exist in CLICK before main's Call instructions are pasted.
    """
    items: list[tuple[str, Path]] = []
    sub_dir = folder / "subroutines"
    if sub_dir.is_dir():
        for p in sorted(sub_dir.glob("*.csv")):
            items.append((f"subroutines/{p.name}", p))
    for p in sorted(folder.glob("*.csv")):
        if p.name.lower() == "nicknames.csv":
            continue
        items.append((p.name, p))
    return items


def read_csv_comment(csv_path: Path) -> str:
    """Return the first ``# …`` comment line from a CSV, or ``''``."""
    try:
        with open(csv_path, encoding="utf-8") as f:
            first_line = f.readline().strip()
            if first_line.startswith("#"):
                return first_line.lstrip("#").strip()
    except OSError:
        pass
    return ""


def count_csv_rungs(csv_path: Path) -> int:
    """Count the rungs in a ladder CSV, or return 0 if it cannot be opened.

    For a CSV that laddercodec cannot read, count the rows that start a rung.
    """
    try:
        return len(read_csv(csv_path, strict=False))
    except Exception:
        pass
    try:
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = csv.reader(handle)
            return sum(1 for row in rows if row and _RUNG_MARKER_RE.fullmatch(row[0].strip()))
    except (OSError, UnicodeDecodeError, csv.Error):
        return 0


def list_program_bundle(folder: Path) -> list[tuple[str, Path]]:
    """List CSV items in a program bundle (subroutines first, then main).

    Raises FileNotFoundError if main.csv is missing.
    """
    main_csv = folder / "main.csv"
    if not main_csv.exists():
        raise FileNotFoundError(f"{folder} is missing required main.csv")

    items: list[tuple[str, Path]] = []
    sub_dir = folder / "subroutines"
    if sub_dir.is_dir():
        for p in sorted(sub_dir.glob("*.csv")):
            items.append((p.stem, p))
    items.append(("Main Program", main_csv))
    return items
