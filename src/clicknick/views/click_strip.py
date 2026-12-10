"""The strip on CLICK's ladder grid that says what the current step of Review Changes asks.

The strip is a window of one line in the row of column letters of the connected CLICK window's
ladder grid. It never takes the focus, and the mouse passes through it to CLICK.
``services/review_strip.py`` chooses its text and its place.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import font as tkfont

import win32con
import win32gui

from ..detection.ladder_grid import (
    Cover,
    LadderGrid,
    capture_screen,
    cover,
    find_ladder_grids,
)
from ..services.review_strip import (
    ClickStep,
    GridMeasure,
    Room,
    fit_text,
    shows_program,
    step_window,
    strip_room,
    strip_texts,
)
from .review_step_card import StepCard, check_mark, unmarked

# How often the strip follows the grid while it has a step to show
_INTERVAL_MS = 100
# The background and the border of the strip, by the state of the Ctrl+C check
_COLOURS = {
    "match": ("#dafbe1", "#1a7f37"),
    "differs": ("#ffebe9", "#cf222e"),
}
_WAITING = ("#fff8c5", "#9a6700")
_TEXT = "#000000"
# The space between the border and the text, in pixels at 96 DPI
_PAD = 6
_SMALLEST_FONT = 6
# The strip never becomes the active window, shows in no taskbar, and lets the mouse through
_EX_STYLE = (
    win32con.WS_EX_NOACTIVATE
    | win32con.WS_EX_TOOLWINDOW
    | win32con.WS_EX_TOPMOST
    | win32con.WS_EX_LAYERED
    | win32con.WS_EX_TRANSPARENT
)


def _style(top: tk.Toplevel) -> int:
    """Make *top* a window that never activates and lets the mouse through. Return its handle."""
    hwnd = int(top.wm_frame(), 16)
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
    win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style | _EX_STYLE)
    # A layered window shows nothing until it has its alpha
    win32gui.SetLayeredWindowAttributes(hwnd, 0, 255, win32con.LWA_ALPHA)
    return hwnd


class ClickStrip:
    """Shows the step of a ``StepCard`` on the ladder grid of the connected CLICK window.

    *get_click_hwnd* returns the connected CLICK window, or None. *find_grids*, *find_cover*
    and *capture* look at the desktop. A test can pass fakes for them.

    Only one strip shows at a time. Each Review Changes window has its own strip, and the
    strip of the window that the user last worked in shows (``claim``). If that window has no
    step for CLICK, the strip of the window before it shows.
    """

    # Every strip that is not closed, from the one claimed first to the one claimed last
    _claims: list[ClickStrip] = []

    def __init__(
        self,
        master: tk.Misc,
        get_click_hwnd: Callable[[], int | None],
        *,
        find_grids: Callable[[int], list[LadderGrid]] = find_ladder_grids,
        find_cover: Callable[[int, int, int, int, int], Cover] = cover,
        capture: Callable[[int, int, int, int], bytes | None] = capture_screen,
    ) -> None:
        self._master = master
        self._get_click_hwnd = get_click_hwnd
        self._find_grids = find_grids
        self._find_cover = find_cover
        # Finds where the grid's parts lie at the zoom that CLICK shows
        self._measure = GridMeasure(capture)
        self._card: StepCard | None = None
        self._timer = ""
        self._top: tk.Toplevel | None = None
        self._frame: tk.Frame | None = None
        self._mark: tk.Label | None = None
        self._text: tk.Label | None = None
        self._font: tkfont.Font | None = None
        # The height that the font was chosen for
        self._font_height = 0
        # The height of a strip in the smallest font, once it is known
        self._least_height = 0
        # The handle of the strip's window, once it has shown
        self._hwnd = 0
        # What the strip shows and where, or None while it is hidden
        self._shown: tuple[str, str, Room] | None = None
        # True while the window asks a question, so the strip hides
        self._paused = False
        self._claims.append(self)

    @property
    def shown(self) -> tuple[str, str, Room] | None:
        """The state of the check, the text and the place of the strip, or None while hidden."""
        return self._shown

    def show(self, card: StepCard) -> None:
        """Show the step of *card* on CLICK's ladder grid, and follow the grid while it has one.

        Hide the strip if *card* has no step for CLICK.
        """
        if card.click is None:
            had = self._card is not None
            self._card = None
            self._stop()
            self._hide()
            if had:
                # The strip of another window may show now
                self._update_all()
            return
        self._card = card
        # The strip of another window hides if this one comes in front
        self._update_all()
        if not self._timer:
            self._timer = self._master.after(_INTERVAL_MS, self._tick)

    def claim(self) -> None:
        """Make this strip the one that shows, if its window has a step for CLICK."""
        if self not in self._claims or self._claims[-1] is self:
            return
        self._claims.remove(self)
        self._claims.append(self)
        self._update_all()

    def pause(self) -> None:
        """Hide the strip until ``resume``."""
        self._paused = True
        self._hide()

    def resume(self) -> None:
        """Let the strip show again after ``pause``.

        The strip shows at its next tick, or when its window shows a card. So the window can
        change the step before the strip shows again.
        """
        self._paused = False

    def close(self) -> None:
        """Remove the strip. Calling this again does nothing."""
        self._card = None
        self._stop()
        self._shown = None
        self._hwnd = 0
        if self._top is not None:
            top, self._top = self._top, None
            try:
                top.destroy()
            except tk.TclError:
                pass  # Tk is shutting down, or the window is already gone
        if self in self._claims:
            self._claims.remove(self)
            self._update_all()

    def _update_all(self) -> None:
        """Update every strip, so that only the one in front shows."""
        for strip in list(self._claims):
            try:
                strip.update()
            except tk.TclError:
                # Tk destroyed the strip's window without closing the strip
                strip._claims.remove(strip)

    def _in_front(self) -> bool:
        """Return whether this is the last claimed strip whose window has a step for CLICK."""
        front = next((strip for strip in reversed(self._claims) if strip._card is not None), None)
        return front is self

    def update(self) -> None:
        """Put the strip where the grid is now, or hide it if it has no place to show."""
        place = self._where()
        if place is None:
            self._hide()
        else:
            self._put(*place)

    def _stop(self) -> None:
        if self._timer:
            self._master.after_cancel(self._timer)
            self._timer = ""

    def _tick(self) -> None:
        # Set the next tick first, so that an error in update does not stop the strip
        self._timer = self._master.after(_INTERVAL_MS, self._tick)
        self.update()

    def _scale(self) -> float:
        return max(self._master.winfo_fpixels("1i") / 96, 1.0)

    def _font_for(self, height: int) -> tkfont.Font:
        """Return the strip's font: the default font, made smaller until it fits in *height*."""
        if self._font is not None and self._font_height == height:
            return self._font
        default = tkfont.nametofont("TkDefaultFont", root=self._master)
        font = self._font or default.copy()
        # Tk gives a size in points, or in pixels as a negative number
        size = int(default.cget("size"))
        smaller = 1 if size < 0 else -1
        font.configure(size=size)
        # The border takes a pixel at the top and at the bottom
        while abs(size) > _SMALLEST_FONT and font.metrics("linespace") > height - 2:
            size += smaller
            font.configure(size=size)
        self._font, self._font_height = font, height
        return font

    def _height(self, row: int) -> int:
        """Return the height of the strip on a letter row *row* pixels high.

        At a small zoom, the strip grows taller than the letter row, so that its text stays
        readable in the smallest font.
        """
        if not self._least_height:
            font = tkfont.nametofont("TkDefaultFont", root=self._master).copy()
            size = int(font.cget("size"))
            font.configure(size=-_SMALLEST_FONT if size < 0 else _SMALLEST_FONT)
            # The border takes a pixel at the top and at the bottom
            self._least_height = int(font.metrics("linespace")) + 2
        return max(row, self._least_height)

    def _width(self, font: tkfont.Font, mark: str, text: str) -> int:
        """Return the width of the strip that shows *mark* and *text*, with its border."""
        pad = round(_PAD * self._scale())
        marked = font.measure(f"{mark} ") if mark else 0
        return 2 + 2 * pad + marked + font.measure(text)

    def _where(self) -> tuple[str, str, Room] | None:
        """Return the state of the check, the text and the place of the strip, or None."""
        card = self._card
        if card is None or card.click is None or self._paused or not self._in_front():
            return None
        hwnd = self._get_click_hwnd()
        if not hwnd:
            return None
        grids = self._find_grids(hwnd)
        if not grids:
            return None
        step = card.click
        active = grids[0]
        grid = grids[step_window([grid.title for grid in grids], step.program)]
        if shows_program(grid.title, step.program):
            found = self._on(grid, step, card)
            if found is None:
                return None
            shown, over = found
            if not over:
                return shown
            if over == "other" or grid is active:
                return None
            # Another program window of CLICK lies over the program's grid, as a maximised
            # window does. The strip asks on the active grid to open the program.
        found = self._on(active, step, card)
        if found is None or found[1]:
            return None
        return found[0]

    def _on(
        self, grid: LadderGrid, step: ClickStep, card: StepCard
    ) -> tuple[tuple[str, str, Room], Cover] | None:
        """Return what the strip shows on *grid* and what lies over that place, or None.

        Return None if no text fits on the grid.
        """
        parts = self._measure.parts(
            grid.hwnd,
            (grid.left, grid.top, grid.right, grid.bottom),
            self._scale(),
            lambda left, top, right, bottom: (
                not self._find_cover(grid.hwnd, left, top, right, bottom)
            ),
        )
        room = strip_room(grid.left, grid.top, grid.right, parts)
        if room is None:
            return None
        said = strip_texts(step, check=card.check, status=unmarked(card.status), shown=grid.title)
        mark, _colour = check_mark(said.check)
        height = self._height(room.height)
        font = self._font_for(height)
        text = fit_text(said.texts, room.width, lambda text: self._width(font, mark, text))
        if text is None:
            return None
        place = Room(room.x, room.y, self._width(font, mark, text), height)
        over = self._find_cover(
            grid.hwnd, place.x, place.y, place.x + place.width, place.y + place.height
        )
        return (said.check, text, place), over

    def _build(self) -> tk.Toplevel:
        """Make the strip's window, hidden."""
        top = tk.Toplevel(self._master)
        top.withdraw()
        top.overrideredirect(True)
        # On CLICK 4.00, Tk was observed to ignore the WS_EX_TOPMOST style and a SetWindowPos to
        # HWND_TOPMOST until this was set. With it set, a probe with a second topmost Tk window
        # showed that each show puts the strip above a topmost window that showed after it.
        top.attributes("-topmost", True)
        self._frame = tk.Frame(top)
        self._frame.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        self._mark = tk.Label(self._frame, padx=0, pady=0, borderwidth=0)
        self._text = tk.Label(self._frame, padx=0, pady=0, borderwidth=0, foreground=_TEXT)
        self._top = top
        return top

    def _put(self, check: str, text: str, place: Room) -> None:
        """Show *text* at *place*, marked and coloured for the state *check* of the check."""
        if self._shown == (check, text, place):
            return
        top = self._top or self._build()
        assert self._frame is not None and self._mark is not None and self._text is not None
        font = self._font_for(place.height)
        background, border = _COLOURS.get(check, _WAITING)
        mark, colour = check_mark(check)
        pad = round(_PAD * self._scale())
        top.configure(background=border)
        self._frame.configure(background=background, padx=pad)
        self._mark.configure(text=mark, foreground=colour, background=background, font=font)
        self._text.configure(text=text, background=background, font=font)
        self._mark.pack_forget()
        self._text.pack_forget()
        if mark:
            self._mark.pack(side=tk.LEFT, padx=(0, font.measure(" ")))
        self._text.pack(side=tk.LEFT)
        top.geometry(f"{place.width}x{place.height}+{place.x}+{place.y}")
        if self._shown is None:
            top.deiconify()
            top.update_idletasks()
            if not self._hwnd:
                self._hwnd = _style(top)
        top.update_idletasks()
        self._shown = (check, text, place)

    def _hide(self) -> None:
        if self._shown is None:
            return
        self._shown = None
        if self._top is not None:
            try:
                self._top.withdraw()
            except tk.TclError:
                pass  # The window is already gone
