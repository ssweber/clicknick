"""A Simulator for the user checks: the real window, session and pyrung process, and a mock project.

``make_rig`` builds the Simulator window on a ``SimulationSession`` that launches pyrung's DAP
server on the mock project's workspace. Nothing is faked but the connection to CLICK: a save in
CLICK is ``Rig.save()``, which writes the project again and gives the session a new analysis.
The window, the session, the pyrung process and its Modbus server are the app's own.

Test modules import ``make_rig`` and use it as a fixture:

    from . import sim_rig

    make_rig = sim_rig.make_rig
"""

from __future__ import annotations

import socket
import time
import tkinter as tk
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mock_project import PROJECT_FILE, MockProject
from sim_driver import Driver

from clicknick.simulation_session import SimEvent, SimStatus, SimulationSession
from clicknick.views import sim_palette
from clicknick.views.simulator_window import SimulatorWindow

from .notices import Notices

BANNER = "Simulator banner"
CONSOLE = "Simulator Console"
STATUS = "Simulator status line"


class StillPointer:
    """A ``sim_driver.Pointer`` that draws nothing. Its bounds start at the screen's top left."""

    def __init__(self) -> None:
        self.bounds = (0, 0, 0, 0)
        self.pointer = (0, 0)

    def show_click(self, seconds: float = 0.0) -> None:
        pass


def run_tk(root: tk.Misc, seconds: float) -> None:
    """Let Tk run its main loop for *seconds*.

    The session posts its work from background threads with ``root.after``. Tk accepts a call
    from another thread only while the main loop runs, so ``root.update()`` is not enough here.
    """
    root.after(max(1, round(seconds * 1000)), root.quit)
    root.mainloop()


def free_port() -> int:
    """Return a TCP port that nothing listens on, so that a check never takes port 502."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@dataclass
class Rig:
    """The Simulator of one check, and the mock project that it runs."""

    root: tk.Misc
    project: MockProject
    sim: SimulationSession
    win: SimulatorWindow
    store: Any
    driver: Driver
    notices: Notices
    #: Each message that the session sent and each change of its status, in order
    events: list[str] = field(default_factory=list)
    #: The durable workspace of the PLC, or None when the rig runs on the temporary workspace
    workspace: Path | None = None
    #: How many times the window opened Workspace setup
    workspace_setups: int = 0
    _window_factory: Callable[[], SimulatorWindow] | None = None

    # -- Waiting ------------------------------------------------------------

    def settle(self, seconds: float = 0.1) -> None:
        run_tk(self.root, seconds)

    def wait(self, condition: Callable[[], Any], what: str, timeout: float = 30.0) -> None:
        """Let Tk run until *condition* is true. Raise TimeoutError after *timeout* seconds.

        A timeout is not an AssertionError, so an xfail mark that expects an AssertionError does not
        hide a wait that never ends.
        """
        end = time.monotonic() + timeout
        while not condition():
            if time.monotonic() >= end:
                raise TimeoutError(f"Waited {timeout:g} s for {what}.")
            run_tk(self.root, 0.02)

    def start(self) -> None:
        """Turn the simulation on, as opening the Simulator does, and wait until it is ready.

        ``free_port`` closes its probe before the simulation binds the port. If another
        program binds the port in between, move the simulation to another free port. Try
        three ports at most.
        """
        self.sim.turn_on()
        for _attempt in range(3):
            port = self.sim.modbus_port
            self.wait(lambda: self.sim.status is SimStatus.READY, "the simulation to start", 90)
            self.wait(
                lambda: self.sim.modbus_available or bool(self.sim.modbus_info.get("error")),
                f"the Modbus server on port {port}",
                30,
            )
            if self.sim.modbus_available:
                self.settle()
                return
            self.sim.set_modbus_port(free_port())
            self.wait(
                lambda: not self.sim.modbus_info.get("error"), "the simulation to restart", 30
            )
        raise AssertionError(f"Three Modbus ports failed. The last: {self.sim.modbus_text}")

    # -- A save in CLICK -----------------------------------------------------

    def save(self, **parts: Any) -> None:
        """Save the project as CLICK does, with the program, mapping or Project.ini in *parts*.

        The window shows the nicknames of the save. ClickNick does the same after CLICK saves
        and it syncs.
        """
        self.project.save(**parts)
        self.store.visible_state = self.project.rows()
        for observer in list(self.store.observers):
            observer(self.store)
        self.settle()

    # -- The panel -----------------------------------------------------------

    def panel(self, address: str) -> dict[str, bool]:
        """Return what the panel shows for the X or Y terminal *address*.

        ``lit`` is True while its LED is lit. For an X terminal, ``switch`` is True while its
        switch shows on.
        """
        canvas = self.win._canvas
        shown: dict[str, bool] = {}
        if address in self.win._inputs:
            info = self.win._inputs[address]
            shown["switch"] = canvas.itemcget(info["track"], "fill") == sim_palette.SWITCH_ON
        else:
            info = self.win._outputs[address]
        shown["lit"] = canvas.itemcget(info["led"], "fill") == sim_palette.LED_ON
        return shown

    def card_titles(self) -> list[str]:
        """Return the title of each card that the panel drew, in order on the screen."""
        canvas = self.win._canvas
        titles = []
        for item in canvas.find_all():
            if canvas.type(item) != "text":
                continue
            text = canvas.itemcget(item, "text")
            if text.startswith(("CPU", "Option slot", "Expansion")):
                titles.append((canvas.bbox(item)[1], canvas.bbox(item)[0], text))
        return [text for _top, _left, text in sorted(titles)]

    def click_switch(self, address: str) -> None:
        """Press and release the switch of the X terminal *address*, as a click does."""
        point = self.driver.switch_point(address)
        self.driver._canvas_event("<Motion>", point)
        self.driver._canvas_event("<ButtonPress-1>", point)
        self.driver._canvas_event("<ButtonRelease-1>", point)
        self.settle(0.05)

    def click_mode(self, position: str) -> None:
        """Click the CPU's mode switch at ``"stop"``, ``"step"`` or ``"run"``."""
        point = self.driver.mode_point(position)
        self.driver._canvas_event("<ButtonPress-1>", point)
        self.driver._canvas_event("<ButtonRelease-1>", point)
        self.settle(0.05)

    def banner_buttons(self) -> list[str]:
        """Return the labels of the buttons on the banners that show now."""
        found: list[str] = []
        for row in self.win._banner.winfo_children():
            for child in row.winfo_children():
                if child.winfo_class() == "TButton":
                    found.append(str(child.cget("text")))
        return found

    def press_banner_button(self, label: str) -> None:
        """Press the banner button *label*, as a click does."""
        for row in self.win._banner.winfo_children():
            for child in row.winfo_children():
                if child.winfo_class() == "TButton" and child.cget("text") == label:
                    child.invoke()
                    return
        raise AssertionError(
            f"No banner button {label!r}. The buttons are {self.banner_buttons()}."
        )

    def value(self, address: str) -> Any:
        return self.sim.values.get(address)

    def record_label(self) -> str:
        """Return the text of the Record button."""
        return str(self.win._record_btn.cget("text"))

    def click_record(self) -> None:
        """Click the Record button, which reads Stop recording while a recording runs."""
        self.win._record_btn.invoke()
        self.settle(0.05)

    def reopen(self) -> None:
        """Close the Simulator window and open a new one. The simulation keeps running."""
        assert self._window_factory is not None
        self.win._on_close()
        self.settle(0.2)
        self.win = self._window_factory()
        self.driver = Driver(self.win, self.sim, StillPointer())
        self.settle(0.2)

    def write_program(self, button: str) -> None:
        """Press *button* on the banner that offers the changed program, and wait for the write."""
        self.press_banner_button(button)
        self.wait(lambda: self.sim.writing, "the write to start", 5)
        self.wait(lambda: not self.sim.writing, "the write to end", 60)
        self.settle(0.3)

    def wait_for_offer(self, *buttons: str) -> str:
        """Wait until the banner offers the changed program. Return its text.

        The banner must have a button for each of *buttons*.
        """
        self.wait(lambda: self.sim.program_change is not None, "the offer to write", 20)
        self.settle(0.2)
        change = self.sim.program_change
        assert change is not None
        shown = self.banner_buttons()
        assert all(button in shown for button in buttons), f"{buttons} are not in {shown}"
        return change.text


def _record_banners(notices: Notices, win: SimulatorWindow) -> None:
    """Record each banner of *win* with its buttons, as it first shows and when it changes."""
    original = win._refresh_banners
    seen: list[tuple] = []

    def refresh() -> None:
        original()
        if win._destroyed:
            return
        for row in win._banner.winfo_children():
            labels = [c for c in row.winfo_children() if c.winfo_class() == "TLabel"]
            buttons = [
                str(c.cget("text")) for c in row.winfo_children() if c.winfo_class() == "TButton"
            ]
            text = " ".join(str(label.cget("text")) for label in labels)
            key = (text, tuple(buttons))
            if key in seen:
                continue
            seen.append(key)
            shown = f"{text}\n[Buttons: {', '.join(reversed(buttons))}]" if buttons else text
            notices.record(BANNER, shown)

    win._refresh_banners = refresh  # type: ignore[method-assign]


@pytest.fixture
def make_rig(
    app: Any, notices: Notices, tmp_path: Path, request: pytest.FixtureRequest
) -> Iterator[Callable[..., Rig]]:
    """Return a function that builds a Rig for a mock project. Each rig is closed after the check.

    Pass the arguments of ``MockProject`` to start from another program, TagMap or Project.ini.
    The Simulator window is open, the simulation is off, and its Modbus port is free.

    With ``durable=True`` the mock project's pyrung workspace is the PLC's durable workspace,
    as after Workspace setup. Otherwise the rig runs on the temporary workspace. Then the
    window's Record button opens Workspace setup, and the rig counts that in
    ``Rig.workspace_setups``.
    """
    made: list[Rig] = []

    def make(*args: Any, durable: bool = False, **kwargs: Any) -> Rig:
        workdir = tmp_path / f"sim{len(made)}"
        project = MockProject(workdir, *args, **kwargs)
        workspace = project.project_dir if durable else None
        store = SimpleNamespace(
            visible_state=project.rows(),
            observers=[],
            add_observer=lambda callback: store.observers.append(callback),
            remove_observer=lambda callback: store.observers.remove(callback),
        )
        root = app.root
        sim = SimulationSession(
            scheduler=root,
            get_analysis=lambda: project.analysis,
            get_project_ini=lambda: project.project_ini,
            session_name=f"clicknick-usercheck-{uuid.uuid4().hex[:12]}",
            app_data_root=workdir / "appdata",
            get_workspace_dir=lambda: workspace,
        )
        # The settings stay in the app data folder. A workspace that holds them needs the
        # .clicknick.toml that Workspace setup writes, and Record does not read them.
        sim.set_state_location("ClickConveyor", None)
        sim.set_modbus_port(free_port())
        events: list[str] = []

        def open_workspace_setup() -> None:
            notices.record("Workspace setup", "Workspace setup opened.")
            rig.workspace_setups += 1

        def open_window() -> SimulatorWindow:
            win = SimulatorWindow(
                root,
                simulation=sim,
                get_store=lambda: store,
                get_analysis=lambda: project.analysis,
                open_dataview=lambda: None,
                title_suffix=PROJECT_FILE,
                open_workspace_setup=open_workspace_setup,
            )
            _record_banners(notices, win)
            notices.watch(win._status_var, STATUS)
            win.update()
            return win

        def hear(event: SimEvent) -> None:
            if event.kind == "message" and event.text:
                where = CONSOLE if event.level != "error" else f"{CONSOLE} (error)"
                notices.record(where, event.text)
                events.append(event.text)
            elif event.kind == "status":
                events.append(f"status {sim.status.name}")

        sim.add_listener(hear)
        win = open_window()
        rig = Rig(
            root,
            project,
            sim,
            win,
            store,
            Driver(win, sim, StillPointer()),
            notices,
            events,
            workspace,
            _window_factory=open_window,
        )
        made.append(rig)
        return rig

    yield make

    for rig in made:
        try:
            if not rig.win._destroyed:
                rig.win._on_close()
        except tk.TclError:
            pass
        rig.sim.close()
