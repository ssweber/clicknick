"""Tests for AnalysisService — mapping and query methods.

The full pipeline (Scr*.tmp → pyrung → graph) requires real ladder files,
so these tests focus on the mapping and query layers using a mock graph.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pyclickplc import read_csv
from pyclickplc.addresses import get_addr_key, iter_address_slots, parse_address
from pyclickplc.banks import MEMORY_TYPE_TO_DATA_TYPE, DataType
from pyrung import Program
from pyrung.click import (
    SystemNicknameRepair,
    SystemNicknameRepairRequired,
    ladder_to_pyrung_project,
)

from clicknick.connection_session import no_workspace_reason
from clicknick.live.tag_commands import _export_tags
from clicknick.models.address_row import AddressRow
from clicknick.services.analysis_service import (
    AnalysisResult,
    AnalysisService,
    AnalysisStatus,
    ProgramStop,
    _build_graph,
    _build_tag_addr_key_map,
    _clean_generated,
    _publish_generated_project,
    _regenerate_persisted_project,
    _write_nicknames_csv,
    filter_stop_notice,
    undecoded_rungs_in,
)
from clicknick.services.project_workspace import (
    WorkspaceMissingError,
    backup_plc_source,
    generated_source_state_path,
    older_plc_backups,
    plc_backup_dir,
    plc_source_is_modified,
    write_export_stamp,
)
from clicknick.services.pyrung_pin import installed_pyrung_version, is_release, pin_pyrung
from clicknick.services.workspace_guide import (
    AGENTS_GUIDE,
    BUILD_FAILED_FILE,
    CLICKNICK_CLI_PERMISSION,
    GUIDE_FILES,
    README_GUIDE,
    agents_guide,
    allow_clicknick_cli,
    readme_guide,
    write_guides,
)
from clicknick.services.workspace_mirror import (
    ProjectWorkspaceConfig,
    save_project_workspace_config,
)
from clicknick.services.workspace_service import get_workspace_status
from clicknick.simulation_session import SimulationSession


class TestBuildTagAddrKeyMap:
    """The tag map comes from the same nickname snapshot as the generated code."""

    def test_maps_nicknames(self, tmp_path):
        y1, y2 = get_addr_key("Y", 1), get_addr_key("Y", 2)
        rows = {
            y1: AddressRow(memory_type="Y", address=1, nickname="MotorOut"),
            y2: AddressRow(memory_type="Y", address=2, nickname="PumpRun"),
        }
        tag_to_key, key_to_tag = _build_tag_addr_key_map(_write_nicknames_csv(tmp_path, rows))
        assert tag_to_key["MotorOut"] == y1
        assert tag_to_key["PumpRun"] == y2
        assert key_to_tag[y1] == "MotorOut"

    def test_a_blank_sd132_with_a_comment_is_a_tag_named_by_its_address(self, tmp_path):
        # pyclickplc 0.11.0 listed a blank name as an old name for SD132, and pyrung refused it.
        sd132 = get_addr_key("SD", 132)
        rows = {
            sd132: AddressRow(
                memory_type="SD", address=132, nickname="", comment="note", data_type=DataType.INT
            )
        }

        _tag_to_key, key_to_tag = _build_tag_addr_key_map(_write_nicknames_csv(tmp_path, rows))

        assert key_to_tag[sd132] == "SD132"

    def test_unnamed_addresses_fall_back_to_display_address(self):
        tag_to_key, key_to_tag = _build_tag_addr_key_map(None)
        x1 = get_addr_key("X", 1)
        assert tag_to_key["X001"] == x1
        assert key_to_tag[x1] == "X001"

    def test_names_are_the_tags_pyrung_reads_from_the_snapshot(self, tmp_path):
        """The tag map names each tag as the installed pyrung does, whatever it does with spaces."""
        from pyrung.click import TagMap

        rows = {
            get_addr_key("C", 1): AddressRow(memory_type="C", address=1, nickname="Pump "),
            get_addr_key("C", 2): AddressRow(memory_type="C", address=2, nickname=" Fan"),
            get_addr_key("C", 3): AddressRow(memory_type="C", address=3, nickname="Motor"),
            get_addr_key("C", 4): AddressRow(memory_type="C", address=4, nickname="  "),
        }
        nickname_csv = _write_nicknames_csv(tmp_path, rows)
        pyrung_names = {
            get_addr_key(*parse_address(entry.hardware.name)): entry.logical.name
            for entry in TagMap.from_nickname_file(nickname_csv).tags()
        }

        _tag_to_key, key_to_tag = _build_tag_addr_key_map(nickname_csv)

        # If pyrung gives an address no tag, the map names it by its address. The generated code
        # does the same.
        assert {key: key_to_tag[key] for key in rows} == {
            key: pyrung_names.get(key, row.display_address) for key, row in rows.items()
        }

    @pytest.mark.parametrize("named", [True, False])
    def test_a_system_point_has_the_name_of_its_system_tag(self, tmp_path, named):
        """The program names SC1 ``sys.always_on``, whatever CLICK calls it."""
        sc1, sd21 = get_addr_key("SC", 1), get_addr_key("SD", 21)
        sc20 = get_addr_key("SC", 20)
        rows = {
            sc1: AddressRow(memory_type="SC", address=1, nickname="_Always_ON"),
            sd21: AddressRow(
                memory_type="SD", address=21, nickname="_RTC_Month", data_type=DataType.INT
            ),
            sc20: AddressRow(memory_type="SC", address=20, nickname="_I/O Module Error"),
        }

        tag_to_key, key_to_tag = _build_tag_addr_key_map(
            _write_nicknames_csv(tmp_path, rows) if named else None
        )

        assert (key_to_tag[sc1], key_to_tag[sd21]) == ("sys.always_on", "rtc.month")
        assert (tag_to_key["sys.always_on"], tag_to_key["rtc.month"]) == (sc1, sd21)
        assert "_RTC_Month" not in tag_to_key
        # pyrung has no system tag for SC20 or SC12
        assert key_to_tag[sc20] == ("_I/O Module Error" if named else "SC20")
        assert key_to_tag[get_addr_key("SC", 12)] == "SC12"

    def test_an_unnamed_slot_of_a_block_has_the_name_the_program_gives_it(self, tmp_path):
        """pyrung names the slots of a ``:block`` range after the block.

        The tag map uses the same names.
        """
        rows = {
            get_addr_key("C", 1): AddressRow("C", 1, nickname="Fill_A", comment="<Fill:block>"),
            get_addr_key("C", 4): AddressRow("C", 4, comment="</Fill:block>"),
            get_addr_key("DS", 5): AddressRow(
                "DS", 5, comment="<Empty:block />", data_type=DataType.INT
            ),
        }

        tag_to_key, key_to_tag = _build_tag_addr_key_map(_write_nicknames_csv(tmp_path, rows))

        names = [key_to_tag[get_addr_key("C", n)] for n in range(1, 6)]
        assert names == ["Fill_A", "Fill2", "Fill3", "Fill4", "C5"]
        assert key_to_tag[get_addr_key("DS", 5)] == "Empty1"
        assert tag_to_key["Fill3"] == get_addr_key("C", 3)
        assert "C3" not in tag_to_key

    def test_covers_every_address_slot(self):
        tag_to_key, key_to_tag = _build_tag_addr_key_map(None)
        assert len(key_to_tag) == sum(1 for _ in iter_address_slots())
        assert len(tag_to_key) == len(key_to_tag)

    def test_pyrung_reads_a_row_at_every_address_that_the_snapshot_can_hold(self, tmp_path):
        """Check that pyrung reads a row at every address that the snapshot can hold.

        pyclickplc's ``read_csv`` refuses a row whose Address or Data Type CLICK would not write.

        Each address here has its bank's type, as CLICK's SC_.mdb gives it. The comments keep
        a space or a tab at their ends, and hold a comma, a double quote and a line break. The
        Text values are a space, a comma, a double quote and a tab.
        """
        from pyrung.click import TagMap

        comments = [" lead", "trail ", "\tTab", "a,b", 'say "hi"', "line1\r\nline2", ""]
        texts = [" ", ",", '"', "\t", "a", ""]
        rows = {}
        for n, (memory_type, address) in enumerate(iter_address_slots()):
            data_type = MEMORY_TYPE_TO_DATA_TYPE[memory_type]
            rows[get_addr_key(memory_type, address)] = AddressRow(
                memory_type,
                address,
                nickname=f"Tag{n}",
                comment=comments[n % len(comments)],
                data_type=data_type,
                initial_value=texts[n % len(texts)] if data_type == DataType.TXT else "",
            )

        tag_map = TagMap.from_nickname_file(_write_nicknames_csv(tmp_path, rows))

        names = {
            get_addr_key(*parse_address(entry.hardware.name)): entry.logical.name
            for entry in tag_map.tags()
        }
        assert names.items() <= {key: row.nickname for key, row in rows.items()}.items()
        # pyrung keeps its own names for some of CLICK's SC and SD system points, and lists no tag
        # there.
        assert {rows[key].memory_type for key in rows.keys() - names.keys()} == {"SC", "SD"}


@dataclass(frozen=True)
class _FakeDataView:
    """The part of pyrung's ``DataView`` that AnalysisService queries."""

    roles: dict[str, str]
    cones: dict[str, dict[str, frozenset[str]]]
    tags: frozenset[str] = frozenset()

    def _of(self, tags) -> _FakeDataView:
        return replace(self, tags=frozenset(tags))

    def _role(self, role: str) -> _FakeDataView:
        return self._of(tag for tag in self.tags if self.roles[tag] == role)

    def inputs(self) -> _FakeDataView:
        return self._role("input")

    def terminals(self) -> _FakeDataView:
        return self._role("terminal")

    def pivots(self) -> _FakeDataView:
        return self._role("pivot")

    def isolated(self) -> _FakeDataView:
        return self._role("isolated")

    def upstream(self, tag: str) -> _FakeDataView:
        return self._of(self.cones["upstream"].get(tag, frozenset()))

    def downstream(self, tag: str) -> _FakeDataView:
        return self._of(self.cones["downstream"].get(tag, frozenset()))


def _make_service_with_mock_graph(
    tag_roles: dict[str, str],
    tag_to_addr_key: dict[str, int],
    upstream: dict[str, frozenset[str]] | None = None,
    downstream: dict[str, frozenset[str]] | None = None,
) -> AnalysisService:
    """Create an AnalysisService whose program's DataView is a fake."""
    dataview = _FakeDataView(
        roles=dict(tag_roles),
        cones={"upstream": upstream or {}, "downstream": downstream or {}},
        tags=frozenset(tag_roles),
    )

    addr_key_to_tag = {v: k for k, v in tag_to_addr_key.items()}

    svc = AnalysisService()
    svc._result = AnalysisResult(
        dataview=dataview,
        program=MagicMock(),
        tag_to_addr_key=dict(tag_to_addr_key),
        addr_key_to_tag=addr_key_to_tag,
    )
    return svc


class TestAnalysisServiceRoleQueries:
    def setup_method(self):
        self.svc = _make_service_with_mock_graph(
            tag_roles={
                "Sensor1": "input",
                "Sensor2": "input",
                "MotorOut": "terminal",
                "Logic1": "pivot",
                "Orphan": "isolated",
            },
            tag_to_addr_key={
                "Sensor1": 100,
                "Sensor2": 200,
                "MotorOut": 300,
                "Logic1": 400,
                "Orphan": 500,
            },
        )

    def test_input_keys(self):
        assert self.svc.get_role_keys("input") == {100, 200}

    def test_output_keys(self):
        assert self.svc.get_role_keys("output") == {300}

    def test_pivot_keys(self):
        assert self.svc.get_role_keys("pivot") == {400}

    def test_isolated_keys(self):
        assert self.svc.get_role_keys("isolated") == {500}

    def test_unknown_role(self):
        assert self.svc.get_role_keys("bogus") == set()

    def test_role_cache(self):
        result1 = self.svc.get_role_keys("input")
        result2 = self.svc.get_role_keys("input")
        assert result1 is result2

    def test_unmapped_tag_excluded(self):
        svc = _make_service_with_mock_graph(
            tag_roles={"Mapped": "input", "Unmapped": "input"},
            tag_to_addr_key={"Mapped": 100},
        )
        assert svc.get_role_keys("input") == {100}


class TestAnalysisServiceGraphQueries:
    def test_upstream_keys(self):
        svc = _make_service_with_mock_graph(
            tag_roles={"A": "input", "B": "pivot", "C": "terminal"},
            tag_to_addr_key={"A": 100, "B": 200, "C": 300},
            upstream={"C": frozenset({"A", "B"})},
        )
        assert svc.get_upstream_keys("C") == {100, 200}

    def test_downstream_keys(self):
        svc = _make_service_with_mock_graph(
            tag_roles={"A": "input", "B": "pivot", "C": "terminal"},
            tag_to_addr_key={"A": 100, "B": 200, "C": 300},
            downstream={"A": frozenset({"B", "C"})},
        )
        assert svc.get_downstream_keys("A") == {200, 300}

    def test_upstream_unmapped_excluded(self):
        svc = _make_service_with_mock_graph(
            tag_roles={"A": "input", "B": "pivot"},
            tag_to_addr_key={"A": 100},
            upstream={"B": frozenset({"A", "Unmapped"})},
        )
        assert svc.get_upstream_keys("B") == {100}


_SUBROUTINE_PROGRAM = """from pyrung import Bool, Program, call, out, rung, subroutine

with Program(strict=False) as logic:
    with rung(Bool("Permit")):
        out(Bool("Enable"))
    with rung(Bool("Enable")):
        call("Fill")
    with subroutine("Fill"):
        with rung(Bool("Level")):
            out(Bool("Valve"))
"""


class TestAnalysisServiceCallSiteCones:
    """``upstream:`` and ``downstream:`` stop at the rung that calls a subroutine."""

    @pytest.fixture()
    def svc(self) -> AnalysisService:
        namespace: dict[str, object] = {}
        exec(compile(_SUBROUTINE_PROGRAM, "<program>", "exec"), namespace)  # noqa: S102
        program = namespace["logic"]
        assert isinstance(program, Program)
        tag_to_addr_key = {"Permit": 1, "Enable": 2, "Level": 3, "Valve": 4}
        svc = AnalysisService()
        svc._result = AnalysisResult(
            dataview=program.dataview(),
            program=program,
            tag_to_addr_key=tag_to_addr_key,
            addr_key_to_tag={key: tag for tag, key in tag_to_addr_key.items()},
        )
        return svc

    def test_upstream_of_a_subroutine_write_stops_at_the_call_condition(self, svc):
        # Enable is the call rung's condition. Permit, which writes Enable, is left out.
        assert svc.get_upstream_keys("Valve") == {2, 3}

    def test_downstream_of_a_call_condition_reaches_what_the_subroutine_writes(self, svc):
        assert svc.get_downstream_keys("Enable") == {4}
        # Only the tag that you start from crosses into the subroutine.
        assert svc.get_downstream_keys("Permit") == {2}

    def test_roles_come_from_the_dataview(self, svc):
        assert svc.get_role_keys("input") == {1, 3}
        assert svc.get_role_keys("output") == {4}
        assert svc.known_tag_names() == frozenset({"Permit", "Enable", "Level", "Valve"})


# pyrung source as ladder_to_pyrung writes it for a main program and a subroutine that each hold
# laddercodec's marker. The marker stands in for CLICK's rung 3 of main and rung 2 of Fill Tank.
_MARKER_PROGRAM = """from pyrung import Bool, Program, call, out, rung, subroutine
from pyrung.click import undecoded

with Program(strict=False) as logic:
    with rung(Bool("Permit")):
        out(Bool("Enable"))
    with rung(Bool("Enable")):
        call("Fill Tank")
    with rung():
        undecoded("bad record", rung=2, stop="end")
    with rung(Bool("Enable")):
        out(Bool("Late"))
    with subroutine("Fill Tank"):
        with rung(Bool("Level")):
            out(Bool("Valve"))
        with rung():
            undecoded("bad compare", rung=1, stop="return")
        with rung(Bool("Valve")):
            out(Bool("Drain"))
"""


def _run_source(source: str) -> Program:
    namespace: dict[str, object] = {}
    exec(compile(source, "<program>", "exec"), namespace)  # noqa: S102
    program = namespace["logic"]
    assert isinstance(program, Program)
    return program


class TestUndecodedRungs:
    """The views and Check Program stop at each rung that pyrung's undecoded() stands in for."""

    def test_each_marker_names_clicks_program_and_rung(self):
        program = _run_source(_MARKER_PROGRAM)

        assert undecoded_rungs_in(program) == (
            ProgramStop("Main Program", 3),
            ProgramStop("Fill Tank", 2),
        )
        # pyrung leaves out the rungs after each marker, so the views stop there
        assert "Late" not in program.dataview().tags
        assert "Drain" not in program.dataview().tags

    def test_a_program_with_no_marker_has_none(self):
        assert undecoded_rungs_in(_run_source(_SUBROUTINE_PROGRAM)) == ()

    def test_the_filter_notice_names_each_rung(self):
        main, sub, other = (
            ProgramStop("Main Program", 3),
            ProgramStop("Fill Tank", 2),
            ProgramStop("Mix", 7),
        )

        assert filter_stop_notice(()) == ""
        assert filter_stop_notice((main,)) == (
            "ClickNick could not read rung 3 of Main Program. "
            "This filter covers only the rungs before it. "
            "To include the rest, click that rung's number in CLICK to select the rung. "
            "Then paste the rung again and save."
        )
        assert filter_stop_notice((main, sub)) == (
            "ClickNick could not read rung 3 of Main Program and rung 2 of Fill Tank. "
            "This filter covers only the rungs before each one. "
            "To include the rest, do this in CLICK for each rung that ClickNick cannot read: "
            "click its number to select the rung, and paste the rung again. Then save."
        )
        assert filter_stop_notice((main, sub, other)).startswith(
            "ClickNick could not read rung 3 of Main Program, rung 2 of Fill Tank and rung 7 of "
            "Mix. "
        )

    def test_a_check_takes_its_rungs_from_the_result_that_it_checked(self):
        """A build that finishes during the check does not change which rungs the check reports."""
        program = _run_source(_MARKER_PROGRAM)
        checked = (ProgramStop("Main Program", 2),)
        later = AnalysisResult(
            dataview=program.dataview(), program=program, stops=(ProgramStop("Fill", 9),)
        )
        svc = AnalysisService()

        class _Program:
            def check(self, select):
                svc._result = later
                return "the report"

        svc._result = AnalysisResult(dataview=program.dataview(), program=_Program(), stops=checked)

        run = svc.run_validation()

        assert run is not None
        assert run.report == "the report"
        assert run.stops == checked

    def test_the_build_keeps_the_markers_and_pyrungs_notice(self, monkeypatch, tmp_path):
        program = _run_source(_MARKER_PROGRAM)
        programs = iter([program, _run_source(_SUBROUTINE_PROGRAM)])
        monkeypatch.setattr(
            "clicknick.services.analysis_service._build_graph",
            lambda *_a, **_k: ((p := next(programs)).dataview(), p, tmp_path, ({}, {})),
        )
        svc = AnalysisService()
        assert svc.program_stops == ()
        assert svc.undecoded_notice == ""

        assert svc.build(tmp_path, None)

        assert svc.program_stops == (
            ProgramStop("Main Program", 3),
            ProgramStop("Fill Tank", 2),
        )
        assert svc.undecoded_notice.splitlines() == [
            "laddercodec could not decode CLICK rung 3 of the main program: bad record. "
            "undecoded() stands in for that rung at main rung 3 in pyrung. Each scan ends at "
            "this rung, so no rung after it in main runs.",
            "laddercodec could not decode CLICK rung 2 of its subroutine: bad compare. "
            "undecoded() stands in for that rung at subroutine 'Fill Tank' rung 2 in pyrung. "
            "The subroutine returns at this rung, so no rung after it runs.",
        ]

        # CLICK saved the program again with every rung readable
        assert svc.build(tmp_path, None)

        assert svc.program_stops == ()
        assert svc.undecoded_notice == ""


@pytest.mark.parametrize("named", [True, False])
def test_the_workspace_keeps_each_address_retentive_setting_and_initial_value(tmp_path, named):
    # The program uses C1, C2, DS1, DS2, T1, TD1, T2 and TD2.
    # The other addresses are only configured.
    settings = {
        "C1": (True, ""),
        "C2": (False, "1"),
        "DS1": (False, "42"),
        "DS2": (True, ""),
        "DS3": (False, "5"),
        "T1": (True, ""),
        "TD1": (True, ""),
        "T2": (True, ""),
        "TD2": (False, "5"),
        "T5": (True, ""),
        "TD5": (True, ""),
        "CT2": (False, ""),
        "CTD2": (False, "9"),
    }
    rows = {}
    for name, (retentive, initial) in settings.items():
        memory_type, address = parse_address(name)
        rows[get_addr_key(memory_type, address)] = AddressRow(
            memory_type,
            address,
            nickname=f"Tag_{name}" if named else "",
            data_type=MEMORY_TYPE_TO_DATA_TYPE[memory_type],
            initial_value=initial,
            retentive=retentive,
        )
    columns = [*(chr(ord("A") + n) for n in range(26)), "AA", "AB", "AC", "AD", "AE", "AF"]
    lines = [",".join(["marker", *columns])]
    for contact, output in [
        ("C1", "copy(DS1,DS2)"),
        ("C2", "out(C1)"),
        ("C1", "on_delay(T1,TD1,preset=1000,unit=Tms)"),
        ("C1", "on_delay(T2,TD2,preset=1000,unit=Tms)"),
    ]:
        lines.append(",".join(["R", contact, *["-"] * 30, f'"{output}"']))
    (tmp_path / "main.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    nickname_csv = _write_nicknames_csv(tmp_path, rows)

    files = ladder_to_pyrung_project(tmp_path, nickname_csv=nickname_csv, index=True)
    plc = tmp_path / "plc"
    plc.mkdir()
    (plc / "tags.py").write_text(files["src/plc/tags.py"], encoding="utf-8")
    exported = tmp_path / "exported.csv"
    _export_tags(plc, exported)

    def kept(path):
        return {
            key: (row.nickname, row.retentive, row.initial_value)
            for key, row in read_csv(path).items()
        }

    assert kept(exported) == kept(nickname_csv)


def test_the_build_runs_a_program_that_holds_a_timer(monkeypatch, tmp_path):
    """The generated code names the timer in its call, so it runs from a string."""

    def save(_scr_folder, csv_dir, **_kwargs):
        columns = [*(chr(ord("A") + n) for n in range(26)), "AA", "AB", "AC", "AD", "AE", "AF"]
        rung = ["R", "C1", *["-"] * 30, '"on_delay(T1,TD1,preset=1000,unit=Tms)"']
        (csv_dir / "main.csv").write_text(
            f"{','.join(['marker', *columns])}\n{','.join(rung)}\n", encoding="utf-8"
        )
        return SimpleNamespace(programs=[])

    monkeypatch.setattr("clicknick.ladder.program.program_save", save)

    _dataview, program, _project_dir, _tag_maps = _build_graph(tmp_path, None)

    assert isinstance(program, Program)


class TestAnalysisServiceLifecycle:
    def test_not_available_initially(self):
        svc = AnalysisService()
        assert not svc.is_available
        assert svc.get_role_keys("input") == set()
        assert svc.get_upstream_keys("X") == set()
        assert svc.known_tag_names() == frozenset()

    def test_invalidate(self):
        svc = _make_service_with_mock_graph(
            tag_roles={"A": "input"},
            tag_to_addr_key={"A": 100},
        )
        assert svc.is_available
        svc.invalidate()
        assert not svc.is_available

    def test_a_system_point_is_found_by_tag_name_or_address(self):
        sd21, sc4 = get_addr_key("SD", 21), get_addr_key("SC", 4)
        svc = AnalysisService()
        maps = {"rtc.month": sd21, "sys.clock_10ms": sc4, "Rinse": get_addr_key("C", 1)}
        svc._result = AnalysisResult(
            dataview=SimpleNamespace(tags={"rtc.month", "Rinse"}),
            program=MagicMock(),
            tag_to_addr_key=maps,
            addr_key_to_tag={key: tag for tag, key in maps.items()},
        )

        for text in ("rtc.month", "SD21", "sd21"):
            assert svc.known_tag(text) == "rtc.month", text
        assert svc.known_tag("Rinse") == "Rinse"
        for text in ("SC4", "C1", "Drain"):
            assert svc.known_tag(text) is None, text

    def test_known_tag_names(self):
        svc = _make_service_with_mock_graph(
            tag_roles={"A": "input", "B": "pivot", "C": "terminal"},
            tag_to_addr_key={"A": 100, "B": 200},
        )
        assert svc.known_tag_names() == frozenset({"A", "B"})


class TestAnalysisStatus:
    """The status machine views poll to tell 'still building' from 'failed'."""

    def test_starts_idle(self):
        svc = AnalysisService()
        assert svc.status is AnalysisStatus.IDLE
        assert svc.error is None
        assert not svc.is_available

    def test_mark_failed_records_reason(self):
        svc = AnalysisService()
        svc.mark_failed("No saved ladder files.")
        assert svc.status is AnalysisStatus.FAILED
        assert svc.error == "No saved ladder files."
        assert not svc.is_available

    def test_build_failure_records_reason_and_reraises(self, monkeypatch, tmp_path):
        svc = AnalysisService()

        def _boom(*_args, **_kwargs):
            msg = "bad rung"
            raise ValueError(msg)

        monkeypatch.setattr("clicknick.services.analysis_service._build_graph", _boom)
        with pytest.raises(ValueError, match="bad rung"):
            svc.build(tmp_path, None)

        assert svc.status is AnalysisStatus.FAILED
        assert svc.error == "ValueError: bad rung"
        assert "bad rung" in (svc.error_detail or "")
        assert not svc.is_available

    def test_build_failure_exposes_structured_system_nickname_repairs(self, monkeypatch, tmp_path):
        svc = AnalysisService()
        repair = SystemNicknameRepair(
            memory_type="SD",
            address=132,
            current="_Port1_AL_Denied_Count",
            replacement="_Port1_AL_Denied_No1_Cnt",
        )

        def _needs_repair(*_args, **_kwargs):
            raise SystemNicknameRepairRequired((repair,))

        monkeypatch.setattr("clicknick.services.analysis_service._build_graph", _needs_repair)
        with pytest.raises(SystemNicknameRepairRequired):
            svc.build(tmp_path, None)

        assert svc.status is AnalysisStatus.FAILED
        assert svc.system_nickname_repairs == (repair,)
        assert "CLICK system nicknames need repair" in (svc.error or "")

    @pytest.mark.parametrize("wrapped", ["raised", "cause", "context"])
    def test_a_build_refusing_an_old_comment_form_asks_for_upgrade_project(
        self, monkeypatch, tmp_path, wrapped
    ):
        from pyrung.click import OldCommentFormError

        svc = AnalysisService()

        def _old_form(*_args, **_kwargs):
            error = OldCommentFormError("profile=ramp:up=1", "Level at DF1")
            if wrapped == "raised":
                raise error
            try:
                raise error
            except OldCommentFormError as exc:
                # With "context", the RuntimeError's cause is a different error. Only its context
                # leads back to pyrung's error.
                cause = exc if wrapped == "cause" else KeyError("other")
                raise RuntimeError("project load failed") from cause

        monkeypatch.setattr("clicknick.services.analysis_service._build_graph", _old_form)
        with pytest.raises((OldCommentFormError, RuntimeError)):
            svc.build(tmp_path, None)

        assert svc.status is AnalysisStatus.FAILED
        assert svc.needs_comment_upgrade
        svc.mark_building()
        assert not svc.needs_comment_upgrade

    def test_another_failure_does_not_ask_for_upgrade_project(self, monkeypatch, tmp_path):
        svc = AnalysisService()

        def _fails(*_args, **_kwargs):
            raise ValueError("bad rung")

        monkeypatch.setattr("clicknick.services.analysis_service._build_graph", _fails)
        with pytest.raises(ValueError):
            svc.build(tmp_path, None)
        assert not svc.needs_comment_upgrade

    def test_build_success_is_ready(self, monkeypatch, tmp_path):
        svc = AnalysisService()
        monkeypatch.setattr(
            "clicknick.services.analysis_service._build_graph",
            lambda *_a, **_k: (MagicMock(), MagicMock(), tmp_path, ({}, {})),
        )
        svc.build(tmp_path, None)
        assert svc.status is AnalysisStatus.READY
        assert svc.error is None
        assert svc.is_available

    @pytest.mark.parametrize("fails", [False, True])
    def test_a_build_asked_for_since_keeps_it_building(self, monkeypatch, tmp_path, fails):
        """If a save queues a build while another build runs, the running build publishes the
        earlier save.
        """
        svc = AnalysisService()
        outcomes = iter([fails, False])

        def _graph(*_args, **_kwargs):
            if next(outcomes):
                raise ValueError("bad rung")
            return MagicMock(), MagicMock(), tmp_path, ({}, {})

        monkeypatch.setattr("clicknick.services.analysis_service._build_graph", _graph)
        first = svc.mark_building()
        second = svc.mark_building()  # CLICK saved while the first build runs

        if fails:
            with pytest.raises(ValueError):
                svc.build(tmp_path, None, serves=first)
        else:
            assert svc.build(tmp_path, None, serves=first)
        assert svc.status is AnalysisStatus.BUILDING
        assert svc.error is None
        svc.mark_failed("selection unreadable", serves=first)
        assert svc.status is AnalysisStatus.BUILDING

        assert svc.build(tmp_path, None, serves=second)
        assert svc.status is AnalysisStatus.READY

    @pytest.mark.parametrize("fails", [False, True])
    def test_a_request_failing_before_it_is_queued_waits_for_the_build_running(
        self, monkeypatch, tmp_path, fails
    ):
        """CLICK saves while a build runs and the save's database is not found."""
        svc = AnalysisService()
        during: list[AnalysisStatus] = []

        def _graph(*_args, on_project_generated=None, **_kwargs):
            svc.mark_failed("No Click project database found.")
            during.append(svc.status)
            if fails:
                raise ValueError("bad rung")
            return MagicMock(), MagicMock(), tmp_path, ({}, {})

        monkeypatch.setattr("clicknick.services.analysis_service._build_graph", _graph)
        serves = svc.mark_building()

        if fails:
            with pytest.raises(ValueError):
                svc.build(tmp_path, None, serves=serves)
        else:
            assert svc.build(tmp_path, None, serves=serves), "the build was discarded"
            assert svc.is_available
        assert during == [AnalysisStatus.BUILDING]
        assert svc.status is AnalysisStatus.FAILED
        assert svc.error == "No Click project database found."
        # The failed request is a save the workspace does not hold.
        assert not svc.project_is_current

    @pytest.mark.parametrize("fails", [False, True])
    def test_a_request_failing_during_a_build_writes_the_note(self, monkeypatch, tmp_path, fails):
        """The build publishes the workspace, then the request's failure makes it older."""
        workspace = tmp_path / "Conveyor"
        (workspace / "src" / "plc").mkdir(parents=True)
        svc = AnalysisService()

        def _graph(*_args, on_project_generated=None, **_kwargs):
            on_project_generated(workspace, ({}, {}))
            svc.mark_failed("No Click project database found.")
            if fails:
                raise ValueError("bad rung")
            return MagicMock(), MagicMock(), workspace, ({}, {})

        monkeypatch.setattr("clicknick.services.analysis_service._build_graph", _graph)
        serves = svc.mark_building()

        if fails:
            with pytest.raises(ValueError):
                svc.build(tmp_path, None, persist_dir=workspace, serves=serves)
        else:
            assert svc.build(tmp_path, None, persist_dir=workspace, serves=serves)
        assert not svc.project_is_current
        assert svc.failure_note_written
        note = (workspace / BUILD_FAILED_FILE).read_text(encoding="utf-8")
        assert "    No Click project database found.\n" in note

    def test_a_failed_request_waits_for_the_build_queued_before_it(self, monkeypatch, tmp_path):
        svc = AnalysisService()
        monkeypatch.setattr(
            "clicknick.services.analysis_service._build_graph",
            lambda *_a, **_k: (MagicMock(), MagicMock(), tmp_path, ({}, {})),
        )
        first = svc.mark_building()
        second = svc.mark_building()
        svc.mark_failed("No saved ladder files.")

        assert svc.build(tmp_path, None, serves=first)
        assert svc.status is AnalysisStatus.BUILDING
        svc.mark_failed("selection unreadable", serves=second)  # its build never ran
        assert svc.status is AnalysisStatus.FAILED
        assert svc.error == "No saved ladder files."

    def test_a_later_request_replaces_a_failed_one(self, monkeypatch, tmp_path):
        svc = AnalysisService()
        monkeypatch.setattr(
            "clicknick.services.analysis_service._build_graph",
            lambda *_a, **_k: (MagicMock(), MagicMock(), tmp_path, ({}, {})),
        )
        first = svc.mark_building()
        svc.mark_failed("No saved ladder files.")
        second = svc.mark_building()

        assert svc.build(tmp_path, None, serves=first)
        assert svc.status is AnalysisStatus.BUILDING
        assert svc.build(tmp_path, None, serves=second)
        assert svc.status is AnalysisStatus.READY
        assert svc.error is None

    def test_failed_rebuild_keeps_previous_result(self, monkeypatch, tmp_path):
        """A failed rebuild must not take working analysis away from open windows."""
        svc = AnalysisService()
        monkeypatch.setattr(
            "clicknick.services.analysis_service._build_graph",
            lambda *_a, **_k: (MagicMock(), MagicMock(), tmp_path, ({}, {})),
        )
        svc.build(tmp_path, None)
        assert svc.is_available

        def _boom(*_args, **_kwargs):
            raise RuntimeError("conversion broke")

        monkeypatch.setattr("clicknick.services.analysis_service._build_graph", _boom)
        with pytest.raises(RuntimeError):
            svc.build(tmp_path, None)

        assert svc.status is AnalysisStatus.FAILED
        assert svc.is_available, "previous good result was discarded"

    def test_invalidate_clears_error(self):
        svc = AnalysisService()
        svc.mark_failed("nope")
        svc.invalidate()
        assert svc.status is AnalysisStatus.IDLE
        assert svc.error is None

    def test_invalidated_inflight_build_cannot_publish_stale_result(self, monkeypatch, tmp_path):
        svc = AnalysisService()

        def _build_then_switch(*_args, **_kwargs):
            svc.invalidate()
            return MagicMock(), MagicMock(), tmp_path / "old-workspace", ({}, {})

        monkeypatch.setattr("clicknick.services.analysis_service._build_graph", _build_then_switch)

        svc.build(tmp_path, None)

        assert svc.status is AnalysisStatus.IDLE
        assert not svc.is_available
        assert svc.project_dir is None


class TestBuildValidation:
    @pytest.mark.parametrize(
        ("code", "error_type", "message"),
        [
            (
                'raise TypeError("reset() requires at least one condition")',
                TypeError,
                "requires at least one condition",
            ),
            ("with rung(:", SyntaxError, "invalid syntax"),
            ("logic = object()", TypeError, "must define logic as a pyrung Program"),
        ],
    )
    def test_invalid_generated_code_remains_available_for_editing(
        self, monkeypatch, tmp_path, code, error_type, message
    ):
        source = tmp_path / "src" / "plc" / "main.py"
        source.parent.mkdir(parents=True)
        source.write_text("# existing workspace edits\n", encoding="utf-8")
        monkeypatch.setattr("clicknick.ladder.program.program_save", MagicMock())
        monkeypatch.setattr("pyrung.click.ladder_to_pyrung", lambda *_a, **_k: code)

        def generate(_csv_dir, *, output_dir, **_kwargs):
            generated_source = output_dir / "src" / "plc" / "main.py"
            generated_source.parent.mkdir(parents=True)
            generated_source.write_text(code, encoding="utf-8")

        monkeypatch.setattr("pyrung.click.ladder_to_pyrung_project", generate)
        svc = AnalysisService()

        with pytest.raises(error_type, match=message):
            svc.build(tmp_path, None, persist_dir=tmp_path)

        assert svc.status is AnalysisStatus.FAILED
        assert not svc.is_available
        assert "Traceback" in svc.error_detail
        assert svc.project_dir == tmp_path
        assert source.read_text(encoding="utf-8") == code
        assert (tmp_path / "backup" / "src" / "plc" / "main.py").read_text(
            encoding="utf-8"
        ) == "# existing workspace edits\n"

        exported = tmp_path.parent / f"{tmp_path.name}-export"
        svc.export_project(exported)
        assert (exported / "src" / "plc" / "main.py").read_text(encoding="utf-8") == code

        svc.invalidate()
        assert svc.project_dir is None

    def test_graph_failure_keeps_generated_project_available(self, monkeypatch, tmp_path):
        monkeypatch.setattr("clicknick.ladder.program.program_save", MagicMock())
        monkeypatch.setattr(
            "pyrung.click.ladder_to_pyrung",
            lambda *_a, **_k: "from pyrung import Program\nwith Program() as logic:\n    pass\n",
        )
        monkeypatch.setattr(
            Program, "dataview", MagicMock(side_effect=ValueError("unsupported instruction"))
        )
        project = tmp_path / "workspace"
        regenerate = MagicMock(return_value=project)
        monkeypatch.setattr(
            "clicknick.services.analysis_service._regenerate_persisted_project", regenerate
        )

        svc = AnalysisService()
        with pytest.raises(ValueError, match="unsupported instruction"):
            svc.build(tmp_path, None, persist_dir=project)

        regenerate.assert_called_once()
        assert svc.project_dir == project
        assert not svc.is_available

    def test_failed_codegen_does_not_expose_preexisting_folder(self, monkeypatch, tmp_path):
        monkeypatch.setattr("clicknick.ladder.program.program_save", MagicMock())
        monkeypatch.setattr("pyrung.click.ladder_to_pyrung", MagicMock(return_value="logic = None"))
        monkeypatch.setattr(
            "clicknick.services.analysis_service._regenerate_persisted_project",
            MagicMock(side_effect=ValueError("codegen failed")),
        )
        svc = AnalysisService()

        with pytest.raises(ValueError, match="codegen failed"):
            svc.build(tmp_path, None, persist_dir=tmp_path)

        assert svc.project_dir is None

    def test_invalidated_build_cannot_publish_workspace_path(self, monkeypatch, tmp_path):
        svc = AnalysisService()

        def build_then_switch(*_args, on_project_generated, **_kwargs):
            svc.invalidate()
            on_project_generated(tmp_path, ({}, {}))
            raise ValueError("old project failed")

        monkeypatch.setattr("clicknick.services.analysis_service._build_graph", build_then_switch)
        with pytest.raises(ValueError, match="old project failed"):
            svc.build(tmp_path, None)

        assert svc.status is AnalysisStatus.IDLE
        assert svc.project_dir is None
        assert not svc.project_is_current
        assert svc.project_tag_to_addr_key == {}

    def test_a_rebuild_failing_after_publishing_names_tags_as_the_workspace_does(
        self, monkeypatch, tmp_path
    ):
        """When nicknames are swapped in CLICK, the workspace on disk already uses the new names."""
        ds1, ds2 = get_addr_key("DS", 1), get_addr_key("DS", 2)

        def rows(first: str, second: str) -> tuple[dict[str, int], dict[int, str]]:
            return {first: ds1, second: ds2}, {ds1: first, ds2: second}

        def build_graph(names: tuple[dict[str, int], dict[int, str]], fails: bool):
            def build(*_args, on_project_generated, **_kwargs):
                on_project_generated(tmp_path, names)
                if fails:
                    raise ValueError("graph failed")
                return MagicMock(), MagicMock(), tmp_path, names

            return build

        svc = AnalysisService()
        monkeypatch.setattr(
            "clicknick.services.analysis_service._build_graph",
            build_graph(rows("Fill", "Drain"), fails=False),
        )
        svc.build(tmp_path, None, persist_dir=tmp_path)
        assert svc.project_tag_to_addr_key["Fill"] == ds1
        assert svc.project_is_current

        monkeypatch.setattr(
            "clicknick.services.analysis_service._build_graph",
            build_graph(rows("Drain", "Fill"), fails=True),
        )
        with pytest.raises(ValueError):
            svc.build(tmp_path, None, persist_dir=tmp_path)

        assert svc.project_tag_to_addr_key["Fill"] == ds2
        assert svc.project_addr_key_to_tag[ds2] == "Fill"
        assert svc.tag_to_addr_key["Fill"] == ds1, "the graph's names stay the last good build's"
        assert svc.project_is_current

    def test_a_rebuild_failing_before_publishing_leaves_an_older_workspace(
        self, monkeypatch, tmp_path
    ):
        svc = AnalysisService()
        monkeypatch.setattr(
            "clicknick.services.analysis_service._build_graph",
            lambda *_a, **_k: (MagicMock(), MagicMock(), tmp_path, ({}, {})),
        )
        svc.build(tmp_path, None, persist_dir=tmp_path)

        def _boom(*_args, **_kwargs):
            raise RuntimeError("conversion broke")

        monkeypatch.setattr("clicknick.services.analysis_service._build_graph", _boom)
        with pytest.raises(RuntimeError):
            svc.build(tmp_path, None, persist_dir=tmp_path)

        assert svc.project_dir == tmp_path
        assert not svc.project_is_current

        serves = svc.mark_building()
        svc.mark_failed("selection unreadable", serves=serves)  # its build never ran
        assert not svc.project_is_current


class TestGeneration:
    """Bumped whenever the generated project folder starts being rewritten."""

    def test_starts_at_zero(self):
        assert AnalysisService().generation == 0

    def test_bumps_on_each_build_attempt(self, monkeypatch, tmp_path):
        svc = AnalysisService()
        monkeypatch.setattr(
            "clicknick.services.analysis_service._build_graph",
            lambda *_a, **_k: (MagicMock(), MagicMock(), tmp_path, ({}, {})),
        )
        svc.build(tmp_path, None)
        assert svc.generation == 1
        svc.build(tmp_path, None)
        assert svc.generation == 2

    def test_bumps_even_when_the_build_fails(self, monkeypatch, tmp_path):
        """The folder is wiped before the failure, so readers must still notice."""
        svc = AnalysisService()

        def _boom(*_args, **_kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr("clicknick.services.analysis_service._build_graph", _boom)
        with pytest.raises(RuntimeError):
            svc.build(tmp_path, None)
        assert svc.generation == 1


class TestProjectExport:
    @staticmethod
    def _ready_service(project_dir):
        svc = AnalysisService()
        svc._result = AnalysisResult(
            dataview=MagicMock(),
            program=MagicMock(),
            project_dir=project_dir,
        )
        svc._status = AnalysisStatus.READY
        return svc

    def test_copies_project_without_disposable_environment(self, tmp_path):
        source = tmp_path / "active"
        (source / "src" / "plc").mkdir(parents=True)
        (source / "src" / "plc" / "main.py").write_text("logic\n", encoding="utf-8")
        (source / "tests").mkdir()
        (source / "tests" / "test_logic.py").write_text("test\n", encoding="utf-8")
        (source / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
        (source / ".venv").mkdir()
        (source / ".venv" / "marker").write_text("large\n", encoding="utf-8")
        (source / "tests" / "__pycache__").mkdir()
        (source / "tests" / "__pycache__" / "test.pyc").write_bytes(b"cache")

        destination = tmp_path / "exported"
        count = self._ready_service(source).export_project(destination)

        assert count == 3
        assert (destination / "src" / "plc" / "main.py").is_file()
        assert (destination / "tests" / "test_logic.py").is_file()
        assert (destination / "pyproject.toml").is_file()
        assert not (destination / ".venv").exists()
        assert not (destination / "tests" / "__pycache__").exists()

    def test_requires_new_or_empty_destination(self, tmp_path):
        source = tmp_path / "active"
        source.mkdir()
        (source / "run.py").write_text("run\n", encoding="utf-8")
        destination = tmp_path / "existing"
        destination.mkdir()
        marker = destination / "keep.txt"
        marker.write_text("keep\n", encoding="utf-8")

        with pytest.raises(FileExistsError, match="already exists and is not empty"):
            self._ready_service(source).export_project(destination)

        assert marker.read_text(encoding="utf-8") == "keep\n"

    def test_discards_staged_copy_if_project_rebuild_starts(self, monkeypatch, tmp_path):
        source = tmp_path / "active"
        source.mkdir()
        (source / "run.py").write_text("run\n", encoding="utf-8")
        destination = tmp_path / "exported"
        svc = self._ready_service(source)
        real_copytree = shutil.copytree

        def copy_and_rebuild(*args, **kwargs):
            result = real_copytree(*args, **kwargs)
            svc._generation += 1
            return result

        monkeypatch.setattr("clicknick.services.analysis_service.shutil.copytree", copy_and_rebuild)

        with pytest.raises(RuntimeError, match="during the export, so nothing was exported"):
            svc.export_project(destination)

        assert not destination.exists()


def test_clean_generated_preserves_entire_tests_directory(tmp_path):
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    custom_test = tests_dir / "test_interlock.py"
    custom_test.write_text("def test_interlock(): pass\n", encoding="utf-8")
    (tests_dir / "conftest.py").write_text("old fixture\n", encoding="utf-8")
    (tests_dir / "test_smoke.py").write_text("old smoke\n", encoding="utf-8")
    test_cache = tests_dir / "__pycache__"
    test_cache.mkdir()
    (test_cache / "cached.pyc").write_bytes(b"cache")
    backup_source = tmp_path / "backup" / "src" / "plc"
    backup_source.mkdir(parents=True)
    (backup_source / "main.py").write_text("proposed logic\n", encoding="utf-8")
    generated_source = tmp_path / "src" / "plc"
    generated_source.mkdir(parents=True)
    (generated_source / "main.py").write_text("old logic\n", encoding="utf-8")

    _clean_generated(tmp_path)

    assert custom_test.is_file()
    assert (tests_dir / "conftest.py").read_text(encoding="utf-8") == "old fixture\n"
    assert (tests_dir / "test_smoke.py").read_text(encoding="utf-8") == "old smoke\n"
    assert (test_cache / "cached.pyc").is_file()
    assert (backup_source / "main.py").read_text(encoding="utf-8") == "proposed logic\n"
    assert not (tmp_path / "src").exists()


def _staged_project(root, source_text: str):
    source = root / "src" / "plc"
    source.mkdir(parents=True)
    (source / "main.py").write_text(source_text, encoding="utf-8")
    (root / "project_to_csv.py").write_text("# generated\n", encoding="utf-8")
    return root


def test_dirty_source_is_snapshotted_before_click_regeneration(tmp_path):
    persist = tmp_path / "pyrung_project"
    first = _staged_project(tmp_path / "first", "generated one\n")
    _publish_generated_project(first, persist)
    (persist / "src" / "plc" / "main.py").write_text("unfinished work\n", encoding="utf-8")

    second = _staged_project(tmp_path / "second", "generated two\n")
    _publish_generated_project(second, persist)

    assert (persist / "src" / "plc" / "main.py").read_text(encoding="utf-8") == ("generated two\n")
    assert (persist / "backup" / "src" / "plc" / "main.py").read_text(
        encoding="utf-8"
    ) == "unfinished work\n"


def test_a_failed_publish_keeps_the_nicknames_that_belong_with_the_code(tmp_path, monkeypatch):
    from clicknick.services import project_workspace

    persist = tmp_path / "pyrung_project"
    first = _staged_project(tmp_path / "first", "generated one\n")
    (first / "nicknames.csv").write_text("first nicknames\n", encoding="utf-8")
    (first / "nicknames.pyrung.csv").write_text("first export\n", encoding="utf-8")
    _publish_generated_project(first, persist)
    second = _staged_project(tmp_path / "second", "generated two\n")
    (second / "nicknames.csv").write_text("second nicknames\n", encoding="utf-8")

    def refuse(_pairs):
        raise PermissionError("main.py is open in another program")

    monkeypatch.setattr(project_workspace, "_replace_trees", refuse)
    with pytest.raises(PermissionError):
        _publish_generated_project(second, persist)

    assert (persist / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "generated one\n"
    assert (persist / "nicknames.csv").read_text(encoding="utf-8") == "first nicknames\n"
    assert (persist / "nicknames.pyrung.csv").read_text(encoding="utf-8") == "first export\n"


def test_edits_backed_up_by_one_save_survive_edits_backed_up_by_the_next(tmp_path):
    persist = tmp_path / "pyrung_project"
    _publish_generated_project(_staged_project(tmp_path / "first", "generated one\n"), persist)
    (persist / "src" / "plc" / "main.py").write_text("edits A, half pasted\n", encoding="utf-8")
    _publish_generated_project(_staged_project(tmp_path / "second", "generated two\n"), persist)
    # Edits B on the regenerated source, without restoring A first.
    (persist / "src" / "plc" / "main.py").write_text("edits B\n", encoding="utf-8")

    _publish_generated_project(_staged_project(tmp_path / "third", "generated three\n"), persist)

    assert (persist / "backup" / "src" / "plc" / "main.py").read_text(
        encoding="utf-8"
    ) == "edits B\n"
    (older,) = older_plc_backups(persist)
    assert (persist / "backup" / "older" / older / "src" / "plc" / "main.py").read_text(
        encoding="utf-8"
    ) == "edits A, half pasted\n"
    assert generated_source_state_path(persist).is_file()


def test_regeneration_preserves_workspace_owned_files(tmp_path):
    persist = tmp_path / "Example Workspace"
    (persist / ".git").mkdir(parents=True)
    (persist / ".git" / "HEAD").write_text("ref: user\n", encoding="utf-8")
    (persist / "tests").mkdir()
    (persist / "tests" / "test_machine.py").write_text("user test\n", encoding="utf-8")
    (persist / "README.md").write_text("user docs\n", encoding="utf-8")
    (persist / "pyproject.toml").write_text("user config\n", encoding="utf-8")

    staged = _staged_project(tmp_path / "staged", "generated\n")
    (staged / "tests").mkdir()
    (staged / "tests" / "test_machine.py").write_text("default test\n", encoding="utf-8")
    (staged / "README.md").write_text("default docs\n", encoding="utf-8")
    (staged / "pyproject.toml").write_text("default config\n", encoding="utf-8")

    _publish_generated_project(staged, persist)

    assert (persist / "src" / "plc" / "main.py").read_text(encoding="utf-8") == ("generated\n")
    assert (persist / ".git" / "HEAD").read_text(encoding="utf-8") == "ref: user\n"
    assert (persist / "tests" / "test_machine.py").read_text(encoding="utf-8") == ("user test\n")
    assert (persist / "README.md").read_text(encoding="utf-8") == "user docs\n"
    assert (persist / "pyproject.toml").read_text(encoding="utf-8") == "user config\n"


_POINTER = "<!-- pyrung:guidance --> Read @AGENTS.pyrung.md first."


def _staged_guidance(path):
    staged = _staged_project(path, "generated\n")
    (staged / "AGENTS.md").write_text(f"# Machine: Line1\n\n{_POINTER}\n", encoding="utf-8")
    (staged / "AGENTS.pyrung.md").write_text("fresh guidance\n", encoding="utf-8")
    return staged


def test_regeneration_rewrites_pyrungs_guidance_and_keeps_the_users(tmp_path):
    persist = tmp_path / "Example Workspace"
    persist.mkdir()
    user = f"# Machine: Line1\n\n{_POINTER}\n\n## Notes\n\nStation 3 prox is flaky.\n"
    (persist / "AGENTS.md").write_text(user, encoding="utf-8")
    (persist / "AGENTS.pyrung.md").write_text("stale guidance\n", encoding="utf-8")

    _publish_generated_project(_staged_guidance(tmp_path / "staged"), persist)

    assert (persist / "AGENTS.md").read_text(encoding="utf-8") == user
    assert (persist / "AGENTS.pyrung.md").read_text(encoding="utf-8") == "fresh guidance\n"


def test_guidance_written_whole_by_an_older_pyrung_moves_aside(tmp_path):
    persist = tmp_path / "Example Workspace"
    persist.mkdir()
    old = (
        "# Machine: Line1\n\n"
        "<!-- pyrung:workspace-lifecycle:start -->\n"
        "temporary guidance\n"
        "<!-- pyrung:workspace-lifecycle:end -->\n\n"
        "Edited by hand.\n"
    )
    (persist / "AGENTS.md").write_text(old, encoding="utf-8")

    staged = _staged_guidance(tmp_path / "staged")
    _publish_generated_project(staged, persist)

    assert (persist / "AGENTS.previous.md").read_text(encoding="utf-8") == old
    assert (persist / "AGENTS.md").read_text(encoding="utf-8") == (
        (staged / "AGENTS.md").read_text(encoding="utf-8")
    )


def test_an_ansi_guidance_file_does_not_stop_the_build(tmp_path):
    persist = tmp_path / "Example Workspace"
    _publish_generated_project(_staged_project(tmp_path / "first", "generated one\n"), persist)
    ansi = (
        "# Line 1\r\n\r\nOven at 180\N{DEGREE SIGN}C, caf\N{LATIN SMALL LETTER E WITH ACUTE}.\r\n"
    )
    (persist / "AGENTS.md").write_bytes(ansi.encode("cp1252"))
    staged = _staged_guidance(tmp_path / "second")
    (staged / "csv").mkdir()
    (staged / "csv" / "main.csv").write_text("rung\n", encoding="utf-8")
    (staged / "src" / "plc" / "main.py").write_text("generated two\n", encoding="utf-8")

    _publish_generated_project(staged, persist)

    assert (persist / "AGENTS.md").read_bytes() == ansi.encode("cp1252")
    assert (persist / "csv" / "main.csv").is_file()
    assert (persist / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "generated two\n"


_MARKER = "<!-- pyrung:guidance -->"
_SEEDS = ("AGENTS.md", "README.md", "CLAUDE.md")


def _marked_line(text: str) -> str:
    return next(line for line in text.splitlines() if _MARKER in line)


def _fresh_seeds(tmp_path, monkeypatch):
    """Return the CLICK files of an invented project, and the seeds of a new workspace."""
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    fresh = tmp_path / "fresh"
    assert AnalysisService().build(scr, scr / "made_up.mdb", fresh)
    return scr, {name: (fresh / name).read_text(encoding="utf-8") for name in _SEEDS}


@pytest.mark.parametrize(
    ("bom", "newline"), [(b"", "\n"), (b"", "\r\n"), (b"\xef\xbb\xbf", "\r\n")]
)
def test_a_build_rewrites_only_the_marked_line_of_the_users_seeds(
    tmp_path, monkeypatch, bom, newline
) -> None:
    """An older workspace gets the links to ClickNick's guides. The user's notes stay."""
    scr, fresh = _fresh_seeds(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    old_line = f"{_MARKER} Read [AGENTS.pyrung.md](AGENTS.pyrung.md) first."
    notes = ["## Notes", "", "Station 3 prox is flaky."]

    def seed(line: str) -> bytes:
        return bom + newline.join(["# Machine: Line1", "", line, "", *notes, ""]).encode("utf-8")

    for name in ("AGENTS.md", "README.md"):
        (workspace / name).write_bytes(seed(old_line))

    assert AnalysisService().build(scr, scr / "made_up.mdb", workspace)

    for name, guide in [("AGENTS.md", AGENTS_GUIDE), ("README.md", README_GUIDE)]:
        new_line = _marked_line(fresh[name])
        assert f"[{guide}]({guide})" in new_line
        assert (workspace / name).read_bytes() == seed(new_line)


def test_a_build_adds_the_guides_to_an_old_one_line_claude_md(tmp_path, monkeypatch) -> None:
    scr, fresh = _fresh_seeds(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")

    assert AnalysisService().build(scr, scr / "made_up.mdb", workspace)

    claude = (workspace / "CLAUDE.md").read_text(encoding="utf-8")
    assert claude == fresh["CLAUDE.md"]
    assert f"@{AGENTS_GUIDE}" in _marked_line(claude)


@pytest.mark.parametrize("marked", [True, False])
def test_a_build_changes_a_users_claude_md_only_on_its_marked_line(
    tmp_path, monkeypatch, marked
) -> None:
    """pyrung's rule: a file with a marked line gets the new line, and any other stays."""
    scr, fresh = _fresh_seeds(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    old_line = f"@AGENTS.pyrung.md {_MARKER}" if marked else "@AGENTS.pyrung.md"
    user = ["@AGENTS.md", "@notes/line1.md", old_line, "Ask before you change a timer.", ""]
    (workspace / "CLAUDE.md").write_text("\n".join(user), encoding="utf-8")

    assert AnalysisService().build(scr, scr / "made_up.mdb", workspace)

    if marked:
        user[2] = _marked_line(fresh["CLAUDE.md"])
    assert (workspace / "CLAUDE.md").read_text(encoding="utf-8") == "\n".join(user)


def test_a_build_leaves_an_ansi_seed_as_it_is(tmp_path, monkeypatch) -> None:
    scr, _fresh = _fresh_seeds(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    ansi = f"# Line 1\r\n\r\n{_MARKER} Old words.\r\n\r\nOven at 180\N{DEGREE SIGN}C.\r\n"
    (workspace / "AGENTS.md").write_bytes(ansi.encode("cp1252"))

    assert AnalysisService().build(scr, scr / "made_up.mdb", workspace)

    assert (workspace / "AGENTS.md").read_bytes() == ansi.encode("cp1252")
    assert (workspace / "src" / "plc").is_dir()


def test_a_seed_that_the_user_changed_during_the_build_stays(tmp_path):
    persist = tmp_path / "Example Workspace"
    persist.mkdir()
    (persist / "AGENTS.md").write_text("edited during the build\n", encoding="utf-8")
    staged = _staged_guidance(tmp_path / "staged")

    _publish_generated_project(staged, persist, {"AGENTS.md": b"as copied in\n"})

    assert (persist / "AGENTS.md").read_text(encoding="utf-8") == "edited during the build\n"


def test_a_folder_that_cannot_be_copied_leaves_the_last_one(tmp_path, monkeypatch):
    """A csv/ file open in Excel used to leave the workspace with no csv/ at all."""
    persist = tmp_path / "pyrung_project"
    first = _staged_project(tmp_path / "first", "generated one\n")
    (first / "csv").mkdir()
    (first / "csv" / "main.csv").write_text("first save\n", encoding="utf-8")
    _publish_generated_project(first, persist)
    second = _staged_project(tmp_path / "second", "generated two\n")
    (second / "csv").mkdir()
    (second / "csv" / "main.csv").write_text("second save\n", encoding="utf-8")
    copytree = shutil.copytree

    def refuse_csv(source, *args, **kwargs):
        if Path(source).name == "csv":
            raise PermissionError("main.csv is open in another program")
        return copytree(source, *args, **kwargs)

    monkeypatch.setattr(shutil, "copytree", refuse_csv)

    with pytest.raises(PermissionError):
        _publish_generated_project(second, persist)

    assert (persist / "csv" / "main.csv").read_text(encoding="utf-8") == "first save\n"
    assert (persist / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "generated one\n"


def _save(root: Path, label: str) -> Path:
    staged = _staged_project(root, f"{label}\n")
    (staged / "csv").mkdir()
    (staged / "csv" / "main.csv").write_text(f"{label}\n", encoding="utf-8")
    (staged / "nicknames.csv").write_text(f"{label}\n", encoding="utf-8")
    return staged


def _assert_workspace_holds(persist: Path, label: str) -> None:
    """csv/ and src/plc come from one save, recorded as its generation."""
    assert (persist / "csv" / "main.csv").read_text(encoding="utf-8") == f"{label}\n"
    assert (persist / "src" / "plc" / "main.py").read_text(encoding="utf-8") == f"{label}\n"
    assert not plc_source_is_modified(persist)


def _edit_after_save_1(tmp_path: Path) -> Path:
    """Return a workspace that save 1 built, with edits in src/plc and an export of them."""
    persist = tmp_path / "pyrung_project"
    _publish_generated_project(_save(tmp_path / "first", "save 1"), persist)
    (persist / "src" / "plc" / "main.py").write_text("edits\n", encoding="utf-8")
    (persist / "csv_output").mkdir()
    (persist / "csv_output" / "main.csv").write_text("exported edits\n", encoding="utf-8")
    (persist / BUILD_FAILED_FILE).write_text("an earlier build failed\n", encoding="utf-8")
    return persist


def test_a_build_of_the_same_program_keeps_the_edits_and_takes_no_backup(tmp_path):
    persist = _edit_after_save_1(tmp_path)
    record = generated_source_state_path(persist).read_bytes()
    unchanged = _save(tmp_path / "again", "save 1")
    (unchanged / "nicknames.csv").write_text("nicknames read again\n", encoding="utf-8")
    (unchanged / "run.py").write_text("# runner\n", encoding="utf-8")
    (persist / "nicknames.pyrung.csv").write_text("export of an older build\n", encoding="utf-8")
    (unchanged / "nicknames.pyrung.csv").write_text("export of this build\n", encoding="utf-8")

    _publish_generated_project(unchanged, persist)

    # The stamp in the kept src/plc names its own export
    assert (persist / "nicknames.pyrung.csv").read_text(
        encoding="utf-8"
    ) == "export of an older build\n"

    assert (persist / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "edits\n"
    assert not plc_backup_dir(persist).exists()
    assert generated_source_state_path(persist).read_bytes() == record
    assert plc_source_is_modified(persist)
    # The export of the edits still matches CLICK's program, so it stays.
    assert (persist / "csv_output" / "main.csv").read_text(encoding="utf-8") == "exported edits\n"
    # The rest of the build still lands.
    assert (persist / "csv" / "main.csv").read_text(encoding="utf-8") == "save 1\n"
    assert (persist / "nicknames.csv").read_text(encoding="utf-8") == "nicknames read again\n"
    assert (persist / "run.py").read_text(encoding="utf-8") == "# runner\n"
    assert not (persist / BUILD_FAILED_FILE).exists()


def test_a_build_of_a_changed_program_backs_up_the_edits_and_replaces_them(tmp_path):
    persist = _edit_after_save_1(tmp_path)

    _publish_generated_project(_save(tmp_path / "second", "save 2"), persist)

    _assert_workspace_holds(persist, "save 2")
    assert (persist / "backup" / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "edits\n"
    assert not (persist / "csv_output").exists()


def test_reload_from_click_replaces_edits_to_the_same_program(tmp_path):
    persist = _edit_after_save_1(tmp_path)

    _publish_generated_project(_save(tmp_path / "again", "save 1"), persist, replace_edits=True)

    _assert_workspace_holds(persist, "save 1")
    assert (persist / "backup" / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "edits\n"
    assert not (persist / "csv_output").exists()


@pytest.mark.parametrize("label", ["save 1", "save 2"])
def test_a_build_replaces_unedited_source_without_a_backup(tmp_path, label):
    persist = tmp_path / "pyrung_project"
    _publish_generated_project(_save(tmp_path / "first", "save 1"), persist)
    (persist / "csv_output").mkdir()

    _publish_generated_project(_save(tmp_path / "second", label), persist)

    _assert_workspace_holds(persist, label)
    assert not plc_backup_dir(persist).exists()
    assert not (persist / "csv_output").exists()


def test_edits_without_a_generation_record_are_backed_up_and_replaced(tmp_path):
    persist = _edit_after_save_1(tmp_path)
    generated_source_state_path(persist).unlink()

    _publish_generated_project(_save(tmp_path / "again", "save 1"), persist)

    _assert_workspace_holds(persist, "save 1")
    assert (persist / "backup" / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "edits\n"


def test_a_locked_nicknames_csv_leaves_csv_and_source_from_one_save(tmp_path, monkeypatch):
    persist = tmp_path / "pyrung_project"
    _publish_generated_project(_save(tmp_path / "first", "save 1"), persist)
    copy2 = shutil.copy2

    def refuse_nicknames(source, *args, **kwargs):
        if Path(source).name == "nicknames.csv":
            raise PermissionError("nicknames.csv is open in another program")
        return copy2(source, *args, **kwargs)

    monkeypatch.setattr(shutil, "copy2", refuse_nicknames)

    with pytest.raises(PermissionError):
        _publish_generated_project(_save(tmp_path / "second", "save 2"), persist)

    _assert_workspace_holds(persist, "save 1")


def test_a_refused_source_rename_puts_csv_back_too(tmp_path, monkeypatch):
    persist = tmp_path / "pyrung_project"
    _publish_generated_project(_save(tmp_path / "first", "save 1"), persist)
    replace = Path.replace

    def refuse_source(self, target):
        if self.name == ".plc.staging":
            raise PermissionError("src/plc is in use")
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", refuse_source)

    with pytest.raises(PermissionError):
        _publish_generated_project(_save(tmp_path / "second", "save 2"), persist)

    _assert_workspace_holds(persist, "save 1")
    assert sorted(path.name for path in persist.iterdir() if path.name.startswith(".")) == []
    assert sorted(path.name for path in (persist / "src").iterdir()) == ["plc"]

    monkeypatch.setattr(Path, "replace", replace)
    _publish_generated_project(_save(tmp_path / "third", "save 3"), persist)
    _assert_workspace_holds(persist, "save 3")


def test_regeneration_removes_outputs_it_no_longer_writes(tmp_path):
    persist = tmp_path / "pyrung_project"
    _publish_generated_project(_staged_project(tmp_path / "first", "generated\n"), persist)
    (persist / "csv_output").mkdir()
    (persist / "csv_output" / "main.csv").write_text("exported\n", encoding="utf-8")
    (persist / "run.py").write_text("# runner\n", encoding="utf-8")

    _publish_generated_project(_staged_project(tmp_path / "second", "generated\n"), persist)

    assert not (persist / "csv_output").exists()
    assert not (persist / "run.py").exists()
    assert (persist / "project_to_csv.py").is_file()


def test_clean_regeneration_does_not_replace_existing_recovery_snapshot(tmp_path):
    persist = tmp_path / "pyrung_project"
    first = _staged_project(tmp_path / "first", "generated one\n")
    _publish_generated_project(first, persist)
    backup_plc_source(persist)

    second = _staged_project(tmp_path / "second", "generated two\n")
    _publish_generated_project(second, persist)

    assert (persist / "src" / "plc" / "main.py").read_text(encoding="utf-8") == ("generated two\n")
    assert (persist / "backup" / "src" / "plc" / "main.py").read_text(
        encoding="utf-8"
    ) == "generated one\n"
    assert generated_source_state_path(persist).is_file()


def test_failed_regeneration_keeps_dirty_source_in_place(tmp_path, monkeypatch):
    persist = tmp_path / "pyrung_project"
    initial = _staged_project(tmp_path / "initial", "generated\n")
    _publish_generated_project(initial, persist)
    active = persist / "src" / "plc" / "main.py"
    active.write_text("unfinished work\n", encoding="utf-8")

    csv_dir = tmp_path / "csv"
    csv_dir.mkdir()
    (csv_dir / "main.csv").write_text("ladder\n", encoding="utf-8")

    def fail_generation(*_args, **_kwargs):
        raise RuntimeError("conversion failed")

    monkeypatch.setattr("pyrung.click.ladder_to_pyrung_project", fail_generation)

    with pytest.raises(RuntimeError, match="conversion failed"):
        _regenerate_persisted_project(csv_dir, None, persist, analog_inputs=frozenset())

    assert active.read_text(encoding="utf-8") == "unfinished work\n"
    assert not (persist / "backup" / "src" / "plc").exists()


def test_regeneration_publishes_the_legacy_record_and_removes_it_after_a_clean_save(
    tmp_path, monkeypatch
):
    import warnings

    from laddercodec import LegacyEncodingWarning, Program

    from clicknick.ladder.program import (
        LEGACY_ENCODINGS_FILE,
        program_save,
        read_legacy_encodings,
    )

    stale = [True]

    def decode_program(_data):
        if stale[0]:
            warnings.warn(
                LegacyEncodingWarning(
                    "Math", "H70000", "it is stored as 16-bit and CLICK runs it as 4464.", 0
                ),
                stacklevel=2,
            )
        return Program(name="Main Program", prog_idx=1, rungs=[])

    def generate(_csv_dir, *, output_dir, **_kwargs):
        (output_dir / "src" / "plc").mkdir(parents=True)
        (output_dir / "src" / "plc" / "main.py").write_text("generated\n", encoding="utf-8")

    monkeypatch.setattr("clicknick.ladder.program.decode_program", decode_program)
    monkeypatch.setattr("clicknick.ladder.program.write_csv", lambda *_a, **_k: None)
    monkeypatch.setattr("pyrung.click.ladder_to_pyrung_project", generate)
    scr = tmp_path / "scr"
    scr.mkdir()
    (scr / "Scr1.tmp").write_bytes(b"scr")
    persist = tmp_path / "pyrung_project"

    program_save(scr, tmp_path / "first", index=True)
    _regenerate_persisted_project(tmp_path / "first", None, persist, analog_inputs=frozenset())

    record = persist / "csv" / LEGACY_ENCODINGS_FILE
    assert [item.rung for item in read_legacy_encodings(persist / "csv")] == [1]

    stale[0] = False  # CLICK saved a clean copy
    program_save(scr, tmp_path / "second", index=True)
    _regenerate_persisted_project(tmp_path / "second", None, persist, analog_inputs=frozenset())

    assert not record.exists()


def test_build_with_a_rung_laddercodec_cannot_read_publishes_the_rest(tmp_path, monkeypatch):
    """The build used to stop when write_csv refused a rung, and the workspace went stale."""
    from laddercodec import Coil, Program, Rung, UnknownCondition

    from clicknick.ladder.program import read_legacy_encodings

    def _rung(output: str, first: object = "-") -> Rung:
        conditions = [first, *["-"] * 30]
        return Rung([conditions], [Coil(output)], None)

    rungs = [_rung("C1"), _rung("C2", UnknownCondition(raw=b"Compare")), _rung("C3")]
    monkeypatch.setattr(
        "clicknick.ladder.program.decode_program",
        lambda _data: Program("Main Program", 1, rungs),
    )
    monkeypatch.setattr("clicknick.services.analysis_service._channel_inputs", lambda _s: [])
    scr = tmp_path / "scr"
    scr.mkdir()
    (scr / "Scr1.tmp").write_bytes(b"scr")
    persist = tmp_path / "pyrung_project"
    svc = AnalysisService()

    assert svc.build(scr, None, persist_dir=persist)

    assert svc.status is AnalysisStatus.READY
    assert [(item.rung, item.unreadable) for item in read_legacy_encodings(persist / "csv")] == [
        (2, True)
    ]
    main = (persist / "src" / "plc" / "main.py").read_text(encoding="utf-8")
    assert "from pyrung.click import undecoded\n" in main
    assert 'undecoded("ClickNick cannot read this Compare.", rung=1, stop="end")' in main
    assert "out(C3)" in main
    # The marker names the rung that the finding names
    assert svc.program_stops == (ProgramStop("Main Program", 2),)


def _two_programs(tmp_path, monkeypatch):
    """Return a CLICK folder with a main program and an uncalled subroutine, and its nicknames.

    Rung 2 of the main program cannot be read, and neither can the comment of rung 3. So the
    build also writes both record files.
    """
    import warnings

    from laddercodec import Coil, Program, Rung, UndecodedCommentWarning, UnknownCondition

    def rung(output: str, first: object = "-", comment: str | None = None) -> Rung:
        return Rung([[first, *["-"] * 30]], [Coil(output)], comment)

    programs = {
        b"Scr1.tmp": Program(
            "Main Program",
            1,
            [
                rung("C1", comment="Start"),
                rung("C2", UnknownCondition(raw=b"Compare")),
                rung("C3", comment="UNDECODED comment: bad RTF"),
            ],
        ),
        b"Scr2.tmp": Program("Fill Tank", 2, [rung("C10")]),
    }

    def decode_program(data):
        if data == b"Scr1.tmp":
            warnings.warn(UndecodedCommentWarning(2, "bad RTF", "Main Program"), stacklevel=2)
        return programs[data]

    monkeypatch.setattr("clicknick.ladder.program.decode_program", decode_program)
    scr = tmp_path / "scr"
    scr.mkdir()
    for name in programs:
        (scr / name.decode()).write_bytes(name)
    rows = {get_addr_key("C", 1): AddressRow("C", 1, nickname="Caf\u00e9")}
    monkeypatch.setattr("clicknick.services.analysis_service._read_nickname_rows", lambda _db: rows)
    return scr, rows


def _files(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file()
    }


def test_a_build_reads_clicks_files_once_and_publishes_every_file(tmp_path, monkeypatch) -> None:
    """The workspace holds exactly the files that its own read and code generation would write."""
    from clicknick.ladder import program

    scr, rows = _two_programs(tmp_path, monkeypatch)
    expected = tmp_path / "expected"
    (expected / "csv").mkdir(parents=True)
    program.program_save(scr, expected / "csv", index=True)
    write_guides(expected, "temporary")
    ladder_to_pyrung_project(
        expected / "csv",
        nickname_csv=_write_nicknames_csv(expected / "csv", rows),
        analog_inputs=frozenset(),
        output_dir=expected,
        index=True,
        host_guides=list(GUIDE_FILES),
    )
    allow_clicknick_cli(expected / ".claude" / "settings.json")
    write_export_stamp(expected)
    # pyrung writes pyrung>=<its version> into pyproject.toml. The build changes that to
    # pyrung==<its version>, unless the installed pyrung is a development version.
    if is_release(installed_pyrung_version()):
        assert pin_pyrung(expected / "pyproject.toml", installed_pyrung_version())
    (expected / "csv" / "analog_inputs.json").write_text("[]\n", encoding="utf-8")
    save = MagicMock(side_effect=program.program_save)
    monkeypatch.setattr("clicknick.ladder.program.program_save", save)
    workspace = tmp_path / "workspace"

    assert AnalysisService().build(scr, scr / "made_up.mdb", persist_dir=workspace)

    save.assert_called_once()
    published = _files(workspace)
    published.pop(generated_source_state_path(workspace).relative_to(workspace).as_posix())
    assert published == _files(expected)
    assert program.read_legacy_encodings(workspace / "csv")
    assert program.read_unread_comments(workspace / "csv")


def _pair(workspace: Path) -> None:
    """Make *workspace* a workspace that a project can pair, with its ``.clicknick.toml``."""
    workspace.mkdir(parents=True, exist_ok=True)
    save_project_workspace_config(ProjectWorkspaceConfig("Prewash1", workspace, ("Prewash.ckp",)))


def test_a_build_never_makes_the_folder_of_a_paired_workspace_that_is_gone(
    tmp_path, monkeypatch
) -> None:
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    workspace = tmp_path / "Plants" / "Prewash1"

    with pytest.raises(WorkspaceMissingError, match="Use Another Workspace... > Find Existing"):
        AnalysisService().build(scr, scr / "made_up.mdb", workspace, "persistent")

    assert not workspace.exists()
    assert not workspace.parent.exists()


def test_a_build_writes_nothing_into_a_folder_whose_clicknick_toml_is_gone(
    tmp_path, monkeypatch
) -> None:
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    workspace = tmp_path / "Prewash1"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("mine\n", encoding="utf-8")
    service = AnalysisService()

    with pytest.raises(WorkspaceMissingError) as raised:
        service.build(scr, scr / "made_up.mdb", workspace, "persistent")

    assert str(workspace) in str(raised.value)
    assert [path.name for path in workspace.iterdir()] == ["notes.txt"]
    assert service.status is AnalysisStatus.FAILED
    # The text already says what to do, so the Workspace group and the commands show it
    # without the class name.
    assert service.error == str(raised.value)
    assert get_workspace_status(service).detail == str(raised.value)
    session = SimpleNamespace(
        has_database=True, pairing=SimpleNamespace(unconfirmed=None), analysis=service
    )
    assert no_workspace_reason(session) == f"Could not build the workspace: {raised.value}"
    assert "WorkspaceMissingError" not in no_workspace_reason(session)


def _fail_code_generation(monkeypatch, then=None) -> None:
    """Make the next build fail in pyrung's importer, before it writes the workspace."""

    def refuse(*_args, **_kwargs):
        if then is not None:
            then()
        raise ValueError("rung 3 of Main Program has a bridge.\nRemove it in CLICK.")

    monkeypatch.setattr("pyrung.click.ladder_to_pyrung", refuse)


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_a_failed_build_says_so_in_the_workspace_until_a_build_replaces_it(
    tmp_path, monkeypatch, kind
) -> None:
    import pyrung.click

    scr, _rows = _two_programs(tmp_path, monkeypatch)
    workspace = tmp_path / "Conveyor"
    if kind == "persistent":
        _pair(workspace)
    service = AnalysisService()
    assert service.build(scr, scr / "made_up.mdb", workspace, kind)
    assert not (workspace / BUILD_FAILED_FILE).exists()
    main = (workspace / "src" / "plc" / "main.py").read_bytes()

    generate = pyrung.click.ladder_to_pyrung
    _fail_code_generation(monkeypatch)
    with pytest.raises(ValueError):
        service.build(scr, scr / "made_up.mdb", workspace, kind)

    assert (workspace / "src" / "plc" / "main.py").read_bytes() == main
    note = (workspace / BUILD_FAILED_FILE).read_text(encoding="utf-8")
    # The note quotes the text that the Workspace group shows, line by line
    assert service.error is not None
    for line in service.error.splitlines():
        assert f"    {line}\n" in note
    assert "from an earlier build" in note
    assert service.failure_note_written
    assert "from an earlier build" in SimulationSession._analysis_failure(service)[0]

    monkeypatch.setattr("pyrung.click.ladder_to_pyrung", generate)
    assert service.build(scr, scr / "made_up.mdb", workspace, kind)

    assert not (workspace / BUILD_FAILED_FILE).exists()


def test_a_build_that_fails_after_it_replaced_the_workspace_leaves_no_note(
    tmp_path, monkeypatch
) -> None:
    """src/plc is then from CLICK's last save, so nothing in the workspace calls it older."""
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    workspace = tmp_path / "Conveyor"
    service = AnalysisService()
    assert service.build(scr, scr / "made_up.mdb", workspace)
    # The note that an earlier failed build left
    (workspace / BUILD_FAILED_FILE).write_text("ValueError: bridge\n", encoding="utf-8")
    monkeypatch.setattr(
        "clicknick.services.analysis_service.program_stops_in",
        MagicMock(side_effect=RuntimeError("could not list the markers")),
    )

    with pytest.raises(RuntimeError):
        service.build(scr, scr / "made_up.mdb", workspace)

    assert service.project_is_current
    assert not (workspace / BUILD_FAILED_FILE).exists()


def test_a_failure_after_the_publish_recorded_the_generation_writes_no_note(
    tmp_path, monkeypatch
) -> None:
    """The publish replaced src/plc and csv/ before the failure, so they are this build's."""
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    workspace = tmp_path / "Conveyor"
    service = AnalysisService()
    assert service.build(scr, scr / "made_up.mdb", workspace)
    (workspace / BUILD_FAILED_FILE).write_text("ValueError: bridge\n", encoding="utf-8")
    monkeypatch.setattr(
        "clicknick.services.analysis_service.pin_workspace_pyrung",
        MagicMock(side_effect=PermissionError("pyproject.toml is open")),
    )

    with pytest.raises(PermissionError):
        service.build(scr, scr / "made_up.mdb", workspace)

    assert service.project_is_current
    assert not service.failure_note_written
    assert not (workspace / BUILD_FAILED_FILE).exists()


def test_the_simulator_says_nothing_of_an_earlier_build_after_the_folder_moved(
    tmp_path, monkeypatch
) -> None:
    """The build wrote no note, so the Simulator does not call the workspace's code older."""
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    workspace = tmp_path / "Line1"
    _pair(workspace)
    service = AnalysisService()
    assert service.build(scr, scr / "made_up.mdb", workspace, "persistent")
    workspace.rename(tmp_path / "Line1 moved")

    with pytest.raises(WorkspaceMissingError):
        service.build(scr, scr / "made_up.mdb", workspace, "persistent")

    assert not service.failure_note_written
    reason, _detail = SimulationSession._analysis_failure(service)
    assert service.error is not None
    assert service.error in reason
    assert "earlier" not in reason
    assert "builds it again" not in reason


def test_a_failed_request_writes_the_note_into_a_workspace_with_src_plc(tmp_path) -> None:
    workspace = tmp_path / "Conveyor"
    (workspace / "src" / "plc").mkdir(parents=True)
    service = AnalysisService()

    service.mark_failed("Could not find the database.", workspace=workspace)

    assert service.failure_note_written
    note = (workspace / BUILD_FAILED_FILE).read_text(encoding="utf-8")
    assert "    Could not find the database.\n" in note


def test_a_failed_request_skips_the_note_while_a_backup_holds_the_lock(tmp_path) -> None:
    import threading

    from clicknick.services.project_workspace import workspace_writing

    workspace = tmp_path / "Conveyor"
    (workspace / "src" / "plc").mkdir(parents=True)
    service = AnalysisService()
    held = threading.Event()
    release = threading.Event()

    def backup() -> None:
        with workspace_writing(workspace):
            held.set()
            release.wait(10)

    holder = threading.Thread(target=backup)
    holder.start()
    try:
        assert held.wait(5)
        caller = threading.Thread(
            target=service.mark_failed,
            args=("Could not find the database.",),
            kwargs={"workspace": workspace},
        )
        caller.start()
        caller.join(5)
        assert not caller.is_alive()
    finally:
        release.set()
        holder.join(5)

    assert service.status is AnalysisStatus.FAILED
    assert not service.failure_note_written
    assert not (workspace / BUILD_FAILED_FILE).exists()


def test_a_failed_request_writes_no_note_where_the_build_would_write_none(tmp_path) -> None:
    empty = tmp_path / "Conveyor"
    empty.mkdir()
    unpaired = tmp_path / "Line1"
    (unpaired / "src" / "plc").mkdir(parents=True)
    service = AnalysisService()

    service.mark_failed("no Scr*.tmp files", workspace=empty)
    service.mark_failed("no Scr*.tmp files", workspace=unpaired, paired=True)
    service.mark_building()
    service.mark_failed("no Scr*.tmp files", workspace=unpaired)  # the running build decides

    assert not (empty / BUILD_FAILED_FILE).exists()
    assert not (unpaired / BUILD_FAILED_FILE).exists()
    assert not service.failure_note_written


def test_a_failed_first_build_writes_no_note_and_makes_no_folder(tmp_path, monkeypatch) -> None:
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    workspace = tmp_path / "Conveyor"
    _fail_code_generation(monkeypatch)

    with pytest.raises(ValueError):
        AnalysisService().build(scr, scr / "made_up.mdb", workspace)

    assert not workspace.exists()


def test_a_failed_build_writes_no_note_into_a_paired_folder_without_its_clicknick_toml(
    tmp_path, monkeypatch
) -> None:
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    workspace = tmp_path / "Line1"
    _pair(workspace)
    service = AnalysisService()
    assert service.build(scr, scr / "made_up.mdb", workspace, "persistent")
    (workspace / ".clicknick.toml").unlink()
    _fail_code_generation(monkeypatch)

    with pytest.raises(ValueError):
        service.build(scr, scr / "made_up.mdb", workspace, "persistent")

    assert not (workspace / BUILD_FAILED_FILE).exists()


def test_a_failed_build_writes_no_note_after_the_project_left_the_workspace(
    tmp_path, monkeypatch
) -> None:
    """If Workspace setup pairs another workspace during the build, the old folder gets no note."""
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    workspace = tmp_path / "Conveyor"
    service = AnalysisService()
    assert service.build(scr, scr / "made_up.mdb", workspace)
    _fail_code_generation(monkeypatch, then=service.invalidate)

    with pytest.raises(ValueError):
        service.build(scr, scr / "made_up.mdb", workspace)

    assert not (workspace / BUILD_FAILED_FILE).exists()


def test_a_publish_into_a_paired_workspace_that_is_gone_makes_no_folder(tmp_path) -> None:
    persist = tmp_path / "Prewash1"

    with pytest.raises(WorkspaceMissingError):
        _publish_generated_project(
            _staged_project(tmp_path / "staged", "generated\n"), persist, paired=True
        )

    assert not persist.exists()


@pytest.mark.parametrize(
    ("kind", "shown", "left_out"),
    [
        ("temporary", "When CLICK closes, it deletes the whole folder", "the folder stays"),
        ("persistent", "When CLICK closes, the folder stays", "deletes the whole folder"),
    ],
)
def test_a_build_writes_clicknicks_guides_beside_pyrungs(
    tmp_path, monkeypatch, kind, shown, left_out
) -> None:
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    if kind == "persistent":
        _pair(workspace)

    assert AnalysisService().build(scr, scr / "made_up.mdb", workspace, kind)

    agents = (workspace / AGENTS_GUIDE).read_text(encoding="utf-8")
    readme = (workspace / README_GUIDE).read_text(encoding="utf-8")
    assert agents == agents_guide(kind)
    assert readme == readme_guide(kind)
    words = " ".join(agents.split())
    assert shown in words
    assert left_out not in words
    # pyrung's own files say nothing about ClickNick
    for name in ("AGENTS.pyrung.md", "README.pyrung.md"):
        assert "ClickNick" not in (workspace / name).read_text(encoding="utf-8")


def test_a_build_replaces_clicknicks_guides_and_another_kind_rewrites_them(
    tmp_path, monkeypatch
) -> None:
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    assert AnalysisService().build(scr, scr / "made_up.mdb", workspace, "temporary")
    (workspace / AGENTS_GUIDE).write_text("an edit\n", encoding="utf-8")
    _pair(workspace)

    assert AnalysisService().build(scr, scr / "made_up.mdb", workspace, "persistent")

    assert (workspace / AGENTS_GUIDE).read_text(encoding="utf-8") == agents_guide("persistent")
    assert (workspace / README_GUIDE).read_text(encoding="utf-8") == readme_guide("persistent")


def test_a_build_lets_claude_code_run_clicknick_cli(tmp_path, monkeypatch) -> None:
    """pyrung's settings.json no longer allows clicknick-cli, so ClickNick adds it."""
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"

    assert AnalysisService().build(scr, scr / "made_up.mdb", persist_dir=workspace)

    settings = json.loads((workspace / ".claude" / "settings.json").read_text(encoding="utf-8"))
    allow = settings["permissions"]["allow"]
    assert CLICKNICK_CLI_PERMISSION in allow
    assert "Bash(uv run pyrung live *)" in allow


def _lose_scr2(monkeypatch, scr, when: str) -> None:
    """Make Scr2.tmp disappear at *when*. It comes back unless *when* ends in "for good"."""
    from clicknick.ladder import program

    lost = scr / "Scr2.tmp"
    list_files, decode, save = program.scr_files, program._decode_scr, program.program_save

    if when.startswith("the listing"):

        def list_without(folder):
            return [path for path in list_files(folder) if path.name != lost.name]

        monkeypatch.setattr(program, "scr_files", list_without)
    elif when.startswith("between"):

        def list_then_lose(folder):
            found = list_files(folder)
            lost.unlink()
            return found

        monkeypatch.setattr(program, "scr_files", list_then_lose)
    elif when.startswith("all"):

        def lose_all(*args, **kwargs):
            for path in list_files(scr):
                path.unlink()
            return save(*args, **kwargs)

        monkeypatch.setattr(program, "program_save", lose_all)
    else:

        def decode_then_lose(data):
            if data == b"Scr2.tmp":
                lost.unlink()
            return decode(data)

        monkeypatch.setattr(program, "_decode_scr", decode_then_lose)


@pytest.mark.parametrize(
    ("when", "named"),
    [
        ("the listing only", "Scr2.tmp"),
        ("between the list and the read, for good", "Scr2.tmp"),
        ("all files, for good", "Scr1.tmp and 1 more file"),
    ],
)
def test_a_partial_read_leaves_the_workspace_alone(tmp_path, monkeypatch, when, named) -> None:
    """Nothing calls the subroutine, so pyrung would accept the program without it."""
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    svc = AnalysisService()
    assert svc.build(scr, scr / "made_up.mdb", persist_dir=workspace)
    before = _files(workspace)
    _lose_scr2(monkeypatch, scr, when)

    with pytest.raises(FileNotFoundError):
        svc.build(scr, scr / "made_up.mdb", persist_dir=workspace)

    assert svc.status is AnalysisStatus.FAILED
    assert svc.error.partition(": ")[2] == (
        f"{named} disappeared from {scr} while ClickNick was reading CLICK's program, so "
        "ClickNick did not update the workspace. ClickNick builds again after CLICK's next save."
    )
    assert not svc.project_is_current
    # Only the note that the code is from an earlier save is new
    after = _files(workspace)
    assert BUILD_FAILED_FILE not in before
    assert after.pop(BUILD_FAILED_FILE)
    assert after == before


def test_a_file_that_disappears_after_it_was_read_does_not_fail_the_build(
    tmp_path, monkeypatch
) -> None:
    scr, _rows = _two_programs(tmp_path, monkeypatch)
    _lose_scr2(monkeypatch, scr, "after the read, for good")

    assert AnalysisService().build(scr, scr / "made_up.mdb", persist_dir=tmp_path / "workspace")

    assert not (scr / "Scr2.tmp").exists()
    assert list((tmp_path / "workspace" / "csv" / "subroutines").glob("*.csv"))


@pytest.mark.parametrize(
    "row",
    [
        AddressRow("Y", 1, nickname="Motor", comment="Max 50\u00b0C"),
        AddressRow("Y", 1, nickname="Caf\u00e9"),
    ],
    ids=["comment with a degree sign", "nickname with an e-acute"],
)
def test_the_workspace_builds_from_a_nickname_or_comment_outside_ascii(tmp_path, row) -> None:
    """A nickname or comment that cp1252 has, but ASCII lacks, builds through pyrung from the cp1252 file."""
    from laddercodec import Coil, Rung, write_csv

    csv_dir = tmp_path / "csv"
    csv_dir.mkdir()
    rung = Rung(conditions=[["-"] * 31], instructions=[Coil("Y001")], comment=None)
    write_csv(csv_dir / "main.csv", [rung], index=True)
    persist = tmp_path / "workspace"

    _regenerate_persisted_project(
        csv_dir,
        _write_nicknames_csv(csv_dir, {1: row}),
        persist,
        analog_inputs=frozenset(),
    )

    nicknames = persist / "csv" / "nicknames.csv"
    assert row.nickname in nicknames.read_bytes().decode("cp1252")
    assert row.nickname in (persist / "nicknames.csv").read_bytes().decode("cp1252")
    assert (b"Caf\xe9" if row.nickname == "Caf\u00e9" else b"50\xb0C") in nicknames.read_bytes()


def test_every_row_click_cannot_hold_is_listed_before_the_nickname_csv_is_written(
    tmp_path,
) -> None:
    rows = {
        1: AddressRow("Y", 1, nickname="Motor", comment="a→b"),
        2: AddressRow("Y", 2, nickname="PumpЖ"),
        3: AddressRow("Y", 3, nickname="Fine"),
    }

    with pytest.raises(ValueError) as caught:
        _write_nicknames_csv(tmp_path, rows)

    assert str(caught.value) == (
        "Y001's comment has '→', which CLICK cannot hold.\n"
        "Y002's nickname has 'Ж', which CLICK cannot hold.\n"
        "Change the characters in the Address Editor and Sync."
    )
    assert not (tmp_path / "nicknames.csv").exists()


def test_the_nickname_csv_error_lists_ten_rows_and_counts_the_rest(tmp_path) -> None:
    rows = {i: AddressRow("DS", i, nickname=f"Tag{i}→") for i in range(1, 14)}

    with pytest.raises(ValueError) as caught:
        _write_nicknames_csv(tmp_path, rows)

    lines = str(caught.value).splitlines()
    assert len(lines) == 12
    assert lines[10] == "and 3 more."
