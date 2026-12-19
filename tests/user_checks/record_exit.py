"""Exit as ClickNick does while a recording runs. ``test_simulator_record.py`` runs this file.

    python record_exit.py <folder>

The script saves the lamp project of ``lamp_project`` in *folder*, with its pyrung workspace
as the PLC's durable workspace. It starts the simulation, moves the CPU to RUN, starts a
recording and switches X001 on, with the Simulator window open. Once the window reads X001
on, the script lets pyrung scan for half a second. Then, in a Tk callback, it closes the
window and the session and destroys the root window, as ``ClickNickApp.on_closing`` does.
The main loop returns and the script ends. Python then waits for the thread that
``SimulationSession.close`` started.

The script prints ``RECORDING <path>`` with the file that the recording goes to, and
``CLOSED <seconds>`` with the time that ``close()`` took. If the process has not ended
``HANG_DUMP_S`` seconds after ``close()``, it prints the stack of every thread and exits
with code 1.
"""

from __future__ import annotations

from pyrung import Bool, out, program, rung
from pyrung.click import ClickBlocks, TagMap

CPU_ONLY = "[SystemConfig]\nItem1=212\n"
#: Seconds after close() before the script prints every thread's stack and ends itself
HANG_DUMP_S = 10.0


def lamp_project() -> tuple:
    """Return a program and its TagMap: Y001 (Lamp) is on while X001 (Button) and X002 (Enable) are."""
    x, y, *_ = ClickBlocks()
    button = Bool("Button")
    enable = Bool("Enable")
    lamp = Bool("Lamp")

    @program(strict=False)
    def lamp_needs_both():
        with rung(button, enable):
            out(lamp)

    mapping = TagMap(
        [button.map_to(x[1]), enable.map_to(x[2]), lamp.map_to(y[1])], include_system=False
    )
    return lamp_needs_both, mapping


def main(folder: str) -> None:
    import faulthandler
    import socket
    import sys
    import time
    import tkinter as tk
    import uuid
    from pathlib import Path
    from types import SimpleNamespace

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "devtools"))
    from mock_project import PROJECT_FILE, MockProject

    from clicknick.simulation_session import SimStatus, SimulationSession
    from clicknick.views.simulator_window import SimulatorWindow

    work = Path(folder)
    project = MockProject(work, *lamp_project(), CPU_ONLY)
    root = tk.Tk()
    root.withdraw()
    sim = SimulationSession(
        scheduler=root,
        get_analysis=lambda: project.analysis,
        get_project_ini=lambda: project.project_ini,
        session_name=f"clicknick-usercheck-{uuid.uuid4().hex[:12]}",
        app_data_root=work / "appdata",
        get_workspace_dir=lambda: project.project_dir,
    )
    sim.set_state_location("ClickConveyor", None)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        sim.set_modbus_port(int(probe.getsockname()[1]))
    store = SimpleNamespace(
        visible_state=project.rows(),
        observers=[],
        add_observer=lambda callback: store.observers.append(callback),
        remove_observer=lambda callback: store.observers.remove(callback),
    )
    # The window reads the values over Modbus. The session reads none without it.
    win = SimulatorWindow(
        root,
        simulation=sim,
        get_store=lambda: store,
        get_analysis=lambda: project.analysis,
        open_dataview=lambda: None,
        title_suffix=PROJECT_FILE,
    )
    sim.turn_on()
    deadline = time.monotonic() + 90
    step = {"name": "start", "at": 0.0}

    def close() -> None:
        print(f"RECORDING {sim.recording_path}", flush=True)
        win._on_close()
        started = time.perf_counter()
        sim.close()
        print(f"CLOSED {time.perf_counter() - started:.3f}", flush=True)
        # If a thread hangs the exit, print where every thread waits, and end the process.
        faulthandler.dump_traceback_later(HANG_DUMP_S, exit=True)
        root.destroy()

    def tick() -> None:
        if time.monotonic() > deadline:
            print(f"TIMEOUT in step {step['name']}", flush=True)
            sim.close()
            root.destroy()
            return
        if step["name"] == "start" and sim.status is SimStatus.READY and sim.modbus_available:
            sim.set_switch_position("run")
            step["name"] = "run"
        elif step["name"] == "run" and sim.mode == "run":
            sim.start_recording()
            step["name"] = "record"
        elif step["name"] == "record" and sim.recording is not None:
            sim.toggle_switch("X001")
            step["name"] = "switch"
        elif step["name"] == "switch" and sim.values.get("X001") is True:
            # pyrung has the patch, so the recording holds it.
            step["name"], step["at"] = "scan", time.monotonic()
        elif step["name"] == "scan" and time.monotonic() - step["at"] > 0.5:
            close()
            return
        root.after(50, tick)

    root.after(50, tick)
    root.mainloop()


if __name__ == "__main__":
    import sys

    main(sys.argv[1])
