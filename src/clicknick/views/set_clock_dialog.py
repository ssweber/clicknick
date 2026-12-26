"""Ask for the date and time that the simulated PLC's clock gets.

The Simulator opens this dialog from the clock on its toolbar. The dialog starts with the
clock's own date and time, so you can change only the part that you want to test. **Set**
passes the new date and time to the Simulator window, which sends it to the session.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from datetime import datetime
from tkinter import ttk

TITLE = "Set date and time"

_DATE_FORMAT = "%Y-%m-%d"
_TIME_FORMATS = ("%H:%M:%S", "%H:%M")
_NOTE = (
    "The clock stands still in STOP and runs on from here in RUN. "
    "A Restart sets it back to the computer's time, or to the time in your PLC data file."
)


def parse_clock(date: str, time: str) -> datetime:
    """Return the date and time that the texts *date* and *time* name.

    *time* may leave out the seconds, and they are then 0. Raise ValueError to say which text
    is wrong.
    """
    try:
        day = datetime.strptime(date.strip(), _DATE_FORMAT).date()
    except ValueError:
        raise ValueError("Type a date that exists, such as 2026-12-31.") from None
    if day.year == 9999:
        raise ValueError("The simulation cannot use the year 9999.")
    for form in _TIME_FORMATS:
        try:
            return datetime.combine(day, datetime.strptime(time.strip(), form).time())
        except ValueError:
            continue
    raise ValueError("Type a time from 00:00:00 to 23:59:59, such as 17:59:50.")


class SetClockDialog(tk.Toplevel):
    """Asks for a date and a time."""

    def __init__(
        self, button: tk.Widget, *, clock: datetime, on_set: Callable[[datetime], None]
    ) -> None:
        """Open the dialog under *button*, with *clock* in its boxes.

        Set passes the new date and time to *on_set*.
        """
        super().__init__(button.winfo_toplevel())
        self.title(TITLE)
        self.transient(button.winfo_toplevel())
        self.geometry(f"+{button.winfo_rootx()}+{button.winfo_rooty() + button.winfo_height() + 4}")
        self.resizable(False, False)
        self._on_set = on_set
        self._date_var = tk.StringVar(value=clock.date().isoformat())
        self._time_var = tk.StringVar(value=clock.strftime(_TIME_FORMATS[0]))
        self._error_var = tk.StringVar()

        body = ttk.Frame(self, padding=12)
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text="Date").grid(row=0, column=0, sticky="w", padx=(0, 12), pady=2)
        ttk.Entry(body, textvariable=self._date_var, width=14).grid(
            row=0, column=1, sticky="w", pady=2
        )
        ttk.Label(body, text="Time").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=2)
        self._time_entry = ttk.Entry(body, textvariable=self._time_var, width=14)
        self._time_entry.grid(row=1, column=1, sticky="w", pady=2)
        ttk.Label(body, text=_NOTE, foreground="gray", wraplength=300).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(8, 0)
        )
        self._error = ttk.Label(
            body, textvariable=self._error_var, foreground="#b00020", wraplength=300
        )
        self._error.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self._error.grid_remove()  # shown only with an error

        buttons = ttk.Frame(self, padding=(12, 0, 12, 12))
        buttons.pack(fill=tk.X)
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Set", command=self.set_clock, default="active").pack(
            side=tk.RIGHT, padx=(0, 6)
        )
        ttk.Button(buttons, text="Use computer's time", command=self.use_computer_time).pack(
            side=tk.LEFT, padx=(0, 24)
        )

        self.bind("<Return>", self._on_return)
        self.bind("<Escape>", lambda _e: self.destroy())
        self._time_entry.focus_set()
        self._time_entry.selection_range(0, tk.END)
        self.grab_set()

    def _on_return(self, event: tk.Event) -> None:
        """Press the button that has the focus, or Set from a box."""
        if isinstance(event.widget, ttk.Button):
            event.widget.invoke()
        else:
            self.set_clock()

    def use_computer_time(self) -> None:
        """Put the computer's date and time in the boxes."""
        now = datetime.now()
        self._date_var.set(now.date().isoformat())
        self._time_var.set(now.strftime(_TIME_FORMATS[0]))
        self._show_error("")

    def _show_error(self, text: str) -> None:
        self._error_var.set(text)
        if text:
            self._error.grid()
        else:
            self._error.grid_remove()

    def set_clock(self) -> None:
        """Close the dialog and pass on the date and time, or say what is wrong with them."""
        try:
            when = parse_clock(self._date_var.get(), self._time_var.get())
        except ValueError as exc:
            self._show_error(str(exc))
            self.bell()
            return
        self.destroy()
        self._on_set(when)
