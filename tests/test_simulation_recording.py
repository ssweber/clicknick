"""Recording in the Simulator: the Record button, the Console's record lines, and the saved file.

The tests on FakeDap check the lines that the session sends and what it shows. The tests on
pyrung save a recording in a workspace that a real build wrote, and replay it with the
workspace's own pytest.
"""

from __future__ import annotations

import re
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_simulation_session import (
    Harness,
    _echoes,
    _on_pyrung_built,
    _ready_analysis,
)

# The fixture that runs pyrung. A test asks for it with request.getfixturevalue().
from test_simulation_session import pyrung_dap as pyrung_dap_fixture  # noqa: F401

from clicknick import simulation_session
from clicknick.services.dap_service import DapRequestError
from clicknick.services.project_workspace import project_environment
from clicknick.services.recordings import free_recording_path
from clicknick.simulation_session import RECORDING_NAME, WATCH_MS


@pytest.fixture()
def ready(tmp_path):
    """A simulation that runs a project with a durable workspace, so it can record."""
    project = tmp_path / "project"
    project.mkdir()
    (project / "tests").mkdir()
    harness = Harness(tmp_path, _ready_analysis(project))
    harness.workspace, harness.plc_name = project, "CasePacker"
    harness.open()
    return harness


def _notice(harness) -> str:
    return harness.sim.notice or ""


# ----------------------------------------------------------------------
# Where the Simulator saves
# ----------------------------------------------------------------------


def test_a_recording_is_offered_a_free_name_in_the_workspace_tests_folder(tmp_path):
    (tmp_path / "tests").mkdir()
    assert free_recording_path(tmp_path, "recording") == tmp_path / "tests" / "recording.rec"
    (tmp_path / "tests" / "recording.rec").write_text("", encoding="utf-8")
    (tmp_path / "tests" / "recording-2.rec").write_text("", encoding="utf-8")
    assert free_recording_path(tmp_path, "recording") == tmp_path / "tests" / "recording-3.rec"


def test_a_workspace_without_a_tests_folder_is_offered_its_own_folder(tmp_path):
    assert free_recording_path(tmp_path, "fill") == tmp_path / "fill.rec"


# ----------------------------------------------------------------------
# The Record button
# ----------------------------------------------------------------------


def test_record_starts_and_stop_saves_in_the_workspace_tests_folder(ready):
    sim = ready.sim
    sim.start_recording()
    ready.scheduler.run_ready()
    assert sim.recording == RECORDING_NAME
    assert ready.dap.recording == RECORDING_NAME
    path = ready.workspace / "tests" / f"{RECORDING_NAME}.rec"
    assert sim.recording_path == path

    sim.stop_recording()
    assert sim.recording is None, "the window shows the stop at once"
    ready.scheduler.run_ready()

    assert ready.dap.lines[-2:] == [f"record {RECORDING_NAME}", f'record save "{path}"']
    assert _echoes(ready)[-2:] == ready.dap.lines[-2:]
    assert ready.dap.saved == [str(path)]
    assert ready.dap.recording is None
    assert f"Recording '{RECORDING_NAME}' from scan 0" in ready.messages("output")
    assert _notice(ready) == f"Recording stopped. Saved '{RECORDING_NAME}' (0 command(s)) to {path}"
    assert ready.messages("error") == ""


def test_a_later_recording_takes_a_free_name(ready):
    (ready.workspace / "tests" / f"{RECORDING_NAME}.rec").write_text("", encoding="utf-8")
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    ready.sim.stop_recording()
    ready.scheduler.run_ready()
    assert ready.dap.saved == [str(ready.workspace / "tests" / f"{RECORDING_NAME}-2.rec")]


def _console_line(harness, line: str, ok: bool = True) -> None:
    """Follow the answer to a *line* that the user typed in the Console."""
    harness.sim.follow_console()(line, ok)
    harness.scheduler.run_ready()


def test_a_console_recording_is_saved_under_its_own_name(ready):
    ready.dap.recording = "fill_tank"  # the Console sent record fill_tank
    _console_line(ready, "record fill_tank")
    ready.sim.stop_recording()
    ready.scheduler.run_ready()
    assert ready.dap.saved == [str(ready.workspace / "tests" / "fill_tank.rec")]


@pytest.mark.parametrize(
    ("name", "file"),
    [
        ("a:b", "a_b.rec"),
        ('x<y>"z"', "x_y__z_.rec"),
        ("con", "con_.rec"),
        ("CON.x", "CON_.x.rec"),
        ("end.", "end.rec"),
    ],
)
def test_a_console_recording_name_that_windows_refuses_is_saved_under_a_safe_name(
    ready, name, file
):
    ready.dap.recording = name
    _console_line(ready, f"record {name}")
    ready.sim.stop_recording()
    ready.scheduler.run_ready()
    assert ready.dap.saved == [str(ready.workspace / "tests" / file)]


@pytest.mark.parametrize(
    ("saved", "plc_name", "says"),
    [
        (False, None, "Save the project in CLICK first."),
        (True, None, "Set up a workspace for this PLC first"),
        (True, "CasePacker", "Set up a workspace for this PLC first"),
    ],
)
def test_record_needs_a_durable_workspace(ready, tmp_path, saved, plc_name, says):
    """A recording goes only in a workspace that the user keeps, never the temporary one.

    Only a project that CLICK never saved has no Project.ini. A saved project with no PLC
    name gets a workspace through Workspace setup, which asks for the name.
    """
    if not saved:
        (tmp_path / "Project.ini").unlink()
    ready.plc_name, ready.workspace = plc_name, None
    assert ready.sim.project_saved is saved
    assert says in (ready.sim.recording_refusal() or "")
    lines = list(ready.dap.lines)

    ready.sim.start_recording()
    ready.scheduler.run_ready()

    assert ready.sim.recording is None
    assert ready.dap.lines == lines
    assert says in ready.messages("error")


def test_a_project_with_a_durable_workspace_can_record(ready):
    assert ready.sim.recording_refusal() is None


@pytest.mark.parametrize("stop", ["stop_recording", "turn_off"])
def test_a_recording_is_saved_in_the_workspace_that_it_started_in(ready, tmp_path, stop):
    """The recording goes with the program that it ran, even if the pairing changes."""
    first = ready.workspace
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    ready.workspace = tmp_path / "other"  # the user paired another workspace meanwhile

    getattr(ready.sim, stop)()
    ready.scheduler.run_ready()

    assert ready.dap.saved == [str(first / "tests" / f"{RECORDING_NAME}.rec")]


def test_a_console_recording_with_no_workspace_stops_and_stays_in_pyrung(ready):
    project, ready.workspace = ready.workspace, None
    ready.dap.recording = "fill_tank"  # the Console sent record fill_tank
    _console_line(ready, "record fill_tank")
    ready.workspace = project  # a workspace set up later does not take the recording

    ready.sim.stop_recording()
    ready.scheduler.run_ready()

    assert ready.dap.lines[-1] == "record stop"
    assert ready.dap.saved == []
    assert "Recording stopped." in ready.messages("output")


def test_what_a_replay_cannot_restore_shows_in_the_notice(ready):
    """pyrung's answer to the save ends with what the replay cannot restore."""
    ready.dap.save_notice = "The replay cannot restore counter inputs."
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    ready.sim.stop_recording()
    ready.scheduler.run_ready()
    assert _notice(ready).endswith("\nThe replay cannot restore counter inputs.")


def test_starting_a_recording_sets_no_notice(ready):
    ready.sim.force("X001", True)
    ready.scheduler.run_ready()
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    assert ready.sim.notice is None
    assert f"Recording '{RECORDING_NAME}' from scan 0" in ready.messages("output")


def test_a_refused_start_shows_pyrungs_text_and_no_recording(ready):
    ready.dap.recording = "agent"  # an agent started one through pyrung live
    ready.sim.start_recording()
    ready.scheduler.run_ready()

    assert ready.sim.recording is None
    assert (
        "Starting the recording failed: Already recording 'agent'. Use 'record stop' first."
        in ready.messages("error")
    )


def test_a_refused_save_still_shows_no_recording(ready):
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    ready.dap.recording = None  # an agent stopped it through pyrung live

    ready.sim.stop_recording()
    ready.scheduler.run_ready()

    assert ready.sim.recording is None
    assert (
        "Saving the recording failed: Nothing to save. Start a recording with 'record <action>'."
        in ready.messages("error")
    )


def test_a_save_that_pyrung_cannot_write_says_how_to_save_it_from_the_console(ready):
    """pyrung stopped the recording and holds it, so a Console record save can still write it."""
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    ready.dap.save_error = DapRequestError("Cannot write the file: disk full")

    ready.sim.stop_recording()
    ready.scheduler.run_ready()

    assert ready.sim.recording is None
    errors = ready.messages("error")
    assert "Saving the recording failed: Cannot write the file: disk full" in errors
    assert 'To save the recording to another file, type record save "<file>"' in errors


def test_record_does_nothing_while_the_simulation_is_off(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    harness = Harness(tmp_path, _ready_analysis(project))
    harness.sim.start_recording()
    assert harness.sim.recording is None
    assert harness.daps == []


# ----------------------------------------------------------------------
# The Console's record lines
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "ok", "recording"),
    [
        ("record fill_tank", True, "fill_tank"),
        ("RECORD fill_tank", True, "fill_tank"),
        ("record fill_tank", False, None),
        ("record", False, None),
        ("step 3", True, None),
    ],
)
def test_a_console_record_line_starts_a_recording(ready, line, ok, recording):
    _console_line(ready, line, ok)
    assert ready.sim.recording == recording


@pytest.mark.parametrize("line", ["record stop", "record save", "record save tests/fill.rec"])
def test_a_console_record_stop_or_save_ends_the_recording(ready, line):
    _console_line(ready, "record fill_tank")
    _console_line(ready, line)
    assert ready.sim.recording is None


def test_a_console_answer_that_comes_after_a_restart_is_ignored(ready):
    """The user types record fill_tank, then clicks Restart before pyrung answers."""
    answered = ready.sim.follow_console()
    ready.sim.restart()
    ready.scheduler.run_ready()

    answered("record fill_tank", True)
    ready.scheduler.run_ready()

    assert ready.sim.is_ready
    assert ready.sim.recording is None


# ----------------------------------------------------------------------
# What ends a recording
# ----------------------------------------------------------------------


def test_a_restart_saves_the_recording_before_the_simulation_stops(ready):
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    first = ready.dap

    ready.sim.restart()
    ready.scheduler.run_ready()

    path = ready.workspace / "tests" / f"{RECORDING_NAME}.rec"
    assert first.saved == [str(path)]
    assert first.lines[-2:] == ["stop", f'record save "{path}"'], (
        "a stop ends a running step or run first"
    )
    assert first.calls[-1] == ("terminate",), "the save comes before the process ends"
    assert ready.dap is not first and ready.sim.is_ready
    assert ready.sim.recording is None
    assert _notice(ready) == (
        f"The recording ended with its simulation. Saved '{RECORDING_NAME}' (0 command(s)) "
        f"to {path}"
    )


def test_turning_the_simulation_off_saves_the_recording(ready):
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    dap = ready.dap
    ready.sim.turn_off()
    ready.scheduler.run_ready()
    assert dap.saved == [str(ready.workspace / "tests" / f"{RECORDING_NAME}.rec")]
    assert ready.sim.recording is None


@pytest.mark.parametrize("record", [True, False])
def test_a_restart_saves_after_the_record_lines_that_wait_for_the_worker(ready, record):
    """Record, or Stop recording, then Restart at once still saves the recording.

    The worker holds the record line when the user clicks Restart. It sends the line to the
    old simulation, then saves, then ends that simulation. The new one launches after that.
    """
    jobs: list = []
    launches: list = []
    if not record:
        ready.sim.start_recording()
        ready.scheduler.run_ready()
    first = ready.dap
    path = ready.workspace / "tests" / f"{RECORDING_NAME}.rec"
    ready.sim._run_serial = jobs.append  # the worker is busy
    ready.sim._run_background = lambda target, _name: launches.append(target)
    if record:
        ready.sim.start_recording()
    else:
        ready.sim.stop_recording()
    ready.sim.restart()
    ready.scheduler.run_ready()
    ready.sim._run_serial = lambda job: job()
    ready.sim._run_background = lambda target, _name: target()
    for job in jobs + launches:
        job()
    ready.scheduler.run_ready()

    assert first.saved == [str(path)]
    sent = first.lines[first.lines.index("stop") :]
    record_line = [f"record {RECORDING_NAME}"] if record else []
    assert sent == ["stop", *record_line, f'record save "{path}"'], (
        "the stop goes at once, and the save after the record line that the worker held"
    )
    assert first.calls[-1] == ("terminate",)
    assert ready.messages("error") == ""
    assert ready.dap is not first and ready.sim.is_ready


def test_a_launch_waits_until_the_old_simulation_has_ended(ready):
    """The old process holds the Modbus port until it ends, so the launch waits for that."""
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    first = ready.dap
    jobs: list = []
    ready.sim._run_serial = jobs.append  # the worker is busy
    ready.sim._run_background = lambda _target, _name: None  # nothing launches yet
    ready.sim.restart()

    waited = threading.Thread(target=ready.sim._wait_for_stop)
    waited.start()
    waited.join(0.2)
    assert waited.is_alive(), "the launch waits while the save is queued"

    for job in jobs:
        job()
    waited.join(5)
    assert not waited.is_alive()
    assert first.calls[-1] == ("terminate",)


def test_a_launch_ends_an_old_simulation_that_never_answers(ready, monkeypatch):
    monkeypatch.setattr(simulation_session, "STOP_WAIT_S", 0.05)
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    first = ready.dap
    ready.sim._run_serial = lambda _job: None  # the worker never gets to the save
    ready.sim._run_background = lambda _target, _name: None
    ready.sim.restart()

    ready.sim._wait_for_stop()

    assert first.calls[-1] == ("terminate",)


def test_a_save_on_stop_does_not_replace_a_newer_notice(ready):
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    jobs: list = []
    ready.sim._run_serial = jobs.append
    ready.sim.turn_off()
    ready.sim._set_notice("A newer notice.", "output")
    for job in jobs:
        job()
    ready.scheduler.run_ready()

    assert _notice(ready) == "A newer notice."
    assert "The recording ended with its simulation." in ready.messages("output")


def test_closing_the_session_does_not_wait_for_the_save(ready):
    """close() runs on the Tk thread, and pyrung's frames need that thread to be free."""
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    dap = ready.dap
    jobs: list = []
    ready.sim._run_serial = jobs.append  # the worker saves later

    ready.sim.close()

    assert dap.saved == []
    for job in jobs:
        job()
    assert dap.saved == [str(ready.workspace / "tests" / f"{RECORDING_NAME}.rec")]
    assert dap.calls[-1] == ("terminate",)


def test_python_waits_for_the_save_after_close(ready):
    """A thread that is not a daemon waits for the save, so the app's exit waits too."""
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    jobs: list = []
    ready.sim._run_serial = jobs.append
    before = set(threading.enumerate())

    ready.sim.close()

    (waiter,) = [t for t in threading.enumerate() if t not in before]
    assert not waiter.daemon
    assert waiter.is_alive()
    for job in jobs:
        job()
    waiter.join(5)
    assert not waiter.is_alive()


def test_a_save_that_fails_as_the_simulation_stops_says_the_recording_is_lost(ready):
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    dap = ready.dap
    dap.save_error = DapRequestError("Cannot write the file: disk full")

    ready.sim.turn_off()
    ready.scheduler.run_ready()

    assert dap.calls[-1] == ("terminate",)
    assert (
        f"The recording '{RECORDING_NAME}' ended without being saved: Cannot write the file: "
        "disk full" in ready.messages("error")
    )


def test_a_crash_loses_the_recording_and_says_so(ready):
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    dap = ready.dap

    dap.callbacks["on_state"](SimpleNamespace(value="error"), None)
    ready.scheduler.run_ready()

    assert dap.saved == []
    assert ready.sim.recording is None
    assert (
        f"The recording '{RECORDING_NAME}' ended without being saved, because the simulation "
        "stopped." in ready.messages("error")
    )


def _rebuilt(harness) -> None:
    from test_simulation_session import _rebuild

    _rebuild(harness)
    harness.scheduler.fire(WATCH_MS)


def test_no_write_while_a_recording_runs(ready):
    """pyrung refuses a reload while it records. ClickNick says so before it sends one."""
    ready.sim.start_recording()
    ready.scheduler.run_ready()
    _rebuilt(ready)
    change = ready.sim.program_change
    assert change is not None
    assert "A recording runs. Stop it before you write the program." in change.text

    ready.sim.write_program()
    ready.scheduler.run_ready()

    assert not any(line.startswith("reload") for line in ready.dap.lines)
    assert (
        "Cannot write the program while a recording runs. Stop the recording first."
        in ready.messages("error")
    )

    ready.sim.stop_recording()
    ready.scheduler.run_ready()
    ready.sim.write_program()
    ready.scheduler.run_ready()
    assert any(line.startswith("reload") for line in ready.dap.lines)


# ----------------------------------------------------------------------
# On pyrung: the saved file replays to what the Simulator showed
# ----------------------------------------------------------------------


def _workspace_pytest(workspace: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run pytest in *workspace*, as ``uv run pytest`` there does, with ClickNick's Python.

    The workspace's own environment installs its ``src/plc``. Here ``src`` goes on PYTHONPATH,
    as for the simulation.
    """
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *args],
        cwd=workspace,
        env=project_environment(workspace),
        capture_output=True,
        text=True,
        timeout=120,
    )


def _with_asserts(recording: Path, values: dict[str, object], name: str) -> Path:
    """Copy *recording* beside it as *name*, with an ``assert`` line for each of *values*."""
    lines = [f"assert {tag} == {str(value).lower()}" for tag, value in values.items()]
    copy = recording.with_name(name)
    copy.write_text(recording.read_text(encoding="utf-8") + "\n".join(lines) + "\n", "utf-8")
    return copy


def _counter_rungs(folder: Path) -> tuple:
    """Return the laddercodec rung X001 and X005 -> count_up(CT1, CTD1, preset 3), reset by X006."""
    import csv

    from laddercodec import read_csv

    header = ["marker", *"ABCDEFGHIJKLMNOPQRSTUVWXYZ", "AA", "AB", "AC", "AD", "AE", "AF"]
    rows = [
        header,
        ["R", "X001", "X005", *["-"] * 29, "count_up(CT1,CTD1,preset=3)"],
        ["", "X006", *["-"] * 30, ".reset()"],
    ]
    path = folder / "counter.csv"
    with open(path, "w", encoding="utf-8", newline="") as out:
        csv.writer(out).writerows(rows)
    return tuple(read_csv(path))


def _recording_on_pyrung(tmp_path, request, monkeypatch) -> Harness:
    """Return a harness on pyrung for a built workspace, with the PLC name and workspace set.

    The program is X001 -> C1, DS1 == 1 -> C2, X002 -> C3, and X001 and X005 -> a counter
    (:func:`_counter_rungs`). The simulation runs in STOP.
    """
    pyrung_dap = request.getfixturevalue("pyrung_dap_fixture")
    harness = _on_pyrung_built(
        tmp_path, pyrung_dap, monkeypatch, unreadable=False, more_rungs=_counter_rungs(tmp_path)
    )
    harness.open()
    assert harness.sim.is_ready, harness.messages()
    workspace = harness.analysis.project_dir
    harness.workspace, harness.plc_name = workspace, "CasePacker"
    assert (workspace / "tests" / "conftest.py").is_file(), "the build wrote the workspace's tests"
    harness.dap.frame()
    harness.scheduler.run_ready()
    return harness


def _toggle(harness, address: str, scans: int = 1) -> None:
    """Flip the switch at *address* on the panel, then scan."""
    harness.sim.toggle_switch(address)
    harness.scheduler.run_ready()
    harness.dap.scan(scans)


def _record(harness, actions: Callable[[], None]) -> Path:
    """Record *actions* with the Record button, stop, and return the saved file."""
    sim = harness.sim
    sim.start_recording()
    harness.scheduler.run_ready()
    assert sim.recording == RECORDING_NAME, harness.messages()
    actions()
    path = sim.recording_path
    assert path == harness.workspace / "tests" / f"{RECORDING_NAME}.rec"
    sim.stop_recording()
    harness.scheduler.run_ready()
    assert path.is_file(), harness.messages()
    return path


def _replays_to(harness, path: Path, shown: dict[str, object], other: dict[str, object]) -> None:
    """Assert that the workspace's pytest replays *path* to the values in *shown*.

    The saved file passes, and so does a copy that asserts *shown*. A copy that asserts
    *other* fails, so the asserts run.
    """
    _with_asserts(path, shown, "shown.rec")
    _with_asserts(path, other, "other.rec")

    result = _workspace_pytest(harness.workspace, "tests")

    assert "1 failed, 3 passed" in result.stdout, result.stdout + result.stderr
    assert "FAILED tests/other.rec::other" in result.stdout, result.stdout


def test_a_recording_from_power_on_replays_to_the_values_the_simulator_showed(
    tmp_path, request, monkeypatch
):
    """Record from power-on: the panel's switch, mode and force, a typed Console line, scans."""
    from pyrung.live import send_command

    harness = _recording_on_pyrung(tmp_path, request, monkeypatch)
    sim, dap = harness.sim, harness.dap

    def actions() -> None:
        sim.set_switch_position("run")
        harness.scheduler.run_ready()
        dap.scan(2)
        _toggle(harness, "X001", 3)
        sim.force("X002", True)
        harness.scheduler.run_ready()
        # The user types a line in the Console, which sends it through pyrung's live socket.
        ok, text = send_command(dap._test_session, "patch DS1 1")
        assert ok, text
        sim.follow_console()("patch DS1 1", ok)
        dap.scan(4)
        harness.scheduler.run_ready()

    path = _record(harness, actions)

    # pyrung counts the two lines that set the mode and clear the forces at the start.
    assert sim.notice == f"Recording stopped. Saved '{RECORDING_NAME}' (9 command(s)) to {path}"
    text = path.read_text(encoding="utf-8")
    assert "# program: ../run.py" in text
    assert text.splitlines()[-9:] == [
        "mode stop",
        "clear_forces",
        "mode run",
        "step 2",
        "patch X001 true",
        "step 3",
        "force X002 true",
        "live: patch DS1 1",
        "step 4",
    ]
    shown = {tag: dap.tag(tag) for tag in ("C1", "C2", "C3")}
    assert shown == {"C1": True, "C2": True, "C3": True}
    _replays_to(harness, path, shown, {**shown, "C3": False})


def test_a_recording_starts_from_the_switches_forces_and_values_held_at_record(
    tmp_path, request, monkeypatch
):
    """The simulation runs with X001 held on, a force, a typed value and the bench wiring off.

    The counter counts only while X001 is on, and it counted once before Record. In the
    recording it counts twice more, to its preset. The replay sets X001, the force, DS1, the
    counter's count and the bench wiring from the start, so it ends at the values that the
    Simulator showed.
    """
    from pyrung.live import send_command

    harness = _recording_on_pyrung(tmp_path, request, monkeypatch)
    sim, dap = harness.sim, harness.dap
    sim.set_switch_position("run")
    harness.scheduler.run_ready()
    _toggle(harness, "X001")
    _toggle(harness, "X005")
    _toggle(harness, "X005")
    sim.force("X002", True)
    harness.scheduler.run_ready()
    sim.set_bench_wiring(False)
    harness.scheduler.run_ready()
    ok, text = send_command(dap._test_session, "patch DS1 1")
    assert ok, text
    dap.scan(1)
    assert dap.tag("CTD1") == 1

    def actions() -> None:
        for _ in range(2):
            _toggle(harness, "X005")
            _toggle(harness, "X005")
        dap.scan(3)

    path = _record(harness, actions)

    text = path.read_text(encoding="utf-8")
    assert "mode run\nclear_forces\nstart: patch " in text
    assert "force X002 true\nlinks bench off\n" in text
    assert "The replay cannot restore" not in (sim.notice or "")
    shown = {tag: dap.tag(tag) for tag in ("C1", "C2", "C3", "CTD1", "CT1")}
    assert shown == {"C1": True, "C2": True, "C3": True, "CTD1": 3, "CT1": True}
    _replays_to(harness, path, shown, {**shown, "CTD1": 2})


def test_a_recording_that_starts_in_stop_replays_the_change_to_run(tmp_path, request, monkeypatch):
    """Record in STOP with X001 on, then switch to RUN and scan."""
    harness = _recording_on_pyrung(tmp_path, request, monkeypatch)
    sim, dap = harness.sim, harness.dap
    sim.toggle_switch("X001")
    harness.scheduler.run_ready()
    assert sim.switch_position == "stop"

    def actions() -> None:
        sim.set_switch_position("run")
        harness.scheduler.run_ready()
        dap.scan(1)
        _toggle(harness, "X005")
        _toggle(harness, "X005", 2)

    path = _record(harness, actions)

    lines = path.read_text(encoding="utf-8").splitlines()
    commands = [line for line in lines if line and not line.startswith("#")]
    assert commands[:4] == [
        "mode stop",
        "clear_forces",
        "patch X001 true",
        'mode run {"patches": {"X001": true}}',
    ]
    shown = {tag: dap.tag(tag) for tag in ("C1", "CTD1")}
    assert shown == {"C1": True, "CTD1": 1}
    _replays_to(harness, path, shown, {**shown, "C1": False})


def test_turning_off_during_a_long_step_saves_the_recording_at_once(tmp_path, request, monkeypatch):
    """pyrung answers nothing else while it runs a step, so the session sends stop first.

    pyrung ends the step on that stop, then saves. The scans that ran stay in the recording,
    and the workspace's pytest replays it.
    """
    import time

    harness = _recording_on_pyrung(tmp_path, request, monkeypatch)
    sim, dap = harness.sim, harness.dap
    sim.set_switch_position("run")
    harness.scheduler.run_ready()
    sim.start_recording()
    harness.scheduler.run_ready()
    assert sim.recording == RECORDING_NAME, harness.messages()
    path = sim.recording_path
    errors: list[BaseException] = []

    def long_step() -> None:
        try:
            dap.scan(10**9)
        except BaseException as exc:  # pragma: no cover - only for the message below
            errors.append(exc)

    stepping = threading.Thread(target=long_step, daemon=True)
    stepping.start()
    time.sleep(1.0)
    assert stepping.is_alive(), "pyrung is busy with the step"

    started = time.monotonic()
    sim.turn_off()
    harness.scheduler.run_ready()
    took = time.monotonic() - started
    stepping.join(10)

    assert not stepping.is_alive(), "the stop ended the step"
    assert errors == []
    assert path is not None and path.is_file(), harness.messages()
    assert took < simulation_session.RECORDING_SAVE_TIMEOUT, took
    assert (sim.notice or "").startswith("The recording ended with its simulation. Saved")
    assert dap._proc is None, "the process ended"
    # pyrung writes the scans that ran before the stop as one "run <scans>" line.
    assert re.search(r"^run [1-9]\d*$", path.read_text(encoding="utf-8"), re.M), (
        "the scans that ran are recorded"
    )
    result = _workspace_pytest(harness.workspace, f"tests/{path.name}")
    assert "1 passed" in result.stdout, result.stdout + result.stderr


def test_pyrungs_line_about_what_a_replay_cannot_restore_shows_in_the_notice(
    tmp_path, request, monkeypatch
):
    """Record while the counter's input is on. A replay cannot restore that input's last state."""
    harness = _recording_on_pyrung(tmp_path, request, monkeypatch)
    sim = harness.sim
    sim.set_switch_position("run")
    harness.scheduler.run_ready()
    _toggle(harness, "X001")
    _toggle(harness, "X005")

    path = _record(harness, lambda: harness.dap.scan(1))

    assert sim.notice is not None
    assert sim.notice.startswith(f"Recording stopped. Saved '{RECORDING_NAME}'"), sim.notice
    assert sim.notice.endswith("\nThe replay cannot restore counter inputs."), sim.notice
    assert str(path) in sim.notice
