"""The list of files in Review Changes, as a column of small cards that scrolls."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from tkinter import font as tkfont
from tkinter import ttk

from .fit_text import wrap

_BACKGROUND = "#ffffff"
_LIST_BACKGROUND = "#f3f4f6"
_EDGE = "#d0d7de"
_SELECTED = "#0067b8"
_TEXT = "#24292e"
_MUTED = "#586069"
# Pixels between two cards, and inside a card around its text
_GAP = 4
_INSIDE = 6
# The key state bits of Shift, Ctrl and Alt in a Tk event on Windows
_SHIFT, _CONTROL, _ALT = 0x0001, 0x0004, 0x20000


@dataclass(frozen=True)
class FileCard:
    """What the list shows for one file."""

    # The status mark, such as "▶" for the current file
    mark: str
    name: str
    # The grey line under the name, such as "15 rungs · 4 changed"
    detail: str
    # The comment at the top of the file's CSV, or another line about the file
    comment: str = ""
    background: str | None = None
    foreground: str | None = None


class _CardView:
    """The widgets of one card."""

    def __init__(self, parent: tk.Frame, bold: tkfont.Font):
        self._bold = bold
        self._base = tkfont.nametofont("TkDefaultFont", root=parent)
        # The width that the texts were last broken for
        self._room = 0
        self.frame = tk.Frame(
            parent,
            background=_BACKGROUND,
            highlightthickness=1,
            highlightbackground=_EDGE,
            highlightcolor=_EDGE,
            padx=_INSIDE,
            pady=_INSIDE // 2,
        )
        self.frame.columnconfigure(1, weight=1)
        self.mark = tk.Label(self.frame, font=bold, anchor="w", padx=0, pady=0, width=2)
        self.mark.grid(row=0, column=0, sticky="nw")
        self.name = tk.Label(self.frame, font=bold, anchor="w", justify=tk.LEFT, padx=0, pady=0)
        self.name.grid(row=0, column=1, sticky="ew")
        self.detail = tk.Label(
            self.frame, foreground=_MUTED, anchor="w", justify=tk.LEFT, padx=0, pady=0
        )
        self.detail.grid(row=1, column=1, sticky="ew")
        self.comment = tk.Label(self.frame, anchor="w", justify=tk.LEFT, padx=0, pady=0)
        self.card: FileCard | None = None

    @property
    def widgets(self) -> tuple[tk.Widget, ...]:
        return (self.frame, self.mark, self.name, self.detail, self.comment)

    def show(self, card: FileCard, *, selected: bool) -> None:
        background = card.background or _BACKGROUND
        foreground = card.foreground or _TEXT
        edge = _SELECTED if selected else _EDGE
        self.frame.configure(
            background=background,
            highlightthickness=2 if selected else 1,
            highlightbackground=edge,
            highlightcolor=edge,
        )
        self.mark.configure(text=card.mark, background=background, foreground=foreground)
        self.name.configure(background=background, foreground=foreground)
        self.detail.configure(background=background)
        self.comment.configure(background=background, foreground=foreground)
        if card.comment:
            self.comment.grid(row=2, column=1, sticky="ew")
        else:
            self.comment.grid_remove()
        self.card = card
        self._break_lines()

    def wrap(self, width: int) -> None:
        """Break the texts of the card into lines for a card *width* pixels wide."""
        room = max(width - 2 * _INSIDE - 4 - self.mark.winfo_reqwidth(), 20)
        if room != self._room:
            self._room = room
            self._break_lines()

    def _break_lines(self) -> None:
        """Show the card's texts, broken into lines that fit the card's width.

        A line breaks only after a space or a "/". A word that is too wide ends in "…".
        Tk's own wrap would break a long name in the middle of a word.
        """
        card = self.card
        if card is None or self._room == 0:
            return
        for label, text, font in (
            (self.name, card.name, self._bold),
            (self.detail, card.detail, self._base),
            (self.comment, card.comment, self._base),
        ):
            label.configure(text=wrap(text, font, self._room))


class FileList(tk.Frame):
    """Shows each file as a small card, one under the other, and scrolls when they do not fit.

    A card shows the file's status mark and name, a grey line, and the CSV's comment if the
    file has one. A click on a card selects it. With the list focused, the Up and Down
    arrows, Page Up, Page Down, Home and End select another card. Each of these calls
    *on_select* with the card's index. ``select`` changes the selection without a call.
    """

    def __init__(self, parent: tk.Misc, on_select: Callable[[int], None]):
        super().__init__(parent, background=_LIST_BACKGROUND)
        self._on_select = on_select
        self._bold = tkfont.nametofont("TkDefaultFont", root=self).copy()
        self._bold.configure(weight="bold")
        self._base = tkfont.nametofont("TkDefaultFont", root=self)
        self._cards: list[FileCard] = []
        self._views: list[_CardView] = []
        self._selected: int | None = None
        self.canvas = tk.Canvas(
            self,
            background=_LIST_BACKGROUND,
            highlightthickness=1,
            highlightbackground=_LIST_BACKGROUND,
            highlightcolor=_SELECTED,
            borderwidth=0,
            takefocus=True,
            width=1,
        )
        self.scroll = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._scrolled)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._inner = tk.Frame(self.canvas, background=_LIST_BACKGROUND)
        self._window = self.canvas.create_window(_GAP, _GAP, window=self._inner, anchor="nw")
        self._inner.bind("<Configure>", lambda _event: self._update_region())
        self.canvas.bind("<Configure>", lambda _event: self._fit_width())
        for widget in (self.canvas, self._inner):
            widget.bind("<MouseWheel>", self._wheel)
            widget.bind("<Button-1>", lambda _event: self.canvas.focus_set())
        for key, move in (
            ("Up", lambda: self._move(-1)),
            ("Down", lambda: self._move(1)),
            ("Prior", lambda: self._move(-self._page())),
            ("Next", lambda: self._move(self._page())),
            ("Home", lambda: self._move_to(0)),
            ("End", lambda: self._move_to(len(self._cards) - 1)),
        ):
            self.canvas.bind(f"<{key}>", lambda event, move=move: self._on_key(event, move))

    # ------------------------------------------------------------------
    # What the list shows
    # ------------------------------------------------------------------

    @property
    def cards(self) -> list[FileCard]:
        """The cards as shown, from the top."""
        return list(self._cards)

    @property
    def selected(self) -> int | None:
        """The index of the selected card, or None."""
        return self._selected

    def show(self, cards: Sequence[FileCard]) -> None:
        """Show *cards*, from the top. The selection stays on the same index if it still exists."""
        cards = list(cards)
        if self._selected is not None and self._selected >= len(cards):
            self._selected = None
        while len(self._views) < len(cards):
            view = _CardView(self._inner, self._bold)
            index = len(self._views)
            for widget in view.widgets:
                widget.bind("<Button-1>", lambda _event, index=index: self._click(index))
                widget.bind("<MouseWheel>", self._wheel)
            view.frame.pack(fill=tk.X, pady=(0, _GAP))
            self._views.append(view)
        while len(self._views) > len(cards):
            self._views.pop().frame.destroy()
        for index, (view, card) in enumerate(zip(self._views, cards, strict=True)):
            if view.card != card or self._was_selected(view) != (index == self._selected):
                view.show(card, selected=index == self._selected)
        self._cards = cards
        self._fit_width()

    @staticmethod
    def _was_selected(view: _CardView) -> bool:
        return int(view.frame.cget("highlightthickness")) == 2

    def select(self, index: int | None) -> None:
        """Select the card at *index*, or no card if it is None. This does not call on_select."""
        if index is not None and not 0 <= index < len(self._cards):
            index = None
        old, self._selected = self._selected, index
        for changed in (old, index):
            if changed is not None and changed < len(self._views):
                self._views[changed].show(self._cards[changed], selected=changed == index)

    def see(self, index: int) -> None:
        """Scroll the list so that the card at *index* is in view."""
        if not 0 <= index < len(self._views):
            return
        self.update_idletasks()
        frame = self._views[index].frame
        total = max(self._inner.winfo_reqheight() + 2 * _GAP, 1)
        top, bottom = frame.winfo_y() + _GAP, frame.winfo_y() + frame.winfo_height() + 2 * _GAP
        seen = self.canvas.winfo_height()
        first = round(self.canvas.canvasy(0))
        if top < first:
            self.canvas.yview_moveto((top - _GAP) / total)
        elif bottom > first + seen:
            self.canvas.yview_moveto(max(bottom - seen, 0) / total)

    def wanted_width(self, most: int) -> int:
        """Return how wide the list must be for its longest name and grey line, up to *most*."""
        self.update_idletasks()
        mark = self._bold.measure("▶") + 8
        texts = [self._bold.measure(card.name) for card in self._cards]
        texts += [self._base.measure(card.detail) for card in self._cards]
        widest = max(texts, default=0)
        width = widest + mark + 2 * _INSIDE + 4 + 2 * _GAP + 2
        return min(width, most)

    # ------------------------------------------------------------------
    # Layout and scrolling
    # ------------------------------------------------------------------

    def _fit_width(self) -> None:
        """Make the cards as wide as the list, and wrap their texts to that width."""
        width = max(self.canvas.winfo_width() - 2 * _GAP - 2, 1)
        self.canvas.itemconfigure(self._window, width=width)
        for view in self._views:
            view.wrap(width)
        self._update_region()

    def _update_region(self) -> None:
        height = self._inner.winfo_reqheight() + _GAP
        self.canvas.configure(scrollregion=(0, 0, 1, height))
        self._show_scroll(height > self.canvas.winfo_height() > 1)

    def _show_scroll(self, needed: bool) -> None:
        if needed and not self.scroll.winfo_manager():
            self.scroll.pack(side=tk.RIGHT, fill=tk.Y, before=self.canvas)
        elif not needed and self.scroll.winfo_manager():
            self.scroll.pack_forget()
            self.canvas.yview_moveto(0)

    def _scrolled(self, first: str, last: str) -> None:
        self.scroll.set(first, last)

    def _wheel(self, event: tk.Event) -> str:
        if self.scroll.winfo_manager():
            self.canvas.yview_scroll(-round(event.delta / 120) * 3, "units")
        return "break"

    # ------------------------------------------------------------------
    # The user's choice
    # ------------------------------------------------------------------

    def _click(self, index: int) -> None:
        self.canvas.focus_set()
        self._choose(index)

    def _choose(self, index: int) -> None:
        self.select(index)
        self.see(index)
        self._on_select(index)

    def _page(self) -> int:
        """Return how many cards one page of the list holds, at least 1."""
        if not self._views:
            return 1
        height = max(view.frame.winfo_height() + _GAP for view in self._views)
        return max(self.canvas.winfo_height() // max(height, 1), 1)

    def _move(self, step: int) -> None:
        if not self._cards:
            return
        start = self._selected if self._selected is not None else (-1 if step > 0 else 0)
        self._move_to(start + step)

    def _move_to(self, index: int) -> None:
        if not self._cards:
            return
        index = max(min(index, len(self._cards) - 1), 0)
        if index != self._selected:
            self._choose(index)

    @staticmethod
    def _on_key(event: tk.Event, move: Callable[[], None]) -> str | None:
        # Alt with an arrow is only for the window, which goes through the differences
        if int(event.state) & (_SHIFT | _CONTROL | _ALT):
            return None
        move()
        return "break"
