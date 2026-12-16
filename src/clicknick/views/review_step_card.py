"""The step card of Review Changes: a heading line, a toolbar and the full card."""

from __future__ import annotations

import re
import tkinter as tk
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from tkinter import font as tkfont
from tkinter import ttk
from typing import Literal

from ..services.review_strip import ClickStep
from ..widgets.tooltip import bind_tooltip
from .fit_text import ShortLabel
from .review_notice import bind_scroll_keys

# What a line's button does. The window maps each one to a method.
CardCommand = Literal["", "action", "load", "new_subroutine", "step_through", "go", "skip_tags"]
# The state of the Ctrl+C check. Empty for a step that has no check.
CheckMark = Literal["", "wait", "match", "differs", "elsewhere", "pasted", "unknown"]

_BORDER = "#0067b8"
_BACKGROUND = "#ffffff"
_CURRENT = "#e3f1fc"
_TEXT = "#000000"
_MUTED = "#586069"
_NOTE = "#842029"
_DONE = "#1a7f37"
_KEY = "#eceff3"
_RUNG = "#fff8c5"
_AMBER = "#9a6700"
_RED = "#cf222e"
# The colours of the step's main button
_MAIN = "#0067b8"
_MAIN_PRESSED = "#005499"
_MAIN_TEXT = "#ffffff"
# The mark of each state of the Ctrl+C check, and its colour
_MARKS: dict[str, tuple[str, str]] = {
    # Until the user copies, the place of the mark stays empty. The step tells them to copy.
    "wait": ("", _MUTED),
    "match": ("✓", _DONE),
    "differs": ("✗", _RED),
    "elsewhere": ("✓", _AMBER),
    "pasted": ("✓", _AMBER),
    "unknown": ("?", _MUTED),
}
# When the full card has too little room, the notes keep this many rows and scroll
_NOTE_ROWS_MIN = 1
# The full card opens above the toolbar, so the arrows point up to open and down to close
_STEPS_CLOSED = "Steps ▴"
_STEPS_OPEN = "Hide steps ▾"

# A card's text marks a key as ⟦Ctrl+V⟧ and a rung number as ⟪19⟫. The card draws each one
# as a small box.
_KEY_OPEN, _KEY_CLOSE = "⟦", "⟧"
_RUNG_OPEN, _RUNG_CLOSE = "⟪", "⟫"
_MARKED = re.compile(
    f"({_KEY_OPEN}[^{_KEY_CLOSE}]*{_KEY_CLOSE}|{_RUNG_OPEN}[^{_RUNG_CLOSE}]*{_RUNG_CLOSE})"
)
# A space on each side keeps the text off the box's edge. Tk never breaks a line at this space.
_PAD = " "
# While a step waits for a check, this line sums up the step by its kind. The numbered lines
# say how. The check's message takes its place.
_CTRL_C = f"{_KEY_OPEN}Ctrl+C{_KEY_CLOSE}"
_CTRL_V = f"{_KEY_OPEN}Ctrl+V{_KEY_CLOSE}"
_DELETE = f"{_KEY_OPEN}Delete{_KEY_CLOSE}"
_WAIT_HINTS = {
    "replace": (
        f"Paste over rungs: select the red rungs in CLICK and press {_CTRL_V}. To have "
        f"ClickNick check the selection first, press {_CTRL_C}."
    ),
    "add": (
        f"Add rungs: add a new empty rung in CLICK, select it and press {_CTRL_V}. To have "
        f"ClickNick check the selection first, press {_CTRL_C}."
    ),
    "delete": (
        f"Delete rungs: select the red rungs in CLICK and press {_DELETE}. To have ClickNick "
        f"check the selection first, press {_CTRL_C}."
    ),
}
_WAIT_HINT = f"To have ClickNick check the selection in CLICK, press {_CTRL_C}."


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


def unmarked(text: str) -> str:
    """Return *text* with each box as its word alone, such as ``Ctrl+V``, for a one-line label."""
    return _MARKED.sub(lambda match: match.group(0)[1:-1], text)


def check_mark(check: str) -> tuple[str, str]:
    """Return the mark of the state *check* of the Ctrl+C check, and the mark's colour."""
    return _MARKS.get(check, ("", _TEXT))


def first_sentence(text: str) -> str:
    """Return the first sentence of *text*, or its first line if that is shorter."""
    line = text.strip().split("\n", 1)[0]
    match = re.search(r"[.!?](\s|$)", line)
    return line[: match.start() + 1] if match else line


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
    """Set how *text* draws a key, a rung number and the name of a button."""
    text.tag_configure("key", background=_KEY, relief=tk.RAISED, borderwidth=1, font=bold)
    text.tag_configure("rung", background=_RUNG, relief=tk.SOLID, borderwidth=1, font=bold)
    text.tag_configure("button", background=_KEY, relief=tk.SOLID, borderwidth=1)


def _main_line(card: StepCard) -> CardLine | None:
    """Return the line whose button is the step's main action, or None.

    It is the first line with an enabled button that the card marks as the one to do now.
    If no such line exists, it is the first line with an enabled button.
    """
    lines = [line for line in card.lines if line.button and line.enabled]
    return next((line for line in lines if line.current), lines[0] if lines else None)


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
    # The state of the Ctrl+C check
    check: CheckMark = ""
    # One short line that the toolbar shows in place of the title, such as what the check found
    status: str = ""
    # The kind of step, such as "replace". It picks the line that waits for the Ctrl+C check.
    kind: str = ""
    # Whether a note asks the user to decide something, so the full card shows
    decision: bool = False
    # The step that the user carries out in CLICK. The strip on CLICK's ladder grid shows it.
    click: ClickStep | None = None

    @property
    def text(self) -> str:
        """Return every text of the card, one per line, with each box in square brackets."""
        parts = [self.title, self.where, self.message, *self.notes]
        for line in self.lines:
            parts += [line.button, line.text]
        parts.append(self.status)
        return plain("\n".join(part for part in parts if part))

    @property
    def headline(self) -> str:
        """Return what the toolbar shows in the title's place: the status, or the title."""
        return unmarked(self.status or self.title)


class StepCardView(tk.Frame):
    """Draws a step card as a heading line, and a footer with the full card over a toolbar.

    The view itself is the heading line. ``foot`` is a frame in the same parent, which the
    window packs at the bottom, under the panes. So the step's buttons sit at the bottom
    right, where ClickNick's other windows have theirs, and the card's lines sit just above
    their buttons.

    The heading line and the toolbar never change height. The heading line holds the mark of
    the Ctrl+C check, where the step is, the title (or one short line in its place) and, at
    the right end, the window's progress. The toolbar holds, from the left, what the window
    puts in ``info``, then at the right end what it puts in ``tools``, a button that opens the
    notes, the buttons of the card's lines, and Steps ▴, which opens and closes the full card.
    The button of the step's main action is blue.

    The full card holds the message, the notes and the numbered lines. The lines are never
    cut. If the card gets less height than it needs (``fit``), only the notes shrink, and
    they scroll.
    """

    def __init__(self, parent: tk.Misc, commands: Mapping[str, Callable[[], None]]):
        super().__init__(parent)
        self._commands = commands
        self._card: StepCard | None = None
        self._open = False
        self._buttons: dict[str, ttk.Button | tk.Button] = {}
        # The blue button, and the text of each button before the toolbar cut it to fit
        self._main_button: tk.Button | None = None
        self._full_texts: dict[str, str] = {}
        # The text of each numbered line. Fit sets the height of each one to its rows.
        self._line_texts: list[tk.Text] = []
        base = self._base = tkfont.nametofont("TkDefaultFont", root=self)
        self._bold = base.copy()
        self._bold.configure(weight="bold")
        self._title_font = self._bold.copy()
        self._title_font.configure(size=base.cget("size") + 1)
        self._row = base.metrics("linespace")
        self._number_width = self._bold.measure("0") * 3

        # The heading line says what to do in CLICK. It holds no buttons.
        head = self._head = ttk.Frame(self)
        head.pack(fill=tk.X)
        head.columnconfigure(2, weight=1)
        # The mark is as wide as its widest text, so the title never moves
        width = max(self._bold.measure(text) for text, _colour in _MARKS.values()) + 8
        self._mark_box = tk.Frame(head, width=width, height=self._row + 4)
        self._mark_box.grid_propagate(False)
        self._mark_box.pack_propagate(False)
        self._mark_box.grid(row=0, column=0, sticky="w", padx=(0, 4))
        self._mark = tk.Label(self._mark_box, font=self._bold, anchor="w", padx=0, pady=0)
        self._mark.pack(fill=tk.BOTH, expand=True)
        self._where = tk.Label(head, font=self._title_font, anchor="w", padx=0, pady=0)
        self._title = tk.Label(
            head, font=self._title_font, anchor="w", justify=tk.LEFT, padx=0, pady=0, width=1
        )
        self._title.grid(row=0, column=2, sticky="ew")
        # The window shows how far the user has got here, at the right end
        self.progress = ttk.Label(head, text="")
        self.progress.grid(row=0, column=3, sticky="e", padx=(10, 0))

        # The footer: the full card, when it is open, over the toolbar
        self.foot = ttk.Frame(parent)
        # The window puts short labels in `info`, at the left, where they take the free width.
        # Everything else sits together at the right end: the controls that move through the
        # differences (`tools`), then the step's buttons.
        bar = self._bar = ttk.Frame(self.foot)
        bar.pack(side=tk.BOTTOM, fill=tk.X)
        bar.columnconfigure(0, weight=1)
        self.tools = ttk.Frame(bar)
        self.tools.grid(row=0, column=1, sticky="e", padx=(6, 0))
        # Buttons in `tools` that the user can do without, such as Copy Diff. When the toolbar
        # is too narrow, it hides them, the last one first. Each one is packed at the left,
        # 6 pixels after the widget before it.
        self.spare: list[tk.Widget] = []
        # A label here gives up its width first when the toolbar is narrow
        self.info_row = ttk.Frame(bar, width=1)
        # The labels in `info` that hide when they have too little room. While one is
        # hidden, its text shows at the end of the card's notes.
        self.info_labels: list[ShortLabel] = []
        self.info_row.grid(row=0, column=0, sticky="ew")
        self._notes_btn = ttk.Button(bar, command=self._open_notes)
        self._button_row = ttk.Frame(bar)
        self._button_row.grid(row=0, column=3, sticky="e", padx=(6, 0))
        self._steps_btn = ttk.Button(bar, text=_STEPS_CLOSED, command=self.toggle)
        self._steps_btn.grid(row=0, column=4, sticky="e", padx=(6, 0))
        for widget in (self._mark, self._title):
            bind_tooltip(widget, self._tooltip)
        # Each title, as it was before it was cut to fit
        self._headline = ""

        full = self._full = tk.Frame(
            self.foot,
            background=_BACKGROUND,
            highlightbackground=_BORDER,
            highlightcolor=_BORDER,
            highlightthickness=2,
            padx=8,
            pady=4,
        )
        self._notes_frame = tk.Frame(full, background=_BACKGROUND)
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
        self._notes.tag_configure("hint", foreground=_MUTED)
        _box_tags(self._notes, self._bold)
        self._notes_scroll = ttk.Scrollbar(
            self._notes_frame, orient=tk.VERTICAL, command=self._notes.yview
        )
        self._notes.configure(yscrollcommand=self._notes_scroll.set)
        self._notes_more = self._label(
            self._notes_frame, foreground=_NOTE, font=self._bold, text="Scroll to read every note"
        )
        self._lines = tk.Frame(full, background=_BACKGROUND)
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

    def _tooltip(self) -> str:
        """Return the whole message, or the whole title if the toolbar cuts it."""
        card = self._card
        if card is None:
            return ""
        if card.message:
            return plain(card.message)
        return self._headline if self._title.cget("text") != self._headline else ""

    @property
    def is_open(self) -> bool:
        """Whether the full card shows."""
        return self._open

    def toggle(self) -> None:
        """Open or close the full card, as the user asked with Steps ▴ or F1."""
        command = self._commands.get("toggle")
        if command is not None:
            command()
        else:
            self.set_open(not self._open)

    def _open_notes(self) -> None:
        """Open the full card at this step only, as the "N notes" button asks."""
        command = self._commands.get("notes")
        if command is not None:
            command()
        else:
            self.set_open(True)

    def set_open(self, is_open: bool, *, squeezed: bool = False) -> None:
        """Show or hide the full card.

        *squeezed* says that the card is closed because the window is too low for it. Steps ▴
        then looks pressed, so the user sees that there is more.
        """
        self._open = is_open
        self._steps_btn.configure(text=_STEPS_OPEN if is_open else _STEPS_CLOSED)
        self._steps_btn.state(["pressed"] if squeezed and not is_open else ["!pressed"])
        if is_open:
            self._full.pack(fill=tk.X, pady=(0, 4), before=self._bar)
        else:
            self._full.pack_forget()
        self._show_notes_button()

    def _note_count(self) -> int:
        card = self._card
        if card is None:
            return 0
        # A check's result is not a note: the heading line already says it, and the tooltip on
        # its mark shows all of it
        checked = card.check not in ("", "wait")
        more = bool(card.message) and plain(card.message) != plain(card.status) and not checked
        return len(card.notes) + more

    def add_info_label(self, label: ShortLabel) -> None:
        """Add *label* to the labels whose text the card's notes show while it is hidden."""
        self.info_labels.append(label)
        label.on_hidden = self._fill_notes

    def _fill_notes(self) -> None:
        """Fill the notes of the full card: the check's message, the notes, and hidden labels."""
        card = self._card
        if card is None:
            return
        self._notes.configure(state=tk.NORMAL)
        self._notes.delete("1.0", tk.END)
        # While the step waits for a check, a line holds the place of what the check finds.
        # So the full card does not grow when the check's message comes.
        hint = ""
        if card.check == "wait" and not card.message:
            hint = _WAIT_HINTS.get(card.kind, _WAIT_HINT)
        hidden = [label.whole for label in self.info_labels if label.hidden]
        for part, tag in (
            (card.message, "message"),
            (hint, "hint"),
            ("\n".join(card.notes), ""),
            ("\n".join(hidden), ""),
        ):
            if part:
                gap = "\n" if self._notes.compare("end-1c", "!=", "1.0") else ""
                _insert_marked(self._notes, gap + part, tag)
        self._notes.configure(state=tk.DISABLED)
        if card.message or card.notes or hint or hidden:
            self._notes_frame.pack(fill=tk.X, before=self._lines)
        else:
            self._notes_frame.pack_forget()

    def _show_notes_button(self) -> None:
        count = self._note_count()
        if count and not self._open:
            self._notes_btn.configure(text="1 note" if count == 1 else f"{count} notes")
            self._notes_btn.grid(row=0, column=2, sticky="e", padx=(6, 0))
        else:
            self._notes_btn.grid_remove()

    def show(self, card: StepCard) -> None:
        """Draw *card*. Keep the keyboard focus on the same button if the card still has it."""
        if card == self._card:
            return
        # focus_get raises KeyError while a Combobox's list has the focus, because Tk made the
        # list and tkinter has no widget for it
        focus = str(self.tk.call("focus"))
        focused = next((key for key, button in self._buttons.items() if str(button) == focus), None)
        self._card = card
        text, colour = check_mark(card.check)
        self._mark.configure(text=text, foreground=colour)
        self._headline = card.headline
        self._title.configure(text=self._headline, foreground=_TEXT)
        self._where.configure(text=f"{card.where} · " if card.where else "")
        self._fill_notes()
        for child in (*self._lines.winfo_children(), *self._button_row.winfo_children()):
            child.destroy()
        self._buttons = {}
        self._main_button = None
        self._full_texts = {}
        self._line_texts = []
        number = 0
        main = _main_line(card)
        for line in card.lines:
            number += line.numbered
            self._draw_line(line, number)
            if line.button:
                self._add_button(line, default=card.check == "match", main=line is main)
        self._show_notes_button()
        if focused is not None:
            again = self._buttons.get(focused) or next(iter(self._buttons.values()), None)
            if again is not None:
                again.focus_set()

    def _add_button(self, line: CardLine, *, default: bool, main: bool) -> None:
        """Put the line's button in the toolbar.

        The *main* button is blue with white text, so it is the one that the eye finds first.
        """
        shown = f"✓ {line.button}" if line.done else line.button
        command = self._commands.get(line.command, lambda: None)
        state = tk.NORMAL if line.enabled else tk.DISABLED
        button: ttk.Button | tk.Button
        if main:
            button = tk.Button(
                self._button_row,
                text=shown,
                state=state,
                command=command,
                font=self._bold,
                background=_MAIN,
                foreground=_MAIN_TEXT,
                activebackground=_MAIN_PRESSED,
                activeforeground=_MAIN_TEXT,
                relief=tk.FLAT,
                borderwidth=0,
                padx=12,
                pady=3,
                cursor="hand2",
            )
            self._main_button = button
        else:
            button = ttk.Button(self._button_row, text=shown, state=state, command=command)
        if default and line.enabled and line.button.startswith("Next"):
            button.configure(default="active")
        button.pack(side=tk.LEFT, padx=(4, 0))
        self._full_texts[str(button)] = shown
        # A button that the toolbar cut to fit shows its whole text when the mouse rests on it
        bind_tooltip(button, lambda: shown if button.cget("text") != shown else "")
        if line.enabled:
            self._buttons.setdefault(line.command, button)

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
        if not (line.text or line.button):
            return
        text = tk.Text(
            row,
            wrap=tk.WORD,
            height=1,
            width=1,
            font=self._base,
            background=background,
            foreground=_TEXT if line.enabled or not line.button else _MUTED,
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
        if line.button:
            # The button is in the toolbar. The line names it, so the user knows which one.
            text.insert(tk.END, f"{_PAD}{line.button}{_PAD}", "button")
            if line.text:
                text.insert(tk.END, " ")
        _insert_marked(text, line.text)
        text.configure(state=tk.DISABLED)
        text.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._line_texts.append(text)

    @property
    def line_texts(self) -> list[tk.Text]:
        """The text of each line of the full card, as drawn."""
        return list(self._line_texts)

    @property
    def buttons(self) -> list[tk.Widget]:
        """The buttons of the toolbar, from the left, without Steps ▴."""
        return [child for child in self._button_row.winfo_children() if child.winfo_manager()]

    def bar_height(self) -> int:
        """Return the height of the heading line and the toolbar. Every card has the same."""
        self.update_idletasks()
        return self._head.winfo_reqheight() + self._bar.winfo_reqheight()

    def _height(self) -> int:
        """Return the height of the heading line and the footer together."""
        return self.winfo_reqheight() + self.foot.winfo_reqheight()

    def _fit_bar(self, width: int) -> None:
        """Cut the title to the width that the heading line leaves it, and end it in "…".

        Where the step is shows before the title only if the whole title fits beside it.
        """
        self._fit_toolbar(width)
        self._where.grid_remove()
        self.update_idletasks()
        others = sum(
            child.winfo_reqwidth() + 10
            for child in self._head.grid_slaves()
            if child not in (self._title, self._where)
        )
        room = max(width - others - 4, 40)
        font = self._title_font
        where = self._where.cget("text")
        if where and font.measure(self._headline) + font.measure(where) <= room:
            self._where.grid(row=0, column=1, sticky="w")
            self._title.configure(text=self._headline)
            return
        shown = self._headline
        if font.measure(shown) > room:
            while shown and font.measure(f"{shown}…") > room:
                shown = shown[:-1]
            shown = f"{shown.rstrip()}…"
        self._title.configure(text=shown)

    def _fit_toolbar(self, width: int) -> None:
        """Make the toolbar fit in *width* pixels, so that Next and Steps ▴ are always in view.

        The toolbar first shows everything. While it is too wide, it gives up these in turn:
        1. the spare buttons, such as Copy Diff;
        2. the "N notes" button, because Steps ▴ opens the same card;
        3. the part in brackets of the main button, such as "(2 rungs)";
        4. the end of the longest button text, which then ends in "…".
        """
        for widget in self.spare:
            if not widget.winfo_manager():
                widget.pack(side=tk.LEFT, padx=(6, 0))
        self._show_notes_button()
        buttons = [child for child in self._button_row.winfo_children() if child.winfo_exists()]
        for button in buttons:
            full = self._full_texts.get(str(button))
            if full is not None and button.cget("text") != full:
                button.configure(text=full)

        def too_wide() -> bool:
            self.update_idletasks()
            return self._bar.winfo_reqwidth() > width

        for widget in reversed(self.spare):
            if not too_wide():
                return
            widget.pack_forget()
        if too_wide():
            self._notes_btn.grid_remove()
        main = self._main_button
        if main is not None and too_wide():
            short = str(main.cget("text")).split(" (", 1)[0]
            main.configure(text=short)
        # Next keeps its text, so the user always finds it
        cuttable = [
            button
            for button in buttons
            if not self._full_texts.get(str(button), "").startswith("Next")
        ]
        while too_wide():
            # Cut the longest text by one character at a time
            longest = max(cuttable, key=lambda button: len(str(button.cget("text"))), default=None)
            if longest is None:
                return
            text = str(longest.cget("text")).rstrip("…")
            if len(text) <= 3:
                return  # No text is left to cut
            longest.configure(text=f"{text[:-1].rstrip()}…")

    def fit(self, width: int, height: int) -> int:
        """Fit the two rows to *width*, and the full card to *width* and *height*.

        The texts of the full card wrap to the width, and the notes shrink if the card is
        higher than *height*. Return the height that the two rows and the card then need.
        """
        self._fit_bar(width)
        if not self._open:
            self.update_idletasks()
            return self._height()
        if self._line_texts:
            self.update_idletasks()  # Each text must have its width before Tk counts its rows
            for text in self._line_texts:
                text.configure(height=_rows(text))
        if not self._notes_frame.winfo_manager():
            self.update_idletasks()
            return self._height()
        self._notes_scroll.pack_forget()
        self._notes_more.pack_forget()
        self._notes_frame.pack_propagate(True)
        self._notes.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._notes.configure(height=1, takefocus=False)
        self.update_idletasks()  # The text must have its width before Tk counts its rows
        rows = _rows(self._notes)
        self._notes.configure(height=rows)
        self.update_idletasks()
        needed = self._height()
        if needed > height and rows > _NOTE_ROWS_MIN:
            self._notes.pack_forget()
            self._notes_more.pack(side=tk.BOTTOM, fill=tk.X)
            self._notes_scroll.pack(side=tk.RIGHT, fill=tk.Y)
            self._notes.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            # The scroll bar asks for more height than one row. The notes' rows set the height.
            self._notes_frame.pack_propagate(False)
            self._hold_notes()
            # The line that says to scroll takes height too
            over = -(-(needed - height + self._notes_more.winfo_reqheight()) // self._row)
            shown = max(rows - over, _NOTE_ROWS_MIN)
            self._notes.configure(height=shown, takefocus=True)
            needed = self._hold_notes()
            # A key or a rung number in a box makes its row higher than a plain row
            while needed > height and shown > _NOTE_ROWS_MIN:
                shown -= 1
                self._notes.configure(height=shown)
                needed = self._hold_notes()
            if needed > height:
                # The scroll bar still shows that there is more
                self._notes_more.pack_forget()
                needed = self._hold_notes()
        return needed

    def _hold_notes(self) -> int:
        """Fit the notes' frame to the notes, and return the height that the card then needs."""
        self.update_idletasks()
        more = self._notes_more.winfo_reqheight() if self._notes_more.winfo_manager() else 0
        self._notes_frame.configure(height=self._notes.winfo_reqheight() + more)
        self.update_idletasks()
        return self._height()
