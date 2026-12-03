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


@pytest.mark.parametrize(("typed", "written"), [("Fh", "Fh"), ("Eh", "0Eh"), ("1Eh", "01Eh")])
def test_a_hex_constant_copied_into_txt_round_trips(tmp_path, typed, written):
    """pyrung writes a zero before a number that ends in E, which laddercodec reads the same."""
    code, out = _round_trip(tmp_path, [_row("-", f"copy({typed},TXT1,{_TO_TEXT})")])

    assert f"copy(0x{typed[:-1]}, TXT1" in code
    assert out == [("-", f"copy({written},TXT1,{_TO_TEXT})")] or out == [
        ("", f"copy({written},TXT1,{_TO_TEXT})")
    ]
