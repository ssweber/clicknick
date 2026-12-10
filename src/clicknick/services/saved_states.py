"""Save a PLC data file into the workspace as a named machine state.

A saved state is two files in ``<workspace>/tests/data/`` with the same stem: the PLC data
CSV and a ``.md`` note. The stem is ``<YYYY-MM-DD>-<kind>-<name slug>``, such as
``2026-12-09-bug-infeed-stuck-after-jam-reset``. The note starts with a front matter block
that gives the kind, the name, when the file was read from the PLC, the PLC name and the file
that it was copied from. The engineer's note follows it.

The Simulator's **PLC Data...** asks for the kind, the name and the note
(``views/plc_data_dialog.py``). This module holds the file names, the copy, the note's text
and the prompt for an AI assistant, so that the dialog holds none of them.
"""

from __future__ import annotations

import contextlib
import re
import shutil
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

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
    saved. Raise OSError if a copy or a write fails.
    """
    problem = state.problem()
    if problem is not None:
        raise ValueError(problem)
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
