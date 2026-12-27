"""User checks of the Simulator's Why popup, which draws the rungs that explain a value."""

from __future__ import annotations

from pyrung import (
    Bool,
    Counter,
    Int,
    Or,
    Real,
    Timer,
    branch,
    call,
    count_up,
    forloop,
    latch,
    math,
    on_delay,
    out,
    program,
    reset,
    rung,
    subroutine,
)
from pyrung.click import ClickBlocks, TagMap
from pyrung.live import send_command

from clicknick.ladder.drawing import CellLive
from clicknick.widgets.long_message import work_area
from clicknick.widgets.nickname_combobox import ComboboxTCLManager

from . import sim_rig

make_rig = sim_rig.make_rig  # the fixture


def _shapes_project() -> tuple:
    """Return a program whose rungs are hard to match to CLICK's grid, and its TagMap."""
    x, y, c, t, ct, sc, ds, _dd, _dh, df, _xd, _yd, _xd0u, _yd0u, td, ctd, _sd, _txt = ClickBlocks()
    go, clear = Bool("Go"), Bool("Clear")
    seen, early, late, hot, mixing = (Bool(n) for n in ("Seen", "Early", "Late", "Hot", "Mixing"))
    big = Bool("Big")
    level, total, temp = Int("Level"), Int("Total"), Real("Temp")
    count, delay = Counter("Count"), Timer("Delay")

    @program
    def shapes():
        with rung(go):
            with branch(~seen):
                out(early)
            with branch():
                latch(seen)
            with branch(~seen):
                out(late)
        with rung(go):
            with forloop(3):
                math(total + 1, total)
                with rung(~clear, total > 1):
                    latch(big)
        with rung(Or(level == 1, level == 2, level > 3), temp >= 1.5):
            out(hot)
        with rung(go):
            count_up(count, 5).reset(clear, ~hot)
        with rung(hot, sc[1]):
            on_delay(delay, 500)
        with rung():
            call("Mixer")
        with subroutine("Mixer"):
            with rung(go, level < 9):
                out(mixing)

    return shapes, TagMap(
        [
            go.map_to(x[1]), clear.map_to(x[2]), early.map_to(y[1]), late.map_to(y[2]),
            hot.map_to(y[3]), mixing.map_to(y[4]), seen.map_to(c[1]), big.map_to(c[2]),
            level.map_to(ds[1]), total.map_to(ds[2]), temp.map_to(df[1]),
            count.Done.map_to(ct[1]), count.Acc.map_to(ctd[1]),
            delay.Done.map_to(t[1]), delay.Acc.map_to(td[1]),
        ],
        include_system=False,
    )  # fmt: skip


def _ask(rig, address: str):
    """Ask why, as the menu does. Return the answer once the popup has drawn it."""
    answers: list = []
    ask = rig.sim.ask_why

    def listen(asked, done, **changes):
        ask(asked, lambda answer: (done(answer), answers.append(answer)), **changes)

    rig.sim.ask_why = listen
    try:
        rig.win._ask_why(address)
        rig.wait(lambda: answers, f"the answer about {address}", 20)
    finally:
        del rig.sim.ask_why
    rig.settle(0.2)
    popup = rig.win._why_popup
    canvas = popup._canvas
    texts = [canvas.itemcget(i, "text") for i in canvas.find_all() if canvas.type(i) == "text"]
    rig.notices.record("Why popup", "\n".join([str(popup._heading.cget("text")), *texts]))
    assert not isinstance(answers[0], str), answers[0]
    return answers[0]


def _titles(rig) -> list[str]:
    """Return the title of each rung that the popup draws, from the top."""
    popup = rig.win._why_popup
    canvas = popup._canvas
    texts = [canvas.itemcget(i, "text") for i in canvas.find_all() if canvas.type(i) == "text"]
    titles = {rung.title for rung in popup._answer.rungs}
    return [text for text in texts if text in titles]


def _send(rig, *lines: str) -> None:
    for line in lines:
        rig.sim._dap.console(line)
    rig.settle(0.2)


def test_why_draws_the_rungs_of_the_conveyor(make_rig, notices) -> None:
    """Simulator: Why is it ON? draws the rungs that hold the motor on."""
    rig = make_rig()
    notices.step("Start the simulation, then turn on the inputs that start the motor")
    rig.start()
    _send(rig, "mode run", "patch X002 true X003 true X004 true X001 true", "step 3")

    notices.step("Right-click Y001 and choose Why is it ON?")
    answer = _ask(rig, "Y001")
    assert (answer.address, answer.nickname, answer.value) == ("Y001", "ConveyorMotor", "ON")
    assert [r.title for r in answer.rungs] == [f"Main Program, rung {n}" for n in (4, 1, 2, 3)]
    assert answer.rungs[1].live.cells == {
        (0, 0): CellLive(True), (0, 1): CellLive(True), (1, 1): CellLive(False),
    }  # fmt: skip
    assert _titles(rig) == ["Main Program, rung 4"], "only the rung that writes Y001"

    notices.step("Click Show 3 more rungs, then Hide 3 rungs")
    more = rig.win._why_popup._more_btn
    assert more.cget("text") == "Show 3 more rungs" and more.winfo_ismapped()
    more.invoke()
    rig.settle(0.2)
    assert _titles(rig) == [f"Main Program, rung {n}" for n in (4, 1, 2, 3)]
    more.invoke()
    assert _titles(rig) == ["Main Program, rung 4"]

    notices.step("Right-click Y002 and choose Why is it OFF?")
    answer = _ask(rig, "Y002")
    assert answer.value == "OFF"
    assert all(r.rung is not None for r in answer.rungs)
    assert answer.rungs[0].live.cells[(0, 1)] == CellLive(False, {"DS5": "0", "DS3": "2"})

    notices.step("Close the Simulator")
    popup = rig.win._why_popup
    rig.win._on_close()
    assert popup.closed


def _double_click(rig, address: str) -> None:
    """Double-click the first place in the popup's drawing that shows *address*."""
    popup = rig.win._why_popup
    canvas = popup._canvas
    spot = next(s for s in popup._spots if s.address == address)
    x = int((spot.x1 + spot.x2) / 2 - canvas.canvasx(0))
    y = int((spot.y1 + spot.y2) / 2 - canvas.canvasy(0))
    canvas.event_generate("<Motion>", x=x, y=y)
    assert canvas.find_withtag("hover"), "the contact under the pointer has a line around it"
    for name in ("<ButtonPress-1>", "<ButtonRelease-1>") * 2:
        canvas.event_generate(name, x=x, y=y)


def test_a_double_click_traces_a_value_and_back_returns(make_rig, notices) -> None:
    """Simulator: Why, double-click C1, then X001, then Back twice -> each answer as it was."""
    rig = make_rig()
    rig.start()
    _send(rig, "mode run", "patch X002 true X003 true X004 true X001 true", "step 3")
    # Open the popup where it does not fit: at the bottom right of the monitor.
    _left, _top, right, bottom = work_area(rig.win)
    rig.win.winfo_pointerx = lambda: right - 40
    rig.win.winfo_pointery = lambda: bottom - 40
    _ask(rig, "Y001")
    popup = rig.win._why_popup

    def heading() -> str:
        return str(popup._heading.cget("text")).split(" since scan ")[0]

    def back() -> tuple[str, bool]:
        return str(popup._back_btn.cget("text")), popup._back_btn.instate(["!disabled"])

    left, top, _right, _bottom = work_area(rig.win)
    assert left <= popup.winfo_rootx() and popup.winfo_rootx() + popup.winfo_width() <= right
    assert top <= popup.winfo_rooty() and popup.winfo_rooty() + popup.winfo_height() <= bottom
    assert back()[1] is False
    assert not any(s.address == "Y001" for s in popup._spots), "it already shows Y001"

    notices.step("Double-click the contact C1")
    _double_click(rig, "C1")
    rig.wait(lambda: heading() == "C1 Running is ON", "the answer about C1", 10)
    assert back()[0].endswith("Back to Y001 ConveyorMotor") and back()[1]

    notices.step("Double-click the contact X001. No rung writes it, so the trace ends there")
    _double_click(rig, "X001")
    rig.wait(lambda: heading().startswith("X001 StartBtn is"), "the answer about X001", 10)
    assert popup._spots == []
    old = popup._answer.scan

    notices.step("Press StopBtn, scan on, click Back and double-click X001 -> still the old scan")
    popup._back_btn.invoke()
    assert heading() == "C1 Running is ON"
    _send(rig, "patch X001 false X002 false", "step 5")
    _double_click(rig, "X001")
    rig.wait(lambda: heading() == "X001 StartBtn is ON", "X001 as it was in the old scan", 10)
    assert popup._scan.cget("text") == f"scan {old}"

    notices.step("Click Back twice. The answers are the ones from before the scans")
    popup._back_btn.invoke()
    assert heading() == "C1 Running is ON"
    assert popup._scan.cget("text") == f"scan {old}"
    popup._back_btn.invoke()
    assert heading() == "Y001 ConveyorMotor is ON"
    assert back()[1] is False

    notices.step("Go to STOP and to RUN, then double-click C1. The old scan is gone")
    _send(rig, "mode stop", "mode run", f"step {old + 5}")
    _double_click(rig, "C1")
    rig.wait(lambda: not popup._asking, "the refusal", 10)
    assert f"can no longer show scan {old}" in popup._canvas.itemcget("all", "text")
    assert back()[1], "Back still returns to the old answer"
    popup._back_btn.invoke()
    _send(rig, "patch X002 true X003 true X004 true X001 true", "step 3")
    _ask(rig, "Y001")

    notices.step("A new question from the Simulator starts a new trace")
    _double_click(rig, "C1")
    rig.wait(lambda: heading() == "C1 Running is ON", "the answer about C1", 10)
    _ask(rig, "Y002")
    assert back()[1] is False


def test_why_matches_contacts_loops_pins_and_subroutines(make_rig, notices) -> None:
    """Simulator: Why finds the CLICK rung and the contact in every kind of rung."""
    rig = make_rig(*_shapes_project())
    rig.start()
    _send(rig, "mode run", "patch X001 true DS1 2 DF1 2.5", "step")

    notices.step("Ask about two branches with the same contact. A coil between them changes it")
    early = _ask(rig, "Y001").rungs[0]
    late = _ask(rig, "Y002").rungs[0]
    assert early.live.cells == {(0, 0): CellLive(True), (0, 1): CellLive(True)}
    assert late.live.cells[(0, 0)] == CellLive(True)
    assert CellLive(False) in late.live.cells.values()
    assert (0, 1) not in late.live.cells, "the first branch is not part of this answer"

    notices.step("Ask about a coil with compares in parallel")
    hot = _ask(rig, "Y003").rungs[0]
    assert hot.title == "Main Program, rung 6", "CLICK counts the For, its two rungs and the Next"
    assert hot.live.cells == {
        (0, 0): CellLive(False, {"DS1": "2"}), (1, 0): CellLive(True, {"DS1": "2"}),
        (2, 0): CellLive(False, {"DS1": "2"}), (0, 1): CellLive(True, {"DF1": "2.5"}),
    }  # fmt: skip

    notices.step("Ask about a counter. Its reset row has contacts of its own")
    count = _ask(rig, "CT1").rungs[0]
    assert [cell.on for cell in count.live.cells.values()] == [True, False, False]
    assert count.live.values == {0: {"CTD1": "1"}}

    notices.step("Ask about a rung in a For loop")
    loop = _ask(rig, "C2").rungs
    by_title = {r.title: r for r in loop}
    assert set(by_title) == {f"Main Program, rung {n}" for n in (2, 3, 4)}
    assert not any(line.startswith("math") for r in loop for line in r.lines)
    assert by_title["Main Program, rung 3"].live.rows == {0: True}
    assert by_title["Main Program, rung 4"].live.cells == {
        (0, 0): CellLive(True), (0, 1): CellLive(True, {"DS2": "3"}),
    }  # fmt: skip

    notices.step("Ask about a timer behind a system bit")
    timer = _ask(rig, "T1").rungs[0]
    assert timer.live.cells[(0, 1)] == CellLive(True), "pyrung calls SC1 sys.always_on"

    notices.step("Ask about a coil in a subroutine")
    mixing = _ask(rig, "Y004").rungs
    assert [r.title for r in mixing] == ["Mixer, rung 1", "Main Program, rung 9"]
    assert _titles(rig) == ["Mixer, rung 1"]

    notices.step("Force the coil OFF and ask again")
    _send(rig, "force Y003 false", "step")
    assert "Y003 Hot is forced OFF. A rung cannot change it." in _ask(rig, "Y003").notes

    notices.step("Ask about an input. No rung writes it")
    answer = _ask(rig, "X001")
    assert answer.notes == ("X001 is an input, and no rung writes it. The trace ends here.",)
    assert not answer.rungs


def test_why_shows_the_call_of_a_subroutine_that_did_not_run(make_rig, notices) -> None:
    """Simulator: Why on a coil in a subroutine that nothing called -> its rung and the Call."""
    x, y, c, *_ = ClickBlocks()
    go, auto, ready, lamp = Bool("Go"), Bool("Auto"), Bool("Ready"), Bool("Lamp")

    @program
    def calls():
        with rung(ready):
            out(auto)
        with rung(auto):
            call("Lights")
        with subroutine("Lights"):
            with rung(go):
                out(lamp)

    mapping = TagMap(
        [go.map_to(x[1]), ready.map_to(x[2]), auto.map_to(c[1]), lamp.map_to(y[1])],
        include_system=False,
    )
    rig = make_rig(calls, mapping)
    rig.start()
    _send(rig, "mode run", "patch X001 true", "step")

    notices.step("Ask about Y001. Its rung is in Lights, and the contact of the Call is off")
    _ask(rig, "Y001")
    assert _titles(rig) == [
        "Lights, rung 1: the scan did not reach this rung", "Main Program, rung 2",
    ]  # fmt: skip
    assert rig.win._why_popup._more_btn.cget("text") == "Show 1 more rung"

    notices.step("Turn X002 on, so that the scan calls Lights, and ask again")
    _send(rig, "patch X002 true", "step")
    _ask(rig, "Y001")
    assert _titles(rig) == ["Lights, rung 1"]


def test_why_goes_to_the_scan_that_latched_a_bit(make_rig, notices) -> None:
    """Simulator: latch a bit, let go of the button, Why, Show scan -> the rung that set it, with power."""
    x, _y, c, *_ = ClickBlocks()
    start, stop, run = Bool("Start"), Bool("Stop"), Bool("Run")

    @program
    def latched():
        with rung(start):
            latch(run)
        with rung(stop):
            reset(run)

    mapping = TagMap(
        [start.map_to(x[1]), stop.map_to(x[2]), run.map_to(c[1])], include_system=False
    )
    rig = make_rig(latched, mapping)
    rig.start()
    _send(rig, "mode run", "step 3", "patch X001 true", "step", "patch X001 false", "step 20")

    notices.step("Ask about C1. Neither of its rungs has power now")
    answer = _ask(rig, "C1")
    popup = rig.win._why_popup
    assert answer.since is not None and answer.scan == answer.since + 20
    assert [r.live.cells[(0, 0)] for r in answer.rungs] == [CellLive(False), CellLive(False)]
    assert popup._heading.cget("text") == f"C1 Run is ON since scan {answer.since}"

    notices.step("Click Show scan. The first rung had power then")
    popup._since_btn.invoke()
    rig.wait(lambda: popup._scan.cget("text") == f"scan {answer.since}", "the old scan", 10)
    assert popup._answer.rungs[0].live.cells == {(0, 0): CellLive(True)}
    assert popup._answer.rungs[0].live.rows == {0: True}
    rig.settle(0.2)
    assert not popup._since_btn.winfo_ismapped()

    notices.step("Click Back, then let the PLC reset the bit and ask again")
    popup._back_btn.invoke()
    assert popup._scan.cget("text") == f"scan {answer.scan}"
    _send(rig, "patch X002 true", "step", "patch X002 false", "step 5")
    off = _ask(rig, "C1")
    assert (off.value, off.since) == ("OFF", answer.scan + 1)

    notices.step("Ask about X002. The heading names the scan, and there is no rung to go to")
    assert _ask(rig, "X002").since is not None
    assert not popup._since_btn.winfo_ismapped()


def test_why_shows_text_when_click_saved_another_program(make_rig, notices) -> None:
    """Simulator: Why draws no rung of a program that the simulation does not run."""
    rig = make_rig(*_shapes_project())
    rig.start()
    _send(rig, "mode run", "patch X001 true", "step")

    notices.step("Save another program in CLICK, do not write it, and ask why")
    x, y, *_ = ClickBlocks()
    lamp, go = Bool("Lamp"), Bool("Go")

    @program
    def other():
        with rung(go):
            out(lamp)

    mapping = TagMap([go.map_to(x[1]), lamp.map_to(y[1])], include_system=False)
    rig.save(program=other, mapping=mapping)
    answer = _ask(rig, "Y001")
    assert all(r.rung is None and r.lines for r in answer.rungs)
    assert any("cannot draw" in note for note in answer.notes)


def test_why_after_a_write_or_a_reload_draws_no_rung_of_the_old_program(make_rig, notices) -> None:
    """Simulator: ask Why, swap two rungs, click Write and ask at once -> the new rung. Then reload from pyrung live -> text."""
    x, y, c, *_ = ClickBlocks()
    go, lamp, stop, spare = Bool("Go"), Bool("Lamp"), Bool("Stop"), Bool("Spare")

    @program
    def before():
        with rung(go):
            out(lamp)
        with rung(stop):
            out(spare)

    @program
    def after():
        with rung(stop):
            out(spare)
        with rung(go):
            out(lamp)

    mapping = TagMap(
        [go.map_to(x[1]), stop.map_to(x[2]), lamp.map_to(y[1]), spare.map_to(c[50])],
        include_system=False,
    )
    rig = make_rig(before, mapping)
    rig.start()
    _send(rig, "mode run", "patch X001 true", "step")
    assert _ask(rig, "Y001").rungs[0].title == "Main Program, rung 1"

    notices.step("Save in CLICK with the two rungs swapped, write the program and ask at once")
    rig.save(program=after)
    rig.wait_for_offer()
    answers: list = []
    rig.press_banner_button(rig.banner_buttons()[0])
    assert rig.sim.writing
    rig.sim.ask_why("Y001", answers.append)
    rig.wait(lambda: answers, "the answer")
    nearest = answers[0].rungs[0]
    assert nearest.title == "Main Program, rung 2"
    assert nearest.rung.instructions[0].operand == "Y001"
    assert nearest.live.cells == {(0, 0): CellLive(True)}

    notices.step("Edit src/plc, and reload as an agent on pyrung live does")
    source = rig.project.project_dir / "src" / "plc" / "main.py"
    text = source.read_text(encoding="utf-8")
    source.write_text("# An agent edited this file.\n\n\n" + text, encoding="utf-8")
    ok, text = send_command(rig.sim.session_name, "reload")
    assert ok, text
    rig.wait(lambda: rig.sim._dap.other_reloads == 1, "the reload's frame", 10)
    answer = _ask(rig, "Y001")
    assert answer.rungs and all(r.rung is None and r.lines for r in answer.rungs)


def test_the_why_button_asks_about_any_address(make_rig, notices, monkeypatch) -> None:
    """Simulator: Why..., type part of a nickname, pick it with Down and Enter -> its rungs."""
    # The dropdown sets up Tk once for each process, but each check has a Tk of its own.
    monkeypatch.setattr(ComboboxTCLManager, "_tcl_setup_done", False)
    rig = make_rig()
    rig.start()
    _send(rig, "mode run", "patch X002 true X003 true X004 true X001 true", "step 3")

    notices.step("Click Why... on the toolbar")
    rig.win._why_btn.invoke()
    popup = rig.win._why_popup
    entry = popup._entry
    popup.focus_force()
    entry.focus_force()
    rig.settle(0.3)

    def heading() -> str:
        return str(popup._heading.cget("text")).split(" since scan ")[0]

    def press(*keys: str) -> None:
        for key in keys:
            entry.event_generate(f"<KeyPress-{key}>")
            entry.event_generate(f"<KeyRelease-{key}>")
            rig.settle(0.1)

    notices.step("Type runn. The list offers Running")
    press("r", "u", "n", "n")
    assert entry.get() == "runn"
    assert entry._dropdown.is_dropdown_open()
    assert list(entry["values"]) == ["Running"]

    notices.step("Press Backspace. It edits the text, and it does not go back")
    press("BackSpace")
    assert entry.get() == "run"

    notices.step("Press Down and Enter. The popup answers about C1")
    press("Down")
    listbox = f"{entry._w}.popdown.f.l"
    entry.tk.call("event", "generate", listbox, "<KeyPress-Return>")
    rig.wait(lambda: heading() == "C1 Running is ON", "the answer about C1", 10)
    assert entry.get() == ""

    notices.step("Type an address of each other kind and press Enter")
    for typed, shown in (("ds5", "DS5 State is 0"), ("T1", "T1 DetTimer_Done is OFF")):
        entry.insert(0, typed)
        press("Return")
        rig.wait(lambda shown=shown: heading() == shown, f"the answer about {typed}", 10)
        assert popup._answer.rungs

    notices.step("Ask about an address that no rung uses")
    entry.insert(0, "C900")
    press("Return")
    rig.wait(lambda: heading() == "C900", "the answer about C900", 10)
    assert popup._answer.notes == ("No rung writes this address.",)

    notices.step("Type a name that does not exist. The answer on screen stays")
    entry.insert(0, "Bogus")
    press("Return")
    assert popup._hint.cget("text") == "No such nickname or address"
    assert heading() == "C900"
    notices.record("Why popup", str(popup._hint.cget("text")))
