"""UiInbox: other threads post callbacks, and the Tk thread runs them in order."""

from __future__ import annotations

import threading

import pytest

from clicknick.utils.scheduling import UiInbox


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
