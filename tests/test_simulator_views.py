"""The Console, Simulator window and Dataview panel as observers of one SimulationSession."""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from pyclickplc.addresses import get_addr_key

tk = pytest.importorskip("tkinter")

from test_simulation_session import Harness, _ready_analysis  # noqa: E402

# The fixture that runs pyrung. A test asks for it with request.getfixturevalue().
from test_simulation_session import pyrung_dap as pyrung_dap_fixture  # noqa: E402, F401

from clicknick.services.analysis_service import AnalysisService  # noqa: E402
from clicknick.services.physical_response import response  # noqa: E402
from clicknick.simulation_session import SimStatus  # noqa: E402
from clicknick.views.simulator_window import RECORD_LABEL, STOP_RECORDING_LABEL  # noqa: E402


@pytest.fixture()
def ready(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    return Harness(tmp_path, _ready_analysis(project))


@pytest.fixture()
def simulator(tk_root, monkeypatch):
    from clicknick.views.console_panel import ConsolePanel
    from clicknick.views.simulator_window import SimulatorWindow

    monkeypatch.setattr(ConsolePanel, "_start_background", lambda _self, _t, *, name: None)
    built = []

    def make(harness, store=None, *, turn_on=True, open_workspace_setup=None):
        win = SimulatorWindow(
            tk_root,
            simulation=harness.sim,
            get_store=lambda: store,
            get_analysis=lambda: harness.analysis,
            open_dataview=lambda: None,
            open_workspace_setup=open_workspace_setup,
        )
        if turn_on:  # what the app does after opening the window
            harness.sim.turn_on()
        harness.scheduler.run_ready()
        built.append(win)
        win.update_idletasks()
        return win

    yield make
    for win in built:
        win._on_close()


def _output(panel) -> str:
    return panel._output.get("1.0", "end-1c")


def _console_listeners(sim) -> int:
    from clicknick.views.console_panel import ConsolePanel

    return sum(isinstance(getattr(cb, "__self__", None), ConsolePanel) for cb in sim._listeners)


def test_console_pane_starts_open_with_the_startup(simulator, ready):
    win = simulator(ready)
    assert win._console_shown()
    assert "OK - simulation ready." in _output(win._console)

    win._on_close()
    assert ready.sim.is_ready, "closing the Simulator leaves the simulation running"
    assert _console_listeners(ready.sim) == 0


def test_console_pane_hides_and_pops_out_keeping_transcript_and_history(simulator, ready):
    win = simulator(ready)
    win._console._append_output("marker\n")
    win._console_history.append("why Y001")

    win._toggle_console()
    assert not win._console_shown()
    win._toggle_console()
    assert win._console_shown()

    win._console._pop_btn.invoke()
    window = win._console_window
    assert window is not None and not win._console_shown()
    assert "OK - simulation ready." in _output(win._console)
    assert "marker" in _output(win._console)
    assert win._console._console_input._history is win._console_history
    assert _console_listeners(ready.sim) == 1

    win._toggle_console()  # raises the popped-out window; nothing docks
    assert win._console_window is window

    win._console._pop_btn.invoke()  # Dock
    assert win._console_window is None and win._console_shown()
    assert "marker" in _output(win._console)
    assert _console_listeners(ready.sim) == 1


def test_plc_data_button_names_the_loaded_file(simulator, ready, tmp_path):
    win = simulator(ready)
    assert win._plc_data_btn.cget("text") == "PLC Data..."
    ready.sim._plc_data_path = tmp_path / "line1_live_values_2026_10_21.csv"
    win._refresh_toolbar()
    text = win._plc_data_btn.cget("text")
    assert text.startswith("PLC Data: line1_live_values")
    assert text.endswith("\N{HORIZONTAL ELLIPSIS}"), "long names are shortened"


def _pick_plc_data(win, monkeypatch, path: Path) -> list[dict]:
    """Choose PLC Data... and pick *path*. Return the arguments of each dialog that opened."""
    import clicknick.views.simulator_window as module

    opened: list[dict] = []
    monkeypatch.setattr(module.filedialog, "askopenfilename", lambda **_kw: str(path))
    monkeypatch.setattr(module, "SaveStateDialog", lambda _parent, **kw: opened.append(kw))
    win._browse_plc_data()
    return opened


def test_plc_data_from_outside_the_workspace_asks_to_save_it(
    simulator, ready, tmp_path, monkeypatch
):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    ready.workspace, ready.plc_name = workspace, "CasePacker"
    win = simulator(ready)
    picked = tmp_path / "stick" / "data.csv"

    (opened,) = _pick_plc_data(win, monkeypatch, picked)

    assert opened["source"] == picked
    assert opened["workspace"] == workspace
    assert opened["plc"] == "CasePacker"
    assert opened["on_load"] == ready.sim.set_plc_data_path
    assert ready.sim.plc_data_path is None, "nothing loads until the dialog closes"


def test_plc_data_from_the_workspace_loads_without_the_dialog(
    simulator, ready, tmp_path, monkeypatch
):
    workspace = tmp_path / "ws"
    picked = workspace / "tests" / "data" / "2026-12-09-bug-infeed.csv"
    picked.parent.mkdir(parents=True)
    picked.write_text("x", encoding="utf-8")
    ready.workspace = workspace
    win = simulator(ready)

    assert _pick_plc_data(win, monkeypatch, picked) == []
    assert ready.sim.plc_data_path == picked


def test_plc_data_without_a_durable_workspace_loads_without_the_dialog(
    simulator, ready, tmp_path, monkeypatch
):
    win = simulator(ready)
    picked = tmp_path / "stick" / "data.csv"

    assert _pick_plc_data(win, monkeypatch, picked) == []
    assert ready.sim.plc_data_path == picked


def test_copying_the_prompt_says_that_it_is_on_the_clipboard(simulator, ready, monkeypatch):
    win = simulator(ready)
    copied: list[str] = []
    monkeypatch.setattr(win, "clipboard_clear", lambda: copied.clear())
    monkeypatch.setattr(win, "clipboard_append", copied.append)

    win._copy_prompt("Read the note.")

    assert copied == ["Read the note."]
    assert _banners_with(win, "The prompt for your AI assistant is on the clipboard.") == 1


def _menu_entries(menu) -> list[tuple[str, str, str]]:
    """Return the type, label and accelerator of each entry in *menu*."""
    last = menu.index("end")
    entries = []
    for index in range(0 if last is None else last + 1):
        kind = menu.type(index)
        if kind == "separator":
            entries.append(("separator", "", ""))
        else:
            label, accelerator = (
                menu.entrycget(index, "label"),
                menu.entrycget(index, "accelerator"),
            )
            entries.append((kind, label, accelerator))
    return entries


def _save_states(workspace: Path) -> dict[str, Path]:
    """Save a bug, a startup state and a file without a note in *workspace*'s tests/data."""
    folder = workspace / "tests" / "data"
    folder.mkdir(parents=True)
    notes = {
        "2026-12-09-bug-infeed-stuck": "kind: bug\nname: Infeed stuck\nread: 2026-12-09 14:32",
        "2026-11-02-startup-cold-start": "kind: startup\nname: Cold start\nread: 2026-11-02 06:00",
    }
    files = {}
    for stem, front in notes.items():
        (folder / f"{stem}.md").write_text(f"---\n{front}\n---\n\nA note.\n", encoding="utf-8")
        files[stem] = folder / f"{stem}.csv"
    files["by-hand"] = folder / "by-hand.csv"
    stamp = datetime(2026, 10, 1, 7, 0).timestamp()
    for path in files.values():
        path.write_text("Address,Data\n", encoding="utf-8")
        os.utime(path, (stamp, stamp))
    return files


def test_plc_data_lists_the_saved_states_by_kind_then_browse(simulator, ready, tmp_path):
    ready.workspace = tmp_path / "ws"
    _save_states(ready.workspace)
    win = simulator(ready)

    win._populate_plc_data_menu()

    menu = win._plc_data_menu
    assert win._plc_data_btn.cget("menu") == str(menu)
    assert _menu_entries(menu) == [
        ("command", "Bug", ""),
        ("command", "Infeed stuck", "2026-12-09"),
        ("separator", "", ""),
        ("command", "Startup", ""),
        ("command", "Cold start", "2026-11-02"),
        ("separator", "", ""),
        ("command", "Other", ""),
        ("command", "by-hand.csv", "2026-10-01"),
        ("separator", "", ""),
        ("cascade", "Copy prompt for AI", ""),
        ("separator", "", ""),
        ("command", "Browse...", ""),
    ]
    assert [menu.entrycget(i, "state") for i in (0, 3, 6)] == ["disabled"] * 3
    assert _menu_entries(win._plc_prompt_menu) == [("command", "Infeed stuck", "2026-12-09")]


def test_choosing_a_saved_state_loads_it_without_the_dialog(
    simulator, ready, tmp_path, monkeypatch
):
    import clicknick.views.simulator_window as module

    ready.workspace = tmp_path / "ws"
    files = _save_states(ready.workspace)
    win = simulator(ready)
    opened: list[dict] = []
    monkeypatch.setattr(module, "SaveStateDialog", lambda _parent, **kw: opened.append(kw))

    win._populate_plc_data_menu()
    win._plc_data_menu.invoke(4)  # Cold start

    assert opened == []
    assert ready.sim.plc_data_path == files["2026-11-02-startup-cold-start"]


def test_copy_prompt_for_ai_copies_the_bug_prompt_again(simulator, ready, tmp_path, monkeypatch):
    ready.workspace = tmp_path / "ws"
    _save_states(ready.workspace)
    win = simulator(ready)
    copied: list[str] = []
    monkeypatch.setattr(win, "clipboard_clear", lambda: copied.clear())
    monkeypatch.setattr(win, "clipboard_append", copied.append)

    win._populate_plc_data_menu()
    win._plc_prompt_menu.invoke(0)

    (prompt,) = copied
    assert prompt.startswith(
        "An operator reported a bug. Their report is in\n"
        "tests/data/2026-12-09-bug-infeed-stuck.md, and the machine's\n"
    )
    assert _banners_with(win, "The prompt for your AI assistant is on the clipboard.") == 1
    assert ready.sim.plc_data_path is None, "copying the prompt loads nothing"


def test_plc_data_lists_the_states_again_each_time_it_opens(simulator, ready, tmp_path):
    ready.workspace = tmp_path / "ws"
    files = _save_states(ready.workspace)
    win = simulator(ready)
    menu = win._plc_data_menu
    win.tk.eval(menu.cget("postcommand"))
    assert ("command", "Cold start", "2026-11-02") in _menu_entries(menu)

    files["2026-11-02-startup-cold-start"].unlink()
    win.tk.eval(menu.cget("postcommand"))

    entries = _menu_entries(menu)
    assert ("command", "Cold start", "2026-11-02") not in entries
    assert entries.count(("command", "Browse...", "")) == 1


def test_browse_stays_in_the_menu_when_the_listing_raises(simulator, ready, tmp_path, monkeypatch):
    import clicknick.views.simulator_window as module

    ready.workspace = tmp_path / "ws"
    _save_states(ready.workspace)
    win = simulator(ready)
    win._populate_plc_data_menu()

    def broken(_workspace):
        raise TypeError("can't compare offset-naive and offset-aware datetimes")

    monkeypatch.setattr(module, "list_saved_states", broken)
    with pytest.raises(TypeError):
        win._populate_plc_data_menu()

    assert _menu_entries(win._plc_data_menu) == [("command", "Browse...", "")]


def test_without_a_durable_workspace_plc_data_offers_only_browse(simulator, ready, monkeypatch):
    win = simulator(ready)
    picked: list[bool] = []
    monkeypatch.setattr(win, "_browse_plc_data", lambda: picked.append(True))

    win._populate_plc_data_menu()

    assert _menu_entries(win._plc_data_menu) == [("command", "Browse...", "")]
    win._plc_data_menu.invoke(0)
    assert picked == [True]


def test_a_missing_plc_data_file_shows_a_banner_until_dismissed(simulator, ready, tmp_path):
    from clicknick.services.sim_state import SimulatorState, save_state

    workspace = tmp_path / "ws"
    workspace.mkdir()
    save_state(workspace / "simulator.toml", SimulatorState(plc_data="tests/data/gone.csv"))
    ready.sim.set_state_location("Line1", workspace)
    win = simulator(ready)

    assert _banners_with(win, "tests/data/gone.csv") == 1
    ready.sim.dismiss_plc_data_missing()
    win._refresh_banners()
    assert _banners_with(win, "tests/data/gone.csv") == 0


def test_dragging_the_console_header_resizes_the_pane(simulator, ready):
    from clicknick.views.simulator_window import MIN_RACK_H

    win = simulator(ready)
    win.geometry("1100x760")
    win.update()
    paned = win._paned
    sash = paned.sashpos(0)
    top = paned.winfo_rooty()
    grab = top + sash + 10  # a point on the header, just under the sash

    win._resize_console(grab, True)
    win._resize_console(grab - 100, False)
    assert paned.sashpos(0) == sash - 100, "the console grows as the header is dragged up"

    win._resize_console(top - 500, False)
    assert paned.sashpos(0) == MIN_RACK_H, "the rack keeps its minimum"


def test_a_busy_console_stays_where_it_is(simulator, ready):
    win = simulator(ready)
    started: list = []
    ready.sim._run_background = lambda target, _name: started.append(target)
    win._console._send = lambda command, **_kw: (True, "")
    win._console._submit_command_text("run 10s")
    assert str(win._console._pop_btn.cget("state")) == "disabled"
    win._pop_out_console()
    assert win._console_window is None and win._console_shown()
    started.pop()()
    ready.scheduler.run_ready()
    assert str(win._console._pop_btn.cget("state")) == "normal"


def test_a_command_from_a_closed_pane_does_not_stop_pop_out(simulator, ready):
    win = simulator(ready)
    started: list = []
    ready.sim._run_background = lambda target, _name: started.append(target)
    ready.sim.run_console_command(lambda: None, lambda _result: None)
    ready.scheduler.run_ready()
    assert win._console.busy and not win._console.running_here
    assert str(win._console._pop_btn.cget("state")) == "normal"

    win._pop_out_console()

    assert win._console_window is not None
    started.pop()()
    ready.scheduler.run_ready()


def test_a_failed_conversion_shows_in_the_console_and_offers_retry(simulator, tmp_path):
    svc = AnalysisService()
    svc.mark_failed("pyrung conversion crashed", "Traceback...\nValueError: boom")
    harness = Harness(tmp_path, svc)
    win = simulator(harness)

    assert harness.sim.status is SimStatus.FAILED
    assert "pyrung conversion crashed" in _output(win._console)
    assert "Traceback" not in _output(win._console)
    [labels] = [labels for text, labels in win._banner_key if text.startswith("Cannot simulate")]
    assert "Retry" in labels and "Show details" in labels
    assert _banners_with(win, "pyrung conversion crashed") == 1


def _banners_with(win, text: str) -> int:
    win._refresh_banners()
    return sum(text in banner for banner, _labels in win._banner_key)


def test_a_start_from_unclear_plc_data_shows_one_banner(simulator, ready, tmp_path):
    from test_simulation_session import _plc_data_with_unknown_text

    from clicknick.simulation_session import _default_snapshot_reader

    win = simulator(ready, turn_on=False)
    ready.read_snapshot = _default_snapshot_reader
    ready.sim.set_plc_data_path(_plc_data_with_unknown_text(tmp_path))
    ready.sim.turn_on()
    ready.scheduler.run_ready()

    assert ready.sim.is_ready
    assert _banners_with(win, "TXT13-TXT20") == 1


def test_a_restart_from_unclear_plc_data_shows_one_banner(simulator, ready, tmp_path):
    from test_simulation_session import _plc_data_with_unknown_text

    from clicknick.simulation_session import _default_snapshot_reader

    win = simulator(ready)
    ready.read_snapshot = _default_snapshot_reader
    ready.sim.set_plc_data_path(_plc_data_with_unknown_text(tmp_path))
    ready.scheduler.run_ready()

    assert ready.sim.is_ready
    assert _banners_with(win, "TXT13-TXT20") == 1


def test_a_program_with_a_marker_shows_its_stop_notice_until_the_simulation_ends(simulator, ready):
    from test_simulation_session import COMPARE_STOP, _stop_at

    win = simulator(ready, turn_on=False)
    _stop_at(ready, COMPARE_STOP)
    ready.sim.turn_on()
    ready.scheduler.run_ready()

    assert _banners_with(win, "ClickNick could not read rung 4 of Conf_Compare.") == 1
    # The notice holds for as long as the program runs, so it has no Dismiss button
    assert [labels for text, labels in win._banner_key if "rung 4" in text] == [()]

    ready.sim.turn_off()
    ready.scheduler.run_ready()

    assert _banners_with(win, "rung 4 of Conf_Compare") == 0


def test_a_simulation_that_dies_shows_one_banner(simulator, ready):
    win = simulator(ready)
    ready.dap.callbacks["on_state"](SimpleNamespace(value="error"), None)
    ready.scheduler.run_ready()

    assert ready.sim.status is SimStatus.FAILED
    assert _banners_with(win, "stopped unexpectedly") == 1


def test_an_error_that_no_banner_shows_gets_its_own(simulator, ready):
    win = simulator(ready)
    ready.sim._message("Could not save simulator settings to x: disk full", "error")

    assert _banners_with(win, "disk full") == 1


def test_a_plc_data_warning_leaves_the_banner_of_an_earlier_error(simulator, ready, tmp_path):
    from test_simulation_session import _plc_data_with_unknown_text

    from clicknick.simulation_session import _default_snapshot_reader

    win = simulator(ready)
    ready.sim._message("Could not save simulator settings to x: disk full", "error")
    ready.read_snapshot = _default_snapshot_reader
    ready.sim.set_plc_data_path(_plc_data_with_unknown_text(tmp_path))
    ready.scheduler.run_ready()

    assert _banners_with(win, "disk full") == 1
    assert _banners_with(win, "TXT13-TXT20") == 1


def test_a_failed_write_shows_one_banner(simulator, ready):
    from test_simulation_session import _rebuild

    from clicknick.services.dap_service import DapRequestError

    win = simulator(ready)
    _rebuild(ready)
    ready.dap.reload_error = DapRequestError("Reload failed: invalid syntax (main.py, line 3)")
    ready.sim.write_program()
    ready.scheduler.run_ready()

    assert ready.sim.write_error is not None
    assert "Writing the program failed" in ready.messages("error")
    assert _banners_with(win, "invalid syntax") == 1


def test_simulator_draws_the_rack_and_drives_the_session(simulator, ready):
    win = simulator(ready)
    assert set(win._inputs) == {"X001", "X002", "X003"}
    assert set(win._outputs) == {"Y001"}
    assert set(win._analog_in) == {"DF1"}
    assert ready.modbus[-1].polled  # the panel's addresses are polled

    win._on_switch_press("X001")
    assert ready.sim.switch_on("X001")
    assert ready.dap.calls[-1] == ("patch", {"X001": True})

    ready.sim.set_momentary("X002", True)
    win._on_switch_press("X002")
    assert ready.sim.switch_on("X002")
    win._on_any_release(None)
    assert not ready.sim.switch_on("X002")


def test_mode_switch_clicks_and_step_controls(simulator, ready):
    win = simulator(ready)
    sx, sy, zone = win._mode_zone
    ready.dap.calls.clear()
    win._on_mode_click(SimpleNamespace(x=sx + 10, y=sy + 0.5 * zone))  # RUN, on top
    assert ("set_mode", "run", {}, None) in ready.dap.calls
    assert ("continue",) in ready.dap.calls

    ready.dap.frame(mode="run", running=False, source={"origin": "live", "command": "step"})
    ready.scheduler.run_ready()
    win.update_idletasks()
    assert win._step_bar.winfo_manager()
    assert not win._run_bar.winfo_manager()
    assert win._status_var.get() == "Moved to STEP by Console: step"

    ready.dap.frame(mode="run", running=True, source={})
    ready.scheduler.run_ready()
    win.update_idletasks()
    assert win._run_bar.winfo_manager()
    assert not win._step_bar.winfo_manager()


def test_restored_forces_banner_and_badges(simulator, ready):
    ready.sim.force("Y001", True)
    ready.sim._restored_forces = 1
    win = simulator(ready)
    assert "1 force restored" in str(win._banner_key)
    badge = win._outputs["Y001"]["badge"]
    assert win._canvas.itemcget(badge[1], "state") == "normal"

    ready.sim.release_all_forces()
    assert win._banner_key == ()
    assert win._canvas.itemcget(badge[1], "state") == "hidden"


def test_a_waiting_force_is_marked_apart_from_a_force_that_holds(simulator, ready):
    from clicknick.views import sim_palette as P

    win = simulator(ready)
    ready.dap.unreached.add("Y001")
    ready.sim.force("Y001", True)
    ready.sim.force("X001", True)
    ready.scheduler.run_ready()  # pyrung's answer marks the force before any frame
    win._refresh_dynamic()
    win._refresh_toolbar()
    c = win._canvas

    shackle, body = win._outputs["Y001"]["badge"]
    assert c.itemcget(body, "state") == "normal"
    assert (c.itemcget(body, "fill"), c.itemcget(body, "dash")) == (P.CARD_FACE, "2 2")
    assert c.itemcget(shackle, "dash") == "2 2"
    x0, y0, x1, y1 = c.coords(body)
    middle = ((x0 + x1) / 2, (y0 + y1) / 2)
    assert body in c.find_overlapping(*middle, *middle), "a click inside the padlock releases it"
    _frame(ready)
    win._refresh_dynamic()
    win._refresh_toolbar()
    assert c.itemcget(body, "dash") == "2 2", "the frame keeps the mark"
    _, held = win._inputs["X001"]["badge"]
    assert c.itemcget(held, "fill") != "" and c.itemcget(held, "dash") == ""
    assert win._output_hint("Y001").startswith("Force waiting. No rung in the simulation uses Y001")
    assert win._forces_btn.cget("text") == "Forces (1, 1 waiting)"
    assert win._forces_tip().startswith("No rung in the simulation uses Y001 yet")
    win._populate_forces_menu()
    labels = [
        win._forces_menu.entrycget(i, "label")
        for i in range(win._forces_menu.index("end") + 1)
        if win._forces_menu.type(i) == "command"
    ]
    assert labels[:2] == ["Release X001 = ON", "Release Y001 = ON   waiting"]

    # A write brings a rung on Y001. The next frame shows the force holding it.
    ready.dap.unreached.clear()
    ready.dap.forces, ready.dap.waiting_forces = {"X001": True, "Y001": True}, {}
    _frame(ready)
    win._refresh_dynamic()
    win._refresh_toolbar()
    assert (c.itemcget(body, "fill"), c.itemcget(body, "dash")) == (P.FORCED, "")
    assert win._output_hint("Y001").startswith("Forced.")
    assert win._forces_btn.cget("text") == "Forces (2)"
    assert win._forces_tip() == ""


def test_simulator_without_cpu_shows_the_placeholder(simulator, ready):
    from clicknick.services.sim_hardware import build_panel_layout

    ready.sim._layout_reader = lambda _p, used: build_panel_layout((), used)
    win = simulator(ready)
    texts = [
        win._canvas.itemcget(item, "text")
        for item in win._canvas.find_all()
        if win._canvas.type(item) == "text"
    ]
    assert "No CPU" in texts
    assert any(
        t.startswith("No CPU configured. The Simulator still runs the program") for t in texts
    )


def _placeholder_text_bottom(win):
    texts = [
        item
        for item in win._canvas.find_all()
        if win._canvas.type(item) == "text"
        and win._canvas.itemcget(item, "text").startswith(
            ("No CPU configured", "CLICK's Project.ini lists")
        )
    ]
    assert len(texts) == 1
    return win._canvas.bbox(texts[0])[3]


def test_hardware_card_is_tall_enough_for_a_long_error(simulator, ready):
    from pyclickplc import UnknownModule

    from clicknick.services.sim_hardware import build_panel_layout
    from clicknick.views.simulator_window import MARGIN

    unknown = (
        UnknownModule("cpu", 0, -1),
        *(UnknownModule("slot", slot, -1) for slot in range(1, 7)),
    )
    ready.sim._layout_reader = lambda _path, used: build_panel_layout((), used, unknown)
    win = simulator(ready)

    assert win._placeholder_height() > 230  # the old fixed height is too small
    card_bottom = MARGIN + win._placeholder_height()
    assert _placeholder_text_bottom(win) <= card_bottom
    assert float(win._canvas.cget("scrollregion").split()[3]) >= card_bottom


def test_no_cpu_card_is_tall_enough_for_its_text(simulator, ready):
    from clicknick.services.sim_hardware import build_panel_layout
    from clicknick.views.simulator_window import MARGIN

    ready.sim._layout_reader = lambda _p, used: build_panel_layout((), used)
    win = simulator(ready)

    assert _placeholder_text_bottom(win) <= MARGIN + win._placeholder_height()
    assert win._placeholder_height() >= 200


def _canvas_texts(win):
    return [
        win._canvas.itemcget(item, "text")
        for item in win._canvas.find_all()
        if win._canvas.type(item) == "text"
    ]


@pytest.mark.parametrize(
    "error",
    [
        ValueError("Unsupported module ID 8192 at SystemConfig.Item10"),
        PermissionError("locked"),
    ],
    ids=["value error", "os error"],
)
def test_a_hardware_read_error_is_titled_and_shown_without_no_cpu(simulator, ready, error):
    def unreadable(_path, _used):
        raise error

    ready.sim._layout_reader = unreadable
    win = simulator(ready)
    texts = _canvas_texts(win)
    assert "Hardware" in texts
    assert not any("No CPU" in t for t in texts)
    assert any(str(error) in t and "only the X and Y addresses" in t for t in texts)


def test_a_missing_project_ini_is_titled_as_a_hardware_problem(simulator, ready):
    ready.sim._get_project_ini = lambda: None
    win = simulator(ready)
    texts = _canvas_texts(win)
    assert "Hardware" in texts
    assert not any("No CPU" in t for t in texts)
    assert any("Project.ini was not found" in t for t in texts)


def test_an_unknown_module_beside_a_known_cpu_shows_the_cards_and_a_banner(simulator, ready):
    from pyclickplc import UnknownModule

    from clicknick.services.sim_hardware import build_panel_layout

    cpu = SimpleNamespace(
        location="cpu", position=0, module=SimpleNamespace(model="C2-03CPU"),
        inputs=("X001",), outputs=(), analog_inputs=(), analog_outputs=(),
    )  # fmt: skip
    unknown = (UnknownModule("expansion", 2, -1),)
    ready.sim._layout_reader = lambda _path, used: build_panel_layout([cpu], used, unknown)
    win = simulator(ready)
    texts = _canvas_texts(win)

    assert "Built-in I/O" in texts
    assert "Hardware" not in texts
    assert _banners_with(win, "Expansion 2 (module ID -1)") == 1
    assert ready.sim.layout_error is not None


def test_dataview_force_column(tk_root):
    from pyclickplc.addresses import normalize_address

    from clicknick.views.dataview_editor.panel import COL_FORCE, DataviewPanel

    forced: list = []
    panel = DataviewPanel(
        tk_root,
        address_normalizer=normalize_address,
        on_force=lambda address, value: forced.append((address, value)),
    )
    try:
        panel.add_address("Y001")
        panel.set_force_column_visible(True)
        assert COL_FORCE in panel.sheet.MT.displayed_columns

        panel._apply_force_edit(0, "1")
        assert forced == [("Y001", True)]
        assert panel.sheet.get_cell_data(0, COL_FORCE) == "", "only the session's forces show"

        panel.update_forces({"Y001": True})
        assert panel.sheet.get_cell_data(0, COL_FORCE) != ""
        panel._apply_force_edit(0, "")
        assert forced[-1] == ("Y001", None)

        panel.set_force_column_visible(False)
        assert COL_FORCE not in panel.sheet.MT.displayed_columns
    finally:
        panel.destroy()


def test_dataview_marks_a_waiting_force_and_drops_the_mark_once_it_holds(tk_root):
    from pyclickplc.addresses import normalize_address

    from clicknick.views.dataview_editor.panel import COL_ADDRESS, COL_FORCE, DataviewPanel
    from clicknick.views.sim_palette import FORCED_BG, MUTED

    panel = DataviewPanel(tk_root, address_normalizer=normalize_address, on_force=lambda *_: None)
    try:
        panel.add_address("Y001")
        panel.set_force_column_visible(True)
        options = panel.sheet.MT.cell_options

        panel.update_forces({"Y001": True}, {"Y001"})
        assert panel.sheet.get_cell_data(0, COL_FORCE) == "1 (waiting)"
        assert options[(0, COL_FORCE)]["note"]["note"].startswith("Force waiting. No rung")
        highlight = options[(0, COL_FORCE)]["highlight"]
        assert (highlight.bg, highlight.fg) == (None, MUTED)
        assert "highlight" not in options.get((0, COL_ADDRESS), {}), "it holds nothing"
        event = SimpleNamespace(column=COL_FORCE, row=0, value="0 (waiting)")
        assert panel._validate_edit(event) == "0", "an edit ignores the mark"

        panel.update_forces({"Y001": True}, ())
        assert panel.sheet.get_cell_data(0, COL_FORCE) == "1"
        assert "note" not in options[(0, COL_FORCE)]
        assert options[(0, COL_FORCE)]["highlight"].bg == FORCED_BG
        assert options[(0, COL_ADDRESS)]["highlight"].bg == FORCED_BG
    finally:
        panel.destroy()


def _force_cell_readonly(panel, row_idx: int) -> bool:
    from clicknick.views.dataview_editor.panel import COL_FORCE

    return bool(panel.sheet.MT.cell_options.get((row_idx, COL_FORCE), {}).get("readonly"))


def test_dataview_offers_no_force_on_a_system_point(tk_root):
    """pyrung refuses every force on an SC or SD address, so its Force cell takes no edit."""
    from pyclickplc.addresses import normalize_address

    from clicknick.views.dataview_editor.panel import DataviewPanel

    forced: list = []
    panel = DataviewPanel(
        tk_root,
        address_normalizer=normalize_address,
        on_force=lambda address, value: forced.append((address, value)),
    )
    try:
        for address in ("SC50", "SD31", "Y001"):
            panel.add_address(address)
        panel.set_force_column_visible(True)
        rows = {panel.rows[i].address: i for i in range(3)}
        assert [_force_cell_readonly(panel, rows[a]) for a in ("SC50", "SD31", "Y001")] == [
            True,
            True,
            False,
        ]

        panel._apply_force_edit(rows["SD31"], "7")
        panel._apply_force_edit(rows["Y001"], "1")
        assert forced == [("Y001", True)]

        # A row whose address changes to a system point loses its force cell, and back.
        panel.rows[rows["Y001"]].address = "SC1"
        panel._update_row_display(rows["Y001"])
        assert _force_cell_readonly(panel, rows["Y001"])
        panel.rows[rows["Y001"]].address = "Y001"
        panel._update_row_display(rows["Y001"])
        assert not _force_cell_readonly(panel, rows["Y001"])
    finally:
        panel.destroy()


def test_only_an_address_off_sc_and_sd_can_be_forced():
    from clicknick.services.sim_state import can_force

    assert not can_force("SC50")
    assert not can_force("sd31")
    assert can_force("Y001")
    assert can_force("DS1")
    assert can_force("Start_PB"), "a name is not a system point"


def test_simulator_stays_open_with_start_when_turned_off(simulator, ready):
    win = simulator(ready)
    ready.sim.turn_off()
    assert any("Simulation is off" in text for text, _labels in win._banner_key)
    assert set(win._inputs) == {"X001", "X002", "X003"}, "the hardware still shows"
    ready.sim.turn_on()
    ready.scheduler.run_ready()
    assert ready.sim.is_ready
    assert not any("Simulation is off" in text for text, _labels in win._banner_key)


def test_cards_widen_so_24_character_nicknames_show_in_full(simulator, ready):
    from clicknick.views.simulator_window import CARD_W

    rows = {
        get_addr_key("X", 1): SimpleNamespace(nickname="Start_PB"),
        get_addr_key("Y", 1): SimpleNamespace(nickname="Conveyor_Infeed_Gate_Sol"),
    }
    store = SimpleNamespace(
        visible_state=rows, add_observer=lambda _cb: None, remove_observer=lambda _cb: None
    )
    win = simulator(ready, store)
    texts = [
        win._canvas.itemcget(item, "text")
        for item in win._canvas.find_all()
        if win._canvas.type(item) == "text"
    ]
    assert "Start_PB" in texts
    assert "Conveyor_Infeed_Gate_Sol" in texts
    assert win._card_w > CARD_W


def test_slim_cpu_card_with_its_slots_as_one_housing(simulator, ready):
    from clicknick.services.sim_hardware import build_panel_layout
    from clicknick.views.simulator_window import CARD_GAP, CPU_CARD_W, HOUSING_GAP, MARGIN

    def module(location, position, model, inputs=(), outputs=()):
        return SimpleNamespace(
            location=location, position=position, module=SimpleNamespace(model=model),
            inputs=inputs, outputs=outputs, analog_inputs=(), analog_outputs=(),
        )  # fmt: skip

    modules = [
        module("cpu", 0, "C2-03CPU-2"),
        module("slot", 0, "C2-08ND3", inputs=("X001", "X002")),
        module("expansion", 1, "C0-08TD1", outputs=("Y101",)),
    ]
    # The program uses only these modules' points, so no placeholder card joins them.
    ready.analysis = _ready_analysis(ready.analysis.project_dir, used=("X001", "X002", "Y101"))
    ready.sim._layout_reader = lambda _path, used: build_panel_layout(modules, used)
    win = simulator(ready)
    texts = {
        win._canvas.itemcget(item, "text")
        for item in win._canvas.find_all()
        if win._canvas.type(item) == "text"
    }
    assert {"CPU", "Option slot 0", "Expansion 1"} <= texts
    assert "Built-in I/O" not in texts, "a CPU without I/O is just the slim card"

    slot_x = MARGIN + CPU_CARD_W + HOUSING_GAP
    assert win._inputs["X001"]["x"] == slot_x
    assert win._outputs["Y101"]["x"] == slot_x + win._card_w + CARD_GAP


def test_unassigned_io_is_drawn_in_its_position_between_real_cards(simulator, ready):
    from clicknick.services.sim_hardware import build_panel_layout
    from clicknick.views.simulator_window import CARD_GAP

    def module(location, position, model, inputs=()):
        return SimpleNamespace(
            location=location, position=position, module=SimpleNamespace(model=model),
            inputs=inputs, outputs=(), analog_inputs=(), analog_outputs=(),
        )  # fmt: skip

    modules = [
        module("cpu", 0, "C2-03CPU-2"),
        module("expansion", 1, "C0-08ND3", inputs=("X101",)),
        module("expansion", 3, "C0-08ND3", inputs=("X301",)),
    ]
    used = {"X201", "Y201"}
    ready.sim._layout_reader = lambda _path, _used: build_panel_layout(modules, used)
    win = simulator(ready)
    texts = {
        win._canvas.itemcget(item, "text")
        for item in win._canvas.find_all()
        if win._canvas.type(item) == "text"
    }
    assert "Expansion 2 - unassigned" in texts
    assert win._inputs["X201"]["x"] == win._inputs["X101"]["x"] + win._card_w + CARD_GAP
    assert win._inputs["X301"]["x"] == win._inputs["X201"]["x"] + win._card_w + CARD_GAP
    assert "Y201" in win._outputs


def _unassigned_module(location, position, model, inputs=()):
    return SimpleNamespace(
        location=location, position=position, module=SimpleNamespace(model=model),
        inputs=inputs, outputs=(), analog_inputs=(), analog_outputs=(),
    )  # fmt: skip


def _texts(win):
    return {
        win._canvas.itemcget(item, "text")
        for item in win._canvas.find_all()
        if win._canvas.type(item) == "text"
    }


def test_option_slot_placeholder_joins_the_housing_and_its_switch_drives_the_input(
    simulator, ready
):
    from clicknick.services.sim_hardware import build_panel_layout
    from clicknick.views.simulator_window import CPU_CARD_W, HOUSING_GAP, MARGIN

    modules = [
        _unassigned_module("cpu", 0, "C2-03CPU-2"),
        _unassigned_module("slot", 0, "C2-08ND3", inputs=("X001", "X002")),
    ]
    ready.sim._layout_reader = lambda _path, used: build_panel_layout(modules, {"X021", "Y021"})
    win = simulator(ready)

    assert "Option slot 1 - unassigned" in _texts(win)
    slot0_x = MARGIN + CPU_CARD_W + HOUSING_GAP
    assert win._inputs["X021"]["x"] == slot0_x + win._card_w + HOUSING_GAP
    win._on_switch_press("X021")
    assert ready.sim.switch_on("X021")
    assert ready.dap.calls[-1] == ("patch", {"X021": True})


def test_placeholder_subtitle_fits_a_card(simulator, ready):
    from clicknick.services.sim_hardware import build_panel_layout

    ready.sim._layout_reader = lambda _path, _used: build_panel_layout(
        [_unassigned_module("cpu", 0, "C2-03CPU-2")], {"X201"}
    )
    win = simulator(ready)
    assert "Used I/O with no module" in _texts(win)
    assert win._small.measure("Used I/O with no module") <= win._card_w - 20


def test_c0_cpu_placeholders_follow_built_in_io_as_one_housing(simulator, ready):
    from clicknick.services.sim_hardware import build_panel_layout
    from clicknick.views.simulator_window import CPU_CARD_W, HOUSING_GAP, MARGIN

    modules = [
        _unassigned_module("cpu", 0, "C0-02DD1-D", inputs=("X001", "X002", "X003", "X004")),
    ]
    ready.sim._layout_reader = lambda _path, _used: build_panel_layout(modules, {"X005", "X021"})
    win = simulator(ready)

    assert {"Built-in I/O", "CPU - unassigned", "Option slot 1 - unassigned"} <= _texts(win)
    built_in_x = MARGIN + CPU_CARD_W + HOUSING_GAP
    cpu_extra_x = built_in_x + win._card_w + HOUSING_GAP
    assert win._inputs["X001"]["x"] == built_in_x
    assert win._inputs["X005"]["x"] == cpu_extra_x
    assert win._inputs["X021"]["x"] == cpu_extra_x + win._card_w + HOUSING_GAP


def test_slot_0_placeholder_follows_its_slot_and_a_full_rack_of_them_fits(simulator, ready):
    from clicknick.services.sim_hardware import build_panel_layout
    from clicknick.views.simulator_window import CPU_CARD_W, HOUSING_GAP, MARGIN

    # A CLICK PLUS CPU has no built-in points, so X005 belongs to option slot 0.
    modules = [
        _unassigned_module("cpu", 0, "C2-03CPU-2"),
        _unassigned_module("slot", 0, "C2-08ND3", inputs=("X001", "X002", "X003")),
    ]
    used = {"X005", "X021"} | {f"X{n}01" for n in range(1, 9)} | {f"Y{n}01" for n in range(1, 9)}
    ready.sim._layout_reader = lambda _path, _used: build_panel_layout(modules, used)
    win = simulator(ready)

    texts = _texts(win)
    assert {
        "Option slot 0 - unassigned",
        "Option slot 1 - unassigned",
        "Expansion 8 - unassigned",
    } <= texts
    assert "CPU - unassigned" not in texts
    slot0_x = MARGIN + CPU_CARD_W + HOUSING_GAP
    slot0_extra_x = slot0_x + win._card_w + HOUSING_GAP
    assert win._inputs["X001"]["x"] == slot0_x
    assert win._inputs["X005"]["x"] == slot0_extra_x
    assert win._inputs["X021"]["x"] == slot0_extra_x + win._card_w + HOUSING_GAP
    assert all(a in win._inputs for a in used if a.startswith("X"))
    assert all(a in win._outputs for a in used if a.startswith("Y"))
    assert sum(win._drawn_rows) == len(win._drawn_pieces)
    assert float(win._canvas.cget("scrollregion").split()[2]) <= win._requested_width


# ----------------------------------------------------------------------
# Feedback links
# ----------------------------------------------------------------------


class _Session:
    def __init__(self, store) -> None:
        self.store = store

    def set_field(self, addr_key, field, value) -> None:
        self.store.edits.append((addr_key, field, value))
        row = self.store.visible_state[addr_key]
        self.store.visible_state[addr_key] = SimpleNamespace(**{**vars(row), field: value})

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        return None


class _Store:
    def __init__(self, rows) -> None:
        self.visible_state = rows
        self.edits: list = []

    def add_observer(self, _cb) -> None: ...

    def remove_observer(self, _cb) -> None: ...

    def edit_session(self, _description):
        return _Session(self)


def _frame(harness) -> None:
    harness.dap.links_revision += 1
    harness.dap.frame()
    harness.scheduler.run_ready()


def _menu_labels(menu) -> list[str]:
    end = menu.index("end")
    return [
        menu.entrycget(i, "label")
        for i in range(0 if end is None else end + 1)
        if menu.type(i) != "separator"
    ]


def test_a_linked_input_shows_its_driver_instead_of_a_switch(simulator, ready):
    from clicknick.services.sim_state import BenchLink
    from clicknick.views import sim_palette as P

    ready.sim.link("X002", BenchLink("Y001", response=response(on_delay="1s")))
    win = simulator(ready)
    ready.dap.project["X003"] = "Y001"
    _frame(ready)
    c = win._canvas

    bench, project, free = win._inputs["X002"], win._inputs["X003"], win._inputs["X001"]
    assert c.itemcget(bench["pill"], "state") == "normal"
    assert c.itemcget(bench["pill_text"], "text") == "Y001"
    assert c.itemcget(bench["pill"], "fill") == P.LINK_BENCH_BG
    assert c.itemcget(bench["pill"], "outline") == P.LINK_BENCH
    assert c.itemcget(bench["track"], "state") == "hidden"
    assert c.itemcget(project["pill"], "fill") == P.LINK
    assert c.itemcget(free["pill"], "state") == "hidden"
    assert win._link_text("X002").startswith("Bench link: driven by Y001 (on_delay=1s).")
    assert win._link_text("X003").startswith("Program link: driven by Y001 (on_delay=1s).")

    win._show_wire("X002")
    assert len(c.find_withtag("wire")) == 2


def test_a_cut_link_gives_the_switch_back(simulator, ready):
    win = simulator(ready)
    ready.dap.project["X003"] = "Y001"
    _frame(ready)
    ready.sim.cut_link("X003")
    _frame(ready)
    info = win._inputs["X003"]
    assert win._canvas.itemcget(info["pill"], "state") == "hidden"
    assert win._canvas.itemcget(info["track"], "state") == "normal"
    assert win._canvas.itemcget(info["cut"], "state") == "normal"


def test_a_cut_that_waits_shows_a_grey_cut_mark_and_says_what_it_waits_for(simulator, tmp_path):
    from clicknick.views import sim_palette as P

    project = tmp_path / "project"
    project.mkdir()
    # No rung uses X003.
    harness = Harness(tmp_path, _ready_analysis(project, used=("X001", "X002", "Y001")))
    win = simulator(harness)
    _frame(harness)

    harness.sim.cut_link("X003")
    _frame(harness)

    assert harness.sim.waiting_links == {"X003": "feedback"}
    info = win._inputs["X003"]
    assert win._canvas.itemcget(info["cut"], "state") == "normal"
    assert win._canvas.itemcget(info["cut"], "outline") == P.MUTED
    assert win._canvas.itemcget(info["track"], "state") == "normal"
    assert win._link_text("X003") == (
        "Cut waiting. No rung in the simulation uses X003 yet, so the cut does nothing. It "
        "applies once the simulation runs a program that links X003.\n"
        "Right-click for options."
    )

    # With bench wiring off, the waiting ring hides, as the ring of a cut does.
    harness.sim.set_bench_wiring(False)
    _frame(harness)
    assert harness.sim.waiting_links == {"X003": "feedback"}
    assert win._canvas.itemcget(info["cut"], "state") == "hidden"
    harness.sim.set_bench_wiring(True)
    _frame(harness)
    assert win._canvas.itemcget(info["cut"], "state") == "normal"

    # Once the cut no longer waits, as after a write of a program that links X003, its mark
    # takes the cut's own color.
    harness.dap.waiting = {}
    harness.dap.bench["X003"] = {"enable": None, "enabled": True}
    _frame(harness)
    assert win._canvas.itemcget(info["cut"], "outline") == P.LINK_CUT


def test_link_menu_items_follow_the_link(simulator, ready, tk_root):
    win = simulator(ready)
    ready.dap.project["X003"] = "Y001"
    _frame(ready)

    def labels(address):
        menu = tk.Menu(tk_root, tearoff=0)
        win._add_link_items(menu, address, analog=False)
        return _menu_labels(menu)

    assert labels("X001") == ["Link to the tag that drives it..."]
    assert labels("X003") == ["Change link on the bench...", "Cut link (simulate a failure)"]
    ready.sim.cut_link("X003")
    assert labels("X003") == ["Restore the program's link"]


def test_save_link_to_project_writes_the_comment(simulator, ready):
    from clicknick.services.sim_state import BenchLink

    aux, motor = get_addr_key("X", 2), get_addr_key("Y", 1)
    store = _Store(
        {
            aux: SimpleNamespace(nickname="Aux", comment="Aux contact"),
            motor: SimpleNamespace(nickname="Motor", comment=""),
        }
    )
    ready.sim.link("X002", BenchLink("Y001", response=response(on_delay="1s")))
    win = simulator(ready, store)

    win._save_link_to_project("X002")
    assert store.edits == [(aux, "comment", "[link=Motor, on_delay=1s] Aux contact")]
    assert "Saved the link on X002 to the project" in str(win._banner_key)
    assert win._saved_to_project("X002", ready.sim.bench_links["X002"])
    # The banner and the tooltip say the same thing about when the program's link applies.
    replaces = "simulation loads the new program, the program's link replaces the bench link."
    assert replaces in str(win._banner_key)
    assert f"Saved to the project. After you Sync and the {replaces}" in win._link_text("X002")


def test_a_link_with_no_response_shows_no_empty_brackets(simulator, ready):
    """The tooltip guards against a listed link with no response.

    pyrung cannot list such a row. Its console refuses a `link` line with no key, and its
    ``Physical`` refuses a declared link with no response. The fake lists the row anyway.
    """
    win = simulator(ready)
    ready.dap.bench["X002"] = {"enable": "Y001", "enabled": True}
    ready.dap.links_revision += 1
    _frame(ready)

    assert win._link_text("X002").startswith("Bench link: driven by Y001.\n")


def test_save_link_needs_a_nickname(simulator, ready, monkeypatch):
    from clicknick.services.sim_state import BenchLink

    store = _Store({get_addr_key("X", 2): SimpleNamespace(nickname="", comment="")})
    ready.sim.link("X002", BenchLink("Y001", response=response(on_delay="1s")))
    win = simulator(ready, store)
    errors: list[str] = []
    monkeypatch.setattr(win, "_show_action_error", errors.append)
    win._save_link_to_project("X002")
    assert store.edits == []
    assert errors and "nickname first" in errors[0]


def test_wiring_menu_lists_links_and_turns_bench_wiring_off(simulator, ready):
    from clicknick.services.sim_state import BenchLink

    ready.sim.link("X002", BenchLink("Y001", response=response(on_delay="1s")))
    win = simulator(ready)
    ready.dap.project["X003"] = "Y001"
    _frame(ready)
    assert win._wiring_btn.cget("text") == "Wiring (1 bench)"

    win._populate_wiring_menu()
    labels = _menu_labels(win._wiring_menu)
    assert labels[0] == "Apply bench links"
    assert any(label.startswith("X003") and "program" in label for label in labels)
    assert any(label.startswith("X002") and label.endswith("bench") for label in labels)

    win._wiring_menu.invoke(0)
    assert ready.sim.bench_wiring is False
    assert ready.dap.calls[-1] == ("set_links", False, {})


def test_restored_links_banner(simulator, ready):
    from clicknick.services.sim_state import BenchLink

    ready.sim.link("X002", BenchLink("Y001", response=response(on_delay="1s")))
    ready.sim._restored_links = 1
    win = simulator(ready)
    assert "1 bench link restored" in str(win._banner_key)
    ready.sim.discard_bench_links()
    assert "bench link restored" not in str(win._banner_key)


def _menu_states(menu) -> dict[str, str]:
    return {
        menu.entrycget(i, "label"): menu.entrycget(i, "state")
        for i in range(menu.index("end") + 1)
        if menu.type(i) not in ("separator", "radiobutton")
    }


@pytest.mark.parametrize(
    ("tag", "words"),
    [
        ("Motor Run", ('"Motor Run"', '"Motor Run"')),
        ("2ndPump", ("2ndPump", '"2ndPump"')),
    ],
)
def test_the_analysis_menu_quotes_a_name_that_pyrung_cannot_read_bare(
    simulator, ready, tk_root, monkeypatch, tag, words
):
    """Each entry of the menu puts the tag name in quotes when pyrung's console needs them.

    The console reads ``why Motor Run`` as a question about the two tags ``Motor`` and ``Run``.
    The ``how`` line reads an expression, and pyrung's expression parser refuses a bare name
    that starts with a digit, such as ``2ndPump``. The ``why`` and ``simplified`` lines read
    such a name bare.
    """
    from test_simulation_session import _name

    word, target = words
    _name(ready, "Y001", tag)
    win = simulator(ready)
    sent: list[str] = []
    monkeypatch.setattr(win, "_run_in_console", sent.append)
    # The first entry opens the Why popup, whose Ask in Console button sends the console line.
    monkeypatch.setattr(win, "_ask_why", win._why_in_console)
    menu = tk.Menu(tk_root, tearoff=0)
    win._add_analysis_items(menu, "Y001", output=True)

    for i in range(menu.index("end") + 1):
        if menu.type(i) == "command":
            menu.invoke(i)
        elif menu.type(i) == "cascade":
            how = menu.nametowidget(menu.entrycget(i, "menu"))
            for j in range(how.index("end") + 1):
                how.invoke(j)

    assert sent == [f"why {word}", f"simplified {word}", f"how {target}", f"how ~{target}"]


def _why_text(popup) -> str:
    canvas = popup._canvas
    items = [i for i in canvas.find_all() if canvas.type(i) == "text"]
    return "\n".join(canvas.itemcget(i, "text") for i in items)


def test_the_why_popup_is_reused_and_shows_a_refusal(simulator, ready, monkeypatch):
    """One popup answers each question. A late answer to an older question changes nothing."""
    win = simulator(ready)
    asked: list = []
    monkeypatch.setattr(
        ready.sim, "ask_why", lambda address, done, **_: asked.append((address, done))
    )

    win._ask_why("Y001")
    popup = win._why_popup
    win._ask_why("X001")
    assert win._why_popup is popup
    assert [address for address, _done in asked] == ["Y001", "X001"]

    asked[1][1]("pyrung refused")
    asked[0][1]("too late")
    assert _why_text(popup) == "pyrung refused"

    popup.close()
    win._ask_why("Y001")
    assert win._why_popup is not popup, "a closed popup is replaced"
    win._on_close()
    assert win._why_popup.closed


def test_the_why_popup_shows_the_rungs_that_write_the_address_first(simulator, ready, monkeypatch):
    """A button shows the rungs that lead to those. Back and Refresh keep what it shows."""
    from clicknick.services.why_rungs import WhyAnswer, WhyRung
    from clicknick.views.why_popup import _Seen

    def answer(address: str, *rungs: WhyRung) -> WhyAnswer:
        return WhyAnswer(address, "", "ON", 4, (), rungs)

    # Two rungs with the same text are still two rungs.
    lead = WhyRung("Lead", lines=("out(C1)",), direct=False)
    motor = answer("Y001", WhyRung("Motor"), lead, replace(lead))
    many = answer("DS1", *(WhyRung(f"Step {n}") for n in range(20)))
    alone = answer("C1", WhyRung("Alone"))
    answers = {"Y001": motor, "DS1": many, "C1": alone}
    monkeypatch.setattr(ready.sim, "ask_why", lambda address, done, **_: done(answers[address]))
    win = simulator(ready)
    win._ask_why("Y001")
    popup = win._why_popup
    more = popup._more_btn

    def shown() -> list[str]:
        titles = {rung.title for each in answers.values() for rung in each.rungs}
        return [line for line in _why_text(popup).splitlines() if line in titles]

    assert shown() == ["Motor"]
    assert more.cget("text") == "Show 2 more rungs"
    more.invoke()
    assert shown() == ["Motor", "Lead", "Lead"]
    assert more.cget("text") == "Hide 2 rungs"
    popup._refresh_btn.invoke()
    assert len(shown()) == 3, "Refresh asks about the same address"

    popup._trail.append(_Seen(motor, True, 0, 0))
    popup._ask("C1", motor)
    assert shown() == ["Alone"]
    assert not popup._canvas.find_withtag("more"), "there is nothing more to show"
    popup._go_back()
    assert len(shown()) == 3
    more.invoke()
    assert shown() == ["Motor"]

    win._ask_why("DS1")
    assert len(shown()) == 15
    assert more.cget("text") == "Show 5 more rungs"
    more.invoke()
    assert len(shown()) == 20


def test_the_why_popup_shows_the_scan_that_set_the_value(simulator, ready, monkeypatch):
    from clicknick.services.why_rungs import WhyAnswer, WhyRung

    rungs = (WhyRung("Latch"),)
    now = WhyAnswer("C1", "Running", "ON", 24, (), rungs, since=4, moment="run 1")
    then = WhyAnswer("C1", "Running", "ON", 4, (), rungs, moment="run 1")
    asked: list = []

    def ask_why(address, done, *, traced_from=None):
        asked.append((address, traced_from))
        done(now if traced_from is None else then)

    monkeypatch.setattr(ready.sim, "ask_why", ask_why)
    win = simulator(ready)
    win._ask_why("C1")
    popup = win._why_popup
    button = popup._since_btn
    assert popup._heading.cget("text") == "C1 Running is ON since scan 4"
    assert button.cget("text") == "Show scan 4" and button.winfo_manager()

    button.invoke()
    assert asked[-1] == ("C1", replace(now, scan=4)), "the session checks the run of the answer"
    assert popup._heading.cget("text") == "C1 Running is ON"
    assert popup._scan.cget("text") == "scan 4"
    assert not button.winfo_manager()
    assert popup._back_btn.cget("text").endswith("Back to scan 24")

    popup._back_btn.invoke()
    assert popup._scan.cget("text") == "scan 24" and button.winfo_manager()

    popup._show_answer(replace(now, rungs=()))
    assert popup._heading.cget("text").endswith("since scan 4")
    assert not button.winfo_manager(), "no rung writes an input, so the scan has none to show"


def test_the_why_button_asks_about_any_address(simulator, ready, monkeypatch):
    """The toolbar's Why... opens the popup with a box for a nickname or an address."""
    from test_simulation_session import _name

    _name(ready, "DS5", "Step_No")
    asked: list[str] = []
    monkeypatch.setattr(ready.sim, "ask_why", lambda address, done, **_: asked.append(address))
    win = simulator(ready)
    assert win._why_btn.instate(["!disabled"])
    win._why_btn.invoke()
    popup = win._why_popup
    assert _why_text(popup).startswith("Type a nickname or an address")
    assert popup._refresh_btn.instate(["disabled"]) and popup._console_btn.instate(["disabled"])

    entry = popup._entry
    entry.insert(0, "Step_X")
    entry.submit()
    assert asked == []
    assert popup._hint.cget("text") == "No such nickname or address"
    assert entry.get() == "Step_X", "the text stays, so that the user can correct it"

    entry._accept_completion("Step_No")
    assert asked == ["DS5"], "a pick from the list asks at once"
    assert entry.get() == "" and popup._hint.cget("text") == ""
    assert popup._refresh_btn.instate(["!disabled"])

    entry.insert(0, "c7")
    entry.submit()
    assert asked == ["DS5", "C7"]
    win._why_btn.invoke()
    assert win._why_popup is popup and popup._address == "C7", "the answer stays"


def test_the_why_box_offers_nicknames_through_the_active_filter(simulator, ready, monkeypatch):
    names = ["Fill_Done", "Motor_Run", "Step_No"]
    monkeypatch.setattr(type(ready.sim), "addressed_tags", property(lambda _self: names))
    win = simulator(ready)
    win._why_btn.invoke()
    popup = win._why_popup
    assert popup._names("run") == ["Motor_Run"]
    popup._filter_func = lambda found, text: [n for n in found if n.startswith(text)]
    assert popup._names("St") == ["Step_No"]


def test_the_why_button_waits_for_the_simulation(simulator, ready):
    win = simulator(ready, turn_on=False)
    win._refresh_toolbar()
    assert win._why_btn.instate(["disabled"])


def test_a_point_that_no_rung_uses_works_and_its_link_waits(
    simulator, tmp_path, tk_root, monkeypatch
):
    from clicknick.services.sim_state import BenchLink
    from clicknick.views import sim_palette as P

    project = tmp_path / "project"
    project.mkdir()
    # No rung uses X003 or DF1.
    harness = Harness(tmp_path, _ready_analysis(project, used=("X001", "X002", "Y001")))
    harness.sim.link("X003", BenchLink("Y001", response=response(on_delay="1s")))
    win = simulator(harness)
    c = win._canvas
    errors: list[str] = []
    monkeypatch.setattr(win, "_show_action_error", errors.append)
    opened: list = []
    monkeypatch.setattr(win, "_open_link_dialog", lambda address, **kw: opened.append(address))
    _frame(harness)
    assert harness.messages("error") == "", "pyrung keeps the saved link waiting"
    assert harness.sim.waiting_links == {"X003": "feedback"}

    # The point looks like any other, with a grey ring around its switch.
    texts = [i for i in c.find_withtag("in:X003") if c.type(i) == "text"]
    [label] = [i for i in texts if c.itemcget(i, "text") == "X003"]
    assert c.itemcget(label, "fill") == P.TEXT
    assert c.find_withtag("handle:X003"), "a link drag starts on it"
    assert c.itemcget(win._inputs["X003"]["cut"], "state") == "normal"
    assert c.itemcget(win._inputs["X003"]["cut"], "outline") == P.MUTED
    assert win._switch_text("X003") == (
        "Maintained switch: click to latch. Right-click to change.\n"
        "Drag its label onto an output to link them.\n"
        "Link waiting. No rung in the simulation uses X003 yet, so the bench link does nothing. "
        "It applies once the simulation runs a program with a rung that uses X003."
    )

    # Its switch moves, and its analog entry takes a value.
    win._on_switch_press("X003")
    win._on_switch_release("X003")
    assert harness.sim.switch_on("X003")
    assert str(win._analog_in["DF1"]["entry"].cget("state")) == "normal"

    # Every menu item is enabled.
    menu = tk.Menu(tk_root, tearoff=0)
    win._add_analysis_items(menu, "X003")
    win._add_force_items(menu, "X003", (True, False))
    win._add_link_items(menu, "X003", analog=False)
    states = _menu_states(menu)
    assert states.pop("Release force") == "disabled", "X003 is not forced"
    assert states.pop("Save link to project") == "disabled", "the test has no store"
    assert {"Force ON", "Force OFF"} <= set(states)
    assert set(states.values()) == {"normal"}, states
    menu = tk.Menu(tk_root, tearoff=0)
    win._add_analysis_items(menu, "DF1")
    win._add_link_items(menu, "DF1", analog=True)
    states = _menu_states(menu)
    assert "Link to the tag that drives it..." in states
    assert set(states.values()) == {"normal"}, states

    # Dragging an output onto it finds the input.
    target = win._inputs["X003"]
    win._start_link_drag("Y001")
    win._on_link_drag(SimpleNamespace(x=target["x"] + 100, y=target["cy"]))
    assert win._link_drag["target"] == "in:X003"
    win._on_any_release(None)
    assert opened == ["X003"]
    assert errors == []

    win._populate_wiring_menu()
    assert any(
        label.startswith("X003") and label.endswith("bench, waiting")
        for label in _menu_labels(win._wiring_menu)
    )


def test_link_dialog_builds_bench_links(tk_root):
    from clicknick.services.sim_state import BenchLink
    from clicknick.views.sim_link_dialog import LinkDialog

    linked: list = []
    dialog = LinkDialog(
        tk_root, feedback="X002", analog=False, current=None, enables=["Y001"],
        on_ok=linked.append,
    )  # fmt: skip
    try:
        dialog._enable_var.set("y1")
        dialog._key_vars["on_delay"].set("2s")
        dialog._key_vars["off_delay"].set("")
        assert dialog.build() == BenchLink("Y001", response=response(on_delay="2s"))
        # A bit enable is a contact beside the driver: [O] by default, [/] drives
        # the link while Y001 is off.
        assert dialog._when_bit.winfo_manager() and not dialog._when_word.winfo_manager()
        assert dialog._when_bit.grid_info()["row"] == 0
        assert dialog._when_on.get()
        dialog._when_on.set(False)
        assert dialog.build() == BenchLink("Y001", 0, response(on_delay="2s"))
        # A word enable matches a value instead.
        dialog._enable_var.set("ds1")
        assert dialog._when_word.winfo_manager() and not dialog._when_bit.winfo_manager()
        dialog._trigger_var.set("2")
        dialog._kind_var.set("flasher")
        dialog._on_kind_changed()
        assert dialog.build() == BenchLink(
            "DS1", 2, response(flasher_on="500ms", flasher_off="500ms")
        )
        dialog._enable_var.set("nowhere")
        with pytest.raises(ValueError, match="CLICK address"):
            dialog.build()
    finally:
        dialog.destroy()

    dialog = LinkDialog(
        tk_root, feedback="DF1", analog=True,
        current=BenchLink("Y002", response=response(ramp_on="2.0", ramp_off="-1.0")),
        enables=[], on_ok=linked.append,
    )  # fmt: skip
    try:
        assert dialog._kind_var.get() == "ramp"
        assert dialog._key_vars["ramp_on"].get() == "2.0"
        assert dialog._key_vars["ramp_off"].get() == "-1.0"
        dialog._accept()
        assert linked == [BenchLink("Y002", response=response(ramp_on="2.0", ramp_off="-1.0"))]
    finally:
        if dialog.winfo_exists():
            dialog.destroy()


def test_link_dialog_says_why_its_link_waits(tk_root):
    from clicknick.services.sim_state import BenchLink
    from clicknick.views.sim_link_dialog import LinkDialog

    note = "Link waiting. No rung in the simulation uses X003 yet."
    dialog = LinkDialog(
        tk_root, feedback="X003", analog=False, current=BenchLink("Y001", response=response(
            on_delay="1s")), enables=[], on_ok=lambda _l: None, waiting=note,
    )  # fmt: skip
    try:
        assert dialog._waiting_note is not None
        assert dialog._waiting_note.cget("text") == note
        assert dialog._waiting_note.winfo_manager() == "grid"
    finally:
        dialog.destroy()

    dialog = LinkDialog(
        tk_root, feedback="X002", analog=False, current=None, enables=[], on_ok=lambda _l: None
    )
    try:
        assert dialog._waiting_note is None
    finally:
        dialog.destroy()


def test_a_waiting_link_on_an_analog_input_says_so_beside_its_value(simulator, tmp_path):
    from clicknick.services.sim_state import BenchLink

    project = tmp_path / "project"
    project.mkdir()
    # No rung uses DF1.
    harness = Harness(tmp_path, _ready_analysis(project, used=("X001", "X002", "Y001")))
    win = simulator(harness)
    _frame(harness)

    harness.sim.link("DF1", BenchLink("Y001", response=response(ramp_on="1.0")))
    _frame(harness)

    assert harness.sim.waiting_links == {"DF1": "feedback"}
    assert harness.sim.driving_link("DF1") is None
    info = win._analog_in["DF1"]
    assert win._canvas.itemcget(info["live"], "text") == "\N{LEFTWARDS ARROW} Y001 waiting"
    assert str(info["entry"].cget("state")) == "normal", "the value stays the user's"


def test_link_dialog_offers_pyrungs_kinds_for_the_input(tk_root):
    from pyrung import PHYSICAL_KINDS

    from clicknick.views.sim_link_dialog import LinkDialog

    for analog in (False, True):
        dialog = LinkDialog(
            tk_root, feedback="X001", analog=analog, current=None, enables=[],
            on_ok=lambda _link: None,
        )  # fmt: skip
        try:
            expected = [
                k.name for k in PHYSICAL_KINDS if k.feedback == ("analog" if analog else "bool")
            ]
            assert [k.name for k in dialog._kinds] == expected
            assert dialog._kind_var.get() == expected[0]
        finally:
            dialog.destroy()


def test_link_dialog_shows_each_kinds_fields_and_checks_them(tk_root):
    from clicknick.services.sim_state import BenchLink
    from clicknick.views.sim_link_dialog import LinkDialog

    dialog = LinkDialog(
        tk_root, feedback="X002", analog=False, current=None, enables=[], on_ok=lambda _l: None,
        enable="Y001",
    )  # fmt: skip
    try:

        def shown() -> list[str]:
            return [
                str(widget.cget("text"))
                for widget in dialog._field_widgets
                if int(widget.grid_info()["column"]) == 0
            ]

        assert shown() == ["On delay", "Off delay"]
        # A missing pair is named by its labels, and a value goes through pyrung's parser.
        dialog._key_vars["on_delay"].set("")
        dialog._key_vars["off_delay"].set("")
        with pytest.raises(ValueError, match="Enter on delay or off delay."):
            dialog.build()
        dialog._key_vars["on_delay"].set("2")
        with pytest.raises(ValueError, match=r"^On delay: '2' is not a duration\. Write a time"):
            dialog.build()

        # Timed has a time and a Maintained checkbox.
        dialog._kind_var.set("timed")
        dialog._on_kind_changed()
        assert shown() == ["On time", "Maintained"]
        assert dialog.build() == BenchLink("Y001", None, response(timed="200ms"))
        dialog._key_vars["maintained"].set(True)
        assert dialog.build() == BenchLink("Y001", None, response(timed="200ms", maintained=True))
        dialog._key_vars["timed"].set("")
        with pytest.raises(ValueError, match="Enter on time."):
            dialog.build()

        # Toggle has no field: picking it is the whole response.
        dialog._kind_var.set("toggle")
        dialog._on_kind_changed()
        assert shown() == []
        assert dialog.build() == BenchLink("Y001", None, response(toggle=True))

        # Each key keeps the value typed into it across kinds.
        dialog._kind_var.set("delay")
        dialog._on_kind_changed()
        assert dialog._key_vars["on_delay"].get() == "2"
    finally:
        dialog.destroy()


def test_link_dialog_analog_rates_must_be_numbers(tk_root):
    from clicknick.services.sim_state import BenchLink
    from clicknick.views.sim_link_dialog import LinkDialog

    dialog = LinkDialog(
        tk_root, feedback="DF1", analog=True, current=None, enables=[], on_ok=lambda _l: None,
        enable="Y001",
    )  # fmt: skip
    try:
        dialog._key_vars["ramp_on"].set("fast")
        with pytest.raises(ValueError, match="^Rate on: expected a number"):
            dialog.build()
        # Rate off may be left out: pyrung holds the value.
        dialog._key_vars["ramp_on"].set("0.8")
        dialog._key_vars["ramp_off"].set("")
        assert dialog.build() == BenchLink("Y001", None, response(ramp_on="0.8"))
        # Approach takes a tag name as its target.
        dialog._kind_var.set("approach")
        dialog._on_kind_changed()
        dialog._key_vars["approach_to"].set("Oven_SP")
        assert dialog.build() == BenchLink(
            "Y001", None, response(approach_to="Oven_SP", approach_rate="0.3")
        )
    finally:
        dialog.destroy()


def test_dragging_an_output_onto_an_input_opens_the_link_dialog(simulator, ready, monkeypatch):
    win = simulator(ready)
    opened: list = []
    monkeypatch.setattr(
        win, "_open_link_dialog", lambda address, **kw: opened.append((address, kw))
    )
    target = win._inputs["X002"]

    win._start_link_drag("Y001")
    win._on_link_drag(SimpleNamespace(x=target["x"] + 100, y=target["cy"]))
    assert win._link_drag["target"] == "in:X002"
    assert win._canvas.find_withtag("drag")

    win._on_any_release(None)
    assert opened == [("X002", {"analog": False, "enable": "Y001"})]
    assert not win._canvas.find_withtag("drag")


def test_a_drag_released_off_an_input_does_nothing(simulator, ready, monkeypatch):
    win = simulator(ready)
    opened: list = []
    monkeypatch.setattr(win, "_open_link_dialog", lambda address, **kw: opened.append(address))
    win._start_link_drag("Y001")
    win._on_link_drag(SimpleNamespace(x=2, y=2))
    win._on_any_release(None)
    assert opened == []


def _center(win, item) -> tuple[int, int]:
    x0, y0, x1, y1 = win._canvas.bbox(item)
    return int((x0 + x1) // 2), int((y0 + y1) // 2)


def _label_center(win, tag: str) -> tuple[int, int]:
    """Return the middle of the row's address text, where a link drag starts."""
    text = next(i for i in win._canvas.find_withtag(tag) if win._canvas.type(i) == "text")
    return _center(win, text)


def _press(win, x: int, y: int) -> None:
    win._canvas.event_generate("<Motion>", x=x, y=y)
    win._canvas.event_generate("<ButtonPress-1>", x=x, y=y)


def _release(win, x: int, y: int) -> None:
    win._canvas.event_generate("<ButtonRelease-1>", x=x, y=y)
    win.update()


def test_dragging_an_input_onto_an_output_opens_the_link_dialog(simulator, ready, monkeypatch):
    win = simulator(ready)
    win.geometry("1100x760")
    win.update()
    opened: list = []
    monkeypatch.setattr(
        win, "_open_link_dialog", lambda address, **kw: opened.append((address, kw))
    )
    x, y = _label_center(win, "handle:X002")
    _press(win, x, y)
    assert win._link_drag is not None and win._link_drag["source"] == "X002"

    out_x, out_y = _center(win, "out:Y001")
    win._on_link_drag(SimpleNamespace(x=out_x, y=out_y))
    assert win._link_drag["target"] == "out:Y001"
    assert win._canvas.itemcget(win._canvas.find_withtag("drag")[-1], "arrow") == "first"

    _release(win, out_x, out_y)
    assert opened == [("X002", {"analog": False, "enable": "Y001"})]
    assert not win._canvas.find_withtag("drag")


def test_an_input_dragged_onto_an_input_or_itself_links_nothing(simulator, ready, monkeypatch):
    win = simulator(ready)
    opened: list = []
    monkeypatch.setattr(win, "_open_link_dialog", lambda address, **kw: opened.append(address))
    other = win._inputs["X001"]
    win._start_link_drag("X002")
    win._on_link_drag(SimpleNamespace(x=other["x"] + 100, y=other["cy"]))
    assert win._link_drag["target"] is None
    own = win._inputs["X002"]
    win._on_link_drag(SimpleNamespace(x=own["x"] + 100, y=own["cy"]))
    assert win._link_drag["target"] is None
    win._on_any_release(None)
    assert opened == []


def test_dragging_an_analog_input_onto_an_output_opens_the_link_dialog(
    simulator, ready, monkeypatch
):
    win = simulator(ready)
    opened: list = []
    monkeypatch.setattr(
        win, "_open_link_dialog", lambda address, **kw: opened.append((address, kw))
    )
    out = win._outputs["Y001"]
    win._start_link_drag("DF1")
    assert win._link_drag is not None
    win._on_link_drag(SimpleNamespace(x=out["x"] + 100, y=_center(win, "out:Y001")[1]))
    win._on_any_release(None)
    assert opened == [("DF1", {"analog": True, "enable": "Y001"})]


def test_pressing_an_outputs_row_off_its_label_starts_no_drag(simulator, ready):
    win = simulator(ready)
    win.geometry("1100x760")
    win.update()
    x, y = _center(win, win._outputs["Y001"]["led"])
    _press(win, x, y)
    assert win._link_drag is None
    _release(win, x, y)
    x, y = _label_center(win, "handle:Y001")
    _press(win, x, y)
    assert win._link_drag is not None and win._link_drag["source"] == "Y001"
    _release(win, x, y)


def test_a_redraw_mid_drag_drops_the_drag_and_the_crosshair(simulator, ready, monkeypatch):
    win = simulator(ready)
    win.geometry("1100x760")
    win.update()
    opened: list = []
    monkeypatch.setattr(win, "_open_link_dialog", lambda address, **kw: opened.append(address))
    x, y = _label_center(win, "handle:X002")
    _press(win, x, y)
    win._canvas.configure(cursor="crosshair")
    win._redraw()
    assert win._link_drag is None
    assert str(win._canvas.cget("cursor")) == ""
    _release(win, x, y)
    assert opened == []


def test_escape_cancels_a_drag_in_progress(simulator, ready, monkeypatch):
    win = simulator(ready)
    win.geometry("1100x760")
    win.update()
    opened: list = []
    monkeypatch.setattr(win, "_open_link_dialog", lambda address, **kw: opened.append(address))
    x, y = _label_center(win, "handle:X002")
    _press(win, x, y)
    out_x, out_y = _center(win, "out:Y001")
    win._on_link_drag(SimpleNamespace(x=out_x, y=out_y))
    assert win._canvas.find_withtag("drag")
    win._cancel_link_drag()
    assert win._link_drag is None
    assert not win._canvas.find_withtag("drag")
    assert str(win._canvas.cget("cursor")) == ""
    _release(win, out_x, out_y)
    assert opened == []


def test_clicking_an_input_switch_still_toggles_it(simulator, ready):
    win = simulator(ready)
    win.geometry("1100x760")
    win.update()
    x, y = _center(win, "sw:X001")
    _press(win, x, y)
    assert win._link_drag is None, "the switch's press is not a link drag"
    _release(win, x, y)
    assert ready.sim.switch_on("X001")


def test_a_momentary_input_is_pressed_by_its_switch_and_released_after(
    simulator, ready, monkeypatch
):
    win = simulator(ready)
    win.geometry("1100x760")
    ready.sim.set_momentary("X002", True)
    win.update()
    calls: list = []
    monkeypatch.setattr(ready.sim, "press_input", lambda a: calls.append(("press", a)))
    monkeypatch.setattr(ready.sim, "release_input", lambda a: calls.append(("release", a)))
    x, y = _center(win, "sw:X002")
    _press(win, x, y)
    _release(win, x, y)
    assert calls == [("press", "X002"), ("release", "X002")]


def test_dragging_from_a_momentary_input_row_leaves_it_released(simulator, ready, monkeypatch):
    win = simulator(ready)
    win.geometry("1100x760")
    ready.sim.set_momentary("X002", True)
    win.update()
    calls: list = []
    monkeypatch.setattr(ready.sim, "press_input", lambda a: calls.append(("press", a)))
    monkeypatch.setattr(ready.sim, "release_input", lambda a: calls.append(("release", a)))
    monkeypatch.setattr(ready.sim, "toggle_switch", lambda a: calls.append(("toggle", a)))
    monkeypatch.setattr(win, "_open_link_dialog", lambda address, **kw: None)
    x, y = _label_center(win, "handle:X002")
    _press(win, x, y)
    out_x, out_y = _center(win, "out:Y001")
    win._on_link_drag(SimpleNamespace(x=out_x, y=out_y))
    _release(win, out_x, out_y)
    assert calls == []
    assert win._held is None


# ----------------------------------------------------------------------
# Questions in the console, echo, countdowns
# ----------------------------------------------------------------------


def _labels_of(menu) -> list[str]:
    end = menu.index("end")
    return [
        menu.entrycget(i, "label")
        for i in range(0 if end is None else end + 1)
        if menu.type(i) not in ("separator", "tearoff")
    ]


def _popup_menu(win, monkeypatch, open_menu):
    """Capture the menu that *open_menu* builds, instead of posting it."""
    shown = []
    monkeypatch.setattr(tk.Menu, "tk_popup", lambda self, *_a: shown.append(self))
    open_menu()
    return shown[-1]


def test_output_menu_asks_why_in_the_popup_and_then_in_the_console(simulator, ready, monkeypatch):
    win = simulator(ready)
    event = SimpleNamespace(x_root=0, y_root=0)
    menu = _popup_menu(win, monkeypatch, lambda: win._output_menu(event, "Y001"))
    labels = _labels_of(menu)
    assert labels[:3] == ["Why?", "Show simplified logic", "How (experimental)"]

    win._toggle_console()  # hidden: asking shows it again
    asked = []
    monkeypatch.setattr(ready.sim, "ask_why", lambda address, _done, **_: asked.append(address))
    menu.invoke(0)
    assert asked == ["Y001"]
    assert not win._console_shown(), "the popup answers"

    win._why_popup._console_btn.invoke()
    assert win._console_shown()
    assert ">>> why Y001" in _output(win._console)
    assert win._console_history[-1] == "why Y001"

    # One command at a time: while it runs, the questions are greyed out.
    menu = _popup_menu(win, monkeypatch, lambda: win._input_menu(event, "X001"))
    assert str(menu.entrycget(0, "state")) == "disabled"


def test_how_to_turn_off_negates_the_tag(simulator, ready, monkeypatch):
    win = simulator(ready)
    event = SimpleNamespace(x_root=0, y_root=0)
    menu = _popup_menu(win, monkeypatch, lambda: win._output_menu(event, "Y001"))
    how = menu.nametowidget(menu.entrycget(2, "menu"))
    how.invoke(1)
    assert ">>> how ~Y001" in _output(win._console)


def test_panel_actions_echo_into_the_console(simulator, ready):
    win = simulator(ready)
    ready.sim.toggle_switch("X001")
    ready.scheduler.run_ready()  # the action worker posts the echo
    assert "# patch X001 true" in _output(win._console)
    ranges = win._console._output.tag_ranges("echo")
    assert ranges, "echo lines are styled apart from command output"


def test_link_chip_counts_down_while_the_delay_runs(simulator, ready):
    from clicknick.services.sim_state import BenchLink

    win = simulator(ready)
    ready.sim.link("X002", BenchLink("Y001", response=response(on_delay="2s")))
    _frame(ready)
    win._refresh_dynamic()
    info = win._inputs["X002"]
    assert win._canvas.itemcget(info["pill_text"], "text") == "Y001"

    ready.dap.frame(links_pending={"X002": 1240})
    ready.scheduler.run_ready()
    win._refresh_dynamic()
    assert win._canvas.itemcget(info["pill_text"], "text") == "1.2s"
    assert win._canvas.itemcget(info["pending"], "state") == "normal"


def test_hovering_a_wiring_entry_draws_its_wire(simulator, ready):
    from clicknick.services.sim_state import BenchLink

    win = simulator(ready)
    ready.sim.link("X002", BenchLink("Y001", response=response(on_delay="2s")))
    _frame(ready)
    win._populate_wiring_menu()
    [index] = list(win._wiring_entries)
    win._wiring_menu.activate(index)
    win._on_wiring_select()
    assert win._canvas.find_withtag("wire")
    win._wiring_menu.activate("none")
    win._on_wiring_select()
    assert not win._canvas.find_withtag("wire")


def test_toggling_the_console_brings_it_back_at_its_height(simulator, ready):
    win = simulator(ready)
    win.geometry("1100x760")
    win.update()
    paned = win._paned
    opened = paned.sashpos(0)

    for _ in range(2):  # not a sliver at the bottom, and not shrinking each time
        win._toggle_console()
        win.update()
        win._toggle_console()
        win.update()
        assert abs(paned.sashpos(0) - opened) <= 2

    paned.sashpos(0, opened - 100)  # dragged taller
    win.update()
    win._toggle_console()
    win.update()
    win._toggle_console()
    win.update()
    assert abs(paned.sashpos(0) - (opened - 100)) <= 2


def test_clicking_the_padlock_releases_the_force(simulator, ready):
    win = simulator(ready)
    win.geometry("1100x760")
    ready.sim.force("Y001", True)
    win._refresh_dynamic()
    win.update()
    c = win._canvas
    x0, y0, x1, y1 = c.bbox("badge:Y001")
    x, y = (x0 + x1) // 2, (y0 + y1) // 2
    c.event_generate("<Motion>", x=x, y=y)
    c.event_generate("<ButtonPress-1>", x=x, y=y)
    c.event_generate("<ButtonRelease-1>", x=x, y=y)
    win.update()
    assert "Y001" not in ready.sim.forces
    assert win._link_drag is None, "the click is not also the start of a link drag"


def test_labels_offer_a_tooltip_only_for_a_comment(simulator, ready):
    rows = {
        get_addr_key("X", 1): SimpleNamespace(nickname="Start_PB", comment=""),
        get_addr_key("X", 2): SimpleNamespace(nickname="Motor_Aux", comment="Aux contact on M1"),
    }
    store = SimpleNamespace(
        visible_state=rows, add_observer=lambda _cb: None, remove_observer=lambda _cb: None
    )
    win = simulator(ready, store)
    c = win._canvas

    def has_tooltip(text: str) -> bool:
        [item] = [i for i in c.find_all() if c.type(i) == "text" and c.itemcget(i, "text") == text]
        return bool(c.tag_bind(item, "<Enter>"))

    assert not has_tooltip("Start_PB"), "address and nickname are already on screen"
    assert has_tooltip("Motor_Aux")


def test_double_clicking_an_output_forces_it_the_other_way_then_releases(simulator, ready):
    win = simulator(ready)
    assert win._canvas.tag_bind("out:Y001", "<Double-Button-1>"), "on the LED and the name"
    ready.sim._values = {"Y001": False}
    win._flip_output("Y001")
    assert ready.sim.forces == {"Y001": True}
    assert "release" in win._output_hint("Y001")
    win._flip_output("Y001")
    assert ready.sim.forces == {}

    ready.sim._values = {"Y001": True}
    win._flip_output("Y001")
    assert ready.sim.forces == {"Y001": False}


def test_an_analog_input_gets_its_slider_once_the_simulation_gives_its_range(simulator, ready):
    win = simulator(ready)
    assert "scale" not in win._analog_in["DF1"]

    # The simulation's first frame carries the tag hints.
    ready.dap.tag_hints = {"DF1": {"min": 0.0, "max": 100.0, "rangeDefault": False}}
    ready.dap.frame(scan_id=1)
    ready.scheduler.run_ready()

    assert "scale" in win._analog_in["DF1"]


class _ObservedStore:
    def __init__(self, nickname: str) -> None:
        self.visible_state = {get_addr_key("X", 1): SimpleNamespace(nickname=nickname, comment="")}
        self.observers: list = []

    def add_observer(self, callback) -> None:
        self.observers.append(callback)

    def remove_observer(self, callback) -> None:
        self.observers.remove(callback)


def test_the_simulator_follows_the_address_data_the_app_holds_now(tk_root, monkeypatch, ready):
    from clicknick.views.console_panel import ConsolePanel
    from clicknick.views.simulator_window import SimulatorWindow

    monkeypatch.setattr(ConsolePanel, "_start_background", lambda _self, _t, *, name: None)
    first, second = _ObservedStore("Start_PB"), _ObservedStore("Old")
    current = [first]
    win = SimulatorWindow(
        tk_root,
        simulation=ready.sim,
        get_store=lambda: current[0],
        get_analysis=lambda: ready.analysis,
        open_dataview=lambda: None,
    )
    try:
        assert len(first.observers) == 1
        current[0] = second  # a CSV was loaded: the app holds another store
        win.after_cancel(win._tick_after_id)
        win._tick()

        assert first.observers == []
        assert len(second.observers) == 1
        second.visible_state[get_addr_key("X", 1)] = SimpleNamespace(nickname="Renamed", comment="")
        second.observers[0](second, {get_addr_key("X", 1)})
        texts = [
            win._canvas.itemcget(item, "text")
            for item in win._canvas.find_all()
            if win._canvas.type(item) == "text"
        ]
        assert "Renamed" in texts
    finally:
        win._on_close()
    assert second.observers == []


def _rebuilt(harness) -> None:
    from test_simulation_session import _rebuild

    from clicknick.simulation_session import WATCH_MS

    _rebuild(harness)
    harness.scheduler.fire(WATCH_MS)


def test_a_changed_program_is_offered_with_clicks_ways_of_writing_it(simulator, ready):
    win = simulator(ready)
    _rebuilt(ready)
    [labels] = [labels for text, labels in win._banner_key if "CLICK saved" in text]
    assert labels == ("Write",)

    ready.sim.set_switch_position("run")
    ready.dap.frame(mode="run", running=True)
    ready.scheduler.run_ready()
    [labels] = [labels for text, labels in win._banner_key if "CLICK saved" in text]
    assert labels == ("RUN Time Edit", "Stop and Write")

    [row] = [
        row
        for row in win._banner.winfo_children()
        if "CLICK saved" in str(row.winfo_children()[0].cget("text"))
    ]
    [button] = [
        b
        for b in row.winfo_children()
        if b.winfo_class() == "TButton" and b.cget("text") == "RUN Time Edit"
    ]
    button.invoke()
    ready.scheduler.run_ready()
    assert ("reload",) in ready.dap.calls
    assert not any("CLICK saved" in text for text, _labels in win._banner_key)
    assert len(ready.daps) == 1


def test_restart_starts_the_simulation_over(simulator, ready):
    win = simulator(ready)
    assert str(win._restart_btn.cget("state")) == "normal"
    win._restart_btn.invoke()
    ready.scheduler.run_ready()
    assert len(ready.daps) == 2
    assert ("terminate",) in ready.daps[0].calls

    ready.sim.turn_off()
    win._refresh_toolbar()
    assert str(win._restart_btn.cget("state")) == "disabled"


def test_the_console_refuses_replay_and_sends_nothing(simulator, ready):
    win = simulator(ready)
    sent: list[str] = []
    win._console._send = lambda command, **_kw: (sent.append(command), (True, ""))[1]

    for line in ("replay x.rec", "step 1; replay x.rec", "record x; replay x.rec"):
        win._console._submit_command_text(line)
    ready.scheduler.run_ready()

    assert _output(win._console).count("ClickNick cannot replay a recording.") == 3
    assert "run `uv run pytest` in the workspace folder" in _output(win._console)
    assert sent == []
    assert ready.sim.recording is None


@pytest.mark.parametrize(
    ("line", "commands"),
    [
        ('patch Sep ";"; step 1', ['patch Sep ";"', "step 1"]),
        ("step 5  # one; two", ["step 5"]),
        ('patch Msg "; reload"', ['patch Msg "; reload"']),
        ("step 1  # then; reload", ["step 1"]),
        ("# only a comment", []),
    ],
)
def test_the_console_splits_a_line_as_pyrung_does(simulator, ready, line, commands):
    """A `;` in quotes or in a comment starts no command, so no command there is refused."""
    win = simulator(ready)
    sent: list[str] = []
    win._console._send = lambda command, **_kw: (sent.append(command), (True, ""))[1]

    win._console._submit_command_text(line)
    ready.scheduler.run_ready()

    assert sent == commands
    assert "Send reload on its own" not in _output(win._console)


def _durable(harness) -> Path:
    """Pair *harness*'s project with a durable workspace, so the simulation can record."""
    workspace = harness.analysis.project_dir
    (workspace / "tests").mkdir(exist_ok=True)
    harness.workspace, harness.plc_name = workspace, "CasePacker"
    return workspace


def test_a_console_record_line_shows_on_the_record_button(simulator, ready):
    """The Console sends record lines to pyrung, and the Record button follows them."""
    _durable(ready)
    win = simulator(ready)
    sent: list[str] = []
    win._console._send = lambda command, **_kw: (sent.append(command), (True, ""))[1]
    assert win._record_btn.cget("text") == RECORD_LABEL

    win._console._submit_command_text("record fill_tank; step 1")
    ready.scheduler.run_ready()
    assert sent == ["record fill_tank", "step 1"]
    assert ready.sim.recording == "fill_tank"
    assert win._record_btn.cget("text") == STOP_RECORDING_LABEL

    win._console._submit_command_text("record stop")
    ready.scheduler.run_ready()
    assert ready.sim.recording is None
    assert win._record_btn.cget("text") == RECORD_LABEL


def _banner_texts(win) -> list[str]:
    return [text for text, _labels in win._banner_key]


def test_record_then_stop_saves_in_the_workspace_tests_folder(simulator, ready):
    workspace = _durable(ready)
    win = simulator(ready, open_workspace_setup=lambda: pytest.fail("no setup"))

    win._record_btn.invoke()
    ready.scheduler.run_ready()
    assert ready.dap.lines[-1] == "record recording"
    assert win._record_btn.cget("text") == STOP_RECORDING_LABEL

    win._record_btn.invoke()
    ready.scheduler.run_ready()

    saved = workspace / "tests" / "recording.rec"
    assert ready.dap.lines[-1] == f'record save "{saved}"'
    assert win._record_btn.cget("text") == RECORD_LABEL
    assert f"Recording stopped. Saved 'recording' (0 command(s)) to {saved}" in _banner_texts(win)


@pytest.mark.parametrize("plc_name", ["CasePacker", None])
def test_record_on_a_temporary_workspace_opens_workspace_setup(simulator, ready, plc_name):
    """Record opens Workspace setup and records nothing. The next click records.

    A saved project with no PLC name is on the temporary workspace too. Workspace setup asks
    for the name, and a save in CLICK would not give it one.
    """
    ready.plc_name = plc_name
    setups: list[str] = []
    win = simulator(ready, open_workspace_setup=lambda: setups.append("setup"))
    lines = list(ready.dap.lines)

    win._record_btn.invoke()
    ready.scheduler.run_ready()

    assert setups == ["setup"]
    assert ready.dap.lines == lines
    assert ready.sim.recording is None
    assert any("Click Record again" in text for text in _banner_texts(win))

    _durable(ready)  # the user made a workspace in Workspace setup
    win._record_btn.invoke()
    ready.scheduler.run_ready()
    assert setups == ["setup"]
    assert ready.dap.lines[-1] == "record recording"
    assert not any("Click Record again" in text for text in _banner_texts(win))


def test_record_on_a_project_that_click_never_saved_says_to_save_it(simulator, ready):
    ready.sim._get_project_ini = lambda: None  # CLICK never wrote Project.ini
    setups: list[str] = []
    win = simulator(ready, open_workspace_setup=lambda: setups.append("setup"))
    lines = list(ready.dap.lines)

    win._record_btn.invoke()
    ready.scheduler.run_ready()

    assert setups == []
    assert ready.dap.lines == lines
    assert "Save the project in CLICK first." in ready.messages("error")


@pytest.mark.parametrize(
    ("saved", "plc_name", "says"),
    [
        (False, None, "Save the project in CLICK first."),
        (True, None, "Set up a workspace"),
        (True, "CasePacker", "Set up a workspace"),
    ],
)
def test_the_console_refuses_a_recording_without_a_durable_workspace(
    simulator, ready, saved, plc_name, says
):
    if not saved:
        ready.sim._get_project_ini = lambda: None
    ready.plc_name = plc_name
    setups: list[str] = []
    win = simulator(ready, open_workspace_setup=lambda: setups.append("setup"))
    sent: list[str] = []
    win._console._send = lambda command, **_kw: (sent.append(command), (True, ""))[1]

    win._console._submit_command_text("step 1; record fill_tank")
    win._console._submit_command_text("record stop")
    ready.scheduler.run_ready()

    assert says in _output(win._console)
    assert sent == ["record stop"], "a stop goes to pyrung, which answers it"
    assert setups == []
    assert ready.sim.recording is None


def test_the_record_button_is_disabled_while_the_simulation_is_off(simulator, ready):
    win = simulator(ready)
    assert str(win._record_btn.cget("state")) == "normal"
    ready.sim.turn_off()
    win._refresh_toolbar()
    assert str(win._record_btn.cget("state")) == "disabled"


def test_a_console_reload_writes_the_program_and_autoreload_is_refused(simulator, ready):
    win = simulator(ready)
    _rebuilt(ready)
    sent: list[str] = []
    win._console._send = lambda command, **_kw: (sent.append(command), (True, ""))[1]

    win._console._submit_command_text("autoreload")
    assert "autoreload stays off" in _output(win._console)
    win._console._submit_command_text("reload; continue")
    assert "Send reload on its own." in _output(win._console)
    assert sent == [] and ("reload",) not in ready.dap.calls

    win._console._submit_command_text("reload")
    ready.scheduler.run_ready()
    assert ("reload",) in ready.dap.calls
    assert ready.sim.program_change is None
    assert sent == []


def test_the_console_waits_while_the_program_is_written(simulator, ready):
    from test_simulation_session import _record_unreadable

    win = simulator(ready)
    _rebuilt(ready)
    sent: list[str] = []
    win._console._send = lambda command, **_kw: (sent.append(command), (True, ""))[1]
    jobs: list = []
    ready.sim._run_serial = jobs.append

    win._console._submit_command_text("reload")
    assert ready.sim.writing
    win._refresh_toolbar()
    assert str(win._restart_btn.cget("state")) == "disabled"
    win._console._submit_command_text("force C1 1")
    assert "Send the command again when the write is done." in _output(win._console)
    assert sent == []

    while jobs:
        jobs.pop(0)()
    ready.scheduler.run_ready()
    assert not ready.sim.writing

    _rebuilt(ready)
    _record_unreadable(ready.analysis.project_dir, 4)
    win._console._submit_command_text("reload")
    assert "Cannot write the program: ClickNick cannot copy this rung" in _output(win._console)
    while jobs:
        jobs.pop(0)()
    assert ready.dap.calls.count(("reload",)) == 1


def test_closing_the_simulator_mid_command_does_not_hold_writes_back(simulator, ready):
    win = simulator(ready)
    _rebuilt(ready)
    started: list = []
    ready.sim._run_background = lambda target, _name: started.append(target)
    win._console._send = lambda command, **_kw: (True, f"{command}: done")

    win._console._submit_command_text("run 10s")
    assert win._console.busy
    assert ready.sim.program_change.actions == ()
    win._on_close()  # the command is still in flight

    started.pop()()
    ready.scheduler.run_ready()
    assert ready.sim.program_change.actions == ("write",)

    again = simulator(ready, turn_on=False)
    assert not again._console.busy
    again._console._submit_command_text("reload")
    ready.scheduler.run_ready()
    assert ("reload",) in ready.dap.calls
    assert "while a Console command runs" not in _output(again._console)


def test_a_reopened_console_shows_a_command_still_running_and_stops_it(simulator, ready):
    win = simulator(ready)
    _rebuilt(ready)
    started: list = []
    ready.sim._run_background = lambda target, _name: started.append(target)
    win._console._send = lambda command, **_kw: (True, "")
    win._console._submit_command_text("run 10m")
    win._on_close()

    again = simulator(ready, turn_on=False)
    console = again._console
    assert console.busy and ready.sim.console_busy
    assert console._send_btn.cget("text") == "Stop"
    note = "A Console command is still running. You can write the program once it ends."
    assert note in ready.sim.program_change.text
    assert any(note in text for text, _labels in again._banner_key)

    sent: list[str] = []
    console._send = lambda command, **_kw: (sent.append(command), (True, ""))[1]
    console._start_background = lambda target, *, name: target()
    console._send_btn.invoke()
    assert sent == ["stop"]

    started.pop()()  # pyrung ends the command it was asked to stop
    ready.scheduler.run_ready()
    assert not console.busy
    assert console._send_btn.cget("text") == "Send"
    assert note not in ready.sim.program_change.text
    assert ready.sim.program_change.actions == ("write",)


_RANGE_PROGRAM = """\
import warnings
warnings.simplefilter("ignore")
from pyrung import PLC, Program, rung, out, pack_bits, system
from pyrung.click import ClickBlocks, TagMap
x, y, c, t, ct, sc, ds, dd, dh, df, xd, yd, xd0u, yd0u, td, ctd, sd, txt = ClickBlocks()
DS1 = ds[1]
X001 = x[1]
Y001 = y[1]
mapping = TagMap({})
with Program(strict=False) as logic:
    with rung(X001):
        out(Y001)
    with rung(system.sys.always_on):
        pack_bits(x.select(3, 10), DS1)
runner = PLC(logic, dt=0.010)
"""


def test_a_slot_that_a_range_reaches_works_on_pyrung_and_its_link_runs(
    simulator, tmp_path, tk_root, monkeypatch, request
):
    """X005 is in ``pack_bits(X003..X010, DS1)``. pyrung reaches it, but no rung names it."""
    from clicknick.services.sim_state import BenchLink

    dap_class = request.getfixturevalue("pyrung_dap_fixture")
    project = tmp_path / "project"
    project.mkdir()
    harness = Harness(tmp_path, _ready_analysis(project, used=("X001", "Y001", "DS1")))
    # The code that ClickNick generates for the rung, with the range as a select().
    (project / "run.py").write_text(_RANGE_PROGRAM, encoding="utf-8")

    def factory(**callbacks):
        dap = dap_class(**callbacks)
        harness.daps.append(dap)
        return dap

    harness.sim._dap_factory = factory
    win = simulator(harness)
    errors: list[str] = []
    monkeypatch.setattr(win, "_show_action_error", errors.append)
    sim, dap = harness.sim, harness.dap
    dap.frame()
    harness.scheduler.run_ready()
    sim.set_switch_position("run")
    harness.scheduler.run_ready()

    # The switch on X005 moves DS1 (bit 2), and Force ON on X006 sets bit 3.
    win._on_switch_press("X005")
    win._on_switch_release("X005")
    harness.scheduler.run_ready()
    dap.scan(1)
    assert dap.tag("DS1") == 4
    menu = tk.Menu(tk_root, tearoff=0)
    win._add_force_items(menu, "X006", (True, False))
    menu.invoke("Force ON")
    harness.scheduler.run_ready()
    dap.scan(2)
    assert dap.tag("DS1") == 12
    assert sim.forces == {"X006": True}

    # pyrung reaches X005 through the range, so a link on it runs and does not wait.
    sim.link("X005", BenchLink("Y001", response=response(on_delay="1s")), on_error=errors.append)
    harness.scheduler.run_ready()
    dap.frame()
    harness.scheduler.run_ready()
    assert dap.bench_links() == {"X005": "Y001"}
    assert sim.waiting_links == {}
    assert sim.driving_link("X005") is not None
    assert errors == []
    assert harness.messages("error") == ""
    assert "waiting" not in win._switch_text("X005")


def test_the_toolbar_clock_opens_a_dialog_that_sets_it(simulator, ready, monkeypatch):
    from clicknick.simulation_session import SimulationSession
    from clicknick.views.set_clock_dialog import SetClockDialog

    win = simulator(ready)
    assert not win._clock_btn.winfo_manager(), "the program does not use the clock"

    shown = datetime(2026, 12, 31, 12, 30, 5)
    monkeypatch.setattr(SimulationSession, "clock", property(lambda _self: shown))
    win._refresh_toolbar()
    assert win._clock_btn.winfo_manager()
    assert win._clock_btn.cget("text") == "2026-12-31 12:30:05"

    sent = []
    monkeypatch.setattr(ready.sim, "set_clock", sent.append)
    win._clock_btn.invoke()
    (dialog,) = [w for w in win.winfo_children() if isinstance(w, SetClockDialog)]
    assert (dialog._date_var.get(), dialog._time_var.get()) == ("2026-12-31", "12:30:05")
    dialog._time_var.set("25:00")
    dialog.set_clock()
    assert dialog.winfo_exists() and "such as 17:59:50" in dialog._error_var.get()
    assert sent == []
    dialog._time_var.set("17:59")
    dialog.set_clock()
    assert sent == [datetime(2026, 12, 31, 17, 59)]
    assert not dialog.winfo_exists()


def test_enter_on_a_button_of_the_clock_dialog_presses_that_button(simulator, ready):
    from clicknick.views.set_clock_dialog import SetClockDialog

    win = simulator(ready)
    sent = []

    def press(text):
        dialog = SetClockDialog(win._clock_btn, clock=datetime(2026, 1, 2), on_set=sent.append)
        widgets = [w for frame in dialog.winfo_children() for w in frame.winfo_children()]
        (button,) = [w for w in widgets if w.winfo_class() == "TButton" and w["text"] == text]
        dialog._on_return(SimpleNamespace(widget=button))
        return dialog

    assert not press("Cancel").winfo_exists()
    dialog = press("Use computer's time")
    assert dialog.winfo_exists() and dialog._date_var.get() != "2026-01-02"
    assert sent == []
    dialog._on_return(SimpleNamespace(widget=dialog._time_entry))
    assert len(sent) == 1


@pytest.mark.parametrize("date", ["2026-02-30", "", "9999-01-01", "31.12.2026"])
def test_the_clock_dialog_refuses_a_date_that_pyrung_refuses(date):
    from clicknick.views.set_clock_dialog import parse_clock

    with pytest.raises(ValueError):
        parse_clock(date, "12:00")
