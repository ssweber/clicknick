"""The yellow notice of Review Changes, the keys that scroll its texts, and delayed layout."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import font as tkfont
from tkinter import ttk

_BACKGROUND = "#fff3cd"
_TEXT = "#664d03"
_FOCUS = "#0067b8"
_PAD_X, _PAD_Y = 8, 5
# Bits that are set in an event's state while a key is down
_SHIFT, _CONTROL, _ALT = 0x1, 0x4, 0x20000


class LayoutTimer:
    """Runs a layout once, soon after something asks for it.

    A layout calls ``update_idletasks``, which runs every idle callback. A layout must not run
    inside another one, so this is a timer. Only the event loop runs timers.
    """

    def __init__(self, widget: tk.Misc, layout: Callable[[], None]):
        self._widget = widget
        self._layout = layout
        self._pending = ""

    def start(self) -> None:
        if not self._pending:
            self._pending = self._widget.after(1, self._run)

    @property
    def pending(self) -> bool:
        """Whether the layout is to run and has not run yet."""
        return bool(self._pending)

    def _run(self) -> None:
        self._pending = ""
        self._layout()

    def cancel(self) -> None:
        """Forget a layout that has not run. Call it before the widget is destroyed."""
        if self._pending:
            self._widget.after_cancel(self._pending)
            self._pending = ""


def bind_scroll_keys(text: tk.Text) -> None:
    """Make the arrow and page keys scroll *text*, which the user cannot edit.

    Shift and Ctrl keep what Tk does with them, such as to select text. Alt with an arrow is
    only for the window. So the window's bindings run before Tk's own for a text, and the
    window's binding stops Tk's.
    """
    own, kind, window, everything = text.bindtags()
    text.bindtags((own, window, kind, everything))

    def _bind(key: str, scroll: Callable[[], object]) -> None:
        def _on_key(event: tk.Event) -> str | None:
            if int(event.state) & (_SHIFT | _CONTROL | _ALT):
                return None
            scroll()
            return "break"

        text.bind(f"<{key}>", _on_key)

    _bind("Up", lambda: text.yview_scroll(-1, "units"))
    _bind("Down", lambda: text.yview_scroll(1, "units"))
    _bind("Prior", lambda: text.yview_scroll(-1, "pages"))
    _bind("Next", lambda: text.yview_scroll(1, "pages"))
    _bind("Home", lambda: text.yview_moveto(0))
    _bind("End", lambda: text.yview_moveto(1))


class NoticeBar(tk.Frame):
    """Draws a notice. A notice that has too little room scrolls."""

    def __init__(self, parent: tk.Misc, on_open: Callable[[], None]):
        super().__init__(
            parent,
            background=_BACKGROUND,
            highlightthickness=1,
            highlightbackground=_BACKGROUND,
            highlightcolor=_FOCUS,
            padx=_PAD_X,
            pady=_PAD_Y,
        )
        base = tkfont.nametofont("TkDefaultFont", root=self)
        self.row = base.metrics("linespace")
        self.text = tk.Text(
            self,
            wrap=tk.WORD,
            height=1,
            width=1,
            font=base,
            background=_BACKGROUND,
            foreground=_TEXT,
            relief=tk.FLAT,
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=_BACKGROUND,
            highlightcolor=_FOCUS,
            padx=0,
            pady=0,
            cursor="hand2",
            state=tk.DISABLED,
            takefocus=True,
        )
        self._scroll = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.text.yview)
        self.text.configure(yscrollcommand=self._scroll.set)
        self.text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        bind_scroll_keys(self.text)

        def _open(_event: tk.Event) -> str:
            # A user who drags over the text wants to copy it
            if not self.text.tag_ranges("sel"):
                on_open()
            return "break"

        for sequence in ("<ButtonRelease-1>", "<Return>", "<KP_Enter>", "<space>"):
            self.text.bind(sequence, _open)

    @property
    def shown(self) -> str:
        return self.text.get("1.0", "end-1c")

    def show(self, text: str) -> None:
        if text == self.shown:
            return
        self.text.configure(state=tk.NORMAL)
        self.text.replace("1.0", tk.END, text)
        self.text.configure(state=tk.DISABLED)

    def height_of(self, rows: int) -> int:
        """Return how many pixels the notice takes with *rows* rows of text."""
        return rows * self.row + 2 * (_PAD_Y + 1) + 2

    def needed(self) -> int:
        """Return how many rows show all of the notice at its width."""
        if self.text.winfo_width() <= 1:
            return 1
        rows = self.text.tk.call(self.text, "count", "-update", "-displaylines", "1.0", "end")
        return max(int(rows[0] if isinstance(rows, tuple) else rows or 1), 1)

    def set_rows(self, rows: int, *, scrolls: bool) -> None:
        """Make the notice *rows* rows high, with a scrollbar if it does not show everything."""
        self.text.configure(height=rows)
        if scrolls:
            self._scroll.pack(side=tk.RIGHT, fill=tk.Y, before=self.text)
        else:
            self._scroll.pack_forget()
