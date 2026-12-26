"""Define the timer scheduling interface for pure-Python polling code, and the UI inbox.

Tk widgets satisfy this protocol, so the UI passes its root window in. Services and data
code depend only on these two methods, and never on tkinter.

No thread but Tk's may call Tk. A call from another thread waits until the Tk thread runs
its event loop. If the loop has stopped, as it does when ClickNick exits, the call can wait
forever. So a background thread hands its callback to a ``UiInbox``, and the Tk thread runs
it.

Python's garbage collector can also call Tk from another thread, because deleting a
``tkinter.Variable`` calls Tk. ``TkGarbageCollector`` keeps the collector on the Tk thread.
"""

from __future__ import annotations

import gc
import threading
import traceback
from collections import deque
from collections.abc import Callable
from typing import Any, Protocol


class Scheduler(Protocol):
    """Anything that can run a callback later and cancel it, such as a Tk widget."""

    def after(self, ms: int, func: Callable[[], object]) -> Any: ...

    def after_cancel(self, id: Any) -> None: ...


#: How often the Tk thread looks whether there is enough garbage to collect.
GC_INTERVAL_MS = 500


class TkGarbageCollector:
    """Runs Python's garbage collector on the Tk thread only.

    Python runs the collector on whichever thread creates the next object. A closed window
    leaves its ``tkinter.Variable`` objects behind as garbage, and deleting one calls Tk. On
    another thread, that call waits for the Tk thread. If the Tk thread is waiting for that
    thread, such as in a call to pyclickplc's ``ModbusService``, both wait forever.

    This turns the automatic collector off for the whole process. A timer on the Tk thread
    then collects when Python would have. Most collections look only at objects made since
    the last one. Every 10th also looks at those that survived one, and every 100th at all.
    """

    def __init__(self, scheduler: Scheduler, interval_ms: int = GC_INTERVAL_MS) -> None:
        self._scheduler = scheduler
        self._interval_ms = interval_ms
        self._collections = 0
        self._after_id: Any | None = None
        gc.disable()
        self._schedule()

    def tick(self) -> None:
        """Collect if enough objects were made since the last time. The timer calls this."""
        self._after_id = None
        self._schedule()
        if gc.get_count()[0] <= gc.get_threshold()[0]:
            return
        self._collections += 1
        if self._collections % 100 == 0:
            gc.collect(2)
        elif self._collections % 10 == 0:
            gc.collect(1)
        else:
            gc.collect(0)

    def close(self) -> None:
        """Stop the timer and turn Python's own collector on again.

        ClickNick does not call this when it exits. Threads can still run then, and Tk is gone.
        """
        if self._after_id is not None:
            try:
                self._scheduler.after_cancel(self._after_id)
            except Exception:
                pass  # Tk is gone, so the timer will not run again either.
            self._after_id = None
        gc.enable()

    def _schedule(self) -> None:
        self._after_id = self._scheduler.after(self._interval_ms, self.tick)


class UiInbox:
    """Runs callbacks that other threads post, on the Tk thread.

    :meth:`post` puts a callback on a queue and returns at once. It never calls Tk, so it
    never waits for the Tk thread. A pump on the Tk thread runs the queued callbacks in the
    order they were posted, every *interval_ms*. Create the inbox and close it on the Tk
    thread.
    """

    def __init__(self, scheduler: Scheduler, interval_ms: int) -> None:
        self._scheduler = scheduler
        self._interval_ms = interval_ms
        self._lock = threading.Lock()
        self._queue: deque[Callable[[], object]] = deque()
        self._closed = False
        self._after_id: Any | None = None
        self._schedule()

    @property
    def closed(self) -> bool:
        return self._closed

    def post(self, callback: Callable[[], object]) -> bool:
        """Queue *callback* to run on the Tk thread. Any thread may call this.

        Return False, and drop *callback*, once the inbox is closed.
        """
        with self._lock:
            if self._closed:
                return False
            self._queue.append(callback)
        return True

    def pump(self) -> int:
        """Run the callbacks that were queued when the pump started. Return how many ran.

        The Tk thread calls this every *interval_ms*. The next pump is scheduled first, so a
        callback that opens a modal dialog does not hold the later callbacks until the
        dialog closes. Tk's loop inside the dialog runs the next pump. If a callback raises,
        the exception goes to Tk, and the callbacks after it run at the next pump.
        """
        self._after_id = None
        self._schedule()
        with self._lock:
            due = len(self._queue)
        ran = 0
        for _ in range(due):
            with self._lock:
                if not self._queue:
                    break
                callback = self._queue.popleft()
            ran += 1
            callback()
        return ran

    def close(self, *, run_pending: bool = True) -> None:
        """Stop the pump. The Tk thread calls this. Posts after the close are dropped.

        With *run_pending*, the callbacks still queued run now, so that a thread that handed
        over a process or a result is never ignored. Without it, they are dropped, for a
        caller whose windows are about to go.
        """
        with self._lock:
            self._closed = True
            pending = list(self._queue)
            self._queue.clear()
        if self._after_id is not None:
            try:
                self._scheduler.after_cancel(self._after_id)
            except Exception:
                pass  # Tk is gone, so the pump will not run again either.
            self._after_id = None
        if not run_pending:
            return
        for callback in pending:
            try:
                callback()
            except Exception:
                traceback.print_exc()

    def _schedule(self) -> None:
        if self._closed:
            return
        try:
            self._after_id = self._scheduler.after(self._interval_ms, self.pump)
        except Exception:
            # Tk is gone, so no pump will run again. Drop the posts from now on.
            with self._lock:
                self._closed = True
