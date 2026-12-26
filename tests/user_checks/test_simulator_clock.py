"""User checks of the clock on the Simulator's toolbar, which sets the PLC's date and time."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from pyclickplc import write_plc_data
from pyrung import Bool, out, program, rung, system
from pyrung.click import ClickBlocks, TagMap

from clicknick.simulation_session import SimStatus
from clicknick.views.set_clock_dialog import SetClockDialog

from . import record_exit, sim_rig
from .test_simulator_record import _replays, _stop_and_save

make_rig = sim_rig.make_rig  # the fixture

#: The lamp is on in this hour only. No replay can run in it by accident.
HOUR = datetime(2031, 5, 6, 3)


def _clock_project() -> tuple:
    """Return a program and its TagMap: Y001 (Lamp) is on from 03:00 to 04:00 in the year 2031."""
    _x, y, *_ = ClickBlocks()
    lamp = Bool("Lamp")

    @program(strict=False)
    def lamp_at_three():
        with rung(system.rtc.year4 == HOUR.year, system.rtc.hour == HOUR.hour):
            out(lamp)

    return lamp_at_three, TagMap([lamp.map_to(y[1])])


def _shown(rig: sim_rig.Rig) -> str:
    """Return the text of the toolbar's clock, or "" while the toolbar does not show it."""
    button = rig.win._clock_btn
    return str(button.cget("text")) if button.winfo_manager() else ""


def _set_clock(rig: sim_rig.Rig, when: datetime) -> None:
    """Click the clock, type the date and time, and click Set."""
    rig.win._clock_btn.invoke()
    (dialog,) = [w for w in rig.win.winfo_children() if isinstance(w, SetClockDialog)]
    rig.settle(0.2)
    dialog._date_var.set(when.date().isoformat())
    dialog._time_var.set(when.strftime("%H:%M:%S"))
    dialog.set_clock()


def _lit(rig: sim_rig.Rig) -> bool:
    return bool(rig.panel("Y001")["lit"])


def test_a_time_set_in_stop_shows_at_once_and_turns_the_lamp_on_in_run(make_rig, notices) -> None:
    """Simulator: click the clock and set a time, in STOP and in RUN -> the lamp comes on at 03:00."""
    rig = make_rig(*_clock_project(), record_exit.CPU_ONLY)
    notices.step("Open the Simulator in STOP. The toolbar shows the computer's date")
    rig.start()
    rig.wait(lambda: _shown(rig) != "", "the clock")
    assert abs(datetime.fromisoformat(_shown(rig)) - datetime.now()) < timedelta(minutes=5)

    notices.step("Set 02:59:58 in STOP. The toolbar shows it, and it stands still")
    scan = rig.sim.scan_id
    _set_clock(rig, HOUR - timedelta(seconds=2))
    rig.wait(lambda: _shown(rig) == "2031-05-06 02:59:58", "the new time")
    rig.settle(1.2)
    assert _shown(rig) == "2031-05-06 02:59:58"
    assert rig.sim.scan_id == scan, "no scan ran"

    notices.step("Move the CPU's switch to RUN. The lamp comes on at 03:00")
    rig.click_mode("run")
    rig.wait(lambda: rig.sim.mode == "run", "RUN")
    assert not _lit(rig)
    rig.wait(lambda: _lit(rig), "the lamp", 10)
    assert _shown(rig) >= "2031-05-06 03:00:00"

    notices.step("Set 03:59:58 in RUN. The lamp goes off at 04:00")
    _set_clock(rig, HOUR + timedelta(minutes=59, seconds=58))
    rig.wait(lambda: _shown(rig).startswith("2031-05-06 03:59"), "the new time")
    assert _lit(rig)
    rig.wait(lambda: not _lit(rig), "the lamp to go off", 10)
    assert _shown(rig) >= "2031-05-06 04:00:00"


def test_a_recording_that_sets_the_clock_replays(make_rig, notices) -> None:
    """Simulator: Record, set the clock in RUN, Stop recording -> the replay ends with the lamp on."""
    rig = make_rig(*_clock_project(), record_exit.CPU_ONLY, durable=True)
    rig.start()
    rig.click_record()
    rig.wait(lambda: rig.sim.recording is not None, "the recording to start")
    rig.click_mode("run")
    rig.wait(lambda: rig.sim.mode == "run", "RUN")
    _set_clock(rig, HOUR - timedelta(seconds=1))
    rig.wait(lambda: _lit(rig), "the lamp", 10)
    rig.settle(0.3)
    path = _stop_and_save(rig, notices)
    assert "rtc 2031-05-06 02:59:59" in path.read_text(encoding="utf-8")
    _replays(rig, notices, path, "assert Lamp == true", "assert Lamp == false")


def test_the_toolbar_has_no_clock_for_a_program_that_does_not_use_it(make_rig) -> None:
    """Simulator: a program without SD19 to SD26 -> no clock on the toolbar."""
    rig = make_rig(*record_exit.lamp_project(), record_exit.CPU_ONLY)
    rig.start()
    rig.settle(0.5)
    assert _shown(rig) == ""


def _write_clock(path: Path, when: datetime) -> None:
    """Write a PLC data file that holds the date and time *when*."""
    values = (when.year, when.year % 100, when.month, when.day, when.isoweekday() % 7 + 1)
    values += (when.hour, when.minute, when.second)
    write_plc_data(path, {f"SD{19 + i}": value for i, value in enumerate(values)}, banks=["SD"])


def test_a_restart_sets_the_clock_back(make_rig, notices, tmp_path) -> None:
    """Simulator: set the clock, then Restart -> the computer's time, or the time in the PLC data file."""
    rig = make_rig(*_clock_project(), record_exit.CPU_ONLY)
    data = tmp_path / "plc_data.csv"
    _write_clock(data, HOUR)

    def set_another_time_and_restart() -> None:
        _set_clock(rig, datetime(2032, 1, 2, 12))
        rig.wait(lambda: _shown(rig) == "2032-01-02 12:00:00", "the new time")
        launches = rig.events.count("status STARTING")
        rig.win._restart_btn.invoke()
        rig.wait(lambda: rig.events.count("status STARTING") > launches, "the restart")
        rig.wait(lambda: rig.sim.status is SimStatus.READY, "the simulation to start", 90)

    notices.step("Set another time in STOP, then click Restart. The clock has the computer's time")
    rig.start()
    rig.wait(lambda: _shown(rig) != "", "the clock")
    set_another_time_and_restart()
    rig.wait(lambda: _shown(rig) not in ("", "2032-01-02 12:00:00"), "the computer's time")
    assert abs(datetime.fromisoformat(_shown(rig)) - datetime.now()) < timedelta(minutes=5)

    notices.step("Choose a PLC data file from 2031-05-06 03:00:00. The clock has the file's time")
    rig.sim.set_plc_data_path(data)
    rig.wait(lambda: _shown(rig) == "2031-05-06 03:00:00", "the file's time")
    rig.wait(lambda: rig.sim.status is SimStatus.READY, "the simulation to start", 90)

    notices.step("Set another time, then click Restart. The clock has the file's time again")
    set_another_time_and_restart()
    rig.wait(lambda: _shown(rig) == "2031-05-06 03:00:00", "the file's time")

    notices.step("Move the CPU's switch to RUN. The lamp comes on, because it is past 03:00")
    rig.click_mode("run")
    rig.wait(lambda: _lit(rig), "the lamp", 10)
