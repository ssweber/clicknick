"""The Why popup: the rungs that explain a value in the Simulator, drawn as in CLICK.

The Simulator's right-click menu opens it with **Why is it ON?** and the like. The toolbar's
**Why...** opens it empty. Its box asks about any nickname or address. The popup asks
the session (``SimulationSession.ask_why``) and draws the rungs that write the address. A button
below them shows the rungs that lead to those. A contact or an instruction that passes power is
green, and one that does not is red. A word shows its value beside its address. An address that
the answer does not cover has no color.

The popup shows one scan. **Refresh** asks about the last scan and starts none. If an earlier scan
set the value, the heading names it, and **Show scan** draws the rungs as they were in that scan.
A latched bit needs this, because its rungs can all be off by now.

A double-click on a contact, a coil or an address in a box asks about that address instead, so the
user can trace a value back to its cause. The new answer is about the same scan, also when the
simulation has scanned on. **Back** shows the answer before it again, as it was and without asking.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass, replace
from tkinter import ttk
from typing import TYPE_CHECKING

from pyclickplc.addresses import normalize_address

from ..ladder.drawing import Spot, address_spots, column_widths, lay_out_rung
from ..simulation_session import SimStatus
from ..widgets.long_message import work_area_at
from ..widgets.rung_canvas import COLORS, FontSet, paint
from ..widgets.tag_input import TagInput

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
#: The popup draws at most this many rungs until the user asks for the rest.
MOST_RUNGS = 15
_HINT = "Double-click a contact to see why"
_PROMPT = "Type a nickname or an address, such as C1 or DS5, and press Enter."
_NOT_FOUND = "No such nickname or address"
_ERROR = "#b3261e"
_HOVER = "#0b57d0"
#: The height of the popup without its drawing area: its title bar, box, buttons and heading.
_FRAME_H = 230


@dataclass(frozen=True)
class _Seen:
    """An answer that the user traced on from, and how it was shown."""

    answer: WhyAnswer
    #: True if all its rungs were shown
    all_rungs: bool
    x: float
    y: float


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
        self._enable_buttons()
        if self._simulation.status is not SimStatus.READY and self._asking:
            self._show_text("The simulation stopped before it answered.")

    def _enable_buttons(self) -> None:
        """Enable Refresh and Ask in Console while there is an address to ask about."""
        ready = self._simulation.status is SimStatus.READY
        state = tk.NORMAL if ready and self._address else tk.DISABLED
        self._refresh_btn.configure(state=state)
        self._console_btn.configure(state=state)

    def _fit(self, width: float, height: float) -> None:
        """Size the drawing area to its content, up to the largest size, and add scrollbars."""
        canvas = self._canvas
        _left, top, _right, bottom = work_area_at(*self._place())
        most_h = min(_MAX_H, bottom - top - _FRAME_H)
        # During a trace the window only grows, so it does not jump at each step.
        least_w, least_h = self._size if self._trail else (_MIN_W, _MIN_H)
        self._size = (
            max(min(max(width, _MIN_W), _MAX_W), least_w),
            max(min(max(height, _MIN_H), most_h), least_h),
        )
        canvas.configure(
            scrollregion=(0, 0, width, height), width=self._size[0], height=self._size[1]
        )
        canvas.xview_moveto(0)
        canvas.yview_moveto(0)
        for bar, wanted in ((self._xbar, width > _MAX_W), (self._ybar, height > self._size[1])):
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
        self._answer = None
        self._clear()
        self._hint.configure(text="")
        bottom = self._write(_PAD, _PAD, text, "addr")
        self._fit(self._canvas.bbox("all")[2] + _PAD, bottom + _PAD)

    def _clear(self) -> None:
        self._canvas.delete("all")
        self._since_btn.pack_forget()
        self._spots = []
        self._hovered = None

    def _spot_at(self, event: tk.Event) -> Spot | None:
        """Return the spot under the pointer that a double-click asks about, or None."""
        if self._asking:
            return None
        x, y = self._canvas.canvasx(event.x), self._canvas.canvasy(event.y)
        for spot in self._spots:
            if spot.x1 <= x <= spot.x2 and spot.y1 <= y <= spot.y2:
                return spot
        return None

    def _on_motion(self, event: tk.Event) -> None:
        """Draw a line around the contact under the pointer, if a double-click asks about it."""
        spot = self._spot_at(event)
        if spot is self._hovered:
            return
        self._hovered = spot
        self._canvas.delete("hover")
        if spot is not None:
            self._canvas.create_rectangle(
                spot.x1, spot.y1, spot.x2, spot.y2, outline=_HOVER, tags="hover"
            )

    def _on_leave(self, _event: tk.Event) -> None:
        self._hovered = None
        self._canvas.delete("hover")

    def _trace(self, address: str, answer: WhyAnswer) -> None:
        """Ask about *address* in the scan of *answer*. Back returns to what the popup shows."""
        if self._answer is None:
            return
        self._trail.append(
            _Seen(self._answer, self._all_rungs, self._canvas.xview()[0], self._canvas.yview()[0])
        )
        self._ask(address, answer)

    def _on_double_click(self, event: tk.Event) -> None:
        spot = self._spot_at(event)
        if spot is not None and self._answer is not None:
            self._trace(spot.address, self._answer)

    def _show_since(self) -> None:
        """Draw the rungs as they were in the scan that set the value."""
        if self._answer is not None and not self._asking:
            self._trace(self._address, replace(self._answer, scan=self._answer.since))

    def _go_back(self) -> None:
        """Show the answer before this one, as it was. An answer still on its way is dropped."""
        if not self._trail:
            return
        seen = self._trail[-1]
        self._asked += 1
        self._address = seen.answer.address
        self._all_rungs = seen.all_rungs
        self._show_answer(seen.answer)
        self._canvas.xview_moveto(seen.x)
        self._canvas.yview_moveto(seen.y)
        self._trail.pop()
        self._show_trail()

    def _show_trail(self) -> None:
        """Name on the Back button the address, or the scan of this one, that it goes back to."""
        text = "\N{BLACK LEFT-POINTING TRIANGLE} Back"
        if self._trail:
            answer = self._trail[-1].answer
            same = answer.address == self._address
            place = f"scan {answer.scan}" if same else f"{answer.address} {answer.nickname}"
            text = f"{text} to {place}".rstrip()
        self._back_btn.configure(text=text, state=tk.NORMAL if self._trail else tk.DISABLED)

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
            self._spots += [
                replace(s, x1=s.x1 + _PAD, x2=s.x2 + _PAD, y1=s.y1 + y, y2=s.y2 + y)
                for s in address_spots(drawing, metrics)
                if s.address != self._address and normalize_address(s.address) is not None
            ]
            y += drawing.height
        for line in rung.lines:
            y = self._write(_PAD, y + 2, line, "addr", _MUTED)
        return y + _PAD

    def _show_answer(self, answer: WhyAnswer) -> None:
        self._asking = False
        self._answer = answer
        self._clear()
        name = f"{answer.address} {answer.nickname}".strip()
        # pyrung has no value for an address that no rung uses.
        heading = name if answer.value == "?" else f"{name} is {answer.value}"
        if answer.since is not None:
            heading = f"{heading} since scan {answer.since}"
        self._heading.configure(text=heading)
        if answer.since is not None and answer.rungs:
            self._since_btn.configure(text=f"Show scan {answer.since}")
            self._since_btn.pack(side=tk.LEFT, padx=(6, 0))
        self._scan.configure(text="" if answer.scan is None else f"scan {answer.scan}")
        canvas = self._canvas
        y: float = _PAD if answer.notes else 0
        for note in answer.notes:
            y = self._write(_PAD, y, note, "addr") + 4
        first = [rung for rung in answer.rungs if rung.direct][:MOST_RUNGS]
        rest = [rung for rung in answer.rungs if not any(rung is each for each in first)]
        for rung in first:
            y = self._draw_rung(rung, answer.nicknames, y)
        if rest:
            verb = "Hide" if self._all_rungs else "Show"
            rungs = "rung" if len(rest) == 1 else "rungs"
            if not self._all_rungs:
                rungs = f"more {rungs}"
            self._more_btn.configure(text=f"{verb} {len(rest)} {rungs}")
            canvas.create_window(_PAD, y, window=self._more_btn, anchor="nw", tags="more")
            y += self._more_btn.winfo_reqheight() + _PAD
        for rung in rest if self._all_rungs else ():
            y = self._draw_rung(rung, answer.nicknames, y)
        right = max(
            (canvas.bbox(i)[2] for i in canvas.find_all() if canvas.coords(i)[-2] != 5000),
            default=0,
        )
        self._fit(right + _PAD, y)
        self._hint.configure(text=_HINT if self._spots else "", foreground=_MUTED)
        self._keep_on_screen()

    def _toggle_rest(self) -> None:
        """Show or hide the rungs below the button. The rungs above it stay where they are."""
        if self._answer is None or self._asking:
            return
        top = self._canvas.canvasy(0)
        self._all_rungs = not self._all_rungs
        self._show_answer(self._answer)
        height = float(str(self._canvas.cget("scrollregion")).split()[3])
        self._canvas.yview_moveto(top / height if height else 0)

    def _place(self) -> tuple[int, int]:
        """Return where the popup is. Until its first answer, that is where it asked to open.

        Tk can still report 0, 0 for a new window then.
        """
        return self._opened_at or (self.winfo_x(), self.winfo_y())

    def _keep_on_screen(self) -> None:
        """Move the popup if its new size reaches past the edge of its monitor's work area.

        The monitor is the one that shows the popup's top left corner. At first that is the one
        where the user clicked, also when most of the popup would reach onto the next one.
        """
        self.update_idletasks()
        at = self._place()
        self._opened_at = None
        left, top, right, bottom = work_area_at(*at)
        # The requested size leaves out the title bar and the borders.
        wide, high = self.winfo_reqwidth() + 2 * _PAD, self.winfo_reqheight() + 4 * _PAD
        x = max(min(at[0], right - wide), left)
        y = max(min(at[1], bottom - high), top)
        if (x, y) != at:
            self.geometry(f"+{x}+{y}")
            # Move it at once. A late event with the old place would cancel a move that waits.
            self.update_idletasks()

    def _on_answer(self, asked: int, answer: WhyAnswer | str) -> None:
        if self._closed or asked != self._asked:
            return
        if isinstance(answer, str):
            self._show_text(answer)
        else:
            self._show_answer(answer)

    def ask(self, address: str) -> None:
        """Start a new trace: ask why *address* has its value, and show the answer."""
        self._trail.clear()
        if address != self._address:
            self._show_text("Asking the simulation...")
        self._ask(address)

    def open_empty(self) -> None:
        """Put the cursor in the box. A new popup says what to type there."""
        if not self._address:
            self._show_text(_PROMPT)
            self._keep_on_screen()
        self._entry.focus_set()

    def _ask_typed(self, text: str) -> bool:
        """Ask about the nickname or address *text*. Return False if there is none."""
        address = self._simulation.find_address(text)
        if address is None:
            self._hint.configure(text=_NOT_FOUND, foreground=_ERROR)
            return False
        self.ask(address)
        return True

    def _names(self, text: str) -> list[str]:
        """Return the nicknames that the box offers for *text*."""
        names = self._simulation.addressed_tags
        if self._filter_func is not None:
            return self._filter_func(names, text)
        return [name for name in names if text.casefold() in name.casefold()]

    def _on_backspace(self, _event: tk.Event) -> None:
        if self.focus_get() is not self._entry:
            self._go_back()

    def _ask(self, address: str, traced_from: WhyAnswer | None = None) -> None:
        """Ask why *address* has its value, in the last scan or in the scan of *traced_from*.

        What the popup shows stays until the answer comes.
        """
        if address != self._address:
            self._address = address
            self._all_rungs = False
            self._heading.configure(text=f"Why {address}?")
            self._scan.configure(text="")
        self._canvas.delete("hover")
        self._hovered = None
        self._hint.configure(text=_HINT if self._spots else "", foreground=_MUTED)
        self._enable_buttons()
        self._show_trail()
        self._asked += 1
        self._asking = True
        asked = self._asked
        self._simulation.ask_why(
            address, lambda answer: self._on_answer(asked, answer), traced_from=traced_from
        )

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
        filter_func: Callable[[list[str], str], list[str]] | None = None,
    ) -> None:
        """Open an empty popup at the pointer. *run_in_console* asks about an address there.

        *filter_func* picks the names that the box offers, as in the Console.
        """
        super().__init__(parent)
        self.title("Why")
        self.transient(parent.winfo_toplevel())
        self.resizable(True, True)
        self._simulation = simulation
        self._filter_func = filter_func
        self._fonts = FontSet(self)
        self._address = ""
        self._asked = 0
        self._asking = False
        self._closed = False
        self._answer: WhyAnswer | None = None
        self._all_rungs = False
        self._trail: list[_Seen] = []
        self._size: tuple[float, float] = (_MIN_W, _MIN_H)
        self._spots: list[Spot] = []
        self._hovered: Spot | None = None

        box = ttk.Frame(self, padding=(_PAD, _PAD, _PAD, 0))
        box.pack(fill=tk.X)
        ttk.Label(box, text="Ask about").pack(side=tk.LEFT, padx=(0, 6))
        self._entry = TagInput(box, tag_provider=self._names, on_submit=self._ask_typed)
        ttk.Button(box, text="Ask", width=6, command=self._entry.submit).pack(
            side=tk.RIGHT, padx=(6, 0)
        )
        self._entry.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Back keeps its place and is greyed out at the start of a trace, so nothing moves.
        trace = ttk.Frame(self, padding=(_PAD, 8, _PAD, 0))
        trace.pack(fill=tk.X)
        self._back_btn = ttk.Button(trace, command=self._go_back)
        self._back_btn.pack(side=tk.LEFT)
        self._since_btn = ttk.Button(trace, command=self._show_since)
        self._hint = ttk.Label(trace, foreground=_MUTED)
        self._hint.pack(side=tk.RIGHT, padx=(16, 0))
        self._show_trail()

        head = ttk.Frame(self, padding=(_PAD, 8))
        head.pack(fill=tk.X)
        self._heading = ttk.Label(head, text="Why?", font=("Segoe UI", 11, "bold"))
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
            foot, text="Refresh", command=lambda: self._ask(self._address)
        )
        self._refresh_btn.pack(side=tk.RIGHT, padx=6)
        self._console_btn = ttk.Button(
            foot, text="Ask in Console", command=lambda: run_in_console(self._address)
        )
        self._console_btn.pack(side=tk.RIGHT)
        self._enable_buttons()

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

        self._more_btn = ttk.Button(self._canvas, command=self._toggle_rest)

        self._canvas.bind("<Motion>", self._on_motion)
        self._canvas.bind("<Leave>", self._on_leave)
        self._canvas.bind("<Double-Button-1>", self._on_double_click)
        self.bind("<Alt-Left>", lambda _e: self._go_back())
        self.bind("<BackSpace>", self._on_backspace)
        self.bind("<Escape>", lambda _e: self._on_close())
        self.bind("<F5>", lambda _e: self._refresh_btn.invoke())
        self.bind("<MouseWheel>", self._on_wheel)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        simulation.add_listener(self._on_simulation_event)
        x, y = parent.winfo_pointerx() + 12, parent.winfo_pointery() + 12
        self._opened_at: tuple[int, int] | None = (x, y)
        self.geometry(f"+{x}+{y}")

    @property
    def closed(self) -> bool:
        """Return True once the popup is closed. The Simulator then opens a new one."""
        return self._closed

    def close(self) -> None:
        self._on_close()
