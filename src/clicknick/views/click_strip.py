"""The strip on CLICK's ladder grid that says what the current step of Review Changes asks.

The strip is a window of one line in the row of column letters of the connected CLICK window's
ladder grid. It never takes the focus, and the mouse passes through it to CLICK. Its buttons
lie in a second small window at its right end. That window takes clicks, but it never becomes
the active window either. ``services/review_strip.py`` chooses the text, the buttons and the
place.
"""

from __future__ import annotations

import re
import tkinter as tk
from collections.abc import Callable
from dataclasses import replace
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
    KEY_CLOSE,
    KEY_OPEN,
    RUNG_CLOSE,
    RUNG_OPEN,
    ClickStep,
    GridMeasure,
    Room,
    StripButton,
    fit_text,
    shows_program,
    step_window,
    strip_buttons,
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
# The space beside a button's label, and between two buttons, in pixels at 96 DPI
_BUTTON_PAD = 6
_BUTTON_GAP = 3
# The space beside a key or a rung number in its box, in pixels at 96 DPI
_BOX_PAD = 2
# A key or a rung number in a text of the strip, such as ⟦Ctrl+V⟧ or ⟪19⟫
_MARKED = re.compile(
    f"({KEY_OPEN}[^{KEY_CLOSE}]*{KEY_CLOSE}|{RUNG_OPEN}[^{RUNG_CLOSE}]*{RUNG_CLOSE})"
)
# The outline of a key. A key is flat and not bold, so that it does not look like the strip's
# buttons, which a user can click.
_KEY_LINE = "#8c959f"
_SMALLEST_FONT = 6
# The background, the text and the border of the main button and the second button
_MAIN_BUTTON = ("#2f6fd0", "#ffffff", "#2b5fa8")
_ALT_BUTTON = ("#ffffff", "#2b5fa8", "#2b5fa8")
# The strip never becomes the active window, shows in no taskbar, and lets the mouse through
_EX_STYLE = (
    win32con.WS_EX_NOACTIVATE
    | win32con.WS_EX_TOOLWINDOW
    | win32con.WS_EX_TOPMOST
    | win32con.WS_EX_LAYERED
    | win32con.WS_EX_TRANSPARENT
)
# The window of the buttons takes clicks. A click on it leaves CLICK the active window, so
# Ctrl+V still goes to CLICK's grid.
_BUTTONS_EX_STYLE = win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_TOPMOST


def _style(top: tk.Toplevel, ex_style: int = _EX_STYLE) -> int:
    """Give *top* the extended styles *ex_style*. Return its handle."""
    hwnd = int(top.wm_frame(), 16)
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
    win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style | ex_style)
    if ex_style & win32con.WS_EX_LAYERED:
        # A layered window shows nothing until it has its alpha
        win32gui.SetLayeredWindowAttributes(hwnd, 0, 255, win32con.LWA_ALPHA)
    return hwnd


class ClickStrip:
    """Shows the step of a ``StepCard`` on the ladder grid of the connected CLICK window.

    *get_click_hwnd* returns the connected CLICK window, or None. *on_press* is called with
    the command of a button that the user clicked: "load" or "next". *find_grids*, *find_cover*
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
        on_press: Callable[[str], None] = lambda _command: None,
        find_grids: Callable[[int], list[LadderGrid]] = find_ladder_grids,
        find_cover: Callable[..., Cover] = cover,
        capture: Callable[[int, int, int, int], bytes | None] = capture_screen,
    ) -> None:
        self._master = master
        self._get_click_hwnd = get_click_hwnd
        self._on_press = on_press
        self._find_grids = find_grids
        self._find_cover = find_cover
        # Finds where the grid's parts lie at the zoom that CLICK shows
        self._measure = GridMeasure(capture)
        self._card: StepCard | None = None
        self._timer = ""
        self._top: tk.Toplevel | None = None
        self._frame: tk.Frame | None = None
        self._mark: tk.Label | None = None
        # Holds the text: a label for each run of words, and a box for each rung number
        self._text: tk.Frame | None = None
        self._font: tkfont.Font | None = None
        # The buttons' font: the strip's font in bold
        self._bold: tkfont.Font | None = None
        # The window of the buttons, and its handle once it has shown
        self._button_top: tk.Toplevel | None = None
        self._button_hwnd = 0
        # The buttons that show, or () while none shows
        self._buttons: tuple[StripButton, ...] = ()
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

    @property
    def buttons(self) -> tuple[StripButton, ...]:
        """The buttons that show at the right end of the strip, from the left."""
        return self._buttons if self._shown is not None else ()

    def press(self, command: str) -> None:
        """Do what the strip's button with *command* does, if that button shows."""
        if any(button.command == command for button in self.buttons):
            self._on_press(command)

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
        self._button_hwnd = 0
        for top in (self._top, self._button_top):
            if top is None:
                continue
            try:
                top.destroy()
            except tk.TclError:
                pass  # Tk is shutting down, or the window is already gone
        self._top = self._button_top = None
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
        bold = self._bold or font.copy()
        bold.configure(size=size, weight="bold")
        self._font, self._bold, self._font_height = font, bold, height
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
        return 2 + 2 * pad + marked + self._text_width(font, text)

    def _text_width(self, font: tkfont.Font, text: str) -> int:
        """Return the width of *text*, with each key and rung number in its box."""
        assert self._bold is not None
        pad = round(_BOX_PAD * self._scale())
        width = 0
        for part in _MARKED.split(text):
            if part[:1] == KEY_OPEN:
                width += 2 + 2 * pad + font.measure(part[1:-1])
            elif part[:1] == RUNG_OPEN:
                width += 2 + 2 * pad + self._bold.measure(part[1:-1])
            elif part:
                width += font.measure(part)
        return width

    def _button_widths(self, buttons: tuple[StripButton, ...]) -> list[int]:
        """Return the width of each of *buttons*, with its border."""
        assert self._bold is not None
        pad = round(_BUTTON_PAD * self._scale())
        return [2 + 2 * pad + self._bold.measure(button.label) for button in buttons]

    def _buttons_width(self, buttons: tuple[StripButton, ...]) -> int:
        """Return the width that *buttons* take at the right end of the strip."""
        if not buttons:
            return 0
        gap = round(_BUTTON_GAP * self._scale())
        return sum(self._button_widths(buttons)) + gap * len(buttons)

    def _cover(self, grid: int, left: int, top: int, right: int, bottom: int) -> Cover:
        """Return what lies over the rectangle on *grid*, not counting the strip's buttons."""
        skip = (self._button_hwnd,) if self._button_hwnd else ()
        return self._find_cover(grid, left, top, right, bottom, skip=skip)

    def _where(self) -> tuple[str, str, Room, tuple[StripButton, ...]] | None:
        """Return the state of the check, the text, the place and the buttons, or None."""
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
    ) -> tuple[tuple[str, str, Room, tuple[StripButton, ...]], Cover] | None:
        """Return what the strip shows on *grid* and what lies over that place, or None.

        The strip reaches from the rung-number column to the AF column, with its buttons at
        the right end. Return None if the buttons do not fit on the grid. If no text fits
        beside them, the strip shows only the buttons.
        """
        parts = self._measure.parts(
            grid.hwnd,
            (grid.left, grid.top, grid.right, grid.bottom),
            self._scale(),
            lambda left, top, right, bottom: not self._cover(grid.hwnd, left, top, right, bottom),
        )
        room = strip_room(grid.left, grid.top, grid.right, parts)
        if room is None:
            return None
        # A message of ClickNick's never shows on the strip. Only the check's result does.
        checked = card.check not in ("", "wait")
        said = strip_texts(
            step,
            check=card.check,
            result=unmarked(card.status) if checked else "",
            shown=grid.title,
        )
        mark, _colour = check_mark(said.check)
        height = self._height(room.height)
        font = self._font_for(height)
        buttons = strip_buttons(step)
        free = room.width - self._buttons_width(buttons)
        text = fit_text(said.texts, free, lambda text: self._width(font, mark, text))
        if text is None:
            if not buttons or self._width(font, "", "") > free:
                return None
            text, said = "", replace(said, check="")
        place = Room(room.x, room.y, room.width, height)
        over = self._cover(
            grid.hwnd, place.x, place.y, place.x + place.width, place.y + place.height
        )
        return (said.check, text, place, buttons), over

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
        self._text = tk.Frame(self._frame, borderwidth=0)
        self._top = top
        return top

    def _build_buttons(self) -> tk.Toplevel:
        """Make the window of the buttons, hidden."""
        top = tk.Toplevel(self._master)
        top.withdraw()
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        self._button_top = top
        return top

    def _put_buttons(self, buttons: tuple[StripButton, ...], place: Room, background: str) -> None:
        """Show *buttons* at the right end of the strip at *place*, or hide them if none."""
        if not buttons:
            self._hide_buttons()
            return
        top = self._button_top or self._build_buttons()
        top.configure(background=background)
        if buttons != self._buttons or self._shown is None or self._shown[2] != place:
            assert self._bold is not None
            for child in top.winfo_children():
                child.destroy()
            gap = round(_BUTTON_GAP * self._scale())
            widths = self._button_widths(buttons)
            x = 0
            # Labels, not buttons, so that a click never moves the focus
            for button, width in zip(buttons, widths, strict=True):
                colours = _MAIN_BUTTON if button.main else _ALT_BUTTON
                label = tk.Label(
                    top,
                    text=button.label,
                    font=self._bold,
                    background=colours[0],
                    foreground=colours[1],
                    highlightthickness=1,
                    highlightbackground=colours[2],
                    highlightcolor=colours[2],
                    padx=0,
                    pady=0,
                    borderwidth=0,
                    cursor="hand2",
                )
                label.place(x=x, y=0, width=width, relheight=1.0)
                label.bind(
                    "<ButtonRelease-1>",
                    lambda _event, command=button.command: self._master.after_idle(
                        lambda: self.press(command)
                    ),
                )
                x += width + gap
            total = self._buttons_width(buttons) - gap
            # Inside the strip's border, at its right end
            left = place.x + place.width - 1 - gap - total
            top.geometry(f"{total}x{max(place.height - 2, 1)}+{left}+{place.y + 1}")
        self._buttons = buttons
        if not top.winfo_viewable():
            top.deiconify()
            top.update_idletasks()
            if not self._button_hwnd:
                self._button_hwnd = _style(top, _BUTTONS_EX_STYLE)
        # Over the strip, which showed first
        top.lift()
        top.update_idletasks()

    def _hide_buttons(self) -> None:
        self._buttons = ()
        if self._button_top is not None:
            try:
                self._button_top.withdraw()
            except tk.TclError:
                pass  # The window is already gone

    def _put(
        self, check: str, text: str, place: Room, buttons: tuple[StripButton, ...] = ()
    ) -> None:
        """Show *text* at *place*, marked and coloured for the state *check* of the check.

        Show *buttons* at the right end.
        """
        if self._shown == (check, text, place) and self._buttons == buttons:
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
        self._text.configure(background=background)
        self._fill(text, font, background, border)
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
        self._put_buttons(buttons, place, background)
        self._shown = (check, text, place)

    def _fill(self, text: str, font: tkfont.Font, background: str, border: str) -> None:
        """Show *text* in the strip.

        Each key shows flat in a grey outline, so that it does not look like a button. Each rung
        number shows in bold, in a box drawn in *border*.
        """
        assert self._text is not None and self._bold is not None
        for child in self._text.winfo_children():
            child.destroy()
        pad = round(_BOX_PAD * self._scale())
        for part in _MARKED.split(text):
            if part[:1] == KEY_OPEN:
                tk.Label(
                    self._text,
                    text=part[1:-1],
                    font=font,
                    foreground=_TEXT,
                    background=background,
                    borderwidth=0,
                    padx=pad,
                    pady=0,
                    highlightthickness=1,
                    highlightbackground=_KEY_LINE,
                    highlightcolor=_KEY_LINE,
                ).pack(side=tk.LEFT, fill=tk.Y)
            elif part[:1] == RUNG_OPEN:
                tk.Label(
                    self._text,
                    text=part[1:-1],
                    font=self._bold,
                    foreground=_TEXT,
                    background=background,
                    borderwidth=0,
                    padx=pad,
                    pady=0,
                    highlightthickness=1,
                    highlightbackground=border,
                    highlightcolor=border,
                ).pack(side=tk.LEFT, fill=tk.Y)
            elif part:
                tk.Label(
                    self._text,
                    text=part,
                    font=font,
                    foreground=_TEXT,
                    background=background,
                    borderwidth=0,
                    padx=0,
                    pady=0,
                ).pack(side=tk.LEFT)

    def _hide(self) -> None:
        if self._shown is None:
            return
        self._shown = None
        self._hide_buttons()
        if self._top is not None:
            try:
                self._top.withdraw()
            except tk.TclError:
                pass  # The window is already gone
