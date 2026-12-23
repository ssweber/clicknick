"""Show a message of any length, with its summary and its button always on the screen."""

from __future__ import annotations

import re
import textwrap
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Literal

import win32api

# A message box does not scroll, so only a short text goes into one
_BOX_LINES = 18
_BOX_COLUMNS = 60
_NEAREST_MONITOR = 2
# A capital or a non-ASCII character can be twice as wide as a small letter
_WIDE_RE = re.compile(r"[A-Z]|[^\x00-\x7f]")

Area = tuple[int, int, int, int]


def fits_message_box(text: str) -> bool:
    """Return True if a message box can show *text* on a small screen."""
    wide = _WIDE_RE.sub("xx", text)
    lines = sum(len(textwrap.wrap(line, _BOX_COLUMNS)) or 1 for line in wide.splitlines())
    return lines <= _BOX_LINES


def work_area_at(x: int, y: int) -> Area:
    """Return the work area of the monitor that shows the point (*x*, *y*), without the taskbar."""
    monitor = win32api.MonitorFromPoint((x, y), _NEAREST_MONITOR)
    return win32api.GetMonitorInfo(monitor)["Work"]


def work_area(parent: tk.Misc) -> Area:
    """Return the edges of the screen that *parent* is on, without the taskbar."""
    monitor = win32api.MonitorFromWindow(parent.winfo_id(), _NEAREST_MONITOR)
    return win32api.GetMonitorInfo(monitor)["Work"]


class LongMessageWindow:
    """A window with a summary, text that scrolls and an OK button."""

    def __init__(
        self, parent: tk.Misc, title: str, summary: str, details: str, area: Area | None = None
    ) -> None:
        left, top, right, bottom = area or work_area(parent)
        self.window = tk.Toplevel(parent)
        self.window.title(title)
        if parent.winfo_viewable():
            # Windows hides a transient window of a hidden one
            self.window.transient(parent.winfo_toplevel())
        # Tk gives space in the order of these packs, so only the text shrinks
        self.button = ttk.Button(self.window, text="OK", command=self.window.destroy)
        self.button.pack(side=tk.BOTTOM, pady=10)
        self.summary = ttk.Label(self.window, text=summary, padding=10)
        self.summary.pack(fill=tk.X)
        frame = ttk.Frame(self.window)
        frame.pack(fill=tk.BOTH, expand=True, padx=10)
        self.text = tk.Text(frame, wrap=tk.WORD, width=80, height=24, font="TkDefaultFont")
        scrollbar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=self.text.yview)
        self.text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.text.insert(tk.END, details)
        self.text.configure(state=tk.DISABLED)

        # The title bar and the borders are outside this size
        self.window.update_idletasks()
        # Tk also limits a window to about the size of all screens together
        most_wide, most_high = self.window.maxsize()
        width = min(frame.winfo_reqwidth() + 20, (right - left) * 9 // 10, most_wide)
        self.summary.configure(wraplength=width - 40)
        self.window.update_idletasks()
        height = min(self.window.winfo_reqheight(), (bottom - top) * 8 // 10, most_high)
        x = left + (right - left - width) // 2
        y = top + (bottom - top - height) // 3
        self.window.geometry(f"{width}x{height}+{x}+{y}")
        for key in ("<Return>", "<KP_Enter>", "<Escape>"):
            self.window.bind(key, lambda _event: self.window.destroy())
        self.text.focus_set()

    def wait(self) -> None:
        """Return when the user closes the window. Other windows take no input until then."""
        window = self.window
        try:
            # Windows hides a transient window while its parent is minimised, so the window
            # would never become visible and could not take the grab.
            if window.wm_transient() and window.master.winfo_toplevel().state() == "iconic":
                window.transient("")
                window.deiconify()
            window.wait_visibility()
            window.grab_set()
            window.wait_window()
        except tk.TclError:
            # Tk raises this when the window is destroyed before it is visible
            if window.winfo_exists():
                raise


def show_message(
    parent: tk.Misc,
    title: str,
    summary: str,
    details: str,
    *,
    kind: Literal["info", "warning", "error"],
) -> None:
    """Show *summary* and *details*, and return when the user closes them.

    A short text opens a message box. A longer one opens a window that scrolls *details*.
    """
    text = f"{summary}\n\n{details}"
    if not fits_message_box(text):
        LongMessageWindow(parent, title, summary, details).wait()
    elif kind == "error":
        messagebox.showerror(title, text, parent=parent)
    elif kind == "warning":
        messagebox.showwarning(title, text, parent=parent)
    else:
        messagebox.showinfo(title, text, parent=parent)
