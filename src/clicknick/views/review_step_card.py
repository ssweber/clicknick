"""The step card of Review Changes: what to do in CLICK, as a title and numbered lines."""

from __future__ import annotations

import re
import tkinter as tk
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from tkinter import font as tkfont
from tkinter import ttk
from typing import Literal

from .review_notice import bind_scroll_keys

# What a line's button does. The window maps each one to a method.
CardCommand = Literal["", "action", "new_subroutine", "step_through", "go"]

_BORDER = "#0067b8"
_BACKGROUND = "#ffffff"
_CURRENT = "#e3f1fc"
_TEXT = "#000000"
_MUTED = "#586069"
_NOTE = "#842029"
_DONE = "#1a7f37"
_KEY = "#eceff3"
_RUNG = "#fff8c5"
# When the card has too little room, the notes keep this many rows and scroll
_NOTE_ROWS_MIN = 1

# A card's text marks a key as ⟦Ctrl+V⟧ and a rung number as ⟪19⟫. The card draws each one
# as a small box.
_KEY_OPEN, _KEY_CLOSE = "⟦", "⟧"
_RUNG_OPEN, _RUNG_CLOSE = "⟪", "⟫"
_MARKED = re.compile(
    f"({_KEY_OPEN}[^{_KEY_CLOSE}]*{_KEY_CLOSE}|{_RUNG_OPEN}[^{_RUNG_CLOSE}]*{_RUNG_CLOSE})"
)
# A space on each side keeps the text off the box's edge. Tk never breaks a line at this space.
_PAD = " "


def key(name: str) -> str:
    """Return *name*, such as ``Ctrl+V``, marked to show as a key on the card."""
    return f"{_KEY_OPEN}{name}{_KEY_CLOSE}"


def rung(number: int) -> str:
    """Return *number* marked to show as a box on the card, like CLICK's rung number."""
    return f"{_RUNG_OPEN}{number}{_RUNG_CLOSE}"


def plain(text: str) -> str:
    """Return *text* with each box as the word in square brackets, such as ``[Ctrl+V]``."""
    for mark in (_KEY_OPEN, _RUNG_OPEN):
        text = text.replace(mark, "[")
    for mark in (_KEY_CLOSE, _RUNG_CLOSE):
        text = text.replace(mark, "]")
    return text


def _insert_marked(text: tk.Text, content: str, *tags: str) -> None:
    """Insert *content* at the end of *text*, with each marked key or rung number in a box."""
    for part in _MARKED.split(content):
        if not part:
            continue
        if part[0] == _KEY_OPEN:
            text.insert(tk.END, f"{_PAD}{part[1:-1]}{_PAD}", (*tags, "key"))
        elif part[0] == _RUNG_OPEN:
            text.insert(tk.END, f"{_PAD}{part[1:-1]}{_PAD}", (*tags, "rung"))
        else:
            text.insert(tk.END, part, tags)


def _box_tags(text: tk.Text, bold: tkfont.Font) -> None:
    """Set how *text* draws a key and a rung number."""
    text.tag_configure("key", background=_KEY, relief=tk.RAISED, borderwidth=1, font=bold)
    text.tag_configure("rung", background=_RUNG, relief=tk.SOLID, borderwidth=1, font=bold)


def _rows(text: tk.Text) -> int:
    """Return how many rows *text* takes at its width, or 1 before Tk has laid it out."""
    if text.winfo_width() <= 1:
        return 1
    rows = text.tk.call(text, "count", "-update", "-displaylines", "1.0", "end")
    return max(int(rows[0] if isinstance(rows, tuple) else rows or 1), 1)


@dataclass(frozen=True)
class CardLine:
    """One numbered line of a step card: a button, a text, or both."""

    text: str = ""
    button: str = ""
    command: CardCommand = ""
    enabled: bool = True
    current: bool = False
    done: bool = False
    # False for an extra choice that is not one of the steps
    numbered: bool = True


@dataclass(frozen=True)
class StepCard:
    """What Review Changes tells the user to do."""

    title: str
    # The program, and which of its steps this is
    where: str = ""
    # What just happened, such as why a copy failed
    message: str = ""
    # What to know about the step before doing it
    notes: tuple[str, ...] = ()
    lines: tuple[CardLine, ...] = ()

    @property
    def text(self) -> str:
        """Return every text of the card, one per line, with each box in square brackets."""
        parts = [self.title, self.where, self.message, *self.notes]
        for line in self.lines:
            parts += [line.button, line.text]
        return plain("\n".join(part for part in parts if part))


class StepCardView(tk.Frame):
    """Draws a step card.

    The title and the numbered lines are never cut. If the card gets less height than it
    needs (``fit``), only the notes shrink, and they scroll.
    """

    def __init__(self, parent: tk.Misc, commands: Mapping[str, Callable[[], None]]):
        super().__init__(
            parent,
            background=_BACKGROUND,
            highlightbackground=_BORDER,
            highlightcolor=_BORDER,
            highlightthickness=2,
            padx=8,
            pady=4,
        )
        self._commands = commands
        self._card: StepCard | None = None
        self._buttons: dict[str, ttk.Button] = {}
        # Each label that wraps, and how many pixels its line takes beside it
        self._wrapped: list[tuple[tk.Label, int]] = []
        # The text of each numbered line. Fit sets the height of each one to its rows.
        self._line_texts: list[tk.Text] = []
        base = self._base = tkfont.nametofont("TkDefaultFont", root=self)
        self._bold = base.copy()
        self._bold.configure(weight="bold")
        self._title_font = self._bold.copy()
        self._title_font.configure(size=base.cget("size") + 2)
        self._row = base.metrics("linespace")
        self._number_width = self._bold.measure("0") * 3

        self._title = self._label(self, font=self._title_font)
        self._title.pack(fill=tk.X)
        self._wrapped_always = [(self._title, 0)]
        self._where = self._label(self, foreground=_MUTED)
        self._notes_frame = tk.Frame(self, background=_BACKGROUND)
        self._notes = tk.Text(
            self._notes_frame,
            wrap=tk.WORD,
            height=1,
            font=base,
            background=_BACKGROUND,
            foreground=_NOTE,
            relief=tk.FLAT,
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=_BACKGROUND,
            highlightcolor=_BORDER,
            cursor="arrow",
            takefocus=False,
        )
        bind_scroll_keys(self._notes)
        self._notes.tag_configure("message", foreground=_TEXT, font=self._bold)
        _box_tags(self._notes, self._bold)
        self._notes_scroll = ttk.Scrollbar(
            self._notes_frame, orient=tk.VERTICAL, command=self._notes.yview
        )
        self._notes.configure(yscrollcommand=self._notes_scroll.set)
        self._notes_more = self._label(
            self._notes_frame, foreground=_NOTE, font=self._bold, text="Scroll to read every note"
        )
        self._lines = tk.Frame(self, background=_BACKGROUND)
        self._lines.pack(fill=tk.X)

    @staticmethod
    def _label(parent: tk.Misc, *, foreground: str = _TEXT, **options) -> tk.Label:
        background = options.pop("background", _BACKGROUND)
        return tk.Label(
            parent,
            background=background,
            foreground=foreground,
            anchor="w",
            justify=tk.LEFT,
            padx=0,
            pady=0,
            **options,
        )

    def show(self, card: StepCard) -> None:
        """Draw *card*. Keep the keyboard focus on the same button if the card still has it."""
        if card == self._card:
            return
        # focus_get raises KeyError while a Combobox's list has the focus, because Tk made the
        # list and tkinter has no widget for it
        focus = str(self.tk.call("focus"))
        focused = next((key for key, button in self._buttons.items() if str(button) == focus), None)
        self._card = card
        self._title.configure(text=card.title)
        if card.where:
            self._where.configure(text=card.where)
            self._where.pack(fill=tk.X, after=self._title)
        else:
            self._where.pack_forget()
        self._notes.configure(state=tk.NORMAL)
        self._notes.delete("1.0", tk.END)
        for text, tag in ((card.message, "message"), ("\n".join(card.notes), "")):
            if text:
                gap = "\n" if self._notes.compare("end-1c", "!=", "1.0") else ""
                _insert_marked(self._notes, gap + text, tag)
        self._notes.configure(state=tk.DISABLED)
        if card.message or card.notes:
            self._notes_frame.pack(fill=tk.X, before=self._lines)
        else:
            self._notes_frame.pack_forget()
        for child in self._lines.winfo_children():
            child.destroy()
        self._buttons = {}
        self._wrapped = list(self._wrapped_always)
        self._line_texts = []
        number = 0
        for line in card.lines:
            number += line.numbered
            self._draw_line(line, number)
        if focused is not None:
            again = self._buttons.get(focused) or next(iter(self._buttons.values()), None)
            if again is not None:
                again.focus_set()

    def _draw_line(self, line: CardLine, number: int) -> None:
        background = _CURRENT if line.current else _BACKGROUND
        row = tk.Frame(self._lines, background=background, pady=2)
        row.pack(fill=tk.X)
        mark = "✓" if line.done else str(number) if line.numbered else ""
        box = tk.Frame(row, background=background, width=self._number_width, height=self._row + 4)
        box.pack_propagate(False)
        box.pack(side=tk.LEFT, padx=(4, 0))
        self._label(
            box,
            foreground=_DONE if line.done else _TEXT,
            background=background,
            font=self._bold,
            text=mark,
        ).pack(fill=tk.X)
        if line.button:
            button = ttk.Button(
                row,
                text=line.button,
                state=tk.NORMAL if line.enabled else tk.DISABLED,
                command=self._commands.get(line.command, lambda: None),
            )
            button.pack(side=tk.LEFT, padx=(0, 8))
            if line.enabled:
                self._buttons.setdefault(line.command, button)
        if line.text:
            text = tk.Text(
                row,
                wrap=tk.WORD,
                height=1,
                width=1,
                font=self._base,
                background=background,
                foreground=_TEXT,
                relief=tk.FLAT,
                borderwidth=0,
                highlightthickness=0,
                padx=0,
                pady=0,
                spacing1=1,
                spacing3=1,
                cursor="arrow",
                takefocus=False,
            )
            _box_tags(text, self._bold)
            _insert_marked(text, line.text)
            text.configure(state=tk.DISABLED)
            text.pack(side=tk.LEFT, fill=tk.X, expand=True)
            self._line_texts.append(text)

    @property
    def line_texts(self) -> list[tk.Text]:
        """The text of each line, as drawn."""
        return list(self._line_texts)

    def fit(self, width: int, height: int) -> int:
        """Wrap the texts to *width*, and shrink the notes if the card is higher than *height*.

        Return the height that the card then needs.
        """
        inner = max(width - 2 * (8 + 2), 100)
        for label, beside in self._wrapped:
            label.configure(wraplength=max(inner - beside - 4, 80))
        if self._line_texts:
            self.update_idletasks()  # Each text must have its width before Tk counts its rows
            for text in self._line_texts:
                text.configure(height=_rows(text))
        if self._card is None or not (self._card.message or self._card.notes):
            self.update_idletasks()
            return self.winfo_reqheight()
        self._notes_scroll.pack_forget()
        self._notes_more.pack_forget()
        self._notes.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._notes.configure(height=1, takefocus=False)
        self.update_idletasks()  # The text must have its width before Tk counts its rows
        rows = _rows(self._notes)
        self._notes.configure(height=rows)
        self.update_idletasks()
        needed = self.winfo_reqheight()
        if needed > height and rows > _NOTE_ROWS_MIN:
            self._notes.pack_forget()
            self._notes_more.pack(side=tk.BOTTOM, fill=tk.X)
            self._notes_scroll.pack(side=tk.RIGHT, fill=tk.Y)
            self._notes.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            # The line that says to scroll takes height too
            over = -(-(needed - height + self._notes_more.winfo_reqheight()) // self._row)
            self._notes.configure(height=max(rows - over, _NOTE_ROWS_MIN), takefocus=True)
            self.update_idletasks()
            needed = self.winfo_reqheight()
        return needed
