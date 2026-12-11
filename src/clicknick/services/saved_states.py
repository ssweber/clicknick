"""Save a PLC data file into the workspace as a named machine state.

A saved state is two files in ``<workspace>/tests/data/`` with the same stem: the PLC data
CSV and a ``.md`` note. The stem is ``<YYYY-MM-DD>-<kind>-<name slug>``, such as
``2026-12-09-bug-infeed-stuck-after-jam-reset``. The note starts with a front matter block
that gives the kind, the name, when the file was read from the PLC, the PLC name and the file
that it was copied from. The engineer's note follows it.

The Simulator's **PLC Data...** asks for the kind, the name and the note
(``views/plc_data_dialog.py``). This module holds the file names, the copy, the note's text
and the prompt for an AI assistant, so that the dialog holds none of them. It also reads the
notes back for the list of saved states in the **PLC Data...** menu.
"""

from __future__ import annotations

import contextlib
import re
import shutil
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .project_workspace import check_workspace_exists

#: The folder of the saved states, relative to the workspace.
SAVED_STATES_DIR = Path("tests", "data")

#: The longest name slug in a file name, in characters.
SLUG_MAX = 60


@dataclass(frozen=True)
class StateKind:
    """A kind of saved state: the word in its file name, its label and the note's label."""

    word: str
    label: str
    note_label: str
    #: Whether a save needs a note. A kind with a prompt needs one, because the prompt
    #: sends the agent to the note.
    note_required: bool = False
    #: The prompt for an AI assistant, or None. ``{note}`` stands for the note's path.
    prompt: str | None = None


#: The Bug prompt. The ``.md`` path replaces ``{note}``. Edit the text here.
BUG_PROMPT = """\
An operator reported a bug. Their report is in
{note}, and the machine's
state at the stop is the .csv beside it, loaded in the Simulator.

1. Reproduce it in the simulation. Tell me which rungs cause it and why.
2. Write a pytest in tests/ that fails because of this bug. Start it from the
   data file. Run it and show me that it fails for that reason.
3. Only then propose the smallest change to src/plc/ that makes the test pass,
   without breaking the other tests. Run clicknick-cli check.
4. Open Review Changes with clicknick-cli rung apply. Don't stage anything else.
"""

BUG = StateKind("bug", "Bug", "What did the operator see?", note_required=True, prompt=BUG_PROMPT)
STARTUP = StateKind("startup", "Startup", "What state is the machine in?")
RECIPE = StateKind("recipe", "Recipe", "What does this recipe run?")

#: The kinds in the order that the dialog offers them.
KINDS = (BUG, STARTUP, RECIPE)

#: The format of the ``read`` time in the note, and in the dialog.
READ_FORMAT = "%Y-%m-%d %H:%M"


def kind_of(word: str) -> StateKind:
    """Return the kind whose file-name word is *word*. Raise KeyError for an unknown word."""
    for kind in KINDS:
        if kind.word == word:
            return kind
    raise KeyError(word)


def slug(name: str) -> str:
    """Return *name* as lowercase words joined by hyphens, for a file name.

    An accented letter loses its accent. Every other run of characters that are not ASCII
    letters or digits becomes one hyphen. A slug longer than :data:`SLUG_MAX` is cut at the
    last hyphen before the limit.
    """
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
    if len(text) > SLUG_MAX:
        text = text[:SLUG_MAX]
        cut = text.rfind("-")
        text = text[:cut] if cut > 0 else text
    return text


def parse_read_time(text: str) -> datetime:
    """Return the time in *text*, such as ``2026-12-09 14:32`` or ``2026-12-09``.

    Raise ValueError with a message for the user when *text* is not such a time.
    """
    try:
        return datetime.fromisoformat(text.strip())
    except ValueError:
        raise ValueError("Enter the date as YYYY-MM-DD, with an optional HH:MM.") from None


def file_read_time(path: Path) -> datetime:
    """Return the modified time of *path*, to the minute.

    CLICK writes the file when it reads the PLC, and a copy on Windows keeps the time.
    """
    return datetime.fromtimestamp(path.stat().st_mtime).replace(second=0, microsecond=0)


@dataclass(frozen=True)
class MachineState:
    """What the engineer said about a PLC data file."""

    kind: StateKind
    name: str
    read: datetime
    note: str

    def problem(self) -> str | None:
        """Return why the state cannot be saved, for the user, or None if it can."""
        if not slug(self.name):
            return "Enter a name that has a letter from A to Z or a digit."
        if self.kind.note_required and not self.note.strip():
            return f"Answer {self.kind.note_label!r} before you save."
        return None

    @property
    def stem(self) -> str:
        """The file name without a suffix or a number: date, kind and name slug."""
        return f"{self.read:%Y-%m-%d}-{self.kind.word}-{slug(self.name)}"


@dataclass(frozen=True)
class SavedFiles:
    """The two files of a saved state."""

    csv: Path
    note: Path


def _files(folder: Path, stem: str) -> SavedFiles:
    return SavedFiles(folder / f"{stem}.csv", folder / f"{stem}.md")


def free_files(workspace: Path, state: MachineState) -> SavedFiles:
    """Return the files that a save of *state* in *workspace* writes now.

    If a file with the state's stem exists, as a ``.csv`` or as a ``.md``, add ``-2``, then
    ``-3`` and so on, until neither file exists.
    """
    folder = workspace / SAVED_STATES_DIR
    stem = state.stem
    files = _files(folder, stem)
    number = 1
    while files.csv.exists() or files.note.exists():
        number += 1
        files = _files(folder, f"{stem}-{number}")
    return files


#: The words that YAML 1.1 reads as a bool or as null when they are plain. Case is ignored.
_YAML_WORDS = frozenset({"y", "n", "yes", "no", "true", "false", "on", "off", "null"})


def _yaml_text(value: str) -> str:
    """Return *value* as a YAML scalar that reads back as the same string.

    Leave the text plain only when it starts with a letter, is not one of :data:`_YAML_WORDS`
    and holds nothing that YAML reads as a mapping or a comment. YAML then reads it as a
    string. Single-quote any other text, such as ``2026-12-09``, ``1:30``, ``0x10`` or
    ``.inf``. A single-quoted scalar has no backslash escapes, so a Windows path stays
    readable.
    """
    plain = (
        re.fullmatch(r"[A-Za-z][^\n]*", value) is not None
        and value == value.strip()
        and ": " not in value
        and " #" not in value
        and not value.endswith(":")
        and value.lower() not in _YAML_WORDS
    )
    if plain:
        return value
    return "'" + value.replace("'", "''").replace("\n", " ") + "'"


def note_text(state: MachineState, *, plc: str | None, copied_from: Path) -> str:
    """Return the ``.md`` text for *state*: the front matter, then the engineer's note."""
    lines = [
        "---",
        f"kind: {state.kind.word}",
        f"name: {_yaml_text(state.name.strip())}",
        f"read: {state.read:{READ_FORMAT}}",
    ]
    if plc:
        lines.append(f"plc: {_yaml_text(plc)}")
    lines += [f"copied_from: {_yaml_text(str(copied_from))}", "---", ""]
    note = state.note.strip()
    if note:
        lines += [note, ""]
    return "\n".join(lines)


def save_machine_state(
    workspace: Path, source: Path, state: MachineState, *, plc: str | None
) -> SavedFiles:
    """Copy *source* into the workspace's saved states and write its note beside it.

    The file names come from :func:`free_files`. Nothing is overwritten. If another program
    makes a file of the same name meanwhile, the save moves on to the next number. If a copy
    or a write fails, the save removes each file that it created.

    Raise ValueError with the text of :meth:`MachineState.problem` if the state cannot be
    saved. Raise OSError if a copy or a write fails. Raise WorkspaceMissingError, an OSError,
    if *workspace* has no ``.clicknick.toml``. The function never makes the workspace folder,
    only the folder for saved states in it.
    """
    problem = state.problem()
    if problem is not None:
        raise ValueError(problem)
    check_workspace_exists(workspace)
    (workspace / SAVED_STATES_DIR).mkdir(parents=True, exist_ok=True)
    text = note_text(state, plc=plc, copied_from=source)
    while True:
        files = free_files(workspace, state)
        created: list[Path] = []
        try:
            with source.open("rb") as reader, files.csv.open("xb") as writer:
                created.append(files.csv)
                shutil.copyfileobj(reader, writer)
            shutil.copystat(source, files.csv)
            _write_new(files.note, text, created)
        except FileExistsError:
            _remove(created)
            continue
        except OSError:
            _remove(created)
            raise
        return files


def _write_new(path: Path, text: str, created: list[Path]) -> None:
    """Create *path* with *text*, and add it to *created* once it exists.

    Raise FileExistsError if *path* exists.
    """
    with path.open("x", encoding="utf-8", newline="\n") as writer:
        created.append(path)
        writer.write(text)


def _remove(paths: list[Path]) -> None:
    """Delete each file in *paths*, as far as Windows allows."""
    for path in paths:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)


def relative_name(workspace: Path, path: Path) -> str:
    """Return *path* relative to *workspace*, with forward slashes."""
    return path.relative_to(workspace).as_posix()


def prompt_for(kind: StateKind, workspace: Path, files: SavedFiles) -> str | None:
    """Return the prompt of *kind* for the saved *files*, or None if the kind has no prompt."""
    if kind.prompt is None:
        return None
    return kind.prompt.format(note=relative_name(workspace, files.note))


def is_inside(workspace: Path, path: Path) -> bool:
    """Return True if *path* is in *workspace* or in a folder below it."""
    try:
        path.resolve().relative_to(workspace.resolve())
    except ValueError:
        return False
    return True


#: The label of the group that lists a ``.csv`` whose ``.md`` is missing, unreadable, or
#: lacks a known kind or a name.
OTHER_LABEL = "Other"

#: The most lines that :func:`read_front_matter` reads, and the most characters in each.
#: The menu reads every note on the Tk thread, so a large ``.md`` must not stall it.
FRONT_MATTER_MAX_LINES = 40
FRONT_MATTER_MAX_LINE = 1000


@dataclass(frozen=True)
class SavedState:
    """A PLC data file in the workspace's saved states, as the **PLC Data...** list shows it."""

    csv: Path
    #: The kind that the ``.md`` names, or None for a file in the "Other" group.
    kind: StateKind | None
    #: The name in the ``.md``, or the file name for a file in the "Other" group.
    name: str
    #: The ``read`` time in the ``.md``, or the file's modified time if the ``.md`` gives none.
    read: datetime

    @property
    def files(self) -> SavedFiles:
        """The ``.csv`` and the ``.md`` beside it."""
        return SavedFiles(self.csv, self.csv.with_suffix(".md"))


@dataclass(frozen=True)
class StateGroup:
    """The saved states of one kind, newest first."""

    label: str
    states: tuple[SavedState, ...]


def _scalar(text: str) -> str:
    """Return the string that the YAML scalar *text* holds.

    Read the forms that :func:`_yaml_text` writes: plain, and single-quoted with ``''`` for a
    quote. Strip the quotes of a double-quoted scalar, which a person may write by hand.
    """
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return text[1:-1]
    return text


def read_front_matter(path: Path) -> dict[str, str]:
    """Return the keys and values of the front matter at the top of the ``.md`` at *path*.

    Read no more than :data:`FRONT_MATTER_MAX_LINES` lines of up to
    :data:`FRONT_MATTER_MAX_LINE` characters each. Return an empty dict if the file does not
    start with a ``---`` line, or has no closing ``---`` line within that limit. Skip each
    line that has no ``key: value``. Raise OSError or UnicodeDecodeError if the file cannot
    be read.
    """
    with path.open(encoding="utf-8-sig") as reader:
        if reader.readline(FRONT_MATTER_MAX_LINE).strip() != "---":
            return {}
        values: dict[str, str] = {}
        for _ in range(FRONT_MATTER_MAX_LINES - 1):
            line = reader.readline(FRONT_MATTER_MAX_LINE)
            if not line:
                return {}
            if line.strip() == "---":
                return values
            key, sep, value = line.partition(":")
            if sep and key.strip():
                values[key.strip()] = _scalar(value)
    return {}


def _note_read_time(text: str) -> datetime | None:
    """Return the ``read`` time in *text* as a local time without a time zone, or None.

    A time written by hand may name a zone, such as ``2026-12-09T14:32Z``. Convert it to the
    local time, so that it sorts beside the times that ClickNick writes.
    """
    try:
        read = datetime.fromisoformat(text)
        if read.tzinfo is not None:
            read = read.astimezone().replace(tzinfo=None)
    except (ValueError, OverflowError, OSError):
        return None
    return read


def _saved_state(csv: Path) -> SavedState:
    """Return the entry for *csv*, from the ``.md`` beside it if that names a known kind.

    Raise OSError, ValueError or OverflowError if the ``.csv`` has no modified time that
    :func:`file_read_time` can read.
    """
    note = csv.with_suffix(".md")
    try:
        values = read_front_matter(note) if note.is_file() else {}
    except (OSError, UnicodeDecodeError):
        values = {}
    try:
        kind: StateKind | None = kind_of(values.get("kind", ""))
    except KeyError:
        kind = None
    name = values.get("name", "").strip()
    if kind is None or not name:
        return SavedState(csv, None, csv.name, file_read_time(csv))
    read = _note_read_time(values.get("read", ""))
    return SavedState(csv, kind, name, read if read is not None else file_read_time(csv))


def list_saved_states(workspace: Path | None) -> list[StateGroup]:
    """Return the saved states in *workspace*'s ``tests/data/``, grouped by kind.

    The groups follow :data:`KINDS`, then "Other", and an empty group is left out. Each group
    lists its states newest first by read time, then by name. A ``.csv`` is listed under
    "Other" by its file name when its ``.md`` is missing or cannot be read, or when the
    ``.md`` lacks a known kind or a name. A ``.csv`` that has no modified time that
    :func:`file_read_time` can read is left out. Return an empty list when *workspace* is
    None or the folder does not exist.
    """
    if workspace is None:
        return []
    try:
        entries = list((workspace / SAVED_STATES_DIR).iterdir())
    except OSError:
        return []
    states: list[SavedState] = []
    for path in entries:
        if path.suffix.lower() != ".csv" or not path.is_file():
            continue
        with contextlib.suppress(OSError, ValueError, OverflowError):
            states.append(_saved_state(path))
    states.sort(key=lambda state: state.name.casefold())
    states.sort(key=lambda state: state.read, reverse=True)
    groups = [(kind.label, kind) for kind in KINDS] + [(OTHER_LABEL, None)]
    listed = []
    for label, kind in groups:
        members = tuple(state for state in states if state.kind is kind)
        if members:
            listed.append(StateGroup(label, members))
    return listed
