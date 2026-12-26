"""UiInbox and TkGarbageCollector: what other threads leave for the Tk thread to do."""

from __future__ import annotations

import gc
import threading

import pytest
from pyclickplc import ModbusService

from clicknick.utils.scheduling import GC_INTERVAL_MS, TkGarbageCollector, UiInbox


class _Clock:
    """Keeps after() jobs until the test runs them. Raises once *gone* is set, as Tk does."""

    def __init__(self) -> None:
        self.jobs: dict[int, tuple[int, object]] = {}
        self._next = 0
        self.gone = False
        self.cancelled: list[int] = []

    def after(self, ms, func):
        if self.gone:
            raise RuntimeError("main thread is not in main loop")
        self._next += 1
        self.jobs[self._next] = (ms, func)
        return self._next

    def after_cancel(self, job_id) -> None:
        self.cancelled.append(job_id)
        self.jobs.pop(job_id, None)

    def tick(self) -> int:
        """Run the due jobs, as Tk's loop does. Return what the pumps ran."""
        jobs, self.jobs = self.jobs, {}
        return sum(func() for _ms, func in jobs.values())


def test_a_post_from_another_thread_runs_at_the_next_pump_in_order() -> None:
    clock = _Clock()
    inbox = UiInbox(clock, 15)
    assert [ms for ms, _f in clock.jobs.values()] == [15]
    ran: list[int] = []

    workers = [
        threading.Thread(target=inbox.post, args=(lambda n=n: ran.append(n),)) for n in range(3)
    ]
    for worker in workers:
        worker.start()
        worker.join()

    # Posting called no Tk: the only job is still the pump.
    assert len(clock.jobs) == 1
    assert ran == []
    assert clock.tick() == 3
    assert ran == [0, 1, 2]
    # The pump scheduled itself again.
    assert [ms for ms, _f in clock.jobs.values()] == [15]


def test_a_callback_that_raises_leaves_the_rest_for_the_next_pump() -> None:
    clock = _Clock()
    inbox = UiInbox(clock, 15)
    ran: list[str] = []

    def fails() -> None:
        raise ValueError("boom")

    inbox.post(fails)
    inbox.post(lambda: ran.append("after"))
    with pytest.raises(ValueError, match="boom"):
        clock.tick()
    assert ran == []
    assert clock.tick() == 1
    assert ran == ["after"]


def test_a_post_made_while_a_pump_runs_waits_for_the_next_pump() -> None:
    clock = _Clock()
    inbox = UiInbox(clock, 15)
    ran: list[str] = []
    inbox.post(lambda: (ran.append("first"), inbox.post(lambda: ran.append("second"))))

    assert clock.tick() == 1
    assert ran == ["first"]
    assert clock.tick() == 1
    assert ran == ["first", "second"]


def test_close_runs_what_was_posted_and_drops_later_posts() -> None:
    clock = _Clock()
    inbox = UiInbox(clock, 15)
    ran: list[str] = []
    assert inbox.post(lambda: ran.append("before"))

    inbox.close()

    assert ran == ["before"]
    assert clock.jobs == {}
    assert inbox.post(lambda: ran.append("after")) is False
    assert clock.tick() == 0
    assert ran == ["before"]


def test_close_without_run_pending_drops_what_was_posted() -> None:
    clock = _Clock()
    inbox = UiInbox(clock, 15)
    ran: list[str] = []
    inbox.post(lambda: ran.append("before"))

    inbox.close(run_pending=False)

    assert ran == []
    assert inbox.closed


def test_once_tk_is_gone_posts_are_dropped_and_nothing_blocks() -> None:
    clock = _Clock()
    inbox = UiInbox(clock, 15)
    ran: list[str] = []
    inbox.post(lambda: ran.append("last"))
    clock.gone = True

    # The pump runs what is queued, but cannot schedule itself again.
    assert clock.tick() == 1
    assert inbox.closed
    assert inbox.post(lambda: ran.append("dropped")) is False
    assert ran == ["last"]
    # Closing it again is harmless.
    inbox.close()


@pytest.fixture
def collector():
    """Return a collector on a _Clock, and the clock. Python's own collector is on again after."""
    gc.collect()
    clock = _Clock()
    made = TkGarbageCollector(clock)
    yield made, clock
    made.close()
    assert gc.isenabled()


def _make_garbage(deleted_on: list[threading.Thread]) -> None:
    """Leave an object in a reference cycle that notes the thread that deletes it."""

    class Leftover:
        def __del__(self) -> None:
            deleted_on.append(threading.current_thread())

    leftover = Leftover()
    leftover.me = leftover  # type: ignore[attr-defined]


def _make_many_objects() -> list[list[int]]:
    """Return more objects than the threshold at which Python's own collector runs."""
    return [[i] for i in range(gc.get_threshold()[0] * 3)]


def test_garbage_is_deleted_on_the_tk_thread_and_not_on_a_busy_one(collector) -> None:
    _made, clock = collector
    deleted_on: list[threading.Thread] = []
    _make_garbage(deleted_on)

    worker = threading.Thread(target=_make_many_objects)
    worker.start()
    worker.join()
    assert deleted_on == []

    kept = _make_many_objects()
    for _ms, tick in list(clock.jobs.values()):
        tick()
    assert kept
    assert deleted_on == [threading.current_thread()]


def test_a_quiet_tick_collects_nothing_and_schedules_the_next(collector, monkeypatch) -> None:
    made, clock = collector
    monkeypatch.setattr(gc, "get_count", lambda: (0, 0, 0))
    monkeypatch.setattr(gc, "collect", lambda _generation=2: pytest.fail("collected"))
    clock.jobs.clear()
    made.tick()
    assert [ms for ms, _tick in clock.jobs.values()] == [GC_INTERVAL_MS]
    monkeypatch.undo()


def test_older_objects_are_looked_at_less_often(collector, monkeypatch) -> None:
    made, _clock = collector
    generations: list[int] = []
    monkeypatch.setattr(gc, "get_count", lambda: (10**9, 0, 0))
    monkeypatch.setattr(gc, "collect", generations.append)
    for _ in range(200):
        made.tick()
    monkeypatch.undo()
    assert [generations.count(g) for g in (0, 1, 2)] == [180, 18, 2]


def test_a_modbus_call_on_the_tk_thread_does_not_hang_over_a_closed_window() -> None:
    """The Tk thread waits for the Modbus thread, while a closed window's variable is garbage."""
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk is not available: {exc}")
    root.withdraw()
    made = TkGarbageCollector(root)
    service = ModbusService()
    normal = service._set_poll_config_async
    collected_there: list[int] = []

    async def busy(*args, **kwargs):
        before = gc.get_stats()[0]["collections"]
        _make_many_objects()
        collected_there.append(gc.get_stats()[0]["collections"] - before)
        return await normal(*args, **kwargs)

    service._set_poll_config_async = busy  # type: ignore[method-assign]

    class Window:
        pass

    try:
        window = Window()
        window.me = window  # type: ignore[attr-defined]
        window.var = tk.StringVar(root, "text")  # type: ignore[attr-defined]
        del window
        service.set_poll_addresses(["X001"])
        assert collected_there == [0]
    finally:
        service.disconnect()
        made.close()
        root.destroy()
        gc.collect()
