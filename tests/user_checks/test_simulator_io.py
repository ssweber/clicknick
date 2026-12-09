"""User checks of the Simulator's unassigned I/O: points that the program uses and no module provides."""

from __future__ import annotations

from pyrung import Bool, out, program, rung
from pyrung.click import ClickBlocks, TagMap

from . import sim_rig

make_rig = sim_rig.make_rig  # the fixture

#: The CPU alone (C0-11DD1E-D: X001-X008, Y001-Y006).
CPU_ONLY = "[SystemConfig]\nItem1=212\n"
#: The CPU and a C0-08ND3 (X101-X108) in Expansion 1.
WITH_EXPANSION_1 = "[SystemConfig]\nItem1=212\nItem2=8\n"
#: The CPU, and a C0-08ND3 in Expansion 1 and in Expansion 3. Expansion 2 is empty.
EXPANSIONS_1_AND_3 = "[SystemConfig]\nItem1=212\nItem2=8\nItem3=0\nItem4=8\n"

x, y, *_rest = ClickBlocks()


def _expansion_io():
    """Return a program that copies X101-X108 to Y101-Y108, and its TagMap."""
    ins = [Bool(f"In{n}") for n in range(1, 9)]
    outs = [Bool(f"Out{n}") for n in range(1, 9)]

    @program(strict=False)
    def copy_io():
        for source, target in zip(ins, outs, strict=True):
            with rung(source):
                out(target)

    entries = [tag.map_to(x[100 + n]) for n, tag in enumerate(ins, start=1)]
    entries += [tag.map_to(y[100 + n]) for n, tag in enumerate(outs, start=1)]
    return copy_io, TagMap(entries, include_system=False)


def _expansion_2_input():
    """Return a program that copies X201 to Y001, and its TagMap."""
    door = Bool("Door")
    lamp = Bool("Lamp")

    @program(strict=False)
    def lamp_follows_door():
        with rung(door):
            out(lamp)

    return lamp_follows_door, TagMap([door.map_to(x[201]), lamp.map_to(y[1])], include_system=False)


def _dashed_frames(win) -> list[tuple[float, float]]:
    """Return the left and right edge of each card frame on the panel that has a dashed edge.

    Only the frame of a card without a module is dashed, with a dash of 4 and a gap of 3.
    """
    canvas = win._canvas
    frames = []
    for item in canvas.find_all():
        if canvas.type(item) != "polygon" or canvas.itemcget(item, "dash") != "4 3":
            continue
        left, _top, right, _bottom = canvas.bbox(item)
        frames.append((left, right))
    return frames


def test_unassigned_io_has_a_dashed_card_and_its_switches_drive(make_rig, notices) -> None:
    """Program using X101-X108 and Y101-Y108 with no module -> one dashed 'Expansion 1 - unassigned' card in order; switches drive, LEDs show; switch positions kept when a module is later configured."""
    program_, mapping = _expansion_io()
    rig = make_rig(program_, mapping, CPU_ONLY)

    notices.step("Open the Simulator for a project whose Project.ini has the CPU and no module")
    rig.start()
    assert [(c.key, c.installed) for c in rig.sim.layout.cards] == [
        ("cpu", True),
        ("expansion1", False),
    ]
    placeholder = rig.sim.layout.cards[1]
    assert placeholder.title == "Expansion 1 - unassigned"
    assert [t.address for t in placeholder.terminals if t.kind == "input"] == [
        f"X10{n}" for n in range(1, 9)
    ]
    assert [t.address for t in placeholder.terminals if t.kind == "output"] == [
        f"Y10{n}" for n in range(1, 9)
    ]
    # One card, drawn after the CPU card and with a dashed edge.
    titles = rig.card_titles()
    assert titles == ["CPU", "Expansion 1 - unassigned"]
    ((left, right),) = _dashed_frames(rig.win)
    assert left < rig.win._inputs["X101"]["x"] < right
    assert left < rig.win._outputs["Y101"]["x"] < right
    assert rig.win._inputs["X101"]["x"] > rig.win._inputs["X001"]["x"]

    notices.step("Move the CPU's switch to RUN, then switch X101 and X108 on")
    rig.click_mode("run")
    rig.wait(lambda: rig.sim.switch_position == "run" and rig.sim.mode == "run", "RUN")
    rig.click_switch("X101")
    rig.click_switch("X108")
    rig.wait(lambda: rig.value("Y101") is True and rig.value("Y108") is True, "Y101 and Y108")
    rig.wait(lambda: rig.panel("Y101")["lit"] and rig.panel("Y108")["lit"], "the LEDs")
    assert rig.panel("X101")["switch"] and rig.panel("X108")["switch"]
    assert not rig.panel("X102")["switch"]
    assert not rig.panel("Y102")["lit"]

    notices.step("Switch X101 off")
    rig.click_switch("X101")
    rig.wait(lambda: rig.value("Y101") is False, "Y101 off")
    rig.wait(lambda: not rig.panel("Y101")["lit"], "the LED off")
    assert rig.panel("Y108")["lit"]
    rig.click_switch("X101")
    rig.wait(lambda: rig.value("Y101") is True, "Y101 on again")

    notices.step("Save in CLICK with a C0-08ND3 in Expansion 1")
    rig.save(project_ini=WITH_EXPANSION_1)
    rig.wait(
        lambda: (
            [(c.key, c.installed) for c in rig.sim.layout.cards]
            == [("cpu", True), ("expansion1", True), ("expansion1", False)]
        ),
        "the layout to follow Project.ini",
    )
    rig.wait(lambda: "Expansion 1" in rig.card_titles(), "the panel to draw the module")
    # The module owns the eight inputs. The outputs stay on a placeholder after it.
    assert rig.card_titles() == ["CPU", "Expansion 1", "Expansion 1 - unassigned"]
    assert rig.sim.switch_on("X101") and rig.sim.switch_on("X108")
    assert rig.panel("X101")["switch"] and rig.panel("X108")["switch"]
    assert not rig.panel("X102")["switch"]
    assert rig.value("Y101") is True and rig.value("Y108") is True
    assert rig.panel("Y101")["lit"]


def test_unassigned_input_sits_between_real_cards_and_its_switch_drives(make_rig, notices) -> None:
    """X201 only -> input placeholder between real cards; switches drive, LEDs show."""
    program_, mapping = _expansion_2_input()
    rig = make_rig(program_, mapping, EXPANSIONS_1_AND_3)

    notices.step("Open the Simulator for a project with modules in Expansion 1 and 3")
    rig.start()
    assert [(c.key, c.installed) for c in rig.sim.layout.cards] == [
        ("cpu", True),
        ("expansion1", True),
        ("expansion2", False),
        ("expansion3", True),
    ]
    assert rig.card_titles() == [
        "CPU",
        "Expansion 1",
        "Expansion 2 - unassigned",
        "Expansion 3",
    ]
    inputs = rig.win._inputs
    assert inputs["X101"]["x"] < inputs["X201"]["x"] < inputs["X301"]["x"]
    ((left, right),) = _dashed_frames(rig.win)
    assert left < inputs["X201"]["x"] < right
    placeholder = rig.sim.layout.cards[2]
    assert [t.address for t in placeholder.terminals] == ["X201"], "X201 only"

    notices.step("Move the CPU's switch to RUN, then switch X201 on")
    rig.click_mode("run")
    rig.wait(lambda: rig.sim.mode == "run", "RUN")
    assert not rig.panel("Y001")["lit"]
    rig.click_switch("X201")
    rig.wait(lambda: rig.value("Y001") is True, "Y001 on")
    rig.wait(lambda: rig.panel("Y001")["lit"], "the LED")
    assert rig.panel("X201")["switch"]

    notices.step("Switch X201 off")
    rig.click_switch("X201")
    rig.wait(lambda: rig.value("Y001") is False, "Y001 off")
    rig.wait(lambda: not rig.panel("Y001")["lit"], "the LED off")
