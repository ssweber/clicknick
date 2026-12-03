"""Export a copy of CLICK's saved program that holds no names and no comments.

The copy is built from CLICK's files. It is not made by deleting from a workspace, where a
private file could be missed. Every file is stripped before it is written.
"""

from __future__ import annotations

import re
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from ..utils.click_temp import path_in_folder, scr_files

if TYPE_CHECKING:
    from ..ladder.program import MissingRung, StrippedSave
    from ..models.address_row import AddressRow

# Each list in the notice, except the one of missing rungs, holds at most this many lines
_LISTED = 10
_NUMBER_RE = re.compile(r"[-+]?([0-9]+\.?[0-9]*|\.[0-9]+)(E[-+]?[0-9]+)?", re.IGNORECASE)
_HEX_RE = re.compile(r"[0-9A-F]{1,4}h?", re.IGNORECASE)
_SUB_NAME_RE = re.compile(r"\bSub([1-9][0-9]*)\b", re.IGNORECASE)


def _listed(items: Sequence[object]) -> str:
    lines = [f"  {item}" for item in items[:_LISTED]]
    if len(items) > _LISTED:
        lines.append(f"  and {len(items) - _LISTED} more")
    return "\n".join(lines)


def _by_program(missing: Iterable[MissingRung]) -> list[str]:
    """Return a line for each program that names every one of its rungs in *missing*.

    Three or more numbers in a row become a range. The text can be of any length.
    """
    programs: dict[int, list[MissingRung]] = {}
    for item in missing:
        programs.setdefault(item.prog_idx, []).append(item)
    lines = []
    for prog_idx, items in programs.items():
        program = items[0].program
        if prog_idx != 1 and program == "Main Program":
            program += " (subroutine)"
        names: list[str] = []
        run: list[str] = []
        for item in items:
            name = str(item)
            if run and name == str(int(run[-1]) + 1):
                run.append(name)
                continue
            names += _run_names(run)
            run = [name] if name.isdecimal() else []
            names += [] if run else [name]
        names += _run_names(run)
        noun = "rung" if len(items) == 1 else "rungs"
        lines.append(f"  {program}, {noun}: {', '.join(names)}")
    return lines


def _run_names(run: list[str]) -> list[str]:
    return [f"{run[0]}-{run[-1]}"] if len(run) > 2 else run


@dataclass(frozen=True)
class StrippedExport:
    """Result of export_stripped_project()."""

    file_count: int
    missing: tuple[MissingRung, ...] = ()
    # What else may be missing. Each line can hold private names.
    doubts: tuple[str, ...] = ()
    # The rungs that CLICK may run differently from how the copy reads
    older: tuple[str, ...] = ()

    @property
    def exact(self) -> bool:
        """True if ClickNick knows of no difference in the rungs."""
        return not (self.missing or self.doubts or self.older)

    def details(self) -> str:
        """Return what the user needs to know about the copy before they share it.

        The headline is not in this text. The text can be of any length.
        """
        text = (
            "The copy is CLICK's last save without nicknames, Address Comments, rung comments, "
            "the PLC name, the project name and subroutine names. Each character of text in an "
            "instruction or a TXT startup value is x. Each IP address is 0.0.0.0. Numbers, "
            "addresses, ports and $hh character codes are unchanged."
        )
        if self.older:
            text = (
                "CLICK may run these rungs differently from how the copy reads:\n"
                f"{_listed(self.older)}\n\n{text}"
            )
        if self.doubts:
            text = f"The copy may be incomplete:\n{_listed(self.doubts)}\n\n{text}"
        return f"{self._missing_details()}\n\n{text}" if self.missing else text

    def headline(self) -> str:
        """Return how many rungs the copy lacks, or an empty string if it lacks none."""
        if not self.missing:
            return ""
        at_least = "At least " if any(item.to_the_end for item in self.missing) else ""
        count = len(self.missing)
        noun = "1 rung is" if count == 1 else f"{count} rungs are"
        return f"{at_least}{noun} missing from the copy."

    def _missing_details(self) -> str:
        lines: list[str] = []
        unread = [item for item in self.missing if not item.private]
        private = [item for item in self.missing if item.private]
        if unread:
            lines += ["ClickNick could not read or copy:", *_by_program(unread)]
        if private:
            lines += ["May hold private text that ClickNick cannot find:", *_by_program(private)]
        places = [item.place for item in self.missing]
        if "marker" in places:
            lines.append(
                f"An undecoded() marker stands in place of {_which(places, 'marker')}. If you run "
                "the copy, the rungs after a marker in the same program do not run."
            )
        if "empty" in places:
            lines.append(
                f"An empty rung stands in place of {_which(places, 'empty')}. If it stands in "
                "place of a Next, the loop runs on to a later Next or to the end of the program."
            )
        return "\n".join(lines)


def _which(places: Sequence[str | None], place: str) -> str:
    """Return the words for the missing rungs that have *place*."""
    if len(places) == 1:
        return "it"
    count = places.count(place)
    return "each one" if count == len(places) else f"{count} of them"


def _stripped_row(row: AddressRow) -> AddressRow:
    """Return *row* with no nickname, no Address Comment and no text in its initial value.

    The initial value of a TXT becomes "x" of the same length. Keep this the same as what
    laddercodec does with text in instructions. A numeric initial value stays. Raise ValueError
    if the initial value of another address is not a number, because it could be private text.
    """
    value = row.initial_value
    if "TXT" in (row.memory_type, row.data_type_display):
        value = "x" * len(value)
    elif value and (
        (_HEX_RE if row.data_type_display == "HEX" else _NUMBER_RE).fullmatch(value) is None
    ):
        raise ValueError(
            f"The initial value of {row.display_address} is not a number. Change it in the "
            "Address Editor and Sync. Then export again."
        )
    return replace(row, nickname="", comment="", initial_value=value)


def _source_stamps(scr_folder: Path) -> dict[str, tuple[int, int]]:
    stamps = {}
    for path in scr_files(scr_folder):
        stat = path.stat()
        stamps[path.name] = (stat.st_mtime_ns, stat.st_size)
    # Reading SC_.mdb through Access may change its time, so it is not here
    ini = scr_folder / "Project.ini"
    if stamps and ini.exists():
        stat = ini.stat()
        stamps[ini.name] = (stat.st_mtime_ns, stat.st_size)
    return stamps


def _with_click_names(message: str, saved: StrippedSave) -> str:
    """Return *message*, followed by CLICK's name for each subroutine that it names."""
    numbers = sorted({int(number) for number in _SUB_NAME_RE.findall(message)})
    names = [
        f"In the copy, Sub{number} is {saved.subroutines[number - 1]}."
        for number in numbers
        if number <= len(saved.subroutines)
    ]
    return " ".join([message, *names])


def _generate(
    scr_folder: Path,
    rows: Mapping[int, AddressRow],
    analog_inputs: frozenset[str],
    project_dir: Path,
) -> StrippedSave:
    """Write the stripped pyrung project into *project_dir*."""
    from pyrung.click import ladder_to_pyrung_project

    from ..ladder.program import program_save_stripped
    from .analysis_service import _write_analog_inputs, _write_nicknames_csv

    csv_dir = project_dir / "csv"
    csv_dir.mkdir(parents=True)
    saved = program_save_stripped(scr_folder, csv_dir)
    nickname_csv = _write_nicknames_csv(
        csv_dir, {key: _stripped_row(row) for key, row in rows.items()}
    )
    _write_analog_inputs(csv_dir, analog_inputs)
    try:
        ladder_to_pyrung_project(
            csv_dir,
            nickname_csv=nickname_csv,
            analog_inputs=analog_inputs,
            output_dir=project_dir,
            index=True,
            # The copy lies outside CLICK's temp folder, and closing CLICK does not delete it
            workspace_kind="persistent",
        )
    except ValueError as exc:
        # The temporary folder is gone by the time that the user reads this
        message = str(exc).replace(str(project_dir), "the copy")
        message = _with_click_names(message, saved)
        if saved.missing:
            # A Next whose For was left out inside another loop is such an error
            lines = "\n".join(_by_program(saved.missing))
            message += (
                "\n\nThe cause may be a rung that ClickNick left out of the copy:\n"
                f"{lines}\nIn CLICK, save the project under another name. In that new project, "
                "delete or replace the rungs in this list and any For or Next that belongs to "
                "them. Then save in CLICK and export again."
            )
        raise ValueError(message) from exc
    return saved


def export_stripped_project(
    scr_folder: Path,
    db_path: Path,
    destination: Path,
    *,
    keep_out: Iterable[Path] = (),
) -> StrippedExport:
    """Write the stripped copy of the program in *scr_folder* to *destination*.

    *destination* must be new or empty, and outside each folder in *keep_out*. The copy is
    built in a temporary folder beside *destination* and moved there last. If the export
    fails, it leaves nothing at *destination*. The message of an error can hold private names,
    so show it only to the user.
    """
    from ..ladder.codec_warnings import silenced
    from .analysis_service import (
        _read_channel_inputs,
        _read_nickname_rows,
        check_export_folder,
        move_to_export_folder,
    )

    destination = destination.resolve()
    for folder in keep_out:
        if path_in_folder(destination, folder.resolve()):
            raise ValueError(
                f"The export folder is inside {folder}, which belongs to the open project. "
                "Choose another parent folder."
            )
    check_export_folder(destination)
    before = _source_stamps(scr_folder)
    if not before:
        raise FileNotFoundError(
            "The project folder has no Scr*.tmp ladder files. Save the project in CLICK first."
        )
    rows = _read_nickname_rows(db_path)
    hardware: list[str] = []
    analog_inputs = _read_channel_inputs(scr_folder, hardware.append)
    with tempfile.TemporaryDirectory(
        prefix=f".{destination.name}-export-", dir=destination.parent
    ) as stage_root:
        staged = Path(stage_root) / "project"
        # pyrung's warnings and laddercodec's can quote the program
        with silenced():
            saved = _generate(scr_folder, rows, analog_inputs, staged)
        if _source_stamps(scr_folder) != before:
            raise RuntimeError(
                "CLICK saved the project during the export, so nothing was exported. Try again."
            )
        file_count = sum(path.is_file() for path in staged.rglob("*"))
        move_to_export_folder(staged, destination)
    return StrippedExport(file_count, saved.missing, (*saved.doubts, *hardware), saved.older)
