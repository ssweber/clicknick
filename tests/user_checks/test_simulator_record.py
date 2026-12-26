"""User checks of the Simulator's Record button."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

from clicknick.services.project_workspace import project_environment
from clicknick.simulation_session import RECORDING_NAME, STOP_WAIT_S
from clicknick.views.simulator_window import RECORD_LABEL, STOP_RECORDING_LABEL

from . import record_exit, sim_rig

make_rig = sim_rig.make_rig  # the fixture


#: Seconds from close() until the recording is saved and the simulation has ended. pyrung
#: saves in well under a second. A thread that waits for Tk makes it take 5 s or more.
EXIT_LIMIT_S = 3.0


def _workspace_pytest(workspace: Path) -> subprocess.CompletedProcess[str]:
    """Run pytest on the workspace's ``tests`` folder, as ``uv run pytest`` there does.

    The workspace's own environment installs its ``src/plc``. Here ClickNick's Python runs
    pytest, with ``src`` first on PYTHONPATH, as for the simulation.
    """
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "tests"],
        cwd=workspace,
        env=project_environment(workspace),
        capture_output=True,
        text=True,
        timeout=120,
    )


def _with_assert(recording: Path, line: str, name: str) -> Path:
    """Copy *recording* beside it as *name*, with *line* added at the end."""
    copy = recording.with_name(name)
    copy.write_text(recording.read_text(encoding="utf-8") + line + "\n", encoding="utf-8")
    return copy


def _start_running(rig: sim_rig.Rig) -> None:
    rig.click_mode("run")
    rig.wait(lambda: rig.sim.mode == "run", "RUN")


def _stop_and_save(rig: sim_rig.Rig, notices) -> Path:
    """Click Stop recording, wait for the file, and return it."""
    assert rig.record_label() == STOP_RECORDING_LABEL
    path = rig.sim.recording_path
    assert path == rig.workspace / "tests" / f"{RECORDING_NAME}.rec"
    rig.click_record()
    assert rig.record_label() == RECORD_LABEL, "the button shows the stop at once"
    rig.wait(lambda: path.is_file(), "the recording file", 15)
    rig.wait(lambda: path.name in (rig.sim.notice or ""), "the notice that names the file", 15)
    notices.record("Recording file", path.read_text(encoding="utf-8"))
    return path


def _replays(rig: sim_rig.Rig, notices, path: Path, shown: str, wrong: str) -> None:
    """Assert that the workspace's pytest replays *path* to the value *shown*.

    The saved file passes, and so does a copy that ends with the ``assert`` line *shown*. A
    copy that ends with *wrong* fails, so the asserts run.
    """
    _with_assert(path, shown, "shown.rec")
    _with_assert(path, wrong, "wrong.rec")
    result = _workspace_pytest(path.parent.parent)
    notices.record("pytest in the workspace", result.stdout.strip().splitlines()[-1])
    # The build also writes tests/test_smoke.py, which passes.
    assert "1 failed, 3 passed" in result.stdout, result.stdout + result.stderr
    assert "FAILED tests/wrong.rec::wrong" in result.stdout, result.stdout


def test_record_saves_a_test_that_replays_what_the_simulator_showed(make_rig, notices) -> None:
    """Simulator: Record, flip switches, Stop recording -> a .rec in the workspace's tests folder that its pytest replays."""
    rig = make_rig(*record_exit.lamp_project(), record_exit.CPU_ONLY, durable=True)

    notices.step("Open the Simulator for a PLC with a workspace, and click Record")
    rig.start()
    assert rig.record_label() == RECORD_LABEL
    rig.click_record()
    rig.wait(lambda: rig.sim.recording == RECORDING_NAME, "the recording to start")
    assert rig.record_label() == STOP_RECORDING_LABEL

    notices.step("Move the CPU's switch to RUN, then switch X001 and X002 on")
    _start_running(rig)
    rig.click_switch("X001")
    rig.click_switch("X002")
    rig.wait(lambda: rig.panel("Y001")["lit"], "the Lamp LED")
    rig.settle(0.3)

    notices.step("Click Stop recording")
    path = _stop_and_save(rig, notices)
    assert path.parent == rig.workspace / "tests"
    text = path.read_text(encoding="utf-8")
    assert "patch Button true" in text and "patch Enable true" in text, text

    notices.step("Run pytest in the workspace, with a copy that asserts Lamp and one that is wrong")
    _replays(rig, notices, path, "assert Lamp == true", "assert Lamp == false")


def test_a_recording_replays_from_an_input_held_on_at_record(make_rig, notices) -> None:
    """Simulator: Record with X002 already on -> the replay starts with X002 on."""
    rig = make_rig(*record_exit.lamp_project(), record_exit.CPU_ONLY, durable=True)

    notices.step("Move the CPU's switch to RUN and switch X002 on, then click Record")
    rig.start()
    _start_running(rig)
    rig.click_switch("X002")
    rig.wait(lambda: rig.value("X002") is True, "X002 on")
    rig.settle(0.3)
    rig.click_record()
    rig.wait(lambda: rig.sim.recording == RECORDING_NAME, "the recording to start")

    notices.step("Switch X001 on")
    rig.click_switch("X001")
    rig.wait(lambda: rig.panel("Y001")["lit"], "the Lamp LED")
    rig.settle(0.3)

    notices.step("Click Stop recording")
    path = _stop_and_save(rig, notices)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert "start: patch Enable true" in lines, "the recording starts with X002 on"
    assert "patch Enable true" not in lines, "no line in the recording flips X002"

    notices.step("Run pytest in the workspace. Lamp is on only if the replay starts with X002 on")
    _replays(rig, notices, path, "assert Lamp == true", "assert Lamp == false")


def test_closing_the_session_while_recording_saves_the_recording(
    make_rig, notices, monkeypatch
) -> None:
    """Simulator: the session closes while a recording runs, ClickNick stays open -> close() returns at once and the recording is saved."""
    rig = make_rig(*record_exit.lamp_project(), record_exit.CPU_ONLY, durable=True)

    notices.step("Click Record, move the CPU's switch to RUN, and switch X001 on")
    rig.start()
    rig.click_record()
    rig.wait(lambda: rig.sim.recording == RECORDING_NAME, "the recording to start")
    _start_running(rig)
    rig.click_switch("X001")
    rig.wait(lambda: rig.value("X001") is True, "X001 on")
    rig.settle(0.3)
    path = rig.sim.recording_path
    assert path is not None and not path.exists()

    notices.step("Close the Simulator window and the session, as closing ClickNick does")
    rig.win._on_close()
    # The waiter can end before close() returns to this thread, so it records itself as it runs.
    waiters: list[threading.Thread] = []
    wait_for_stop = rig.sim._wait_for_stop

    def recorded_wait() -> None:
        waiters.append(threading.current_thread())
        wait_for_stop()

    monkeypatch.setattr(rig.sim, "_wait_for_stop", recorded_wait)
    started = time.perf_counter()
    rig.sim.close()
    returned = time.perf_counter() - started
    # Tk runs on, as it does when CLICK closes and ClickNick stays open.
    # test_the_recording_is_saved_when_clicknick_exits checks an exit, where Tk stops.
    rig.wait(lambda: waiters and not waiters[0].is_alive(), "the waiter to end", STOP_WAIT_S + 5)
    ended = time.perf_counter() - started
    (waiter,) = waiters
    assert not waiter.daemon, "Python waits for the save before it exits"
    notices.record(
        "Timing", f"close() returned after {returned:.3f} s. The waiter ended after {ended:.2f} s."
    )
    assert returned < 0.5, f"close() took {returned:.3f} s"
    assert ended < EXIT_LIMIT_S, f"the save took {ended:.1f} s"
    assert path.is_file(), "the recording is in the workspace's tests folder"
    notices.record("Recording file", path.read_text(encoding="utf-8"))
    assert "patch Button true" in path.read_text(encoding="utf-8")


def test_the_recording_is_saved_when_clicknick_exits(notices, tmp_path) -> None:
    """Simulator: exit ClickNick while a recording runs -> Python exits within 3 s, and the recording is saved."""
    notices.step("Run record_exit.py: record, then close the session and the main window")
    script = Path(record_exit.__file__)
    started = time.perf_counter()
    proc = subprocess.Popen(
        [sys.executable, str(script), str(tmp_path / "exit")],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert proc.stdout is not None
    output: list[str] = []
    closed_at = None
    path = None
    for line in proc.stdout:
        output.append(line)
        if line.startswith("RECORDING "):
            path = Path(line.removeprefix("RECORDING ").strip())
        elif line.startswith("CLOSED "):
            closed_at = time.perf_counter()
    code = proc.wait(timeout=STOP_WAIT_S + 10)
    exited = time.perf_counter()
    text = "".join(output)
    assert code == 0, text
    assert closed_at is not None and path is not None, text
    after_close = exited - closed_at
    notices.record(
        "Timing",
        f"The process exited {after_close:.2f} s after close(), "
        f"{exited - started:.1f} s after it started.",
    )
    assert path.is_file(), f"the recording is not in the tests folder. The script printed:\n{text}"
    assert after_close < EXIT_LIMIT_S, f"Python waited {after_close:.1f} s for the save"
    notices.record("Recording file", path.read_text(encoding="utf-8"))
    assert "patch Button true" in path.read_text(encoding="utf-8")


def test_record_on_a_temporary_workspace_opens_workspace_setup(make_rig, notices) -> None:
    """Simulator: Record on the temporary workspace -> Workspace setup opens and nothing records."""
    rig = make_rig(*record_exit.lamp_project(), record_exit.CPU_ONLY)

    notices.step("Open the Simulator for a PLC without a workspace, and click Record")
    rig.start()
    rig.click_record()
    rig.settle(0.3)
    assert rig.workspace_setups == 1
    assert rig.sim.recording is None
    assert rig.record_label() == RECORD_LABEL
