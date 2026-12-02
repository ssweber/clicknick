"""Export a copy of CLICK's saved program that holds no names and no comments.

The copy is built from CLICK's files. It is not made by deleting from a workspace, where a
private file could be missed. Every file is stripped before it is written.
"""

from __future__ import annotations

import re
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from ..utils.click_temp import path_in_folder, scr_files

if TYPE_CHECKING:
    from ..ladder.program import MissingRung, StrippedSave
    from ..models.address_row import AddressRow

# The notice lists at most this many missing rungs
_MISSING_LISTED = 10
# The notice lists at most this many doubts
_DOUBTS_LISTED = 10
_NUMBER_RE = re.compile(r"[-+]?([0-9]+\.?[0-9]*|\.[0-9]+)(E[-+]?[0-9]+)?", re.IGNORECASE)
_HEX_RE = re.compile(r"[0-9A-F]{1,4}h?", re.IGNORECASE)
_SUB_NAME_RE = re.compile(r"\bSub([1-9][0-9]*)\b", re.IGNORECASE)


@dataclass(frozen=True)
class StrippedExport:
    """Result of export_stripped_project()."""

    file_count: int
    missing: tuple[MissingRung, ...] = ()
    # What else may be missing. Each line can hold private names.
    doubts: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        """True if ClickNick knows of nothing that the copy lacks."""
        return not self.missing and not self.doubts

    def notice(self) -> str:
        """Return what the user needs to know about the copy before they share it."""
        text = (
            "The copy is CLICK's last save without nicknames, Address Comments, rung comments, "
            "the PLC name, the project name and subroutine names. Each character in a TXT "
            "startup value is x. The other startup values are unchanged. Before you share the "
            "copy, check its instructions for text and IP addresses that you want to keep "
            "private."
        )
        if self.doubts:
            doubts = list(self.doubts[:_DOUBTS_LISTED])
            if len(self.doubts) > len(doubts):
                doubts.append(f"and {len(self.doubts) - len(doubts)} more")
            lines = "\n".join(f"  {line}" for line in doubts)
            text = f"The copy may be incomplete:\n{lines}\n\n{text}"
        if not self.missing:
            return text
        count = len(self.missing)
        shown = [str(item) for item in self.missing[:_MISSING_LISTED]]
        if count > len(shown):
            shown.append(f"and {count - len(shown)} more")
        at_least = "At least " if any(item.to_the_end for item in self.missing) else ""
        if count == 1:
            head, them = f"{at_least}1 rung is", "it"
            place = "its place"
        else:
            head, them = f"{at_least}{count} rungs are", "them"
            place = "place of each one"
        lines = "\n".join(f"  {item}" for item in shown)
        stands = ""
        if any(item.replaced for item in self.missing):
            if not all(item.replaced for item in self.missing):
                place = "place of each of the others"
            stands = f"An undecoded() marker or an empty rung stands in {place}.\n"
        return (
            f"{head} missing from the copy, because ClickNick cannot copy {them} from CLICK:\n"
            f"{lines}\n{stands}\n{text}"
        )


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
        raise ValueError(_with_click_names(message, saved)) from exc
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
    return StrippedExport(file_count, saved.missing, (*saved.doubts, *hardware))
