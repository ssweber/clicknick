"""Check DapService: how it fails without a pyrung subprocess, and how it launches pyrung."""

from __future__ import annotations

import io
import threading
import time
import uuid
from datetime import datetime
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
from clicknick.services.dap_service import (
    DapRequestError,
    DapService,
    DapUnavailableError,
    ForceListing,
    SimState,
    WaitingLink,
)
from clicknick.services.tag_names import name_word, tag_names

pytestmark = pytest.mark.usefixtures("tk_garbage_collected")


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
        dap.console("force X001 true")

    dap._proc = SimpleNamespace()
    dap.answers = {"evaluate": None}
    with pytest.raises(DapUnavailableError, match="the simulation did not answer"):
        dap.console("force X001 true")

    dap.answers = {"evaluate": {"success": False, "message": "unknown tag: BAD1"}}
    with pytest.raises(DapRequestError, match="unknown tag") as refused:
        dap.console("force BAD1 true")
    assert not isinstance(refused.value, DapUnavailableError)


def test_a_console_line_is_one_evaluate_request_and_its_answer_is_data():
    line = 'reload {"forces": {"Start": "StartPB"}}'
    body = {"result": "Reloaded at scan 7 (3 tag(s))", "carried": [{"tag": "Start"}]}
    dap = _Scripted({"evaluate": {"success": True, "body": body}})
    dap._proc = SimpleNamespace()
    sent: list = []
    scripted = dap._send_and_wait

    def record(command, arguments=None, timeout=10.0):
        sent.append((command, arguments, timeout))
        return scripted(command, arguments, timeout)

    dap._send_and_wait = record
    assert dap.console(line, timeout=60.0) == body
    assert sent == [("evaluate", {"expression": line, "context": "repl"}, 60.0)]


def test_a_refusal_carries_pyrung_s_code_and_targets():
    body = {"code": "unreached", "targets": ["X002", "Spare"]}
    refused = {"success": False, "message": "No rung uses X002. Nothing was patched.", "body": body}
    dap = _Scripted({"evaluate": refused})
    dap._proc = SimpleNamespace()

    with pytest.raises(DapRequestError, match="No rung uses X002") as caught:
        dap.console("patch X002 true")
    assert (caught.value.code, caught.value.targets) == ("unreached", ("X002", "Spare"))

    dap.answers = {"evaluate": {"success": False, "message": "Cannot reload while recording"}}
    with pytest.raises(DapRequestError) as caught:
        dap.console("reload {}")
    assert (caught.value.code, caught.value.targets) == ("", ()), "a refusal with no code"


def test_the_waiting_forces_follow_the_frames_and_the_listing():
    dap = _Scripted({})
    waiting = {
        "forces": [
            {"address": "X002", "tag": "Spare", "value": True},
            {"address": None, "tag": "Scratch", "value": 4},  # a tag with no address
            {"address": None, "tag": None, "value": 1},
        ],
        "links": [],
    }
    dap._handle_event({"event": "pyrungScanFrame", "body": {"trace": {}, "waiting": waiting}})
    assert dap.waiting_forces == {"X002": True, "Scratch": 4}

    dap._handle_event({"event": "pyrungScanFrame", "body": {"trace": {}}})
    assert dap.waiting_forces == {"X002": True, "Scratch": 4}, "a frame without the field"

    empty = {"forces": [], "links": []}
    dap._handle_event({"event": "pyrungScanFrame", "body": {"trace": {}, "waiting": empty}})
    assert dap.waiting_forces == {}

    listing = {"forces": {"Start": True}, "waiting": waiting["forces"][:1]}
    dap.answers = {"pyrungListForces": {"success": True, "body": listing}}
    dap._proc = SimpleNamespace()
    assert dap.list_forces() == ForceListing({"Start": True}, {"X002": True})


def test_a_refused_line_is_not_sent_again():
    """pyrung pauses a running continue itself before it reloads."""
    refused = {"success": False, "message": "Timed out waiting for execution to pause"}
    dap = _Scripted({"evaluate": refused})
    dap._proc = SimpleNamespace()
    with pytest.raises(DapRequestError, match="Timed out waiting"):
        dap.console("reload {}")
    assert dap.sent == ["evaluate"]


class _Wire(DapService):
    """Keeps each message that DapService writes, and answers none of them."""

    def __init__(self, **callbacks) -> None:
        super().__init__(**callbacks)
        self._proc = SimpleNamespace()
        self.written: list[dict] = []

    def _write_message(self, msg):
        self.written.append(msg)


def _answer(dap: _Wire, line: str, body: dict, *, success: bool = True) -> None:
    """Send *line* and deliver pyrung's answer to it on the reader thread."""
    dap.console(line, wait=False)
    seq = dap.written[-1]["seq"]
    dap._handle_response({"request_seq": seq, "success": success, "body": body})


def _waiting_frame(dap: DapService, *forces: dict) -> None:
    body = {"trace": {}, "waiting": {"forces": list(forces), "links": []}}
    dap._handle_event({"event": "pyrungScanFrame", "body": body})


X005 = {"address": "X005", "tag": None, "value": True}
Y002 = {"address": "Y002", "tag": "Lamp", "value": False}


def test_every_answer_that_lists_the_waiting_forces_updates_them_in_pyrung_s_order():
    dap = _Wire()
    _answer(dap, "force X005 true", {"waiting": True, "code": "unreached", "waitingForces": [X005]})
    assert dap.waiting_forces == {"X005": True}, "before any frame"

    _answer(dap, "force Y002 false", {"waiting": True, "waitingForces": [X005, Y002]})
    _waiting_frame(dap, X005)  # a frame that pyrung sent before its next answer
    _answer(dap, "unforce X005", {"removed": True, "waiting": True, "waitingForces": [Y002]})
    assert dap.waiting_forces == {"Y002": False}

    _answer(dap, "mode run", {"mode": "run", "waitingForces": [Y002, X005]})
    assert dap.waiting_forces == {"Y002": False, "X005": True}
    _answer(dap, "clear_forces", {"forces": {}, "waitingForces": []})
    assert dap.waiting_forces == {}

    _answer(dap, "force X005 true", {"waiting": True, "waitingForces": [X005]})
    _answer(dap, "force X005 false", {"waitingForces": []}, success=False)
    assert dap.waiting_forces == {"X005": True}, "a refused line changes nothing"
    _answer(dap, "patch X001 true", {"patched": {"X001": True}, "unreached": []})
    assert dap.waiting_forces == {"X005": True}, "a patch answer does not list them"


def test_a_reload_answer_lists_the_forces_that_wait_after_it():
    dap = _Wire()
    _waiting_frame(dap, X005)
    carried = [
        # X005 applies: a rung of the new program uses it.
        {"tag": None, "kind": "force", "old": "X005", "new": "X005", "to": "X005",
         "waited": True, "waiting": False, "dropped": False, "value": True},
        # Lamp's rung is gone, so its force waits at Y002.
        {"tag": "Lamp", "kind": "force", "old": "Y002", "new": "Y002", "to": "Y002",
         "waited": False, "waiting": True, "dropped": False, "value": False},
        {"tag": "X009", "kind": "force", "old": "X009", "new": None, "to": None,
         "waited": True, "waiting": False, "dropped": True, "reason": "conflict", "value": 1},
        {"tag": "X002", "kind": "link", "feedback": "X002", "dropped": False},
    ]  # fmt: skip
    _answer(dap, 'reload {"forces": {}}', {"result": "Reloaded", "carried": carried})
    assert dap.waiting_forces == {"Y002": False}

    seq = dap._send_request("pyrungListForces", None)
    body = {"forces": {}, "waiting": [X005]}
    dap._handle_response({"request_seq": seq, "success": True, "body": body})
    assert dap.waiting_forces == {"X005": True}


SPARE = {"feedback": "Spare", "address": "X002", "end": "feedback"}
X005_LINK = {"feedback": "X005", "address": "X005", "end": "enable"}


def _links_frame(dap: DapService, *links: dict) -> None:
    body = {"trace": {}, "waiting": {"forces": [], "links": list(links)}}
    dap._handle_event({"event": "pyrungScanFrame", "body": body})


def test_the_waiting_links_follow_pyrung_s_answers_and_frames_in_order():
    dap = _Wire()
    unreached = {"waiting": True, "code": "unreached", "end": "feedback", "address": "X002"}
    _answer(dap, "link X002 Y001 on_delay=1s", {"text": "", **unreached})
    assert dap.waiting_links == {"X002": WaitingLink("X002", "X002", "feedback")}, "no frame yet"

    _links_frame(dap, SPARE, X005_LINK)
    assert dap.waiting_links == {
        "X002": WaitingLink("Spare", "X002", "feedback"),
        "X005": WaitingLink("X005", "X005", "enable"),
    }
    # A link line on a waiting link's name that a rung now reaches makes it run.
    _answer(dap, "link Spare Y001", {"text": "", "waiting": False})
    assert set(dap.waiting_links) == {"X005"}
    # A restore removes a waiting link, by its address too. Its answer is plain text.
    _answer(dap, 'restore "X005"', {"result": "Restored X005.", "variablesReference": 0})
    assert dap.waiting_links == {}

    _answer(dap, "unlink X002", {"text": "", **unreached})
    assert dap.waiting_links == {"X002": WaitingLink("X002", "X002", "feedback")}
    _answer(dap, "restore X002", {"result": "nothing"}, success=False)
    assert set(dap.waiting_links) == {"X002"}, "a refused line changes nothing"
    _answer(dap, "patch X001 true", {"patched": {"X001": True}, "unreached": []})
    assert set(dap.waiting_links) == {"X002"}, "a patch answer does not list them"
    _links_frame(dap)
    assert dap.waiting_links == {}

    seq = dap._send_request("pyrungListLinks", None)
    rows = [
        {"feedback": "Lamp", "address": "Y001", "source": "bench", "waiting": False},
        {"feedback": "Spare", "address": "X002", "source": "bench", "waiting": True,
         "end": "both"},
    ]  # fmt: skip
    dap._handle_response({"request_seq": seq, "success": True, "body": {"links": rows}})
    assert dap.waiting_links == {"X002": WaitingLink("Spare", "X002", "both")}


def test_a_reload_answer_lists_the_links_that_wait_after_it():
    dap = _Wire()
    _links_frame(dap, SPARE, X005_LINK)
    carried = [
        # Spare applies: a rung of the new program uses it.
        {"tag": "Spare", "kind": "link", "feedback": "Spare", "old": "X002", "new": "X002",
         "to": "Spare", "waited": True, "waiting": False, "dropped": False},
        # X005 waits on, and the cut on Aux waits now, because no rung uses Aux.
        {"tag": "X005", "kind": "link", "feedback": "X005", "old": "X005", "new": "X005",
         "to": "X005", "waited": True, "waiting": True, "dropped": False, "end": "enable"},
        {"tag": "Aux", "kind": "cut", "feedback": "Aux", "old": "X003", "new": "X003",
         "to": "Aux", "waited": False, "waiting": True, "dropped": False, "end": "feedback"},
        {"tag": "X009", "kind": "link", "feedback": "X009", "old": "X009", "new": None,
         "to": None, "waited": True, "waiting": False, "dropped": True, "reason": "conflict"},
    ]  # fmt: skip
    _answer(dap, 'reload {"forces": {}}', {"result": "Reloaded", "carried": carried})
    assert dap.waiting_links == {
        "X005": WaitingLink("X005", "X005", "enable"),
        "X003": WaitingLink("Aux", "X003", "feedback"),
    }


def test_a_line_sent_without_waiting_leaves_nothing_behind():
    states = []
    dap = _Wire(on_state=lambda state, _error: states.append(state))
    assert dap.console("continue", wait=False) == {}
    seq = dap.written[0]["seq"]
    assert dap.written[0]["arguments"] == {"expression": "continue", "context": "repl"}
    assert states == [SimState.RUNNING], "pyrung sends no event when it starts to scan"

    dap._handle_response({"request_seq": seq, "command": "evaluate", "success": False})
    assert dap._pending == {} and dap._responses == {}


def test_a_request_that_waits_with_no_limit_ends_when_pyrung_exits():
    dap = _Wire()
    dap._proc = SimpleNamespace(stdout=io.BytesIO())
    result = []
    thread = threading.Thread(target=lambda: result.append(_error_of(dap, "run 10s")))
    thread.start()
    deadline = time.monotonic() + 5
    while not dap._pending and time.monotonic() < deadline:
        time.sleep(0.01)
    dap._reader_loop()  # stdout ends at once, as when pyrung exits
    thread.join(5)
    assert not thread.is_alive()
    assert isinstance(result[0], DapUnavailableError)
    assert isinstance(_error_of(dap, "step 5"), DapUnavailableError), "a later line waits on none"


def test_a_request_sent_as_the_process_is_killed_does_not_wait():
    """``terminate`` can kill the process between ``console``'s check and the send."""
    dap = _Wire()
    dap._kill()  # drops the process, then releases every waiting request
    seq = dap._send_request("evaluate", {"expression": "run 10s", "context": "repl"})
    assert dap._pending[seq].is_set(), "no answer can come"
    assert dap._wait_response(seq, None) is None


def _error_of(dap: DapService, line: str) -> Exception | None:
    try:
        dap.console(line, timeout=None)
    except Exception as exc:
        return exc
    return None


def _frame(dap: DapService, tags: dict[str, str]) -> None:
    dap._handle_event({"event": "pyrungScanFrame", "body": {"trace": {"tagTypes": tags}}})


def test_the_program_tags_follow_the_frames_and_a_reload_line_clears_them():
    dap = _Wire()
    assert dap.program_tags is None, "unknown until the first frame"
    _frame(dap, {"Start": "bool", "Light": "bool"})
    assert dap.program_tags == {"Start", "Light"}

    dap.console("force Start true", wait=False)
    dap._handle_response({"request_seq": dap.written[-1]["seq"], "success": True})
    assert dap.program_tags == {"Start", "Light"}, "only a reload line changes the program"

    dap.console("reload {}", wait=False)
    dap._handle_response({"request_seq": dap.written[-1]["seq"], "success": True})
    assert dap.program_tags is None, "the new program's tags come in the next frame"
    _frame(dap, {})
    assert dap.program_tags == frozenset(), "an empty program knows no tags"

    _frame(dap, {"Start": "bool"})
    dap.console("reload {}", wait=False)
    dap._handle_response({"request_seq": dap.written[-1]["seq"], "success": False})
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
        dap.console("force X001 true")
        assert dap.list_forces().forces == {"Start": True}, (
            "the TagMap in plc.tags puts Start on X001"
        )
        dap.console("unforce X001")

        (plc / "main.py").write_text(
            _PLC_MAIN.replace("rung(start)", 'rung(Bool("Other"))'), encoding="utf-8"
        )
        assert dap.console("reload {}", timeout=60.0)["carried"] == []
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
        dap.console("mode run")
        dap.console("continue")
        deadline = time.monotonic() + 10
        while not dap.running and time.monotonic() < deadline:
            time.sleep(0.05)
        assert dap.running, "the program never reported that it runs"

        dap.console("mode stop")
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

    pyrung refuses every force on a system point, because the runtime writes it each scan. It
    takes a patch on a writable one, as a CLICK takes a write there. pyrung never accepts a
    write and ignores it. It reads an address and the tag name that ClickNick gives that
    address as the same slot. It does not know CLICK's nicknames. A ``force`` of a tag that
    it does not know is refused. A ``patch`` skips that tag and lists it as unreached, and is
    refused when it reaches no tag at all.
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

    def force(target: str, value: str) -> dict:
        return dap.console(f"force {target} {value}")

    def patch(target: str, value: str) -> dict:
        return dap.console(f"patch {target} {value}")

    try:
        dap.launch(workspace, session_name=session, start_mode="run")
        assert len(slots) > 50
        for slot, key in zip(slots, keys, strict=True):
            address = format_address_display(*parse_addr_key(key))
            tag = names[key]
            nickname = AUTOMATIONDIRECT_SYSTEM_NICKNAMES[parse_addr_key(key)].nickname
            # False for a bit: a True on SC50 would stop the PLC, and SC65 ejects the card
            value = "false" if slot.memory_type == "SC" else "5"
            for target in (address, tag):
                if slot.read_only:
                    with pytest.raises(DapRequestError, match="read-only system point"):
                        force(target, value)
                    with pytest.raises(DapRequestError, match="read-only system point"):
                        patch(target, value)
                    continue
                with pytest.raises(DapRequestError, match="is a system tag. You cannot force"):
                    force(target, value)
                assert dap.list_forces().forces == {}
                assert not patch(target, value).get("unreached")
            # A nickname that holds a space goes in quotes, so pyrung reads it as one word.
            word = name_word(nickname)
            with pytest.raises(DapRequestError, match="Unknown tag"):
                force(word, "true")
            with pytest.raises(DapRequestError, match="Unknown tag"):
                patch(word, "true")  # it names no tag that pyrung knows
            if not slot.read_only:
                assert patch(f"{word} true {address}", value)["unreached"] == [nickname]

        # The program reads what was written, by address and by name.
        dap.console("patch SD31 7 SC51 true")
        live("step 1")
        assert "DS2 = 7" in live("get DS2")
        assert "C2 = True" in live("get C2")
        for target, value in (("SD31", 8), (names[get_addr_key("SD", 31)], 9)):
            patch(target, str(value))
            live("step 1")
            assert f"DS2 = {value}" in live("get DS2")
        for address in ("SC12", "SC20", "SD100"):  # no system tag, and no rung names it
            with pytest.raises(DapRequestError, match="Unknown tag"):
                force(address, "1")
            with pytest.raises(DapRequestError, match="Unknown tag"):
                patch(address, "1")
    finally:
        dap.terminate()


def test_the_count_of_runs_follows_the_mode_and_not_the_scan_ids():
    dap = DapService()

    def runs_after(mode, scan):
        body = {"trace": {}, "mode": mode, "scanId": scan}
        dap._handle_event({"event": "pyrungScanFrame", "body": body})
        return dap.runs

    assert runs_after("stop", 0) == 0
    assert runs_after("run", 9) == 1
    assert runs_after("run", 8) == 1, "pyrung sent two frames in the wrong order"
    assert runs_after("stop", 9) == 1
    assert runs_after("run", 20) == 2, "the first frame can come after the old scan's number"


def test_a_frame_reports_the_clock_and_one_without_it_keeps_the_last():
    dap = _Wire()
    assert dap.clock is None
    frame = {"event": "pyrungScanFrame", "body": {"trace": {}, "rtc": "2026-12-31T23:59:50"}}
    dap._handle_event(frame)
    assert dap.clock == datetime(2026, 12, 31, 23, 59, 50)
    dap._handle_event({"event": "pyrungScanFrame", "body": {"trace": {}}})
    assert dap.clock == datetime(2026, 12, 31, 23, 59, 50)


def test_only_a_reload_by_another_client_counts_as_one():
    dap = _Wire()
    for origin, command in (
        ("dap", 'reload {"forces": {}}'),
        ("live", "step 5"),
        ("live", "reload"),
        ("autoreload", "reload"),
    ):
        source = {"origin": origin, "command": command}
        dap._handle_event({"event": "pyrungScanFrame", "body": {"trace": {}, "source": source}})
    assert dap.other_reloads == 2
