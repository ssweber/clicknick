"""A mock CLICK project, for scripts and checks that run with no CLICK.

When CLICK saves a project, ClickNick's analysis build reads the Scr*.tmp files and SC_.mdb,
writes ladder CSVs and a nickname CSV, and generates the pyrung workspace from them.
``MockProject`` writes the same CSVs and workspace from a pyrung program and its ``TagMap``.
No CLICK, Scr*.tmp file or SC_.mdb is involved.

    project = MockProject(tmp_path)        # the conveyor below
    project.save(mapping=other_mapping)    # a save in CLICK with other nicknames

record_simulator_gif.py and the checks in tests/user_checks use it.
"""

from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from pyclickplc import AddressRecord, read_csv, write_csv
from pyclickplc.addresses import normalize_address
from pyrung import (
    And,
    Bool,
    Counter,
    Int,
    Or,
    Timer,
    branch,
    comment,
    copy,
    count_up,
    latch,
    named_array,
    on_delay,
    out,
    program,
    reset,
    rise,
    rung,
)
from pyrung.click import (
    ClickBlocks,
    TagMap,
    ladder_to_pyrung,
    pyrung_to_ladder,
)

from clicknick.services.analysis_service import (
    AnalysisResult,
    AnalysisService,
    AnalysisStatus,
    _build_tag_addr_key_map,
    _read_channel_inputs,
    _regenerate_persisted_project,
)

if TYPE_CHECKING:
    from clicknick.models.address_row import AddressRow

PROJECT_FILE = "ClickConveyor.ckp"
#: C0-11DD1E-D CPU (X001-X008, Y001-Y006) and a C0-08ND3 expansion (X101-X108).
PROJECT_INI = "[SystemConfig]\nItem1=212\nItem2=8\n"

# ---------------------------------------------------------------------------
# The conveyor: pyrung's examples/click_conveyor.py, with BinBSensor on the
# expansion because no CLICK CPU has an X009.
# ---------------------------------------------------------------------------

x, y, c, t, ct, sc, ds, dd, dh, df, xd, yd, xd0u, yd0u, td, ctd, sd, txt = ClickBlocks()

StartBtn = Bool()
StopCircuitOK = Bool()
EstopOK = Bool()
Auto = Bool()
Manual = Bool()
EntrySensor = Bool()
DiverterBtn = Bool()
BinASensor = Bool()
BinBSensor = Bool()
ConveyorMotor = Bool()
DiverterCmd = Bool()
StatusLight = Bool()
Running = Bool()
IsLarge = Bool()
CountReset = Bool()


@named_array(Int, stride=4, readonly=True)
class SortState:
    IDLE = 0
    DETECTING = 1
    SORTING = 2
    RESETTING = 3


SortState = cast(Any, SortState)

State = Int(choices=SortState)
SizeReading = Int()
SizeThreshold = Int()
DetTimer = Timer.clone("DetTimer")
HoldTimer = Timer.clone("HoldTimer")
BinACounter = Counter.clone("BinACounter")
BinBCounter = Counter.clone("BinBCounter")

#: The conveyor's tag mappings. A check that adds nicknames builds a TagMap from these and its own.
CONVEYOR_TAGS = [
    StartBtn.map_to(x[1]),
    StopCircuitOK.map_to(x[2]),
    EstopOK.map_to(x[3]),
    Auto.map_to(x[4]),
    Manual.map_to(x[5]),
    EntrySensor.map_to(x[6]),
    DiverterBtn.map_to(x[7]),
    BinASensor.map_to(x[8]),
    BinBSensor.map_to(x[101]),
    ConveyorMotor.map_to(y[1]),
    DiverterCmd.map_to(y[2]),
    StatusLight.map_to(y[3]),
    Running.map_to(c[1]),
    IsLarge.map_to(c[2]),
    CountReset.map_to(c[3]),
    *SortState.map_to(ds.select(1, 4)),
    State.map_to(ds[5]),
    SizeReading.map_to(ds[6]),
    SizeThreshold.map_to(ds[7]),
    DetTimer.Done.map_to(t[1]),
    DetTimer.Acc.map_to(td[1]),
    HoldTimer.Done.map_to(t[2]),
    HoldTimer.Acc.map_to(td[2]),
    BinACounter.Done.map_to(ct[1]),
    BinACounter.Acc.map_to(ctd[1]),
    BinBCounter.Done.map_to(ct[2]),
    BinBCounter.Acc.map_to(ctd[2]),
]

conveyor_mapping = TagMap(CONVEYOR_TAGS, include_system=False)


@program
def conveyor():
    comment("Start/stop: the NC stop button resets when pressed or a wire breaks")
    with rung(StartBtn, Or(Auto, Manual)):
        latch(Running)
    with rung(~StopCircuitOK):
        reset(Running)
    with rung(~EstopOK):
        reset(Running)

    comment("Motor output: EstopOK gates all outputs")
    with rung(EstopOK):
        with branch(Running):
            out(ConveyorMotor)
        with branch(Running):
            out(StatusLight)

    comment("IDLE to DETECTING: a box arrives")
    with rung(State == SortState.IDLE, rise(EntrySensor)):
        copy(SortState.DETECTING, State)

    comment("DETECTING: read size for 0.5 seconds")
    with rung(State == SortState.DETECTING):
        on_delay(DetTimer, 500)
    with rung(State == SortState.DETECTING, SizeReading > SizeThreshold):
        latch(IsLarge)
    with rung(DetTimer.Done):
        copy(SortState.SORTING, State)

    comment("SORTING: hold the diverter for 2 seconds")
    with rung(State == SortState.SORTING):
        on_delay(HoldTimer, 2000)
    with rung(HoldTimer.Done):
        copy(SortState.RESETTING, State)

    comment("RESETTING: clean up and return to idle")
    with rung(State == SortState.RESETTING):
        reset(IsLarge)
        copy(SortState.IDLE, State)

    comment("Diverter output: auto sort or the manual button, gated by EstopOK")
    with rung(
        EstopOK,
        Or(
            And(State == SortState.SORTING, IsLarge, Auto),
            And(Manual, DiverterBtn),
        ),
    ):
        out(DiverterCmd)

    comment("Bin counters")
    with rung(rise(BinASensor)):
        count_up(BinACounter, preset=9999).reset(CountReset)
    with rung(rise(BinBSensor)):
        count_up(BinBCounter, preset=9999).reset(CountReset)


class MockProject:
    """Stands in for a CLICK project that is saved under *root*, and for its analysis build.

    Pass the program, its TagMap and the Project.ini text. By default the project is the
    conveyor above. The constructor saves the project once.
    """

    def __init__(
        self,
        root: Path,
        program: Any = conveyor,
        mapping: TagMap = conveyor_mapping,
        project_ini: str = PROJECT_INI,
    ) -> None:
        self.root = root
        self.program = program
        self.mapping = mapping
        self.project_ini_text = project_ini
        #: An analysis service whose result each save replaces, as a build does.
        self.analysis = AnalysisService()
        self.save()

    @property
    def csv_dir(self) -> Path:
        """The folder of ladder CSVs that a build writes from the Scr*.tmp files."""
        return self.root / "csv"

    @property
    def nicknames(self) -> Path:
        """The nickname CSV, in the form that CLICK exports and ClickNick loads."""
        return self.csv_dir / "nicknames.csv"

    @property
    def project_dir(self) -> Path:
        """The generated pyrung workspace."""
        return self.root / "pyrung_project"

    @property
    def project_ini(self) -> Path:
        """The hardware configuration file, as CLICK writes it."""
        return self.root / "Project.ini"

    def rows(self) -> dict[int, AddressRow]:
        """Return the saved nicknames as address rows, keyed by addr_key."""
        return dict(read_csv(self.nicknames))

    def save(
        self,
        program: Any = None,
        mapping: TagMap | None = None,
        project_ini: str | None = None,
        *,
        address_edits: dict[str, tuple[str, str | None]] | None = None,
    ) -> None:
        """Save the project as CLICK does, with the parts that you pass replaced.

        This writes the ladder CSVs, the nickname CSV and Project.ini again. It generates the
        pyrung workspace again with the analysis build's own code, and replaces the analysis
        result. The analysis generation goes up by one, as it does when a build starts.

        *address_edits* maps a display address such as ``"X002"`` to the nickname and comment
        that the address holds in this save. Each edit stands for a nickname or comment that
        the user typed in CLICK before the save. A comment of None leaves the comment that the
        TagMap wrote. The edits apply to this save only, after the TagMap wrote the nicknames.
        The ladder CSVs still name the addresses that the program uses. An address that the
        TagMap does not map gets a new row. An empty nickname leaves the comment on an address
        without a nickname.
        """
        if program is not None:
            self.program = program
        if mapping is not None:
            self.mapping = mapping
        if project_ini is not None:
            self.project_ini_text = project_ini

        shutil.rmtree(self.csv_dir, ignore_errors=True)
        pyrung_to_ladder(self.program, self.mapping, validate=False).write(self.csv_dir)
        self.mapping.to_nickname_file(self.nicknames)
        if address_edits:
            records = dict(read_csv(self.nicknames))
            for address, (nickname, comment) in address_edits.items():
                shown = normalize_address(address)
                assert shown is not None, f"{address!r} is not a CLICK address"
                new = AddressRecord.from_address(shown, nickname=nickname, comment=comment or "")
                old = records.get(new.addr_key)
                if old is None:
                    records[new.addr_key] = new
                else:
                    kept = old.comment if comment is None else comment
                    records[new.addr_key] = replace(old, nickname=nickname, comment=kept)
            write_csv(self.nicknames, records)
        self.project_ini.write_text(self.project_ini_text, encoding="utf-8")

        # The build's own code writes the workspace, csv/ included. The session reads the links
        # in the workspace's csv/nicknames.csv when it plans what a reload carries over.
        analog_inputs = _read_channel_inputs(self.root, None)
        _regenerate_persisted_project(
            self.csv_dir, self.nicknames, self.project_dir, analog_inputs=analog_inputs
        )
        namespace: dict[str, object] = {}
        code = ladder_to_pyrung(
            self.csv_dir, nickname_csv=self.nicknames, analog_inputs=analog_inputs
        )
        exec(compile(code, "<analysis>", "exec"), namespace)  # noqa: S102
        generated: Any = namespace["logic"]

        tag_to_key, key_to_tag = _build_tag_addr_key_map(self.nicknames)
        self._publish(
            AnalysisResult(
                dataview=generated.dataview(),
                program=generated,
                project_dir=self.project_dir,
                tag_to_addr_key=tag_to_key,
                addr_key_to_tag=key_to_tag,
            )
        )

    def _publish(self, result: AnalysisResult) -> None:
        """Store *result* in the analysis service, as a build that succeeds stores its own."""
        analysis = self.analysis
        with analysis._lock:
            analysis._generation += 1
            analysis._epoch += 1
            analysis._result = result
            analysis._project_dir = result.project_dir
            analysis._project_tags = result.tag_to_addr_key
            analysis._project_keys = result.addr_key_to_tag
            analysis._project_is_current = True
            analysis._status = AnalysisStatus.READY
