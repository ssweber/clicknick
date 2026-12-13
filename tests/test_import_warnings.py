"""Check that the build shows each warning of pyrung's importer, and only its own."""

from __future__ import annotations

import csv
import threading
import warnings
from pathlib import Path

import pytest

from clicknick.ladder import codec_warnings
from clicknick.ladder.codec_warnings import recording_import
from clicknick.services.analysis_service import (
    AnalysisService,
    ProgramStop,
    _build_graph,
    program_stops_in,
)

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
    rows = [_rung("X001", _RAW_FILL), _rung("X003", "out(Y001)"), _rung("X002", _RAW_FILL)]
    _save(monkeypatch, rows)
    found: list[str] = []

    _build_graph(
        tmp_path, None, tmp_path / "workspace" if persist else None, on_warning=found.append
    )

    assert len(found) == 1
    lines = found[0].split("\n")
    assert lines[0] == "pyrung warned about CLICK's program while it built the workspace:"
    assert lines[1:] == [
        f"- {_FILL_WARNING.format(rung=1)}",
        f"- {_FILL_WARNING.format(rung=3)}",
    ]


def test_a_bridge_builds_and_the_program_stops_at_it(tmp_path, monkeypatch):
    """CLICK's Syntax Check refuses a bridge with C0001. pyrung keeps it as as_drawn()."""
    _save(monkeypatch, [_rung("X010", "out(Y010)"), *_bridge(), _rung("X007", "out(Y007)")])
    service = AnalysisService()
    service.mark_building()

    assert service.build(tmp_path, None, tmp_path / "workspace")

    assert service.program_stops == (
        ProgramStop("Main Program", 2, "the circuit is not series-parallel", "C0001"),
    )
    assert service.build_warning is None
    tags = service._result.program.dataview().tags
    assert "X010" in tags
    # The scan stops at the bridge, so the rung after it is not in the program
    assert "X007" not in tags


def test_the_analysis_keeps_the_import_warnings_beside_the_others(tmp_path, monkeypatch):
    _save(monkeypatch, [_rung("X001", _RAW_FILL)])
    (tmp_path / "Project.ini").write_text("not ini", encoding="utf-8")
    service = AnalysisService()
    service.mark_building()

    assert service.build(tmp_path, None, tmp_path / "workspace")

    hardware, imported = service.build_warning.split("\n\n")
    assert "could not read the hardware configuration" in hardware
    assert imported.endswith(f"- {_FILL_WARNING.format(rung=1)}")


def test_a_contact_that_feeds_no_box_builds_and_the_program_stops_at_its_rung(
    tmp_path, monkeypatch
):
    """CLICK's Syntax Check refuses the rung with C0202, and the stop names the contact's cell."""
    _save(monkeypatch, [_rung("X001", "out(Y001)"), _row("", {0: "X002"})])
    found: list[str] = []

    _dataview, program, project, _maps = _build_graph(
        tmp_path, None, tmp_path / "workspace", on_warning=found.append
    )

    assert program_stops_in(program, project / "csv") == (
        ProgramStop(
            "Main Program",
            1,
            "row 2, column A in CLICK's numbering: the contact's output reaches no box",
            "C0202",
        ),
    )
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


def test_a_codec_call_on_the_tk_thread_does_not_wait_for_a_running_import(monkeypatch):
    """The stand-in import blocks until the Tk thread's codec call has ended."""
    passed_on: list[str] = []
    monkeypatch.setattr(
        codec_warnings.warnings,
        "warn_explicit",
        lambda message, *_args: passed_on.append(str(message)),
    )
    filters = list(warnings.filters)
    showwarning = warnings.showwarning
    importing = threading.Event()
    codec_call_ended = threading.Event()
    order: list[str] = []
    lists: dict[str, list[str]] = {}

    def build() -> None:
        with recording_import() as (found, own):
            warnings.warn("pyrung before", stacklevel=1)
            importing.set()
            codec_call_ended.wait(5)
            warnings.warn(LaddercodecWarning("laddercodec in the build"), stacklevel=1)
            warnings.warn("pyrung after", stacklevel=1)
            order.append("import ends")
        lists["build found"] = [str(warning) for warning in found]
        lists["build own"] = [str(warning) for warning in own]

    worker = threading.Thread(target=build)
    worker.start()
    assert importing.wait(5)
    with codec_warnings.recording() as found:
        warnings.warn(LaddercodecWarning("laddercodec on Tk"), stacklevel=1)
        warnings.warn("plain on Tk", stacklevel=1)
    order.append("codec call ends")
    tk_found = [str(warning) for warning in found]
    codec_call_ended.set()
    worker.join(10)

    assert order == ["codec call ends", "import ends"]
    assert tk_found == ["laddercodec on Tk"]
    assert lists["build found"] == ["laddercodec in the build"]
    assert lists["build own"] == ["pyrung before", "pyrung after"]
    # Passed on when the import ends, because the import was still open
    assert passed_on == ["plain on Tk"]
    assert warnings.filters == filters
    assert warnings.showwarning is showwarning


def test_a_library_that_turns_warnings_off_across_a_block_keeps_its_own_change():
    """Thread C stands in for a library's catch_warnings() with "ignore", such as pyrung's
    export in Check Program. C starts before the block opens and ends while it is open."""
    filters = list(warnings.filters)
    showwarning = warnings.showwarning
    c_started, block_open, c_ended = threading.Event(), threading.Event(), threading.Event()

    def library_call() -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            c_started.set()
            assert block_open.wait(5)
        c_ended.set()

    c = threading.Thread(target=library_call)
    c.start()
    assert c_started.wait(5)
    with codec_warnings.recording():
        block_open.set()
        assert c_ended.wait(5)
    c.join(5)

    assert warnings.filters == filters
    assert warnings.showwarning is showwarning
    # record=True leaves the filters as they are, so "ignore" would hide the warning
    with warnings.catch_warnings(record=True) as seen:
        warnings.warn("after the block", stacklevel=1)
    assert [str(record.message) for record in seen] == ["after the block"]


def test_silenced_drops_only_its_own_threads_warnings(monkeypatch):
    passed_on: list[str] = []
    monkeypatch.setattr(
        codec_warnings.warnings,
        "warn_explicit",
        lambda message, *_args: passed_on.append(str(message)),
    )
    other = threading.Thread(target=lambda: warnings.warn("from another thread", stacklevel=1))

    with codec_warnings.silenced():
        warnings.warn("quotes the program", stacklevel=1)
        other.start()
        other.join()

    assert passed_on == ["from another thread"]
