"""User checks of writing a changed program to the Simulator, and of what a write leaves running."""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from pyclickplc import write_plc_data
from pyclickplc.addresses import get_addr_key
from pyrung import Bool, Int, copy, out, program, rung
from pyrung.click import ClickBlocks, TagMap

from . import sim_rig

make_rig = sim_rig.make_rig  # the fixture

CPU_ONLY = "[SystemConfig]\nItem1=212\n"


def _values_project() -> SimpleNamespace:
    """Return two programs and their TagMap. X001 sets DS1 (retentive) and DS2 (not retentive).

    The first program sets DS2 to 6, and the second to 9.
    """
    x, y, c, t, ct, sc, ds, *_ = ClickBlocks()
    go = Bool("Go")
    keep = Int("Keep", retentive=True)
    scratch = Int("Scratch", retentive=False)

    @program(strict=False)
    def sets_6():
        with rung(go):
            copy(5, keep)
            copy(6, scratch)

    @program(strict=False)
    def sets_9():
        with rung(go):
            copy(5, keep)
            copy(9, scratch)

    mapping = TagMap(
        [go.map_to(x[1]), keep.map_to(ds[1]), scratch.map_to(ds[2])], include_system=False
    )
    return SimpleNamespace(first=sets_6, second=sets_9, mapping=mapping)


def test_a_write_in_stop_stays_in_stop_and_the_next_run_clears_non_retentive_values(
    make_rig, notices
) -> None:
    """Write in STOP -> stays in STOP; the next RUN clears non-retentive values."""
    project = _values_project()
    rig = make_rig(project.first, project.mapping, CPU_ONLY)
    rig.sim.watch(rig, ["DS1", "DS2"])

    notices.step("Start the simulation, move the CPU's switch to RUN and switch X001 on")
    rig.start()
    rig.click_mode("run")
    rig.wait(lambda: rig.sim.mode == "run", "RUN")
    rig.click_switch("X001")
    rig.wait(lambda: rig.value("DS1") == 5 and rig.value("DS2") == 6, "DS1 = 5 and DS2 = 6")

    notices.step("Switch X001 off and move the CPU's switch to STOP")
    rig.click_switch("X001")
    rig.click_mode("stop")
    rig.wait(lambda: rig.sim.mode == "stop", "STOP")
    rig.settle(0.5)
    assert (rig.value("DS1"), rig.value("DS2")) == (5, 6), "STOP keeps the values"

    notices.step("Save in CLICK with DS2 set to 9 and not 6")
    rig.save(program=project.second)
    text = rig.wait_for_offer("Write")
    assert "CLICK saved a new program" in text
    assert rig.banner_buttons().count("Write") == 1
    assert "RUN Time Edit" not in rig.banner_buttons(), "in STOP the only offer is Write"

    notices.step("Click Write")
    rig.write_program("Write")
    assert rig.sim.program_change is None
    assert rig.sim.switch_position == "stop"
    assert rig.sim.mode == "stop", "the write leaves the simulation in STOP"
    assert (rig.value("DS1"), rig.value("DS2")) == (5, 6), "a write in STOP keeps the values"

    notices.step("Move the CPU's switch to RUN")
    rig.click_mode("run")
    rig.wait(lambda: rig.sim.mode == "run", "RUN")
    rig.wait(lambda: rig.value("DS2") == 0, "DS2 cleared")
    assert rig.value("DS1") == 5, "the retentive value stays"


# ---------------------------------------------------------------------------
# A link that a comment declares: [link=Motor, on_delay=...]
# ---------------------------------------------------------------------------


def _one_link_project() -> tuple:
    """Return a program and its TagMap. Prox (X002) is linked to Motor (Y001) with a 12 s delay."""
    x, y, *_ = ClickBlocks()
    cmd = Bool("Cmd")
    motor = Bool("Motor")
    prox = Bool("Prox", comment="[link=Motor, on_delay=12s] Box at the end")
    lamp = Bool("Lamp")

    @program(strict=False)
    def lamp_follows_prox():
        with rung(cmd):
            out(motor)
        with rung(prox):
            out(lamp)

    mapping = TagMap(
        [cmd.map_to(x[1]), prox.map_to(x[2]), motor.map_to(y[1]), lamp.map_to(y[2])],
        include_system=False,
    )
    return lamp_follows_prox, mapping


#: A delay that started again after the write has more than this left. Each check waits until
#: every delay has less left before it saves.
HALFWAY_MS = 6000


def _countdown_below(rig, address: str, ms: int) -> bool:
    left = rig.sim.link_countdown(address)
    return left is not None and left < ms


def _run_with_the_link_timing(rig) -> int:
    """Start the simulation in RUN, switch X001 on and return the time that Prox's delay has left.

    Return once less than ``HALFWAY_MS`` is left of the 12 s delay.
    """
    rig.start()
    rig.click_mode("run")
    rig.wait(lambda: rig.sim.mode == "run", "RUN")
    assert [(link.feedback, link.enable) for link in rig.sim.links] == [("X002", "Y001")]
    rig.click_switch("X001")
    rig.wait(lambda: _countdown_below(rig, "X002", HALFWAY_MS), "half of the delay to pass", 20)
    left = rig.sim.link_countdown("X002")
    assert left is not None
    return left


def test_renaming_a_linked_nickname_keeps_its_timing(make_rig, notices) -> None:
    """A link saved in a comment: rename its nickname, save, write -> its timing carries on."""
    rig = make_rig(*_one_link_project(), CPU_ONLY)

    notices.step("Start the simulation in RUN and switch X001 on. Prox's link has a 12 s delay")
    before = _run_with_the_link_timing(rig)

    notices.step("Save in CLICK with the nickname of X002 renamed to ProxSensor")
    rig.save(address_edits={"X002": ("ProxSensor", None)})
    rig.wait_for_offer("RUN Time Edit", "Stop and Write")

    notices.step("Click RUN Time Edit")
    rig.write_program("RUN Time Edit")
    left = rig.sim.link_countdown("X002")
    assert left is not None, "the link still runs its delay"
    assert left <= before, f"the delay went on from {before} ms and did not start again ({left} ms)"
    assert [(link.feedback, link.source) for link in rig.sim.links] == [("X002", "project")]
    assert rig.sim.to_tag("X002") == "ProxSensor"
    assert rig.value("Y002") is not True, "the lamp is still waiting for the delay"
    rig.wait(lambda: rig.value("Y002") is True, "the lamp, when the delay ends", 30)


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "pyrung reads link= only from the comment of an address that has a nickname, so the "
        "link on X002 is dropped until ClickNick pins the pyrung release that fixes this."
    ),
)
def test_moving_only_a_linked_nickname_leaves_the_link_on_the_comments_address(
    make_rig, notices
) -> None:
    """Move only the nickname (comment stays) -> the link stays on the comment's address."""
    rig = make_rig(*_one_link_project(), CPU_ONLY)

    notices.step("Start the simulation in RUN and switch X001 on. Prox's link has a 12 s delay")
    _run_with_the_link_timing(rig)

    notices.step("Save in CLICK with Prox moved from X002 to X005. X002 keeps its comment")
    rig.save(address_edits={"X002": ("", None), "X005": ("Prox", "")})
    assert "[link=Motor, on_delay=12s]" in rig.project.rows()[get_addr_key("X", 2)].comment
    rig.wait_for_offer("RUN Time Edit", "Stop and Write")

    notices.step("Click RUN Time Edit")
    rig.write_program("RUN Time Edit")
    assert rig.sim.to_tag("X005") == "Prox"
    assert [(link.feedback, link.enable) for link in rig.sim.links] == [("X002", "Y001")], (
        "the link stays on X002, where its comment is"
    )
    assert rig.sim.link_countdown("X002") is not None, "the link on X002 still runs its delay"


NEAR_MS = 12000
FAR_MS = 20000


def _two_links_project() -> tuple:
    """Return a program and its TagMap with two links. Near (X002) waits 12 s, Far (X003) 20 s.

    X001 turns on Motor, which Near follows. X004 turns on Horn, which Far follows.
    """
    x, y, *_ = ClickBlocks()
    cmd = Bool("Cmd")
    horn_cmd = Bool("HornCmd")
    motor = Bool("Motor")
    horn = Bool("Horn")
    near = Bool("Near", comment="[link=Motor, on_delay=12s] Near sensor")
    far = Bool("Far", comment="[link=Horn, on_delay=20s] Far sensor")
    near_lamp = Bool("NearLamp")
    far_lamp = Bool("FarLamp")

    @program(strict=False)
    def two_timed_links():
        with rung(cmd):
            out(motor)
        with rung(horn_cmd):
            out(horn)
        with rung(near):
            out(near_lamp)
        with rung(far):
            out(far_lamp)

    mapping = TagMap(
        [
            cmd.map_to(x[1]),
            near.map_to(x[2]),
            far.map_to(x[3]),
            horn_cmd.map_to(x[4]),
            motor.map_to(y[1]),
            near_lamp.map_to(y[2]),
            horn.map_to(y[3]),
            far_lamp.map_to(y[4]),
        ],
        include_system=False,
    )
    return two_timed_links, mapping


def _run_with_two_links_of_different_ages(rig) -> SimpleNamespace:
    """Start in RUN and turn on Far's enable, then Near's enable 8 s later.

    Return once less than ``HALFWAY_MS`` is left of each delay. Near has then run about 6 s,
    and Far about 14 s. Return each delay's age in ms (``near``, ``far``) and the time of the
    reading (``at``, from ``time.monotonic``).
    """
    rig.start()
    rig.click_mode("run")
    rig.wait(lambda: rig.sim.mode == "run", "RUN")
    assert {(link.feedback, link.enable) for link in rig.sim.links} == {
        ("X002", "Y001"),
        ("X003", "Y003"),
    }
    rig.click_switch("X004")
    rig.wait(lambda: _countdown_below(rig, "X003", FAR_MS - 8000), "Far's delay to run 8 s", 20)
    rig.click_switch("X001")
    rig.wait(
        lambda: (
            _countdown_below(rig, "X002", HALFWAY_MS) and _countdown_below(rig, "X003", HALFWAY_MS)
        ),
        "half of each delay to pass",
        20,
    )
    at = time.monotonic()
    near, far = rig.sim.link_countdown("X002"), rig.sim.link_countdown("X003")
    assert near is not None and far is not None
    ages = SimpleNamespace(near=NEAR_MS - near, far=FAR_MS - far, at=at)
    assert ages.far - ages.near > 6000, f"the two delays have different ages: {ages}"
    return ages


def _assert_age(rig, address: str, delay_ms: int, age_before: int, at: float, who: str) -> None:
    """Assert that the delay on *address* went on from *age_before*, the age of *who*'s delay.

    The age may have grown by the time since *at*, and by half a second for the polls.
    """
    left = rig.sim.link_countdown(address)
    assert left is not None, f"the delay on {address} runs"
    age = delay_ms - left
    grown = (time.monotonic() - at) * 1000 + 500
    assert age_before - 500 <= age <= age_before + grown, (
        f"{address} shows a delay of age {age} ms. {who}'s delay had run {age_before} ms."
    )


def test_swapping_two_linked_nicknames_with_their_comments_keeps_each_ones_state(
    make_rig, notices
) -> None:
    """Swap two linked nicknames together with their comments -> each keeps its own state."""
    rig = make_rig(*_two_links_project(), CPU_ONLY)

    notices.step(
        "Start the simulation in RUN. Switch X004 on (Far, 20 s), and X001 (Near, 12 s) 8 s later"
    )
    ages = _run_with_two_links_of_different_ages(rig)

    notices.step("Save in CLICK with the nicknames and comments of X002 and X003 swapped")
    rows = rig.project.rows()
    a, b = rows[get_addr_key("X", 2)], rows[get_addr_key("X", 3)]
    rig.save(
        address_edits={
            "X002": (b.nickname, b.comment),
            "X003": (a.nickname, a.comment),
        }
    )
    rig.wait_for_offer("RUN Time Edit", "Stop and Write")

    notices.step("Click RUN Time Edit")
    rig.write_program("RUN Time Edit")
    assert rig.sim.to_tag("X002") == "Far" and rig.sim.to_tag("X003") == "Near"
    assert {(link.feedback, link.enable) for link in rig.sim.links} == {
        ("X002", "Y003"),
        ("X003", "Y001"),
    }
    # Both names declare a link in the new program, so the session plans no move and pyrung
    # carries each coil on by its name. Near's delay goes on at X003, and Far's at X002.
    _assert_age(rig, "X003", NEAR_MS, ages.near, ages.at, "Near")
    _assert_age(rig, "X002", FAR_MS, ages.far, ages.at, "Far")


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "plan_carry lets a declared link's coil follow its name whenever the new program "
        "links that name, but pyrung settles a coil whose enable changed, so both delays end "
        "at the write."
    ),
)
def test_swapping_only_the_nicknames_leaves_each_link_on_its_comments_address(
    make_rig, notices
) -> None:
    """Swap two linked nicknames and leave the comments -> each link stays on its comment's address."""
    rig = make_rig(*_two_links_project(), CPU_ONLY)

    notices.step(
        "Start the simulation in RUN. Switch X004 on (Far, 20 s), and X001 (Near, 12 s) 8 s later"
    )
    ages = _run_with_two_links_of_different_ages(rig)

    notices.step("Save in CLICK with the nicknames of X002 and X003 swapped. The comments stay")
    rows = rig.project.rows()
    a, b = rows[get_addr_key("X", 2)], rows[get_addr_key("X", 3)]
    rig.save(address_edits={"X002": (b.nickname, None), "X003": (a.nickname, None)})
    rig.wait_for_offer("RUN Time Edit", "Stop and Write")

    notices.step("Click RUN Time Edit")
    rig.write_program("RUN Time Edit")
    assert rig.sim.to_tag("X002") == "Far" and rig.sim.to_tag("X003") == "Near"
    # Each link stays on the address of its comment.
    assert {(link.feedback, link.enable) for link in rig.sim.links} == {
        ("X002", "Y001"),
        ("X003", "Y003"),
    }
    # Near's coil is on X003 and Far's on X002 by name, but the delays come from the comments,
    # which stayed. The roadmap does not say whether a delay's age follows the name or stays
    # on the address. Both ages, about 6 s and about 14 s, are below X003's 20 s delay. So
    # either way, the delay on X003 still runs after the write, with one of the two ages.
    left = rig.sim.link_countdown("X003")
    assert left is not None, (
        f"X003's 20 s delay ended at the write. Near's delay had run {ages.near} ms and Far's "
        f"{ages.far} ms. X002 is {rig.value('X002')}, X003 is {rig.value('X003')}."
    )
    age = FAR_MS - left
    grown = (time.monotonic() - ages.at) * 1000 + 500
    assert any(before - 500 <= age <= before + grown for before in (ages.near, ages.far)), (
        f"X003 shows a delay of age {age} ms. Near's had run {ages.near} ms, Far's {ages.far} ms."
    )


# ---------------------------------------------------------------------------
# A save of the PLC data file while a RUN Time Edit is in flight
# ---------------------------------------------------------------------------


def _write_data(path: Path, **inputs: bool) -> None:
    """Write a PLC data file that holds *inputs*, and make its modification time newer."""
    write_plc_data(path, {name: value for name, value in inputs.items()}, banks=["X"])
    stamp = time.time() + 10 * len(inputs) + 10
    os.utime(path, (stamp, stamp))


def test_saving_the_plc_data_file_during_a_run_time_edit_restarts_after_the_write(
    make_rig, notices, tmp_path
) -> None:
    """Save the PLC data file while a RUN Time Edit is in flight -> the simulation restarts from the data file right after "OK - the simulation runs the new program."."""
    project = _values_project()
    rig = make_rig(project.first, project.mapping, CPU_ONLY)
    data = tmp_path / "plc_data.csv"
    _write_data(data, X002=True)

    notices.step("Choose the PLC data file, start the simulation and move the CPU's switch to RUN")
    rig.sim.set_plc_data_path(data)
    rig.start()
    rig.click_mode("run")
    rig.wait(lambda: rig.sim.mode == "run", "RUN")
    assert rig.sim.switch_on("X002")

    notices.step("Save in CLICK with DS2 set to 9 and not 6, then click RUN Time Edit")
    rig.save(program=project.second)
    rig.wait_for_offer("RUN Time Edit", "Stop and Write")
    # pyrung answers a reload in a few hundredths of a second. Hold its answer back, so that the
    # write is still in flight when the next watch tick (every 2 s) looks at the data file.
    dap = rig.sim._dap
    console_now = dap.console

    def slow_reload(line, **kwargs):
        if line.startswith("reload"):
            time.sleep(5.0)
        return console_now(line, **kwargs)

    dap.console = slow_reload
    rig.press_banner_button("RUN Time Edit")
    rig.wait(lambda: rig.sim.writing, "the write to start", 5)

    notices.step("Save the PLC data file while the write is in flight")
    _write_data(data, X002=False, X003=True)
    rig.wait(
        lambda: any(e.startswith("The PLC data file changed") for e in rig.events),
        "the watch tick to see the file",
        10,
    )
    assert rig.sim.writing, "the file was saved while the write was in flight"

    notices.step("Wait for the write to end and the simulation to restart")
    ok = "OK - the simulation runs the new program."
    rig.wait(lambda: ok in rig.events, "the write's answer", 30)
    rig.wait(lambda: "status READY" in rig.events[rig.events.index(ok) :], "the restart", 60)
    seen = next(i for i, e in enumerate(rig.events) if e.startswith("The PLC data file changed"))
    assert "once the program is written" in rig.events[seen]
    assert seen < rig.events.index(ok), "the watch tick saw the file during the write"
    after = rig.events[rig.events.index(ok) + 1 :]
    assert after[:1] == ["status STARTING"], f"the simulation restarts right after: {after}"
    rig.settle(0.5)
    assert rig.sim.switch_on("X003") and not rig.sim.switch_on("X002"), "the new file's switches"
