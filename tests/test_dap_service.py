"""Check DapService: how it fails without a pyrung subprocess, and how it launches pyrung."""

from __future__ import annotations

import io
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from pyclickplc import AUTOMATIONDIRECT_SYSTEM_NICKNAMES
from pyclickplc.addresses import format_address_display, get_addr_key, parse_addr_key
from pyclickplc.banks import MEMORY_TYPE_TO_DATA_TYPE
from pyrung.click import TagMap
from pyrung.live import send_command

from clicknick.models.address_row import AddressRow
from clicknick.services import dap_service
from clicknick.services.analysis_service import _regenerate_persisted_project, _write_nicknames_csv
from clicknick.services.dap_service import DapRequestError, DapService, DapUnavailableError
from clicknick.services.tag_names import tag_names


class _Scripted(DapService):
    """Answers each request from *answers*. None means no answer arrived in time."""

    def __init__(self, answers, **callbacks) -> None:
        super().__init__(**callbacks)
        self.answers = answers
        self.sent: list[str] = []

    def _send_and_wait(self, command, arguments=None, timeout=10.0):
        self.sent.append(command)
        return self.answers.get(command, {"success": True})


@pytest.fixture()
def no_subprocess(monkeypatch):
    procs: list = []

    def popen(*_args, **_kwargs):
        proc = SimpleNamespace(
            stdin=io.BytesIO(),
            stdout=io.BytesIO(),
            stderr=io.BytesIO(),
            kill=lambda: procs.append("killed"),
            wait=lambda timeout=None: 0,
        )
        return proc

    monkeypatch.setattr(dap_service.subprocess, "Popen", popen)
    monkeypatch.setattr(dap_service, "headless_python", lambda: "python")
    monkeypatch.setattr(dap_service, "project_environment", lambda _dir: {})
    return procs


def test_a_launch_whose_configuration_done_goes_unanswered_fails(tmp_path, no_subprocess):
    (tmp_path / "run.py").write_text("x", encoding="utf-8")
    dap = _Scripted({"configurationDone": None})

    with pytest.raises(RuntimeError, match="stopped answering after it loaded the program"):
        dap.launch(tmp_path)

    assert dap.sent == ["initialize", "launch", "configurationDone"]
    assert "killed" in no_subprocess


def test_the_program_is_launched_without_autoreload(tmp_path, no_subprocess):
    """The simulation runs the program ClickNick launched until it launches another."""
    (tmp_path / "run.py").write_text("x", encoding="utf-8")
    dap = _Scripted({})
    sent: dict = {}
    scripted = dap._send_and_wait

    def record(command, arguments=None, timeout=10.0):
        sent[command] = arguments
        return scripted(command, arguments, timeout)

    dap._send_and_wait = record
    dap.launch(tmp_path)

    assert sent["launch"]["program"] == str(tmp_path / "run.py")
    assert not sent["launch"].get("autoReload")


def test_requests_to_a_simulation_that_is_gone_are_unavailable_not_refused():
    dap = _Scripted({})
    with pytest.raises(DapUnavailableError, match="the simulation is not running"):
        dap.force("X001", True)

    dap._proc = SimpleNamespace()
    dap.answers = {"pyrungForce": None}
    with pytest.raises(DapUnavailableError, match="the simulation did not answer"):
        dap.force("X001", True)

    dap.answers = {"pyrungForce": {"success": False, "message": "unknown tag: BAD1"}}
    with pytest.raises(DapRequestError, match="unknown tag") as refused:
        dap.force("BAD1", True)
    assert not isinstance(refused.value, DapUnavailableError)


def test_a_write_is_one_pyrung_reload_request_with_the_plan():
    plan = {"forces": {"Start": "StartPB"}, "links": {}, "declared": {"Prox": "ProxSensor"}}
    body = {"result": "Reloaded at scan 7 (3 tag(s))", "carried": [{"tag": "Start"}]}
    dap = _Scripted({"pyrungReload": {"success": True, "body": body}})
    dap._proc = SimpleNamespace()
    sent: list = []
    scripted = dap._send_and_wait

    def record(command, arguments=None, timeout=10.0):
        sent.append((command, arguments))
        return scripted(command, arguments, timeout)

    dap._send_and_wait = record
    assert dap.planned_reload(plan) == body
    assert sent == [("pyrungReload", plan)]


def test_a_refused_reload_is_not_asked_again():
    """pyrung pauses a running continue itself before it reloads."""
    refused = {"success": False, "message": "Timed out waiting for execution to pause"}
    dap = _Scripted({"pyrungReload": refused})
    dap._proc = SimpleNamespace()
    with pytest.raises(DapRequestError, match="Timed out waiting"):
        dap.planned_reload({})
    assert dap.sent == ["pyrungReload"]


def test_a_pyrung_without_the_planned_reload_is_named():
    unsupported = {"success": False, "message": "Unsupported command: pyrungReload"}
    dap = _Scripted({"pyrungReload": unsupported})
    dap._proc = SimpleNamespace()
    with pytest.raises(DapRequestError, match=r"pyrung is older than 0\.16\.0") as refused:
        dap.planned_reload({})
    assert not isinstance(refused.value, DapUnavailableError)
    assert dap.sent == ["pyrungReload"]


def _frame(dap: DapService, tags: dict[str, str]) -> None:
    dap._handle_event({"event": "pyrungScanFrame", "body": {"trace": {"tagTypes": tags}}})


def test_the_program_tags_follow_the_frames_and_a_reload_clears_them():
    dap = DapService()
    assert dap.program_tags is None, "unknown until the first frame"
    _frame(dap, {"Start": "bool", "Light": "bool"})
    assert dap.program_tags == {"Start", "Light"}

    dap._handle_response({"request_seq": 1, "command": "pyrungReload", "success": True})
    assert dap.program_tags is None, "the new program's tags come in the next frame"
    _frame(dap, {})
    assert dap.program_tags == frozenset(), "an empty program knows no tags"

    _frame(dap, {"Start": "bool"})
    dap._handle_response({"request_seq": 2, "command": "pyrungReload", "success": False})
    assert dap.program_tags == {"Start"}, "a refused reload keeps the old program"


# ----------------------------------------------------------------------
# A workspace behind a junction, on pyrung's own DAP server
# ----------------------------------------------------------------------

_PLC_TAGS = """from pyrung import Bool
from pyrung.click import ClickBlocks, TagMap

blocks = ClickBlocks()
start = Bool("Start")
mapping = TagMap({start: blocks.x[1]}, include_system=False)
"""

_PLC_MAIN = """from pyrung import Bool, Program, out, rung
from .tags import mapping, start
with Program(strict=False) as logic:
    with rung(start):
        out(Bool("Lamp"))
"""

_RUN = """from pyrung import PLC
from plc.main import logic
runner = PLC(logic)
"""


def _workspace(folder: Path) -> Path:
    """Write the workspace of ``_PLC_MAIN`` into *folder*, and return *folder*."""
    plc = folder / "src" / "plc"
    plc.mkdir(parents=True)
    (plc / "__init__.py").write_text("", encoding="utf-8")
    (plc / "tags.py").write_text(_PLC_TAGS, encoding="utf-8")
    (plc / "main.py").write_text(_PLC_MAIN, encoding="utf-8")
    (folder / "run.py").write_text(_RUN, encoding="utf-8")
    return folder


def _junction(link: Path, target: Path) -> None:
    """Make *link* a junction to the folder *target*, or skip the test."""
    try:
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    except (ImportError, AttributeError, OSError) as exc:
        pytest.skip(f"cannot make a junction here: {exc}")


def test_a_workspace_behind_a_junction_keeps_its_tagmap_and_a_write_loads_the_new_program(
    tmp_path,
):
    """The workspace path goes through a junction, as a temp folder behind one does.

    pyrung resolves the path of ``run.py``. It looks for the TagMap, and for the modules to load
    again at a write, only among modules whose file is under that resolved folder. So the
    folder, ``PYTHONPATH`` and ``run.py`` that ClickNick gives pyrung must be resolved too.
    """
    real = _workspace(tmp_path / "real")
    plc = real / "src" / "plc"
    link = tmp_path / "link"
    _junction(link, real)

    dap = DapService()
    try:
        dap.launch(link, session_name=f"clicknick-test-{uuid.uuid4().hex}", start_mode="stop")
        dap.force("X001", True)
        assert dap.list_forces() == {"Start": True}, "the TagMap in plc.tags puts Start on X001"
        dap.unforce("X001")

        (plc / "main.py").write_text(
            _PLC_MAIN.replace("rung(start)", 'rung(Bool("Other"))'), encoding="utf-8"
        )
        dap.planned_reload({"forces": {}, "links": {}, "declared": {}})
        dap.list_forces()  # pyrung sends the frame after the reload before it answers this
        assert dap.program_tags == {"Other", "Lamp"}, "the write loads the new plc.main"
    finally:
        dap.terminate()


def test_a_stop_while_the_program_runs_leaves_the_mode_stop(tmp_path):
    """pyrung 0.18.0 sent its last frame from the running scan after the frame for STOP.

    ClickNick reads the mode from the last frame, so the CPU switch could show STEP after STOP.
    """
    dap = DapService()
    try:
        dap.launch(
            _workspace(tmp_path),
            session_name=f"clicknick-test-{uuid.uuid4().hex}",
            start_mode="stop",
        )
        dap.set_mode("run")
        dap.continue_()
        deadline = time.monotonic() + 10
        while not dap.running and time.monotonic() < deadline:
            time.sleep(0.05)
        assert dap.running, "the program never reported that it runs"

        dap.set_mode("stop")
        dap.list_forces()  # pyrung answers this after every frame that it sent before

        assert (dap.mode, dap.running) == ("stop", False)
    finally:
        dap.terminate()


# ----------------------------------------------------------------------
# CLICK's system points, in a workspace that pyrung generates
# ----------------------------------------------------------------------

_SYSTEM_ROWS = (
    ("SC4", "out(C1)"),
    ("", '"copy(SD21,DS1)"'),
    ("", '"copy(SD31,DS2)"'),
    ("SC51", "out(C2)"),
    ("", "end()"),
)


def _system_workspace(folder: Path) -> tuple[Path, Path]:
    """Generate the workspace of ``_SYSTEM_ROWS``, with a nickname on every system point.

    Return the workspace and its nickname CSV.
    """
    header = ["marker", *"ABCDEFGHIJKLMNOPQRSTUVWXYZ", "AA", "AB", "AC", "AD", "AE", "AF"]
    lines = [",".join(header)]
    for contact, af in _SYSTEM_ROWS:
        lines.append(",".join(["R", contact or "-", *["-"] * 30, af]))
    csv_dir = folder / "csv"
    csv_dir.mkdir(parents=True)
    (csv_dir / "main.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    rows = {}
    for (bank, number), guidance in AUTOMATIONDIRECT_SYSTEM_NICKNAMES.items():
        if bank in ("SC", "SD"):
            rows[get_addr_key(bank, number)] = AddressRow(
                memory_type=bank,
                address=number,
                nickname=guidance.nickname,
                data_type=MEMORY_TYPE_TO_DATA_TYPE[bank],
            )
    nicknames = _write_nicknames_csv(csv_dir, rows)
    workspace = folder / "workspace"
    _regenerate_persisted_project(csv_dir, nicknames, workspace, analog_inputs=frozenset())
    return workspace, nicknames


# Tag names written out by hand from pyrung's system tags, read-only and writable
_SYSTEM_TAGS = {
    "SC1": "sys.always_on",
    "SC50": "sys.cmd_mode_stop",
    "SC53": "rtc.apply_date",
    "SC65": "storage.sd.eject_cmd",
    "SD1": "fault.code",
    "SD19": "rtc.year4",
    "SD21": "rtc.month",
    "SD29": "rtc.new_year4",
    "SD31": "rtc.new_month",
}


def test_a_force_or_patch_on_a_system_point_takes_effect_or_is_refused(tmp_path):
    """Each SC and SD address is forced and patched by address, by tag name and by CLICK nickname.

    pyrung never accepts a write and ignores it. It reads an address and the tag name that
    ClickNick gives that address as the same slot. It does not know CLICK's nicknames.
    """
    workspace, nicknames = _system_workspace(tmp_path)
    slots = [s for s in TagMap.from_nickname_file(nicknames).mapped_slots() if s.source == "system"]
    keys = [get_addr_key(slot.memory_type, slot.address) for slot in slots]
    names = tag_names(nicknames, keys)
    session = f"clicknick-test-{uuid.uuid4().hex}"

    def live(command: str) -> str:
        return send_command(session, command)[1]

    shown = {format_address_display(*parse_addr_key(key)): names[key] for key in keys}
    assert {address: shown.get(address) for address in _SYSTEM_TAGS} == _SYSTEM_TAGS

    dap = DapService()
    try:
        dap.launch(workspace, session_name=session, start_mode="run")
        assert len(slots) > 50
        for slot, key in zip(slots, keys, strict=True):
            address = format_address_display(*parse_addr_key(key))
            tag = names[key]
            nickname = AUTOMATIONDIRECT_SYSTEM_NICKNAMES[parse_addr_key(key)].nickname
            # False for a bit: a True on SC50 would stop the PLC, and SC65 ejects the card
            value = False if slot.memory_type == "SC" else 5
            for target in (address, tag):
                if slot.read_only:
                    with pytest.raises(DapRequestError, match="read-only system point"):
                        dap.force(target, value)
                    with pytest.raises(DapRequestError, match="read-only system point"):
                        dap.patch({target: value})
                    continue
                dap.force(target, value)
                assert dap.list_forces() == {tag: value}
                dap.unforce(target)
                assert dap.list_forces() == {}
                dap.patch({target: value})
            for refused in (
                lambda name=nickname: dap.force(name, True),
                lambda name=nickname: dap.patch({name: True}),
            ):
                with pytest.raises(DapRequestError, match="Unknown tag"):
                    refused()

        # The program reads what was written, by address and by name.
        dap.force("SD31", 7)
        dap.force("SC51", True)
        live("step 1")
        assert "DS2 = 7" in live("get DS2")
        assert "C2 = True" in live("get C2")
        dap.clear_forces()
        for target, value in (("SD31", 8), (names[get_addr_key("SD", 31)], 9)):
            dap.patch({target: value})
            live("step 1")
            assert f"DS2 = {value}" in live("get DS2")
        for address in ("SC12", "SC20", "SD100"):  # no system tag, and no rung names it
            with pytest.raises(DapRequestError, match="Unknown tag"):
                dap.force(address, 1)
            with pytest.raises(DapRequestError, match="Unknown tag"):
                dap.patch({address: 1})
    finally:
        dap.terminate()
