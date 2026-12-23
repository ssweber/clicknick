"""The Why popup: the rungs that explain a value in the Simulator, drawn as in CLICK.

The Simulator's right-click menu opens it with **Why is it ON?** and the like. The popup asks
the session (``SimulationSession.ask_why``) and draws each rung of the answer, the nearest
first. A contact or an instruction that passes power is green, and one that does not is red.
A word shows its value beside its address. An address that the answer does not cover has no
color.

The popup shows one moment. **Refresh** asks again. It keeps no rung and starts no scan.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import TYPE_CHECKING

from ..ladder.drawing import column_widths, lay_out_rung
from ..simulation_session import SimStatus
from ..widgets.rung_canvas import COLORS, FontSet, paint

if TYPE_CHECKING:
    from ..services.why_rungs import WhyAnswer, WhyRung
    from ..simulation_session import SimEvent, SimulationSession

_BG = "#ffffff"
_TITLE_BG = "#eef0f3"
_MUTED = "#6b7280"
_PAD = 10
#: The largest drawing area. A larger answer scrolls.
_MAX_W, _MAX_H = 860, 560
_MIN_W, _MIN_H = 380, 90
#: The popup draws at most this many rungs, and counts the rest.
MOST_RUNGS = 15


class WhyPopup(tk.Toplevel):
    """Shows why one address has its value."""

    def _on_close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._simulation.remove_listener(self._on_simulation_event)
        self.destroy()

    def _on_simulation_event(self, event: SimEvent) -> None:
        if event.kind != "status" or self._closed:
            return
        ready = self._simulation.status is SimStatus.READY
        self._refresh_btn.configure(state=tk.NORMAL if ready else tk.DISABLED)
        if not ready and self._asking:
            self._show_text("The simulation stopped before it answered.")

    def _fit(self, width: float, height: float) -> None:
        """Size the drawing area to its content, up to the largest size, and add scrollbars."""
        canvas = self._canvas
        canvas.configure(
            scrollregion=(0, 0, width, height),
            width=min(max(width, _MIN_W), _MAX_W),
            height=min(max(height, _MIN_H), _MAX_H),
        )
        canvas.xview_moveto(0)
        canvas.yview_moveto(0)
        for bar, wanted in ((self._xbar, width > _MAX_W), (self._ybar, height > _MAX_H)):
            if wanted:
                bar.grid()
            else:
                bar.grid_remove()

    def _write(self, x: float, y: float, text: str, font: str, color: str = "#000000") -> float:
        """Write *text* on the canvas, wrapped, with its top at *y*. Return its bottom."""
        item = self._canvas.create_text(
            x, y, text=text, anchor="nw", font=self._fonts.names[font], fill=color,
            width=_MAX_W - x - _PAD,
        )  # fmt: skip
        return float(self._canvas.bbox(item)[3])

    def _show_text(self, text: str) -> None:
        self._asking = False
        self._canvas.delete("all")
        bottom = self._write(_PAD, _PAD, text, "addr")
        self._fit(self._canvas.bbox("all")[2] + _PAD, bottom + _PAD)

    def _draw_rung(self, rung: WhyRung, nicknames, y: float) -> float:
        """Draw one rung under its title, with its top at *y*. Return where it ends."""
        canvas, fonts = self._canvas, self._fonts
        bottom = self._write(_PAD, y + 3, rung.title, "bold")
        band = canvas.create_rectangle(0, y, 5000, bottom + 3, fill=_TITLE_BG, width=0)
        canvas.tag_lower(band)
        y = bottom + 6
        if rung.rung is not None:
            metrics = fonts.metrics()
            columns = column_widths([(rung.rung, nicknames)], metrics, rung.live)
            drawing = lay_out_rung(
                rung.rung, metrics, nicknames=nicknames, columns=columns, live=rung.live
            )
            paint(canvas, drawing, fonts, _PAD, y)
            y += drawing.height
        for line in rung.lines:
            y = self._write(_PAD, y + 2, line, "addr", _MUTED)
        return y + _PAD

    def _show_answer(self, answer: WhyAnswer) -> None:
        self._asking = False
        name = f"{answer.address} {answer.nickname}".strip()
        self._heading.configure(text=f"{name} is {answer.value}")
        self._scan.configure(text="" if answer.scan is None else f"scan {answer.scan}")
        canvas = self._canvas
        canvas.delete("all")
        y: float = _PAD if answer.notes else 0
        for note in answer.notes:
            y = self._write(_PAD, y, note, "addr") + 4
        shown = answer.rungs[:MOST_RUNGS]
        for rung in shown:
            y = self._draw_rung(rung, answer.nicknames, y)
        if more := len(answer.rungs) - len(shown):
            y = self._write(_PAD, y, f"{more} more rungs lead to these.", "addr", _MUTED) + _PAD
        right = max(
            (canvas.bbox(i)[2] for i in canvas.find_all() if canvas.coords(i)[-2] != 5000),
            default=0,
        )
        self._fit(right + _PAD, y)

    def _on_answer(self, asked: int, answer: WhyAnswer | str) -> None:
        if self._closed or asked != self._asked:
            return
        if isinstance(answer, str):
            self._show_text(answer)
        else:
            self._show_answer(answer)

    def ask(self, address: str) -> None:
        """Ask why *address* has its value, and show the answer in this popup."""
        if address != self._address:
            self._address = address
            self._heading.configure(text=f"Why {address}?")
            self._scan.configure(text="")
            self._show_text("Asking the simulation...")
        self._asked += 1
        self._asking = True
        asked = self._asked
        self._simulation.ask_why(address, lambda answer: self._on_answer(asked, answer))

    def _legend(self, parent: ttk.Frame, role: str, text: str) -> None:
        tk.Frame(
            parent, width=12, height=12, background=COLORS[role], highlightthickness=1,
            highlightbackground="#8d96a3",
        ).pack(side=tk.LEFT, padx=(0, 4))  # fmt: skip
        ttk.Label(parent, text=text).pack(side=tk.LEFT, padx=(0, 12))

    def _on_wheel(self, event: tk.Event) -> None:
        if not self._ybar.winfo_ismapped():
            return
        self._canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def __init__(
        self,
        parent: tk.Misc,
        *,
        simulation: SimulationSession,
        run_in_console: Callable[[str], None],
    ) -> None:
        """Open an empty popup at the pointer. *run_in_console* asks about an address there."""
        super().__init__(parent)
        self.title("Why")
        self.transient(parent.winfo_toplevel())
        self.resizable(True, True)
        self._simulation = simulation
        self._fonts = FontSet(self)
        self._address = ""
        self._asked = 0
        self._asking = False
        self._closed = False

        head = ttk.Frame(self, padding=(_PAD, 8))
        head.pack(fill=tk.X)
        self._heading = ttk.Label(head, font=("Segoe UI", 11, "bold"))
        self._heading.pack(side=tk.LEFT)
        self._scan = ttk.Label(head, foreground=_MUTED)
        self._scan.pack(side=tk.RIGHT)

        # The footer is packed before the drawing, so that a small window keeps its buttons.
        foot = ttk.Frame(self, padding=(_PAD, 8))
        foot.pack(side=tk.BOTTOM, fill=tk.X)
        self._legend(foot, "live.on", "Passes power")
        self._legend(foot, "live.off", "Does not")
        ttk.Button(foot, text="Close", command=self._on_close).pack(side=tk.RIGHT)
        self._refresh_btn = ttk.Button(
            foot, text="Refresh", command=lambda: self.ask(self._address)
        )
        self._refresh_btn.pack(side=tk.RIGHT, padx=6)
        self._console_btn = ttk.Button(
            foot, text="Ask in Console", command=lambda: run_in_console(self._address)
        )
        self._console_btn.pack(side=tk.RIGHT)

        body = ttk.Frame(self)
        body.pack(fill=tk.BOTH, expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self._canvas = tk.Canvas(body, background=_BG, highlightthickness=0, yscrollincrement=24)
        self._xbar = ttk.Scrollbar(body, orient=tk.HORIZONTAL, command=self._canvas.xview)
        self._ybar = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self._canvas.yview)
        self._canvas.configure(xscrollcommand=self._xbar.set, yscrollcommand=self._ybar.set)
        self._canvas.grid(row=0, column=0, sticky="nsew")
        self._xbar.grid(row=1, column=0, sticky="ew")
        self._ybar.grid(row=0, column=1, sticky="ns")

        self.bind("<Escape>", lambda _e: self._on_close())
        self.bind("<F5>", lambda _e: self._refresh_btn.invoke())
        self.bind("<MouseWheel>", self._on_wheel)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        simulation.add_listener(self._on_simulation_event)
        self.geometry(f"+{parent.winfo_pointerx() + 12}+{parent.winfo_pointery() + 12}")

    @property
    def closed(self) -> bool:
        """Return True once the popup is closed. The Simulator then opens a new one."""
        return self._closed

    def close(self) -> None:
        self._on_close()
