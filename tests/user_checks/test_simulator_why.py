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
    rung,
    subroutine,
)
from pyrung.click import ClickBlocks, TagMap

from clicknick.ladder.drawing import CellLive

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

    def listen(asked, done):
        ask(asked, lambda answer: (done(answer), answers.append(answer)))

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

    notices.step("Right-click Y002 and choose Why is it OFF?")
    answer = _ask(rig, "Y002")
    assert answer.value == "OFF"
    assert all(r.rung is not None for r in answer.rungs)
    assert answer.rungs[0].live.cells[(0, 1)] == CellLive(False, {"DS5": "0", "DS3": "2"})

    notices.step("Close the Simulator")
    popup = rig.win._why_popup
    rig.win._on_close()
    assert popup.closed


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
    assert {r.title for r in loop} >= {"Main Program, rung 2", "Main Program, rung 4"}

    notices.step("Ask about a timer behind a system bit")
    timer = _ask(rig, "T1").rungs[0]
    assert timer.live.cells[(0, 1)] == CellLive(True), "pyrung calls SC1 sys.always_on"

    notices.step("Ask about a coil in a subroutine")
    mixing = _ask(rig, "Y004").rungs
    assert [r.title for r in mixing] == ["Mixer, rung 1", "Main Program, rung 9"]

    notices.step("Force the coil OFF and ask again")
    _send(rig, "force Y003 false", "step")
    assert "Y003 Hot is forced OFF. A rung cannot change it." in _ask(rig, "Y003").notes

    notices.step("Ask about an input. No rung writes it")
    answer = _ask(rig, "X001")
    assert answer.notes == ("No rung writes this address.",) and not answer.rungs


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
