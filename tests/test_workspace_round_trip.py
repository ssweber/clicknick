"""Check that a generated workspace writes back the ladder CSV that it was generated from."""

from __future__ import annotations

import csv
import os
import subprocess
import sys
from pathlib import Path

import pytest

from clicknick.services.analysis_service import _regenerate_persisted_project, _write_nicknames_csv

_HEADER = [
    "marker", *"ABCDEFGHIJKLMNOPQRSTUVWXYZ", "AA", "AB", "AC", "AD", "AE", "AF"
]  # fmt: skip
_TO_TEXT = "convert=to_text(suppress_zero=1,termination_code=none)"


def _row(contact: str, instruction: str) -> list[str]:
    pin = instruction.startswith(".")
    return ["" if pin else "R", contact, *["" if pin else "-"] * 30, instruction]


def _round_trip(folder: Path, rows: list[list[str]]) -> tuple[str, list[tuple[str, str]]]:
    """Generate a workspace from *rows* and run its ``project_to_csv.py``.

    Return the code of its main program. Also return the contact and the instruction of each
    row that came out.
    """
    csv_dir = folder / "csv"
    csv_dir.mkdir()
    with open(csv_dir / "main.csv", "w", encoding="utf-8", newline="") as out:
        csv.writer(out).writerows([_HEADER, *rows, _row("-", "end()")])
    workspace = folder / "workspace"
    nicknames = _write_nicknames_csv(csv_dir, {})
    _regenerate_persisted_project(csv_dir, nicknames, workspace, analog_inputs=frozenset())
    code = (workspace / "src" / "plc" / "main.py").read_text(encoding="utf-8")
    run = subprocess.run(
        [sys.executable, "project_to_csv.py"],
        cwd=workspace,
        env=dict(os.environ, PYTHONPATH=str(workspace / "src")),
        capture_output=True,
        text=True,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert run.returncode == 0, run.stdout + run.stderr
    (main,) = [path for path in workspace.rglob("main.csv") if "csv_output" in str(path)]
    with open(main, encoding="utf-8", newline="") as lines:
        written = list(csv.reader(lines))[1:]
    return code, [(row[1], row[-1]) for row in written if row[-1] != "end()"]


def test_immediate_contacts_round_trip(tmp_path):
    rows = [
        _row("X116.immediate", "out(C1)"),
        _row("X001", "on_delay(T1,TD1,preset=1000,unit=Tms)"),
        _row("X002.immediate", ".reset()"),
        _row("X003", "count_up(CT1,CTD1,preset=3)"),
        _row("~X004.immediate", ".reset()"),
        _row("X005", "count_up(CT2,CTD2,preset=3)"),
        _row("X006.immediate", ".down()"),
        _row("X007.immediate", ".reset()"),
    ]

    code, written = _round_trip(tmp_path, rows)

    assert "immediate(X116)" in code
    contacts = [contact for contact, _ in written]
    assert contacts == [
        "immediate(X116)",
        "X001",
        "immediate(X002)",
        "X003",
        "~immediate(X004)",
        "X005",
        "immediate(X006)",
        "immediate(X007)",
    ]


@pytest.mark.parametrize("typed", ["Fh", "Eh", "1Eh"])
def test_a_hex_constant_copied_into_txt_round_trips(tmp_path, typed):
    """The export writes the hex digits that CLICK holds, with no zero added before an E."""
    code, out = _round_trip(tmp_path, [_row("-", f"copy({typed},TXT1,{_TO_TEXT})")])

    assert f"copy(0x{typed[:-1]}, TXT1" in code
    assert out == [("-", f"copy({typed},TXT1,{_TO_TEXT})")]


# Each token is how laddercodec writes a Copy Binary rung that CLICK 4.00 saved.
_COPY_BINARY = [
    "copy(000Fh,TXT1,convert=to_binary)",
    "copy(Fh,TXT1,convert=to_binary(termination_code=$0D))",
    "copy(15,TXT1,convert=to_binary(termination_code=$0D))",
]


@pytest.mark.parametrize("token", _COPY_BINARY)
def test_a_copy_binary_into_txt_that_click_saved_round_trips(tmp_path, token):
    """pyrung used to drop the zeros of 000Fh and to refuse a termination code here."""
    _code, out = _round_trip(tmp_path, [_row("X001", token)])

    assert out == [("X001", token)]


@pytest.mark.parametrize(
    ("source", "low_byte"),
    [("Fh", "\x0f"), ("15", "\x0f"), ("000Fh", "\x0f"), ("4142h", "\x42")],
)
def test_a_copy_binary_with_a_termination_code_writes_two_txts(tmp_path, source, low_byte):
    """A PLC was observed to write the low byte, then the end character, and nothing more."""
    token = f"copy({source},TXT1,convert=to_binary(termination_code=$0D))"
    from pyrung import PLC
    from pyrung.click import ladder_to_pyrung

    with open(tmp_path / "main.csv", "w", encoding="utf-8", newline="") as out:
        csv.writer(out).writerows([_HEADER, _row("X001", token), _row("-", "end()")])
    names: dict = {}
    exec(compile(ladder_to_pyrung(tmp_path), "main", "exec"), names)
    plc = PLC(names["logic"])
    plc.patch({"X001": True})

    tags = plc.step().tags

    written = {name: value for name, value in tags.items() if name.startswith("TXT") and value}
    assert written == {"TXT1": low_byte, "TXT2": "\r"}
