"""Check that the build shows each warning of pyrung's importer, and only its own."""

from __future__ import annotations

import csv
import threading
import warnings
from pathlib import Path

import pytest

from clicknick.ladder import codec_warnings
from clicknick.ladder.codec_warnings import recording_import
from clicknick.services.analysis_service import AnalysisService, _build_graph

_HEADER = [
    "marker", *"ABCDEFGHIJKLMNOPQRSTUVWXYZ", "AA", "AB", "AC", "AD", "AE", "AF"
]  # fmt: skip
# What laddercodec 0.7.1 writes for a CLICK Fill of "A" into TXT1..TXT5 with the code $0D
_RAW_FILL = (
    'raw(Copy,0x2721,1,rows=2,sub=2,6074="A",6075=,6076=TXT1,6077=TXT5,2206=0,11f8=0,'
    "2223=2,3218=8976,2227=0,1221=-1,3216=13,1201=0,0000=)"
)
_FILL_WARNING = (
    "pyrung cannot run the Fill into TXT1 with a termination code in main, rung {rung}. "
    "The simulation skips it."
)
_BRIDGE_WARNING = "The rung has a bridge, a contact that joins two parallel branches."


def _row(marker: str, cells: dict[int, str], instruction: str = "") -> list[str]:
    row = [marker, *[""] * 31, instruction]
    for column, cell in cells.items():
        row[column + 1] = cell
    return row


def _rung(contact: str, instruction: str) -> list[str]:
    return _row("R", {0: contact, **{column: "-" for column in range(1, 31)}}, instruction)


def _bridge() -> list[list[str]]:
    """Return a rung whose contact X005 joins two parallel branches."""
    top = {0: "X001", 1: "T", 2: "X003", 3: "T", **{column: "-" for column in range(4, 31)}}
    return [
        _row("R", top, "out(Y001)"),
        _row("", {1: "X005", 2: "|", 3: "|"}),
        _row("", {0: "X002", 1: "-", 2: "X004"}),
    ]


def _save(monkeypatch, rows: list[list[str]]) -> None:
    """Make ``program_save`` write a main program of *rows*, as CLICK's files would read."""

    def save(_source, destination: Path, *, index: bool) -> None:
        with open(destination / "main.csv", "w", encoding="utf-8", newline="") as out:
            csv.writer(out).writerows([_HEADER, *rows, _rung("-", "end()")])

    monkeypatch.setattr("clicknick.ladder.program.program_save", save)


@pytest.mark.parametrize("persist", [False, True])
def test_the_build_lists_each_import_warning_once(tmp_path, monkeypatch, persist):
    rows = [_rung("X001", _RAW_FILL), *_bridge(), _rung("X002", _RAW_FILL)]
    _save(monkeypatch, rows)
    found: list[str] = []

    _build_graph(
        tmp_path, None, tmp_path / "workspace" if persist else None, on_warning=found.append
    )

    assert len(found) == 1
    lines = found[0].split("\n")
    assert lines[0] == "pyrung warned about CLICK's program while it built the workspace:"
    # pyrung checks every rung for a Fill before it reads the wiring of any rung
    assert lines[1:3] == [
        f"- {_FILL_WARNING.format(rung=1)}",
        f"- {_FILL_WARNING.format(rung=3)}",
    ]
    assert len(lines) == 4
    assert lines[3].startswith(f"- {_BRIDGE_WARNING}")


def test_the_analysis_keeps_the_import_warnings_beside_the_others(tmp_path, monkeypatch):
    _save(monkeypatch, [_rung("X001", _RAW_FILL)])
    (tmp_path / "Project.ini").write_text("not ini", encoding="utf-8")
    service = AnalysisService()
    service.mark_building()

    assert service.build(tmp_path, None, tmp_path / "workspace")

    hardware, imported = service.build_warning.split("\n\n")
    assert "could not read the hardware configuration" in hardware
    assert imported.endswith(f"- {_FILL_WARNING.format(rung=1)}")


def test_a_rung_that_pyrung_refuses_fails_the_build_and_names_the_contact(tmp_path, monkeypatch):
    """pyrung warns about a contact that reaches no output, then refuses the rung."""
    _save(monkeypatch, [_rung("X001", "out(Y001)"), _row("", {0: "X002"})])
    found: list[str] = []

    with pytest.raises(ValueError, match="connect to no output: X002"):
        _build_graph(tmp_path, None, tmp_path / "workspace", on_warning=found.append)

    assert found == []


def test_a_build_with_no_import_warning_adds_none(tmp_path, monkeypatch):
    _save(monkeypatch, [_rung("X001", "out(Y001)")])
    found: list[str] = []

    _build_graph(tmp_path, None, tmp_path / "workspace", on_warning=found.append)

    assert found == []


class LaddercodecWarning(UserWarning):
    """Stands in for a warning that laddercodec issues."""


LaddercodecWarning.__module__ = "laddercodec"


def test_an_import_block_keeps_only_its_own_threads_pyrung_warnings(monkeypatch):
    passed_on: list[str] = []
    monkeypatch.setattr(
        codec_warnings.warnings,
        "warn_explicit",
        lambda message, *_args: passed_on.append(str(message)),
    )
    other = threading.Thread(target=lambda: warnings.warn("from another thread", stacklevel=1))

    with recording_import() as (found, own):
        warnings.warn("from pyrung", stacklevel=1)
        warnings.warn(LaddercodecWarning("from laddercodec"), stacklevel=1)
        warnings.warn("a deprecation", DeprecationWarning, stacklevel=1)
        other.start()
        other.join()

    assert [str(warning) for warning in own] == ["from pyrung"]
    assert [str(warning) for warning in found] == ["from laddercodec"]
    assert sorted(passed_on) == ["a deprecation", "from another thread"]


def test_an_import_block_waits_for_a_laddercodec_block_on_another_thread():
    inside = threading.Event()
    release = threading.Event()
    order: list[str] = []

    def other_block() -> None:
        with codec_warnings.recording():
            inside.set()
            release.wait(5)
            order.append("laddercodec block ends")

    other = threading.Thread(target=other_block)
    other.start()
    inside.wait(5)
    timer = threading.Timer(0.2, release.set)
    timer.start()
    with recording_import():
        order.append("import block starts")
    other.join()

    assert order == ["laddercodec block ends", "import block starts"]
