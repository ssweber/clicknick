"""User checks of the Simulator's Console pane."""

from __future__ import annotations

from pyrung import Bool, out, program, rung
from pyrung.click import ClickBlocks, TagMap

from . import sim_rig

make_rig = sim_rig.make_rig  # the fixture

CPU_ONLY = "[SystemConfig]\nItem1=212\n"


def _lamp_project() -> tuple:
    """Return a program and its TagMap: X001 turns Y001 on."""
    x, y, *_ = ClickBlocks()
    button = Bool("Button")
    lamp = Bool("Lamp")

    @program(strict=False)
    def lamp_follows_button():
        with rung(button):
            out(lamp)

    return lamp_follows_button, TagMap(
        [button.map_to(x[1]), lamp.map_to(y[1])], include_system=False
    )


def test_pop_out_works_after_closing_and_reopening_during_a_long_run(make_rig, notices) -> None:
    """Simulator: run 10m, close, reopen, Pop out works."""
    rig = make_rig(*_lamp_project(), CPU_ONLY)

    notices.step("Start the simulation and type run 10m in the Console")
    rig.start()
    console = rig.win._console
    assert console.run("run 10m")
    rig.wait(lambda: rig.sim.console_busy, "the command to run", 10)
    rig.settle(0.5)
    assert rig.win._console.running_here
    assert str(rig.win._console._pop_btn.cget("state")) == "disabled", "no Pop out in this window"
    notices.record("Console pane", "".join(text for text, _tag in rig.win._console_transcript))

    notices.step("Close the Simulator and open it again while the command runs")
    rig.reopen()
    console = rig.win._console
    assert rig.sim.console_busy, "closing the window does not end the command"
    assert console.busy and not console.running_here
    assert str(console._pop_btn.cget("state")) == "normal"

    notices.step("Click Pop out")
    console._pop_btn.invoke()
    rig.settle(0.3)
    assert rig.win._console_window is not None, "the Console is in its own window"
    popped = rig.win._console
    assert popped is not console
    assert popped.busy, "the popped-out Console still shows the command as running"

    notices.step("Click Stop in the popped-out Console")
    assert str(popped._send_btn.cget("text")) == "Stop"
    popped._send_btn.invoke()
    rig.wait(lambda: not rig.sim.console_busy, "the run to stop", 30)
    rig.settle(0.3)
    notices.record(
        "Console pane after Stop", "".join(text for text, _tag in rig.win._console_transcript)
    )

    notices.step("Click Dock")
    popped._pop_btn.invoke()
    rig.settle(0.3)
    assert rig.win._console_window is None
    assert rig.win._console_shown()
