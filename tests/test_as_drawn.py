"""A rung that CLICK's Syntax Check refuses, which pyrung keeps as ``as_drawn()``.

The build succeeds and each view of the program stops at that rung. ``rung apply`` writes the
rung back as CLICK drew it, so an unchanged rung is never a change, and a nickname that only
that rung uses survives.
"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from pyclickplc.addresses import get_addr_key
from pyclickplc.banks import DataType

from clicknick.data.address_store import AddressStore
from clicknick.data.data_source import CsvDataSource
from clicknick.live import rung_commands
from clicknick.live.dispatch import DispatchContext, dispatch
from clicknick.models.address_row import AddressRow
from clicknick.services import analysis_service
from clicknick.services.analysis_service import (
    ProgramStop,
    click_rung_number,
    filter_stop_notice,
    program_stops_in,
    simulation_stop_notice,
)
from clicknick.services.program_check import check_stop_notes, project_check_text
from clicknick.services.program_stops import read_program_stops
from clicknick.services.rung_diff import compare_bundle, load_bundle
from clicknick.utils import mdb_operations

_HEADER = [
    "marker", *"ABCDEFGHIJKLMNOPQRSTUVWXYZ", "AA", "AB", "AC", "AD", "AE", "AF"
]  # fmt: skip
_BRIDGE_REASON = "the circuit is not series-parallel"


def _row(marker: str, cells: dict[int, str], instruction: str = "") -> list[str]:
    row = [marker, *[""] * 31, instruction]
    for column, cell in cells.items():
        row[column + 1] = cell
    return row


def _wire(contact: str, instruction: str, marker: str = "R") -> list[str]:
    return _row(marker, {0: contact, **{column: "-" for column in range(1, 31)}}, instruction)


def _bridge(comment: str) -> list[list[str]]:
    """Return a rung whose contact X005 joins two parallel branches. CLICK refuses it (C0001)."""
    top = {0: "X001", 1: "T", 2: "X003", 3: "T", **{column: "-" for column in range(4, 31)}}
    return [
        ["#", comment],
        _row("R", top, "out(Y001)"),
        _row("", {1: "X005", 2: "|", 3: "|"}),
        _row("", {0: "X002", 1: "-", 2: "X004"}),
    ]


# CLICK's rung 1 holds two wires, which pyrung splits into two rungs. Rungs 2 to 5 are a For
# loop, which pyrung holds as one rung. So the bridge is CLICK's rung 8 and pyrung's rung 6.
_MAIN = [
    _wire("X010", "out(Y010)"),
    _wire("X011", "out(Y011)", marker=""),
    _wire("C20", "for(3)"),
    _wire("C21", "out(C121)"),
    _wire("C22", "out(C122)"),
    _wire("-", "next()"),
    ["#", "A note"],
    _wire("-", "NOP"),
    _wire("C30", 'call("Sub One")'),
    *_bridge("The bridge that CLICK refuses"),
    _wire("X007", "out(Y007)"),
    _wire("-", "end()"),
]
_SUB = [
    _wire("C39", "out(C40)"),
    *_bridge("The same bridge in a subroutine"),
    _wire("-", "return()"),
]


def _nickname_rows() -> dict[int, AddressRow]:
    return {
        get_addr_key("X", 5): AddressRow(
            "X",
            5,
            nickname="Bridge_Eye",
            comment="Only the bridge reads it",
            data_type=DataType.BIT,
        ),
        get_addr_key("Y", 7): AddressRow(
            "Y", 7, nickname="Lamp", comment="After the bridge", data_type=DataType.BIT
        ),
    }


def _build(tmp_path: Path, monkeypatch, main: list[list[str]], sub: list[list[str]] | None):
    """Build the workspace from CLICK's programs *main* and *sub*. Return the program and folder."""

    def save(_source, destination: Path, *, index: bool) -> None:
        programs = {destination / "main.csv": main}
        if sub is not None:
            (destination / "subroutines").mkdir(exist_ok=True)
            programs[destination / "subroutines" / "Sub One.csv"] = sub
        for path, rows in programs.items():
            with open(path, "w", encoding="utf-8", newline="") as out:
                csv.writer(out).writerows([_HEADER, *rows])

    monkeypatch.setattr("clicknick.ladder.program.program_save", save)
    monkeypatch.setattr(analysis_service, "_read_nickname_rows", lambda _db: _nickname_rows())
    click_folder = tmp_path / "click"
    click_folder.mkdir(exist_ok=True)
    _dataview, program, project, _maps = analysis_service._build_graph(
        click_folder, click_folder / "SC_.mdb", tmp_path / "workspace"
    )
    return program, project


@pytest.fixture
def built(tmp_path, monkeypatch):
    return _build(tmp_path, monkeypatch, _MAIN, _SUB)


@pytest.fixture
def simple(tmp_path, monkeypatch):
    """A main program with one rung before the bridge and one after it."""
    main = [
        _wire("X010", "out(Y010)"),
        *_bridge("The bridge that CLICK refuses"),
        _wire("X007", "out(Y007)"),
        _wire("-", "end()"),
    ]
    return _build(tmp_path, monkeypatch, main, None)


def test_each_stop_names_clicks_rung_and_its_refusal(built):
    program, project = built

    assert program_stops_in(program, project / "csv") == (
        ProgramStop("Main Program", 8, _BRIDGE_REASON, "C0001"),
        ProgramStop("Sub One", 2, _BRIDGE_REASON, "C0001"),
    )
    # The scan stops at the bridge, so no view holds the rungs after it
    assert "Lamp" not in program.dataview().tags


def test_a_stop_without_clicks_csv_names_no_rung_number(built, tmp_path):
    program, _project = built

    stops = program_stops_in(program, None)
    assert stops == (
        ProgramStop("Main Program", None, _BRIDGE_REASON, "C0001"),
        ProgramStop("Sub One", None, _BRIDGE_REASON, "C0001"),
    )
    assert str(stops[0]) == "a rung of Main Program"
    # A folder without the program's CSV gives no number either
    assert program_stops_in(program, tmp_path / "nothing")[1].rung is None


def test_the_number_is_that_of_the_rung_with_the_same_rows(tmp_path):
    (tmp_path / "subroutines").mkdir()
    rows = [_HEADER, _wire("C1", "out(Y001)"), *_bridge("Odd"), _wire("-", "return()")]
    with open(tmp_path / "subroutines" / "Sub One.csv", "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(rows)
    # pyrung writes the rows without the blank cells at their end, and a rung's first cell as R
    drawn = [
        ["#", "Odd"],
        *(row[: max(i for i, cell in enumerate(row) if cell) + 1] for row in rows[3:6]),
    ]

    assert click_rung_number(tmp_path, "sub one", drawn) == 2
    assert click_rung_number(tmp_path, "Sub One", [["#", "Other"], *drawn[1:]]) is None
    assert click_rung_number(tmp_path, None, drawn) is None


def test_the_notices_give_clicks_reason_and_error_and_say_to_redraw():
    refused = ProgramStop("Main Program", 8, _BRIDGE_REASON, "C0001")

    assert filter_stop_notice((refused,)) == (
        "CLICK's Syntax Check refuses rung 8 of Main Program: the circuit is not "
        "series-parallel (C0001). This filter covers only the rungs before it. To include the "
        "rest, redraw that rung in CLICK until its Syntax Check passes. Then save."
    )
    assert check_stop_notes([refused]) == [
        "CLICK's Syntax Check refuses rung 8 of Main Program: the circuit is not "
        "series-parallel (C0001). In Main Program, the checks cover only the rungs before it. "
        "To include the rest, redraw that rung in CLICK until its Syntax Check passes. Then "
        "save."
    ]
    # The PLC does not run the rung either, so the notice says nothing about what the PLC runs
    assert simulation_stop_notice((refused,)) == (
        "CLICK's Syntax Check refuses rung 8 of Main Program: the circuit is not "
        "series-parallel (C0001). The simulation does not run the rungs after it in that "
        "program. If only those rungs use an X or Y point, the panel can leave it out. To "
        "simulate the rest, redraw that rung in CLICK until its Syntax Check passes. Then save."
    )
    assert ProgramStop("Main Program", 3, "a reason.", None).refusal_sentence() == (
        "CLICK's Syntax Check refuses rung 3 of Main Program: a reason."
    )


def test_a_notice_of_both_kinds_of_stop_names_the_rung_that_each_fix_is_for():
    refused = ProgramStop("Main Program", 8, _BRIDGE_REASON, "C0001")
    other = ProgramStop("Sub One", 2, _BRIDGE_REASON, "C0001")
    unread = ProgramStop("Fill", 2)
    reasons = (
        "ClickNick could not read rung 2 of Fill. CLICK's Syntax Check refuses rung 8 of Main "
        "Program: the circuit is not series-parallel (C0001)."
    )

    assert filter_stop_notice((unread, refused)) == (
        f"{reasons} This filter covers only the rungs before each one. To include the rest, "
        "click the number of rung 2 of Fill in CLICK to select the rung. Then paste the rung "
        "again. Redraw rung 8 of Main Program in CLICK until its Syntax Check passes. Then save."
    )
    assert filter_stop_notice((unread, ProgramStop("Mix", 7), refused, other)).endswith(
        "To include the rest, do this in CLICK for each rung that ClickNick cannot read: click "
        "its number to select the rung, and paste the rung again. Redraw rung 8 of Main "
        "Program and rung 2 of Sub One in CLICK until the Syntax Check passes. Then save."
    )
    # CLICK writes no project with a refused rung to the PLC, so the notice says nothing
    # about what the PLC runs
    assert simulation_stop_notice((unread, refused)) == (
        f"{reasons} The simulation does not run the rungs after each one in its program. If "
        "only those rungs use an X or Y point, the panel can leave it out. To simulate the "
        "rest, click the number of rung 2 of Fill in CLICK to select the rung. Then paste the "
        "rung again. Redraw rung 8 of Main Program in CLICK until its Syntax Check passes. "
        "Then save."
    )


def test_a_notice_of_several_refused_rungs_says_to_redraw_each_one():
    stops = (
        ProgramStop("Main Program", 8, _BRIDGE_REASON, "C0001"),
        ProgramStop("Sub One", 2, _BRIDGE_REASON, "C0001"),
    )

    assert filter_stop_notice(stops).endswith(
        "This filter covers only the rungs before each one. To include the rest, redraw each "
        "of those rungs in CLICK until its Syntax Check passes. Then save."
    )


def test_the_check_notes_each_stop_before_its_findings(built):
    from pyrung.validation import CheckConfig

    program, project = built

    lines = project_check_text(program, CheckConfig(), project / "csv").splitlines()

    assert lines[0].startswith(
        "NOTE: CLICK's Syntax Check refuses rung 8 of Main Program: the circuit is not "
        "series-parallel (C0001). In Main Program, the checks cover only the rungs before it."
    )
    assert lines[1].startswith("NOTE: CLICK's Syntax Check refuses rung 2 of Sub One: ")
    assert lines[2].startswith("Check Program: ")


def test_the_simulator_reads_each_stop_from_src_plc(built):
    _program, project = built

    assert read_program_stops(project) == (
        ProgramStop("Main Program", 8, _BRIDGE_REASON, "C0001"),
        ProgramStop("Sub One", 2, _BRIDGE_REASON, "C0001"),
    )


def test_rung_apply_writes_each_refused_rung_back_as_click_drew_it(built):
    _program, project = built

    output = rung_commands._run_export(project)

    comparison = compare_bundle(load_bundle(output), project / "csv")
    assert comparison.compared
    assert set(comparison.changes) == {"main.csv", "subroutines/Sub One.csv"}
    assert all(change.differences == () for change in comparison.changes.values())
    assert comparison.only_in_click == {}
    assert comparison.missing_in_click == frozenset()


def test_an_edit_before_the_refused_rung_changes_only_that_rung(simple):
    _program, project = simple
    main = project / "src" / "plc" / "main.py"
    source = main.read_text(encoding="utf-8")
    assert source.count("with rung(X010):") == 1
    main.write_text(source.replace("with rung(X010):", "with rung(X007):"), encoding="utf-8")

    output = rung_commands._run_export(project)

    change = compare_bundle(load_bundle(output), project / "csv").changes["main.csv"]
    assert [code for code in change.opcodes if code[0] != "equal"] == [("replace", 0, 1, 0, 1)]


def test_a_nickname_that_only_the_refused_rung_uses_survives(simple):
    _program, project = simple
    key = get_addr_key("X", 5)

    output = rung_commands._run_export(project)

    exported = CsvDataSource(str(output / "nicknames.csv")).load_all_addresses()
    assert exported[key].nickname == "Bridge_Eye"
    assert exported[key].comment == "Only the bridge reads it"
    assert "name='Bridge_Eye'" in (project / "src" / "plc" / "tags.py").read_text(encoding="utf-8")


class _DataSource:
    supports_used_field = True
    stored_row = staticmethod(mdb_operations.stored_row)
    file_path = "test.mdb"
    is_read_only = False
    is_database = True

    def load_all_addresses(self):
        return _nickname_rows()

    def save_changes(self, rows, changed_fields):
        return len(rows)


class _Analysis:
    is_available = True

    def __init__(self, project_dir):
        self.project_dir = project_dir


def test_tag_apply_finds_no_change_in_an_unedited_workspace(simple):
    _program, project = simple
    store = AddressStore(_DataSource())
    store.load_initial_data()
    ctx = DispatchContext(store=store, analysis=_Analysis(project))

    assert "no changes" in dispatch(ctx, "tag apply")
    assert store.get_dirty_keys() == set()
    assert store.visible_state[get_addr_key("X", 5)].nickname == "Bridge_Eye"


def test_rung_apply_refuses_a_refused_rung_that_pyrung_cannot_export(simple):
    """pyrung's export still checks what CLICK refuses on any rung, such as a long comment."""
    _program, project = simple
    main = project / "src" / "plc" / "main.py"
    source = main.read_text(encoding="utf-8")
    long = "x" * 1500
    assert source.count("#,The bridge that CLICK refuses") == 1
    main.write_text(source.replace("#,The bridge that CLICK refuses", f"#,{long}"), "utf-8")

    with pytest.raises(ValueError) as raised:
        rung_commands._run_export(project)

    assert "The comment is too long: CLICK would store 1500 bytes" in str(raised.value)
    # Only undecoded() gets ClickNick's own refusal
    assert "ClickNick cannot export" not in str(raised.value)
