"""Static program analysis via pyrung's dependency graph.

This module is pure Python and does not use tkinter. It builds pyrung's DataView of the
program in the Scr*.tmp files of the connected CLICK project. Its queries about tag roles and dependencies
return sets of addr_keys, and the address editor filters its rows by those sets.
"""

from __future__ import annotations

import csv
import enum
import json
import os
import shutil
import tempfile
import threading
import traceback
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from pyclickplc.addresses import (
    get_addr_key,
    iter_address_slots,
    normalize_address,
    parse_address,
)
from pyrung.click import OldCommentFormError, SystemNicknameRepair, SystemNicknameRepairRequired

from ..utils.click_temp import scr_files
from .project_workspace import (
    PYRUNG_EXPORT_NAME,
    WorkspaceMissingError,
    check_workspace_exists,
    write_export_stamp,
)
from .pyrung_pin import pin_workspace_pyrung
from .workspace_guide import (
    BUILD_FAILED_FILE,
    GUIDE_FILES,
    WorkspaceKind,
    allow_clicknick_cli,
    build_failed_text,
    write_guides,
)

if TYPE_CHECKING:
    from pyclickplc import UnknownModule
    from pyrung import DataView, Program
    from pyrung.validation import ValidationReport

    from ..models.address_row import AddressRow
    from .program_check_selection import ProgramCheckSelection


def _is_old_comment_form(exc: BaseException) -> bool:
    """Return True if *exc*, or an error it wraps, is pyrung rejecting an old annotation form."""
    seen: set[int] = set()
    pending: list[BaseException] = [exc]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, OldCommentFormError):
            return True
        if getattr(current, "code", None) == OldCommentFormError.code:
            return True
        # ``raise X from Y`` inside an ``except`` sets both links, so follow each one.
        pending += [link for link in (current.__cause__, current.__context__) if link is not None]
    return False


class AnalysisStatus(enum.Enum):
    """Lifecycle of the pyrung conversion.

    Views poll this instead of only ``is_available``, which cannot tell
    "still building" apart from "failed and never coming".
    """

    IDLE = "idle"
    BUILDING = "building"
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True)
class ProgramStop:
    """A CLICK rung where the built program stops, because pyrung holds a marker in its place.

    The marker is ``undecoded()`` when ClickNick could not read the rung from CLICK. It is
    ``as_drawn()`` when CLICK's Syntax Check refuses the rung. pyrung leaves every rung after
    the marker out of the program, in the same main program or subroutine. So each view of
    the program stops at this rung.
    """

    #: CLICK's name for the program: "Main Program", or the subroutine's name
    program: str
    #: CLICK's number for the rung, from 1, or None if ClickNick could not find the rung
    rung: int | None
    #: Why CLICK's Syntax Check refuses the rung, in pyrung's words. None for ``undecoded()``.
    refusal: str | None = None
    #: CLICK's error for the refusal, such as "C0001", or None if pyrung has none
    click_id: str | None = None

    def __str__(self) -> str:
        if self.rung is None:
            return f"a rung of {self.program}"
        return f"rung {self.rung} of {self.program}"

    @property
    def refused(self) -> bool:
        """True if CLICK's Syntax Check refuses the rung, so the marker is ``as_drawn()``."""
        return self.refusal is not None

    def refusal_sentence(self) -> str:
        """Return the sentence that says why CLICK refuses the rung, with CLICK's error.

        Call it only for a stop that is :attr:`refused`.
        """
        reason = (self.refusal or "").rstrip().rstrip(".")
        error = f" ({self.click_id})" if self.click_id else ""
        return f"CLICK's Syntax Check refuses {self}: {reason}{error}."


def _program_name(subroutine: str | None) -> str:
    """Return CLICK's name for the program that pyrung names *subroutine*, None for main."""
    return "Main Program" if subroutine is None else subroutine


def undecoded_rungs_in(program: Program) -> tuple[ProgramStop, ...]:
    """Return the CLICK rungs that pyrung's ``undecoded()`` markers in *program* stand in for."""
    from pyrung.click import undecoded_rungs

    return tuple(
        ProgramStop(_program_name(subroutine), marker.rung + 1)
        for subroutine, _index, marker in undecoded_rungs(program)
    )


def program_stops_in(program: Program, csv_dir: Path | None) -> tuple[ProgramStop, ...]:
    """Return the CLICK rungs where *program* stops: the main program first, then each subroutine.

    A stop is a rung that pyrung's ``undecoded()`` or ``as_drawn()`` marker stands in for. An
    ``undecoded()`` marker records CLICK's rung number. An ``as_drawn()`` marker does not. Its
    number is the place of the same rows in *csv_dir*, the CSVs that the build read from
    CLICK (``click_rung_number``). pyrung's own rung number can differ, because pyrung splits
    a CLICK rung that holds several wires into several rungs.
    """
    from pyrung.click import as_drawn_rungs, undecoded_rungs

    found: list[tuple[str | None, ProgramStop]] = [
        (subroutine, ProgramStop(_program_name(subroutine), marker.rung + 1))
        for subroutine, _index, marker in undecoded_rungs(program)
    ]
    for subroutine, _index, marker in as_drawn_rungs(program):
        number = None if csv_dir is None else click_rung_number(csv_dir, subroutine, marker.rows)
        stop = ProgramStop(
            _program_name(subroutine),
            number,
            marker.refusal.message,
            marker.refusal.click_id,
        )
        found.append((subroutine, stop))
    # pyrung lists the main program first, then the subroutines in sorted order. A marker ends
    # its scope, so each scope has one marker at most.
    found.sort(key=lambda item: (item[0] is not None, item[0] or ""))
    return tuple(stop for _subroutine, stop in found)


def _row_key(row: Sequence[str]) -> tuple[str, ...]:
    """Return *row* of a ladder CSV in a form that two writers of the same row agree on.

    A comment row keeps its cells without the blank cells at its end. A data row keeps
    whether it starts a rung and its 32 cells, the blank cells at the end included. A rung's
    first cell can be ``R`` or a numbered form such as ``R12``.
    """
    cells = list(row)
    if cells and cells[0] == "#":
        while len(cells) > 2 and cells[-1] == "":
            cells.pop()
        return tuple(cells)
    cells += [""] * (33 - len(cells))
    start = "R" if cells[0].strip().startswith("R") else ""
    return (start, *cells[1:33])


def _csv_rungs(path: Path) -> list[tuple[tuple[str, ...], ...]]:
    """Return the rows of each rung in the ladder CSV at *path*, its comment rows first.

    The rows before the header row are not part of a rung.
    """
    rungs: list[list[tuple[str, ...]]] = []
    comments: list[tuple[str, ...]] = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        for row in reader:
            if row and row[0] == "marker":
                break
        for row in reader:
            if not row:
                continue
            key = _row_key(row)
            if key[0] == "#":
                comments.append(key)
            elif key[0] == "R":
                rungs.append([*comments, key])
                comments = []
            elif rungs:
                rungs[-1].append(key)
    return [tuple(rung) for rung in rungs]


def click_rung_number(
    csv_dir: Path, subroutine: str | None, rows: Iterable[Sequence[str]]
) -> int | None:
    """Return CLICK's number, from 1, of the rung that *rows* hold, in the program *subroutine*.

    *subroutine* is pyrung's name for the subroutine, or None for the main program. *csv_dir*
    holds the CSVs that ``program_save`` wrote from CLICK's files. The number is that of the
    first rung of the program's CSV with the same rows. Return None if the folder has no CSV
    for the program, or no rung with those rows.
    """
    from ..ladder.program import program_stem

    if subroutine is None:
        paths = [csv_dir / "main.csv"]
    else:
        stem = program_stem(subroutine).casefold()
        folder = csv_dir / "subroutines"
        paths = sorted(folder.glob("*.csv")) if folder.is_dir() else []
        paths = [path for path in paths if path.stem.casefold() == stem]
    wanted = tuple(_row_key(row) for row in rows)
    for path in paths:
        try:
            rungs = _csv_rungs(path)
        except (OSError, UnicodeError, csv.Error):
            continue
        for number, rung in enumerate(rungs, 1):
            if rung == wanted:
                return number
    return None


def _listed(items: Sequence[object]) -> str:
    """Return *items* as text: "A", "A and B", or "A, B and C"."""
    names = [str(item) for item in items]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def stop_reasons(stops: Sequence[ProgramStop]) -> str:
    """Return the sentences that name each rung in *stops* and say why the program stops there."""
    unread = [stop for stop in stops if not stop.refused]
    sentences = [f"ClickNick could not read {_listed(unread)}."] if unread else []
    sentences += [stop.refusal_sentence() for stop in stops if stop.refused]
    return " ".join(sentences)


def stop_fixes(stops: Sequence[ProgramStop], lead: str) -> str:
    """Return the sentences that tell the user how to fix each rung in *stops* in CLICK.

    *lead* starts the first sentence, such as ``"To include the rest, "``. A rung that
    ClickNick could not read needs a paste in CLICK. A rung that CLICK refuses needs a new
    drawing in CLICK. When *stops* holds both kinds, each fix names the rungs that it is for,
    because "that rung" would no longer say which one.
    """
    from ..ladder.program import paste_again

    unread = [stop for stop in stops if not stop.refused]
    refused = [stop for stop in stops if stop.refused]
    if not refused:
        return paste_again(one=len(unread) == 1, lead=lead)
    if not unread:
        which = "that rung" if len(refused) == 1 else "each of those rungs"
        text = f"{lead}redraw {which} in CLICK until its Syntax Check passes. Then save."
        return text[0].upper() + text[1:]
    if len(unread) == 1:
        text = (
            f"{lead}click the number of {unread[0]} in CLICK to select the rung. "
            "Then paste the rung again."
        )
        paste = text[0].upper() + text[1:]
    else:
        paste = paste_again(one=False, lead=lead, save=False)
    check = "its Syntax Check" if len(refused) == 1 else "the Syntax Check"
    return f"{paste} Redraw {_listed(refused)} in CLICK until {check} passes. Then save."


def filter_stop_notice(rungs: Sequence[ProgramStop]) -> str:
    """Return the notice for a filter that reads the program, or "" if *rungs* is empty.

    The Address Editor shows it beside the results of ``input:``, ``upstream:`` and the other
    filters that read the built program.
    """
    if not rungs:
        return ""
    one = len(rungs) == 1
    return (
        f"{stop_reasons(rungs)} "
        f"This filter covers only the rungs before {'it' if one else 'each one'}. "
        + stop_fixes(rungs, "To include the rest, ")
    )


@dataclass(frozen=True)
class ValidationRun:
    """The findings of one Check Program run, with the rungs that stop the checks.

    Both come from the same analysis result, so the rungs always describe the program that
    *report* checked.
    """

    report: ValidationReport
    #: The CLICK rungs where the checked program stops (``program_stops_in``)
    stops: tuple[ProgramStop, ...]


def simulation_stop_notice(rungs: Sequence[ProgramStop]) -> str:
    """Return the Simulator's notice for a program that stops at *rungs*.

    Return "" if *rungs* is empty. pyrung leaves the rungs after each marker out of the
    program. The simulation never runs them. The panel lays out the points that the latest
    build of CLICK's save uses (``known_tag_names()``), and that build leaves out the rungs
    after its own markers. Until the next write, the build can differ from the program that
    runs. So the text says only that the panel can leave out a point that only those rungs
    use.

    The text says that the PLC runs the rungs after a rung that ClickNick could not read. It
    says nothing about the PLC when any rung in *rungs* is one that CLICK's Syntax Check
    refuses. CLICK does not write a project with such a rung to the PLC, so the PLC runs
    none of this project's rungs. It runs the program that CLICK wrote to it before.
    """
    if not rungs:
        return ""
    one = len(rungs) == 1
    plc = "" if any(stop.refused for stop in rungs) else "The PLC runs them. "
    return (
        f"{stop_reasons(rungs)} The simulation does not run the rungs after "
        f"{'it in that program' if one else 'each one in its program'}. {plc}"
        "If only those rungs use an X or Y point, the panel can leave it out. "
        + stop_fixes(rungs, "To simulate the rest, ")
    )


def export_stop_refusal(rungs: Sequence[ProgramStop]) -> str:
    """Return why the workspace cannot be exported while its source holds *rungs* as markers.

    *rungs* are the rungs that ``undecoded()`` stands in for. CLICK cannot take that marker,
    so pyrung's export refuses it. pyrung's own text suggests removing the rung. The text
    here does not, because Review Changes would then paste the program without that rung and
    delete it in CLICK. pyrung's export writes an ``as_drawn()`` rung back as CLICK drew it,
    so no such rung is in *rungs*.
    """
    from ..ladder.program import paste_again

    one = len(rungs) == 1
    return (
        "ClickNick cannot export the workspace. Its src/plc holds undecoded() in place of "
        f"{_listed(rungs)}, because ClickNick could not read "
        f"{'that rung' if one else 'those rungs'} from CLICK. CLICK has no instruction for "
        "undecoded(). "
        + (
            "In src/plc, write the rung's logic in place of the call. "
            if one
            else "In src/plc, write each rung's logic in place of its call. "
        )
        + paste_again(one=one, lead="Or ")
    )


@dataclass
class AnalysisResult:
    """Cached analysis output."""

    dataview: DataView
    program: Program
    tag_to_addr_key: dict[str, int] = field(default_factory=dict)
    addr_key_to_tag: dict[int, str] = field(default_factory=dict)
    role_cache: dict[str, set[int]] = field(default_factory=dict)
    project_dir: Path | None = None
    #: A message for the user about what the build could not read, or None.
    warning: str | None = None
    #: The CLICK rungs where the program stops (``program_stops_in``)
    stops: tuple[ProgramStop, ...] = ()
    #: pyrung's undecoded_notice() for the program: a line for each undecoded() or as_drawn()
    #: marker, or ""
    undecoded_notice: str = ""


def _read_nickname_rows(db_path: Path) -> dict[int, AddressRow]:
    """Read the saved CLICK nicknames once per build.

    The generated code, the persisted project and the tag map all come from
    this one snapshot, so tag names always match the code that uses them.
    """
    from ..utils.mdb_operations import MdbConnection, load_all_addresses

    with MdbConnection(str(db_path)) as conn:
        return load_all_addresses(conn)


def check_cp1252(rows: Iterable[AddressRow]) -> None:
    """If a row has a character that CLICK cannot hold, raise ``ValueError``.

    The message lists at most ``_CP1252_LISTED`` such rows and ends with where to change them.
    """
    from ..models.validation import cp1252_problems

    problems = cp1252_problems(rows)
    if problems:
        shown = problems[:_CP1252_LISTED]
        if len(problems) > len(shown):
            shown.append(f"and {len(problems) - len(shown)} more.")
        raise ValueError(
            "\n".join(shown) + "\nChange the characters in the Address Editor and Sync."
        )


def _write_nicknames_csv(csv_dir: Path, nickname_rows: Mapping[int, AddressRow]) -> Path:
    """Write the nickname snapshot to csv_dir/nicknames.csv in cp1252, for pyrung."""
    from ..data.data_source import CsvDataSource

    check_cp1252(nickname_rows.values())
    nick_dest = csv_dir / "nicknames.csv"
    # pyclickplc's format_csv refuses a character that CLICK cannot hold. The check above
    # names every such row first. format_csv also refuses a Text initial value that is a
    # line feed, a carriage return or 1Ah, and names the address. The Address Editor shows
    # an error for each of these values, so Sync never writes one.
    CsvDataSource(str(nick_dest)).write_rows(list(nickname_rows.values()))
    return nick_dest


def _channel_inputs(scr_folder: Path) -> frozenset[str]:
    """Return the addresses assigned to the analog inputs of the installed CLICK hardware.

    Read them from the Project.ini in *scr_folder*, beside the saved ladder files. Return an
    empty set if there is no Project.ini.
    """
    from pyclickplc.project import read_channel_parameters

    try:
        return read_channel_parameters(scr_folder / "Project.ini").inputs
    except FileNotFoundError:
        return frozenset()


def _unknown_modules(scr_folder: Path) -> tuple[UnknownModule, ...]:
    """Return the modules in *scr_folder*'s Project.ini that pyclickplc does not know.

    Return an empty tuple if there is no Project.ini.
    """
    from pyclickplc import read_modules

    try:
        return read_modules(scr_folder / "Project.ini").unknown
    except FileNotFoundError:
        return ()


def _read_channel_inputs(
    scr_folder: Path, on_warning: Callable[[str], None] | None
) -> frozenset[str]:
    """Return the analog inputs in *scr_folder*'s Project.ini, or none if pyclickplc rejects it.

    pyclickplc raises ``ValueError`` for a malformed file. The ladder does not depend on the
    answer, so the build goes on without analog inputs and calls *on_warning* with what the
    user needs to know. pyclickplc skips a module that it does not know. The build then goes
    on with the analog inputs of the other modules, and also calls *on_warning*. ``OSError``
    is not caught. The build fails, because a file that exists and cannot be read may be
    readable on a later try. A later build retries: the next save in CLICK, Reload from
    CLICK, or Retry in the Simulator.
    """
    from .sim_hardware import unknown_modules_text

    try:
        inputs = _channel_inputs(scr_folder)
        unknown = _unknown_modules(scr_folder)
    except ValueError as exc:
        if on_warning is not None:
            on_warning(
                f"ClickNick could not read the hardware configuration in CLICK's Project.ini: "
                f"{exc}. ClickNick does not know which addresses are analog inputs. If you turn "
                "on the check Comparison Operand Has No Ladder Writer, Check Program reports "
                "an analog input that a comparison reads as a value that nothing writes."
            )
        return frozenset()
    if unknown and on_warning is not None:
        on_warning(f"{unknown_modules_text(unknown)} {_unknown_modules_effect(unknown)}")
    return inputs


def _unknown_modules_effect(unknown: Sequence[UnknownModule]) -> str:
    """Return what the build does without the analog inputs of the modules in *unknown*."""
    check = "If you turn on the check Comparison Operand Has No Ladder Writer, Check Program"
    if any(module.location == "cpu" for module in unknown):
        # pyclickplc reads no option slot of an unknown CPU.
        return (
            "ClickNick reads the analog inputs of only the expansion modules that it knows. "
            f"{check} may report the analog inputs of the CPU, its option slots and the modules "
            "that ClickNick does not know as values that nothing writes."
        )
    those, assign = ("that module", "assigns") if len(unknown) == 1 else ("those modules", "assign")
    return (
        f"ClickNick does not know which addresses {those} {assign} to analog inputs. The build "
        f"goes on with the analog inputs of the other modules. {check} reports an analog input "
        f"of {those} that a comparison reads as a value that nothing writes."
    )


#: File in a workspace's csv/ that lists the analog input channels it was generated with.
ANALOG_INPUTS_FILENAME = "analog_inputs.json"


def _write_analog_inputs(csv_dir: Path, inputs: frozenset[str]) -> None:
    text = json.dumps(sorted(inputs)) + "\n"
    (csv_dir / ANALOG_INPUTS_FILENAME).write_text(text, encoding="utf-8")


def read_analog_inputs(csv_dir: Path) -> frozenset[str]:
    """Return the analog input channels that the workspace holding *csv_dir* was generated with.

    pyrung marks them ``external``. Regenerating the workspace's code needs the same set.
    """
    path = csv_dir / ANALOG_INPUTS_FILENAME
    try:
        inputs = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(
            "The workspace has no record of its analog inputs. Use Workspace > Reload from "
            "CLICK to rebuild it."
        ) from None
    if not isinstance(inputs, list) or not all(isinstance(item, str) for item in inputs):
        raise ValueError(f"{path} does not hold a list of addresses")
    return frozenset(inputs)


_TagMaps = tuple[dict[str, int], dict[int, str]]


def _build_tag_addr_key_map(nickname_csv: Path | None) -> _TagMaps:
    """Return the tag_name -> addr_key map and the addr_key -> tag_name map of every address.

    ``tag_names`` gets the names by asking pyrung to read *nickname_csv*. That file is the
    nicknames.csv of the snapshot that the code was generated from. The names therefore match
    the code, whichever version of pyrung is installed. An SC or SD address with a system tag
    has that tag's name, such as ``rtc.month`` for SD21. Any other address with no nickname is
    named by its display address (e.g. "X001").
    """
    from .tag_names import tag_names

    keys = (get_addr_key(memory_type, address) for memory_type, address in iter_address_slots())
    key_to_tag = tag_names(nickname_csv, keys)
    tag_to_key = {tag: addr_key for addr_key, tag in key_to_tag.items()}
    return tag_to_key, key_to_tag


# The build error lists this many addresses that CLICK cannot hold a character of, and counts the rest
_CP1252_LISTED = 10

_GENERATED_DIR_NAMES = {"src", "csv", "csv_output"}
_GENERATED_FILE_NAMES = {
    "nicknames.csv",
    # pyrung's export of the code as it generated it. project_to_csv.py and tag apply compare
    # the code with this file, so it must come from the same build as src/plc.
    PYRUNG_EXPORT_NAME,
    "project_to_csv.py",
    "run.py",
    # pyrung's guidance and ClickNick's, rewritten with the program on every save.
    "AGENTS.pyrung.md",
    "README.pyrung.md",
    *GUIDE_FILES,
}
#: The files that belong with the build's src/plc. project_to_csv.py reads both, and tag apply
#: diffs the code with ``nicknames.pyrung.csv``.
_PAIRED_WITH_SOURCE = ("nicknames.csv", PYRUNG_EXPORT_NAME)


def _read_if_present(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _put_back(path: Path, content: bytes | None) -> None:
    """Give *path* the *content* that ``_read_if_present`` read, or remove it if it had none."""
    try:
        if content is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(content)
    except OSError:
        pass  # The error that stopped the publish is the one to report


#: The user's own files that pyrung seeds. In a file that is already there, pyrung rewrites
#: only the line that holds its marker, so the build copies the workspace's files in first
#: (``_stage_user_seeds``).
_USER_SEEDS = ("AGENTS.md", "README.md", "CLAUDE.md")
#: An older pyrung wrote all of the text in AGENTS.md or README.md, and such a file contains
#: this marker. It has no marked line, so pyrung would leave its old text in place.
_OLD_GUIDANCE_MARKER = "<!-- pyrung:workspace-lifecycle:start -->"
_EXPORT_IGNORE = shutil.ignore_patterns(".venv", "__pycache__", "*.pyc")


def _clean_generated(persist_dir: Path, *, keep: frozenset[str] = frozenset()) -> None:
    """Remove the folders and files that ClickNick generates from *persist_dir*.

    Leave those named in *keep*.
    """
    for child in persist_dir.iterdir():
        managed = child.name in _GENERATED_DIR_NAMES or child.name in _GENERATED_FILE_NAMES
        if not managed or child.name in keep:
            continue
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)


def _copy_missing(source: Path, destination: Path) -> None:
    """Copy *source*, a file or a folder, to *destination* in the workspace.

    Do not replace a file that is already there.
    """
    if source.is_dir():
        for child in source.rglob("*"):
            relative = child.relative_to(source)
            target = destination / relative
            if child.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            elif not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(child, target)
    elif not destination.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)


def _written_whole_by_old_pyrung(raw: bytes) -> bool:
    """Return True if *raw* is an AGENTS.md or README.md that an older pyrung wrote in full."""
    return _OLD_GUIDANCE_MARKER.encode("utf-8") in raw


def _stage_user_seeds(persist_dir: Path, staged_dir: Path) -> dict[str, bytes]:
    """Copy the workspace's AGENTS.md, README.md and CLAUDE.md into *staged_dir*, unchanged.

    pyrung then finds each file there and rewrites only its marked line. Return the bytes
    of each file that was copied, so that the publish step can tell whether the user changed
    the file during the build.

    A file that an older pyrung wrote in full is not copied. pyrung then writes a fresh seed,
    and the publish step moves the old file aside. A file that cannot be read is not copied
    either, and the build leaves it as it is.
    """
    copied: dict[str, bytes] = {}
    for name in _USER_SEEDS:
        try:
            raw = (persist_dir / name).read_bytes()
        except OSError:
            continue
        if _written_whole_by_old_pyrung(raw):
            continue
        (staged_dir / name).write_bytes(raw)
        copied[name] = raw
    return copied


def _publish_user_seed(staged: Path, destination: Path, copied: bytes | None) -> None:
    """Copy the seed file *staged* to *destination* in the workspace, if that is safe.

    *copied* holds the bytes that ``_stage_user_seeds`` copied from *destination*, or None.

    - If the workspace has no such file, copy it.
    - If the file was copied in, write pyrung's version only if the user has not changed the
      file since. Otherwise the next build updates it.
    - If an older pyrung wrote the whole file, rename it to ``*.previous.md`` and write
      pyrung's fresh seed in its place. Its text is all out-of-date guidance.

    Leave the file alone in every other case, and when it cannot be read or replaced.
    """
    try:
        if not destination.exists():
            shutil.copy2(staged, destination)
            return
        current = destination.read_bytes()
        if copied is not None:
            if current == copied and staged.read_bytes() != copied:
                staging = destination.with_name(f"{destination.name}.clicknick-guidance")
                try:
                    shutil.copy2(staged, staging)
                    staging.replace(destination)
                finally:
                    staging.unlink(missing_ok=True)
        elif _written_whole_by_old_pyrung(current):
            destination.replace(destination.with_name(f"{destination.stem}.previous.md"))
            shutil.copy2(staged, destination)
    except OSError:
        pass


def build_error_text(exc: BaseException) -> str:
    """Return the text that the Workspace group and the commands show for a failed build.

    A WorkspaceMissingError already says what happened and what to do, so its text shows
    alone. Every other error shows its class name first.
    """
    if isinstance(exc, WorkspaceMissingError):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


def _publish_generated_project(
    staged_dir: Path,
    persist_dir: Path,
    user_seeds: Mapping[str, bytes] | None = None,
    *,
    on_warning: Callable[[str], None] | None = None,
    paired: bool = False,
    on_published: Callable[[], None] | None = None,
    replace_edits: bool = False,
) -> None:
    """Copy a fully generated project from *staged_dir* into the workspace *persist_dir*.

    If the user edited the workspace's src/plc and the staged src/plc is the same as the last
    generation, leave src/plc, ``nicknames.pyrung.csv`` and csv_output/ as they are and take
    no backup. CLICK's program and nicknames have then not changed since that generation.
    Copy everything else. If *replace_edits* is True, as for Reload from CLICK,
    replace the edits anyway.

    If the edits are to be replaced, back them up first so that they are not lost. Wait for
    any backup or restore of the workspace that is under way. Hold the workspace's lock from
    that backup until the new source is recorded as generated.

    *user_seeds* is what ``_stage_user_seeds`` returned (``_publish_user_seed``).

    If *paired* is True, *persist_dir* is the paired workspace. The function then never
    makes the folder. Under the lock, it raises WorkspaceMissingError and writes nothing if
    the folder has no ``.clicknick.toml``. Otherwise it makes the folder if it is not there.

    Right after the generation record, still under the lock, call *on_published*. The
    workspace then holds this build, even if a later step fails. Then delete
    ``BUILD_FAILED_FILE``. If that fails, call *on_warning* with the reason.

    Then set the pyrung entry in the workspace's pyproject.toml to
    the pyrung that ClickNick runs (``pin_workspace_pyrung``). If the new source is not
    published, the pin stays as it was. If the pin fails, call *on_warning* with the reason.
    """
    user_seeds = user_seeds or {}
    from .project_workspace import (
        _replace_tree,
        _replace_trees,
        backup_modified_plc_source,
        is_last_generation,
        plc_source_dir,
        plc_source_is_modified,
        record_generated_plc_source,
        workspace_writing,
    )

    staged_source = plc_source_dir(staged_dir)
    if not staged_source.is_dir():
        raise ValueError(f"staged generated source directory not found: {staged_source}")

    if not paired:
        persist_dir.mkdir(parents=True, exist_ok=True)
    with workspace_writing(persist_dir, wait=True):
        if paired:
            check_workspace_exists(persist_dir)
        keep_edits = (
            not replace_edits
            and plc_source_is_modified(persist_dir)
            and is_last_generation(persist_dir, staged_source)
        )
        if not keep_edits:
            backup_modified_plc_source(persist_dir)

        # Copy the support files first. Replace csv/ and src/plc last, and together, so that a
        # failure such as a file open in Excel never leaves csv/ from one save beside src/plc
        # from another. The generation record is written only after both are replaced.
        # nicknames.csv and nicknames.pyrung.csv belong with src/plc, so they go back to the
        # earlier build's if the replace fails.
        earlier = {name: _read_if_present(persist_dir / name) for name in _PAIRED_WITH_SOURCE}
        try:
            for child in staged_dir.iterdir():
                if child.name in {"src", "csv"}:
                    continue
                destination = persist_dir / child.name
                if keep_edits and child.name == PYRUNG_EXPORT_NAME:
                    # The kept src/plc names its own export in its stamp. After a restore,
                    # that export is from an older build than this one.
                    continue
                if child.name in _GENERATED_DIR_NAMES:
                    _replace_tree(child, destination)
                elif child.name in _GENERATED_FILE_NAMES:
                    shutil.copy2(child, destination)
                elif child.name in _USER_SEEDS:
                    _publish_user_seed(child, destination, user_seeds.get(child.name))
                else:
                    _copy_missing(child, destination)
            # Remove outputs that this generation does not write, such as csv_output/. Kept
            # edits keep their export in csv_output/, because CLICK's program is the same.
            keep = {child.name for child in staged_dir.iterdir()}
            if keep_edits:
                keep.add("csv_output")
            _clean_generated(persist_dir, keep=frozenset(keep))

            pairs = [] if keep_edits else [(staged_source, plc_source_dir(persist_dir))]
            if (staged_dir / "csv").is_dir():
                pairs.insert(0, (staged_dir / "csv", persist_dir / "csv"))
            _replace_trees(pairs)
        except BaseException:
            for name, content in earlier.items():
                _put_back(persist_dir / name, content)
            raise
        if not keep_edits:
            # Kept edits are not generated source. The record already matches the src/plc
            # that this build generated.
            record_generated_plc_source(persist_dir)
        if on_published is not None:
            on_published()
        # src/plc and csv/ are from this save, so delete the note that calls them older.
        try:
            (persist_dir / BUILD_FAILED_FILE).unlink(missing_ok=True)
        except OSError as exc:
            if on_warning is not None:
                on_warning(
                    f"ClickNick could not delete {BUILD_FAILED_FILE} from the workspace: {exc}. "
                    "src/plc and csv/ are from the latest build, so delete the file."
                )
        pin_workspace_pyrung(persist_dir, on_warning)


def _record_build_failure(
    persist_dir: Path,
    error: str,
    *,
    paired: bool,
    still_ours: Callable[[], bool],
    wait: bool,
) -> bool:
    """Write ``BUILD_FAILED_FILE`` with *error* at the root of the workspace *persist_dir*.

    Return True if the file was written. A build calls this when it failed before it replaced
    ``src/plc`` and ``csv/``, and ``mark_failed`` when a request failed before its build
    started. Write nothing if the workspace has no ``src/plc``, because then no earlier build
    is there to warn about. Take the workspace's lock. If *wait* is True, wait for it, as the
    build's own publish step does. Otherwise write nothing if a backup or restore holds it,
    so that the Tk thread never waits. Under the lock, write nothing if *still_ours* returns
    False. It returns False after ``invalidate()``, as when the project pairs another
    workspace or the session closes. If *paired* is True, also write nothing if the folder
    has no ``.clicknick.toml`` (``check_workspace_exists``). The build has already failed,
    so an error here is only printed.
    """
    from .project_workspace import WorkspaceBusyError, plc_source_dir, workspace_writing

    if not plc_source_dir(persist_dir).is_dir():
        return False
    try:
        with workspace_writing(persist_dir, wait=wait):
            if paired:
                check_workspace_exists(persist_dir)
            if not plc_source_dir(persist_dir).is_dir() or not still_ours():
                return False
            (persist_dir / BUILD_FAILED_FILE).write_text(build_failed_text(error), encoding="utf-8")
            return True
    except (WorkspaceMissingError, WorkspaceBusyError):
        return False
    except OSError:
        traceback.print_exc()
        return False


class ScrFilesMissingError(FileNotFoundError):
    """Raised when a Scr*.tmp file disappears before the build has read it."""


def _missing_files_error(scr_folder: Path, missing: Iterable[str]) -> ScrFilesMissingError:
    """Return the error for a read of *scr_folder* that lacks the files in *missing*."""
    first, *others = sorted(missing, key=str.casefold)
    if others:
        first += f" and {len(others)} more file{'' if len(others) == 1 else 's'}"
    return ScrFilesMissingError(
        f"{first} disappeared from {scr_folder} while ClickNick was reading CLICK's program, "
        "so ClickNick did not update the workspace. ClickNick builds again after CLICK's next "
        "save."
    )


def _read_program(scr_folder: Path, csv_dir: Path) -> None:
    """Write the program in *scr_folder* to *csv_dir* as CSVs.

    Raise ScrFilesMissingError if a Scr*.tmp file disappears before it is read. Without its
    subroutine, the program could still convert.
    """
    from ..ladder.program import program_save

    listed = {path.name for path in scr_files(scr_folder)}
    try:
        result = program_save(scr_folder, csv_dir, index=True)
    except FileNotFoundError as exc:
        if exc.filename is None:
            # program_save found no Scr*.tmp file at all
            if not listed:
                raise ScrFilesMissingError(*exc.args) from exc
            raise _missing_files_error(scr_folder, listed) from exc
        lost = Path(exc.filename)
        if lost.parent == scr_folder:
            raise _missing_files_error(scr_folder, {lost.name}) from exc
        raise
    if listed:
        missing = listed - {program.source for program in result.programs}
        if missing:
            raise _missing_files_error(scr_folder, missing)


@contextmanager
def _import_warnings(texts: list[str] | None) -> Iterator[None]:
    """Add the text of each warning that pyrung issues in the block to *texts*, once.

    If *texts* is None, pass pyrung's warnings on. Pass on each laddercodec warning too.
    pyrung reads the CSVs that ``program_save`` wrote, and that save already reported what
    laddercodec found in CLICK's rungs.
    """
    from ..ladder.codec_warnings import pass_on, recording_import

    try:
        with recording_import() as (found, own):
            yield
    finally:
        # Also when the importer raises, so that no recorded warning is lost
        pass_on(found)
        if texts is None:
            pass_on(own)
        else:
            texts.extend(text for text in dict.fromkeys(map(str, own)) if text not in texts)


def _pyrung_warning_text(texts: list[str]) -> str:
    """Return the build warning that lists pyrung's import warnings in *texts*."""
    listed = "\n".join(f"- {text}" for text in texts)
    return f"pyrung warned about CLICK's program while it built the workspace:\n{listed}"


def _regenerate_persisted_project(
    csv_dir: Path,
    nickname_csv: Path | None,
    persist_dir: Path,
    *,
    analog_inputs: frozenset[str],
    workspace_kind: WorkspaceKind = "temporary",
    import_warnings: list[str] | None = None,
    on_warning: Callable[[str], None] | None = None,
    on_published: Callable[[], None] | None = None,
    replace_edits: bool = False,
) -> Path:
    """Generate the pyrung project in a temporary folder beside *persist_dir*, then copy it in.

    Return *persist_dir*. *csv_dir* holds the CSVs that ``program_save`` wrote, and
    *nickname_csv* if there is one. The workspace receives the project only after the whole
    project has been generated. The function records *analog_inputs* in csv/, because
    `tag apply` regenerates the code from csv/.

    If *import_warnings* is a list, each warning that pyrung issues while it reads the CSVs
    is added to it (``_import_warnings``). Otherwise those warnings are passed on.

    *workspace_kind* picks the text about where the folder lives in ClickNick's guide files
    (``write_guides``).

    If ClickNick cannot set the pyrung entry in the workspace's pyproject.toml, the function
    calls *on_warning* with the reason and goes on (``pin_workspace_pyrung``).

    The publish step calls *on_published* once the workspace holds the new project
    (``_publish_generated_project``). That step keeps an edited src/plc if CLICK's program
    has not changed since the last generation, unless *replace_edits* is True.

    A *workspace_kind* of ``"persistent"`` means that *persist_dir* is the paired workspace.
    If it has no ``.clicknick.toml``, the function raises WorkspaceMissingError before it
    makes or writes anything, and again before it copies the project in.
    """
    from pyrung.click import ladder_to_pyrung_project

    paired = workspace_kind == "persistent"
    if paired:
        check_workspace_exists(persist_dir)
    persist_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=f".{persist_dir.name}-regeneration-", dir=persist_dir.parent
    ) as stage_root:
        staged_dir = Path(stage_root) / "project"
        staged_dir.mkdir()
        csv_persist = staged_dir / "csv"
        csv_persist.mkdir()
        _copy_missing(csv_dir, csv_persist)
        _write_analog_inputs(csv_persist, analog_inputs)
        write_guides(staged_dir, workspace_kind)
        user_seeds = _stage_user_seeds(persist_dir, staged_dir)

        with _import_warnings(import_warnings):
            ladder_to_pyrung_project(
                csv_persist,
                nickname_csv=csv_persist / nickname_csv.name if nickname_csv is not None else None,
                analog_inputs=analog_inputs,
                output_dir=staged_dir,
                index=True,
                host_guides=list(GUIDE_FILES),
            )
        # src/plc names the export that this build made, wherever a copy of it goes
        write_export_stamp(staged_dir)
        # pyrung no longer allows clicknick-cli. A workspace that has this file keeps its own.
        allow_clicknick_cli(staged_dir / ".claude" / "settings.json")
        _publish_generated_project(
            staged_dir,
            persist_dir,
            user_seeds,
            on_warning=on_warning,
            paired=paired,
            on_published=on_published,
            replace_edits=replace_edits,
        )
    return persist_dir


def _build_graph(
    scr_folder: Path,
    db_path: Path | None,
    persist_dir: Path | None = None,
    *,
    workspace_kind: WorkspaceKind = "temporary",
    on_project_generated: Callable[[Path, _TagMaps], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
    replace_edits: bool = False,
) -> tuple[DataView, Program, Path | None, _TagMaps]:
    """Run the full pipeline: Scr*.tmp -> CSV -> pyrung code -> exec -> DataView.

    When *persist_dir* is provided, also writes the full pyrung project
    (src/plc/) to disk for consumption by DAP and
    rung apply commands.

    Return the program's DataView, the program, the persisted project folder, and the tag maps of the
    nickname snapshot that the code was generated from. Without a database, the maps name
    every address by its display address.

    *on_warning* receives a message when the build goes on without something it could not read.
    It also receives one message that lists the warnings of pyrung's importer, each once, and
    a message when ClickNick cannot set the pyrung entry in the workspace's pyproject.toml.

    *replace_edits* goes to ``_regenerate_persisted_project``.
    """
    from pyrung.click import ladder_to_pyrung

    nickname_rows = _read_nickname_rows(db_path) if db_path is not None else None
    # Read Project.ini once, like the nicknames, and use it for both the code and the workspace.
    analog_inputs = _read_channel_inputs(scr_folder, on_warning)

    with tempfile.TemporaryDirectory(prefix="clicknick_analysis_") as tmp:
        csv_dir = Path(tmp)
        _read_program(scr_folder, csv_dir)

        nickname_csv = None
        if nickname_rows is not None:
            nickname_csv = _write_nicknames_csv(csv_dir, nickname_rows)

        # pyrung's importer may warn twice about the same rung, once for each call below
        import_warnings: list[str] = []
        with _import_warnings(import_warnings):
            code = ladder_to_pyrung(csv_dir, nickname_csv=nickname_csv, analog_inputs=analog_inputs)
        tag_maps = _build_tag_addr_key_map(nickname_csv)

        # Write the generated source to the workspace before running it. The user can inspect
        # and repair the source even if running it does not produce a Program.
        project_dir = None
        if persist_dir is not None:
            workspace = persist_dir

            def published() -> None:
                # Runs under the workspace lock, right after the generation record. A failure
                # after that, such as in the cleanup of the staging folder, leaves the
                # workspace marked as this build's.
                if on_project_generated is not None:
                    on_project_generated(workspace, tag_maps)

            project_dir = _regenerate_persisted_project(
                csv_dir,
                nickname_csv,
                persist_dir,
                analog_inputs=analog_inputs,
                workspace_kind=workspace_kind,
                import_warnings=import_warnings,
                on_warning=on_warning,
                on_published=published,
                replace_edits=replace_edits,
            )
            if on_project_generated is not None:
                on_project_generated(project_dir, tag_maps)

    if import_warnings and on_warning is not None:
        on_warning(_pyrung_warning_text(import_warnings))

    namespace: dict[str, object] = {}
    exec(compile(code, "<analysis>", "exec"), namespace)  # noqa: S102
    program = namespace["logic"]

    from pyrung import Program

    if not isinstance(program, Program):
        msg = (
            "The generated code must define logic as a pyrung Program. It defined a "
            f"{type(program).__name__}."
        )
        raise TypeError(msg)

    # The first dataview() call builds the dependency graph. Build it here, on the build
    # worker, and not on the Tk thread at the first query.
    return program.dataview(), program, project_dir, tag_maps


def check_export_folder(destination: Path) -> None:
    """Raise unless *destination* is an empty folder, or a new one in a folder that exists."""
    if destination.exists():
        if not destination.is_dir():
            raise ValueError(f"{destination} is a file. Choose another parent folder.")
        if any(destination.iterdir()):
            raise FileExistsError(
                f"{destination} already exists and is not empty. Choose another parent "
                "folder, or empty that folder."
            )
    if not destination.parent.is_dir():
        raise FileNotFoundError(
            f"The folder {destination.parent} does not exist. Choose a folder that exists."
        )


def move_to_export_folder(staged: Path, destination: Path) -> None:
    """Move *staged* to *destination*, which is new or empty.

    If the move fails, an empty folder that was at *destination* is put back.
    """
    existed = destination.exists()
    if existed:
        destination.rmdir()
    try:
        staged.replace(destination)
    except OSError:
        if existed:
            destination.mkdir()
        raise


class AnalysisService:
    """Owns the program analysis lifecycle and exposes query methods."""

    def __init__(self) -> None:
        self.check_selection: ProgramCheckSelection | None = None
        self._result: AnalysisResult | None = None
        self._project_dir: Path | None = None
        # The tag maps of the project in _project_dir, and whether the latest build wrote
        # that project. If a rebuild fails after it writes the workspace, _project_dir and
        # these maps are newer than _result. If it fails before, _project_dir still holds the
        # workspace of an earlier save.
        self._project_tags: dict[str, int] = {}
        self._project_keys: dict[int, str] = {}
        self._project_is_current = False
        # The build thread writes these, and the UI thread reads them. Each write is a plain
        # assignment and never a read-modify-write, so it is atomic enough.
        self._status = AnalysisStatus.IDLE
        self._error: str | None = None
        self._error_detail: str | None = None
        self._system_nickname_repairs: tuple[SystemNicknameRepair, ...] = ()
        self._needs_comment_upgrade = False
        self._failure_note_written = False
        # Builds run on a worker thread, and invalidate() runs on the Tk thread. The lock
        # makes each increase of _epoch atomic. It also makes a build's check that _epoch is
        # unchanged and the storing of its result one atomic step.
        self._lock = threading.Lock()
        self._generation = 0
        self._epoch = 0
        # The number of build requests made so far. Each call to `mark_building` adds one. A
        # build that serves fewer requests than this leaves the status BUILDING, because its
        # result is older than the latest request.
        self._builds_asked = 0
        # If a request fails before it can be queued while a build runs, this holds its reason
        # and detail. The failure is shown once the build that serves every request finishes.
        self._failed_request: tuple[str, str | None] | None = None

    @property
    def is_available(self) -> bool:
        return self._result is not None

    @property
    def status(self) -> AnalysisStatus:
        return self._status

    @property
    def generation(self) -> int:
        """Return a counter that increases by one each time a build starts.

        A build may rewrite the project folder. A caller that reads the generated project
        from disk reads this counter before and after. If the value changed, a build rewrote
        the files while the caller read them. What the caller saw was then a half-written
        project, and an error it met there is not a real error.
        """
        return self._generation

    @property
    def error(self) -> str | None:
        """One-line reason the conversion failed, or None."""
        return self._error

    @property
    def error_detail(self) -> str | None:
        """Full traceback for a failed conversion, or None."""
        return self._error_detail

    @property
    def system_nickname_repairs(self) -> tuple[SystemNicknameRepair, ...]:
        """Return the corrections to CLICK's system nicknames that the current failure needs.

        pyrung lists them in the error that it raises when a system nickname needs a
        correction. For any other failure, and when there is no failure, the tuple is empty.
        """

        return self._system_nickname_repairs

    @property
    def build_warning(self) -> str | None:
        """The warning from the latest build that succeeded, or None.

        The build reads CLICK's Project.ini for the analog inputs. If pyclickplc cannot read it,
        the build goes on without them and this property says so. It also lists the warnings
        that pyrung issued while it read CLICK's program. A blank line separates two warnings.
        """
        result = self._result
        return result.warning if result is not None else None

    @property
    def program_stops(self) -> tuple[ProgramStop, ...]:
        """The CLICK rungs where the latest built program stops (``program_stops_in``).

        pyrung's ``undecoded()`` or ``as_drawn()`` marker stands in for each one. The roles,
        ``known_tag_names()``, the cones and ``run_validation()`` stop at each of these rungs.
        The tuple is empty when nothing is built.
        """
        result = self._result
        return result.stops if result is not None else ()

    @property
    def undecoded_notice(self) -> str:
        """pyrung's ``undecoded_notice()`` for the latest built program, or "".

        It has a line for each ``undecoded()`` or ``as_drawn()`` marker. The line says which
        rung the marker stands in for, why, and what the marker does to the scan.
        """
        result = self._result
        return result.undecoded_notice if result is not None else ""

    @property
    def needs_comment_upgrade(self) -> bool:
        """Return True if the build failed on a comment in an old annotation form."""
        return self._needs_comment_upgrade

    @property
    def failure_note_written(self) -> bool:
        """Whether the latest failure wrote ``BUILD_FAILED_FILE`` in the workspace.

        The Simulator says that the workspace holds an earlier build's code only when this is
        True.
        """
        return self._failure_note_written

    @property
    def project_is_current(self) -> bool:
        """Return True if ``project_dir`` holds what the latest build read from CLICK.

        It is False after a build failed before it wrote the workspace. ``project_dir`` is
        then the workspace of an earlier save.
        """
        return self._project_is_current

    @property
    def project_tag_to_addr_key(self) -> dict[str, int]:
        """Return the tag name -> addr_key map for the tag names in ``project_dir``'s source.

        It is the same as ``tag_to_addr_key`` unless a rebuild failed after it wrote the
        workspace. In that case the DataView and ``tag_to_addr_key`` stay the previous build's,
        while the workspace on disk already uses the new names.
        """
        return self._project_tags

    @property
    def project_addr_key_to_tag(self) -> dict[int, str]:
        """Return the addr_key -> tag name map for ``project_dir``'s source.

        See ``project_tag_to_addr_key``.
        """
        return self._project_keys

    def _record_failure(self, reason: str, detail: str | None) -> None:
        """Set the status to FAILED, with *reason* as the outcome of the latest request.

        The caller must hold ``_lock``.
        """
        self._failed_request = None
        self._epoch += 1
        self._project_is_current = False
        self._status = AnalysisStatus.FAILED
        self._error = reason
        self._error_detail = detail
        self._system_nickname_repairs = ()
        self._needs_comment_upgrade = False
        self._failure_note_written = False

    def mark_failed(
        self,
        reason: str,
        detail: str | None = None,
        *,
        serves: int | None = None,
        workspace: Path | None = None,
        paired: bool = False,
        wait_for_lock: bool = False,
    ) -> None:
        """Record a failure that the build thread never got to raise.

        Call it without *serves* when a request fails before it can be queued, for example
        because there is no project database or no saved ladder file. Views can then say
        *why* instead of waiting forever. If a build is running, the status stays BUILDING.
        The failure is shown once the build that serves every request finishes, unless a
        later request is made first and discards it.

        Call it with *serves*, the value that ``mark_building`` returned for a request, when
        the build for that request failed before ``build()`` ran.
        If that build serves fewer requests than were made, this call does nothing, and the
        build queued after it sets the status.

        *workspace* is the folder that the request would have built, and *paired* says whether
        it is the paired workspace. If this call sets the status, it writes
        ``BUILD_FAILED_FILE`` there with the same guards as a build (``_record_build_failure``).
        If the failure waits for a running build, that build decides. If a backup or restore
        holds the workspace's lock, the call writes no note and returns at once, so the Tk
        thread never waits. A build worker passes *wait_for_lock* True to wait for the lock.
        """
        with self._lock:
            if serves is None:
                if self._status is AnalysisStatus.BUILDING:
                    self._failed_request = (reason, detail)
                    return
            elif serves < self._builds_asked:
                return
            elif self._failed_request is not None:
                reason, detail = self._failed_request
            self._record_failure(reason, detail)
            settled = self._epoch
        if workspace is not None:
            self._write_failure_note(
                workspace, reason, paired=paired, epoch=settled, wait=wait_for_lock
            )

    def _write_failure_note(
        self, workspace: Path, error: str, *, paired: bool, epoch: int, wait: bool
    ) -> None:
        """Write ``BUILD_FAILED_FILE`` in *workspace* unless the analysis moved past *epoch*.

        Record that the note was written (``failure_note_written``).
        """

        def still_ours() -> bool:
            with self._lock:
                return self._epoch == epoch

        if _record_build_failure(workspace, error, paired=paired, still_ours=still_ours, wait=wait):
            with self._lock:
                if self._epoch == epoch:
                    self._failure_note_written = True

    def mark_building(self) -> int:
        """Set the status to BUILDING as soon as a build is queued.

        Views then do not show an old status while they wait for the build's thread to start.

        Return the number of builds asked for so far. Pass it to ``build(serves=)``.
        """
        with self._lock:
            self._builds_asked += 1
            self._failed_request = None
            self._status = AnalysisStatus.BUILDING
            self._error = None
            self._error_detail = None
            self._system_nickname_repairs = ()
            self._needs_comment_upgrade = False
            self._failure_note_written = False
            return self._builds_asked

    @property
    def tag_to_addr_key(self) -> dict[str, int]:
        """Tag name → addr_key map (empty if analysis not built)."""
        if self._result is None:
            return {}
        return self._result.tag_to_addr_key

    @property
    def addr_key_to_tag(self) -> dict[int, str]:
        """addr_key → tag name map (empty if analysis not built)."""
        if self._result is None:
            return {}
        return self._result.addr_key_to_tag

    @property
    def project_dir(self) -> Path | None:
        """Generated workspace, available even if program analysis failed."""
        if self._project_dir is not None:
            return self._project_dir
        if self._result is None:
            return None
        return self._result.project_dir

    def export_project(self, destination: Path) -> int:
        """Copy the ready generated project to a new or empty directory.

        Return the number of files copied. The files go first to a temporary folder beside
        *destination*. That folder is moved to *destination* only if no analysis rebuild
        started while the files were copied. Virtual environments and Python caches are left
        out.
        """
        if self._status is AnalysisStatus.BUILDING:
            raise RuntimeError("The workspace is still being prepared. Try again in a moment.")
        if self.project_dir is None:
            raise RuntimeError(
                "There is no workspace to export. Save the project in CLICK, then try again."
            )

        source = self.project_dir.resolve()
        destination = destination.resolve()
        if not source.is_dir():
            raise RuntimeError(f"The workspace folder {source} does not exist.")
        if destination == source or source in destination.parents or destination in source.parents:
            raise ValueError(
                f"The export folder and the workspace {source} overlap. Choose another parent "
                "folder."
            )
        check_export_folder(destination)

        generation = self._generation
        with tempfile.TemporaryDirectory(
            prefix=f".{destination.name}-export-", dir=destination.parent
        ) as stage_root:
            staged = Path(stage_root) / "project"
            shutil.copytree(source, staged, ignore=_EXPORT_IGNORE)

            if (
                self._generation != generation
                or self._status is AnalysisStatus.BUILDING
                or self.project_dir is None
                or self.project_dir.resolve() != source
            ):
                raise RuntimeError(
                    "ClickNick started rebuilding the workspace during the export, so nothing "
                    "was exported. Try again when the build finishes."
                )

            file_count = sum(path.is_file() for path in staged.rglob("*"))
            move_to_export_folder(staged, destination)
        return file_count

    def build(
        self,
        scr_folder: Path,
        db_path: Path | None,
        persist_dir: Path | None = None,
        workspace_kind: WorkspaceKind = "temporary",
        *,
        serves: int | None = None,
        replace_edits: bool = False,
    ) -> bool:
        """Run the analysis pipeline and cache the result.

        Return True if the result was stored. Return False if invalidate() ran or a newer
        build started while this build ran. The result is then dropped. *serves* is the value
        that ``mark_building`` returned for the request that this build serves. By default it
        is every request so far. If more requests were made since, the status stays BUILDING
        for the build that serves them.

        Call it from a background thread. The main thread reads the results that it stores.
        When *persist_dir* is given, the pyrung project is also written to disk.
        *workspace_kind* picks the text about where the folder lives in ClickNick's guide.
        If CLICK's program has not changed since the last generation, the build keeps an
        edited ``src/plc``. If *replace_edits* is True, it backs up the edits and replaces
        them anyway.

        If the pipeline raises, the status becomes FAILED and the reason is recorded, unless
        a newer build or request has taken over. Either way, the exception is raised again.
        The UI can explain the failure even if the caller swallows the exception. Any previous
        good result is kept, so a failed *rebuild* does not take working analysis away from
        open windows. If the build fails before it replaces the workspace's ``src/plc``, it
        writes ``BUILD_FAILED_FILE`` in *persist_dir* (``_record_build_failure``).
        """
        with self._lock:
            # Readers compare this counter before and after their work to learn whether a
            # rebuild ran meanwhile.
            self._generation += 1
            self._epoch += 1
            epoch = self._epoch
            if serves is None:
                serves = self._builds_asked
            self._project_is_current = False
            self._status = AnalysisStatus.BUILDING
            self._error = None
            self._error_detail = None
            self._system_nickname_repairs = ()
            self._needs_comment_upgrade = False
            self._failure_note_written = False

        def _project_generated(project_dir: Path, tag_maps: _TagMaps) -> None:
            with self._lock:
                if self._epoch == epoch:
                    self._project_dir = project_dir
                    self._project_tags, self._project_keys = tag_maps
                    self._project_is_current = True

        warnings: list[str] = []
        try:
            dataview, program, project_dir, (tag_to_key, key_to_tag) = _build_graph(
                scr_folder,
                db_path,
                persist_dir,
                workspace_kind=workspace_kind,
                on_project_generated=_project_generated,
                on_warning=warnings.append,
                replace_edits=replace_edits,
            )
            from pyrung.click import undecoded_notice

            # project_dir holds csv/, the CSVs that this build read from CLICK
            stops = program_stops_in(program, project_dir / "csv" if project_dir else None)
            notice = undecoded_notice(program)
        except Exception as exc:
            with self._lock:
                # If this build never replaced src/plc, the workspace still holds an earlier
                # build. Read the flag before _record_failure clears it.
                stale = self._epoch == epoch and not self._project_is_current
                if self._epoch == epoch and serves >= self._builds_asked:
                    if self._failed_request is not None:
                        # A request failed while this build ran, so the workspace is older
                        # than CLICK's last save even if this build replaced src/plc.
                        stale = True
                        self._record_failure(*self._failed_request)
                    else:
                        self._status = AnalysisStatus.FAILED
                        self._error = build_error_text(exc)
                        self._error_detail = traceback.format_exc()
                        if isinstance(exc, SystemNicknameRepairRequired):
                            self._system_nickname_repairs = exc.repairs
                        self._needs_comment_upgrade = _is_old_comment_form(exc)
                # _record_failure moves the epoch on, so compare with the epoch from here
                settled = self._epoch
                # The text that the Workspace group shows. A newer request's failure replaces
                # the build's own error.
                shown = self._error or build_error_text(exc)
            if stale and persist_dir is not None:
                self._write_failure_note(
                    persist_dir,
                    shown,
                    paired=workspace_kind == "persistent",
                    epoch=settled,
                    wait=True,
                )
            raise
        with self._lock:
            if self._epoch != epoch:
                return False
            self._project_dir = project_dir
            self._project_tags = tag_to_key
            self._project_keys = key_to_tag
            self._project_is_current = True
            self._result = AnalysisResult(
                dataview=dataview,
                program=program,
                tag_to_addr_key=tag_to_key,
                addr_key_to_tag=key_to_tag,
                project_dir=project_dir,
                warning="\n\n".join(warnings) or None,
                stops=stops,
                undecoded_notice=notice,
            )
            failed_request = None
            if serves >= self._builds_asked:
                if self._failed_request is not None:
                    failed_request = self._failed_request[0]
                    self._record_failure(*self._failed_request)
                else:
                    self._status = AnalysisStatus.READY
            settled = self._epoch
        # A request failed while this build ran. The workspace holds this build, which is
        # older than CLICK's last save.
        if failed_request is not None and persist_dir is not None:
            self._write_failure_note(
                persist_dir,
                failed_request,
                paired=workspace_kind == "persistent",
                epoch=settled,
                wait=True,
            )
        return True

    def relocate(self, old: Path, new: Path) -> None:
        """Point the built workspace at *new*, the folder that the workspace *old* moved to.

        The files are the same, so the result stays and no build is needed. Paths that name
        another folder stay as they are.
        """

        def moved(path: Path | None) -> Path | None:
            if path is not None and os.path.normcase(str(path)) == os.path.normcase(str(old)):
                return new
            return path

        with self._lock:
            self._project_dir = moved(self._project_dir)
            if self._result is not None:
                self._result.project_dir = moved(self._result.project_dir)
            selection = self.check_selection
            if selection is not None:
                selection.workspace = moved(selection.workspace)

    def invalidate(self) -> None:
        with self._lock:
            self._epoch += 1
            self._failed_request = None
            self._result = None
            self._project_dir = None
            self._project_tags = {}
            self._project_keys = {}
            self._project_is_current = False
            self._status = AnalysisStatus.IDLE
            self._error = None
            self._error_detail = None
            self._system_nickname_repairs = ()
            self._needs_comment_upgrade = False
            self._failure_note_written = False

    def known_tag_names(self) -> frozenset[str]:
        """Return the tag names that are both in the program's DataView and in the addr_key map."""
        if self._result is None:
            return frozenset()
        return frozenset(self._result.dataview.tags) & frozenset(self._result.tag_to_addr_key)

    def known_tag(self, text: str) -> str | None:
        """Return the name in ``known_tag_names()`` that *text* stands for, or None.

        *text* is a tag name or the address of an SC or SD point.
        """
        known = self.known_tag_names()
        if text in known:
            return text
        address = normalize_address(text)
        if address is None or not address.startswith(("SC", "SD")):
            return None
        tag = self.addr_key_to_tag.get(get_addr_key(*parse_address(address)))
        return tag if tag in known else None

    def get_role_keys(self, role: str) -> set[int]:
        """Return addr_keys for tags with the given role.

        role is one of: "input", "output" (terminals), "pivot", "isolated".
        """
        if self._result is None:
            return set()

        cached = self._result.role_cache.get(role)
        if cached is not None:
            return cached

        dataview = self._result.dataview
        role_views = {
            "input": dataview.inputs,
            "output": dataview.terminals,
            "pivot": dataview.pivots,
            "isolated": dataview.isolated,
        }
        role_view = role_views.get(role)
        if role_view is None:
            return set()

        keys = self._addr_keys(role_view().tags)

        self._result.role_cache[role] = keys
        return keys

    def get_upstream_keys(self, tag_name: str) -> set[int]:
        """Return the addr_keys of the tags in pyrung's ``DataView.upstream()`` of *tag_name*.

        For a tag that a subroutine writes, the cone stops at the conditions of the rungs that
        call the subroutine.
        """
        if self._result is None:
            return set()
        return self._addr_keys(self._result.dataview.upstream(tag_name).tags)

    def get_downstream_keys(self, tag_name: str) -> set[int]:
        """Return the addr_keys of the tags in pyrung's ``DataView.downstream()`` of *tag_name*.

        If *tag_name* is in the condition of a rung that calls a subroutine, the cone includes
        every tag that the subroutine writes.
        """
        if self._result is None:
            return set()
        return self._addr_keys(self._result.dataview.downstream(tag_name).tags)

    def _addr_keys(self, tag_names: Iterable[str]) -> set[int]:
        """Return the addr_keys of the names in *tag_names* that the addr_key map holds."""
        assert self._result is not None
        tag_to_addr_key = self._result.tag_to_addr_key
        return {tag_to_addr_key[name] for name in tag_names if name in tag_to_addr_key}

    def run_validation(self) -> ValidationRun | None:
        """Check the latest built program and return the findings, or None if nothing is built."""
        result = self._result
        if result is None:
            return None
        from pyrung.validation import CheckConfig, load_check_config

        if self.check_selection is not None:
            config = self.check_selection.load()
            if self.project_dir is not None:
                self.check_selection.sync(self.project_dir)
        else:
            config = (
                load_check_config(self.project_dir / "pyproject.toml") if self.project_dir else None
            ) or CheckConfig()
        report = result.program.check(select=set(config.resolve()))
        return ValidationRun(report, result.stops)
