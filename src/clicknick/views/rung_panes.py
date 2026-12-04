"""The two panes of Review Changes: the rungs in CLICK before a paste and after it, side by side."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from tkinter import font as tkfont
from tkinter import ttk

from ..services.rung_diff import (
    MORE_RUNGS,
    MorePlace,
    MoreRungs,
    PaneRow,
    RungPanes,
    ShownRung,
    more_bar,
)
from .review_notice import LayoutTimer, bind_scroll_keys

# GitHub Desktop's light diff colours
_TEXT = "#24292e"
_MUTED = "#586069"
_STRIP_BACKGROUND = "#fff3cd"
_STRIP_TEXT = "#664d03"
_EDGE = "#a0a0a0"
_FOCUS = "#0067b8"
_BAR_BACKGROUND = "#e8ebef"
_BAR_TEXT = "#4d5761"
# The grey lines that keep the two sides lined up, opposite rungs that only one side has
_FILLER = "#f3f4f6"
_MARGIN = 5  # Pixels left of the numbers, where the current difference's bar goes
# Characters in the gutter: a rung's number, its mark, and a space on each side of the mark
_GUTTER = 9
_PAD = 4  # Pixels between the gutter and a rung's text
_MARKS = {"goes": "-", "new": "+", "same": " "}
_PRESS = ("<Button-1>", "<Return>", "<KP_Enter>", "<space>")
# Pixels that one step of the sideways scroll bar's arrows, or of Shift and the wheel, moves
_SIDEWAYS_STEP = 40
# Bits that are set in an event's state while a key is down
_SHIFT, _CONTROL, _ALT = 0x1, 0x4, 0x20000


@dataclass(frozen=True)
class PanesContent:
    """What the two panes show."""

    now_heading: str = ""
    after_heading: str = ""
    panes: RungPanes = RungPanes()
    # A text under the headings, or all there is if there are no rungs
    note: str = ""
    # What the user does to the rungs that go away, such as "paste or delete". Empty if the
    # user does nothing to them here, so a rung out of view needs no warning.
    check: str = ""
    # Whether the panes may leave out the unchanged rungs and draw one line per rung when
    # there is little room
    trim: bool = False
    # The difference to scroll to and mark. None if the panes show one difference.
    block: int | None = None
    # Which program and difference the panes show
    about: object = None


def _unchanged(row: PaneRow) -> bool:
    """Return whether *row* is an unchanged rung beside a difference, which the panes may leave out."""
    return all(
        len(side) == 1
        and side[0].more is None
        and side[0].state == "same"
        and side[0].block is None
        for side in (row.now, row.after)
    )


def _bar_of(row: PaneRow) -> MoreRungs | None:
    """Return the bar that *row* is, or None if it is not a bar."""
    side = row.now or row.after
    return side[0].more if len(side) == 1 else None


def _where(text: tk.Text) -> tuple[int, int]:
    """Return the line at the top of *text*, and how many of its pixels are above the top."""
    line = int(text.index("@0,0").split(".")[0])
    top = text.dlineinfo(f"{line}.0")
    return line, -top[1] if top else 0


def _go_to(text: tk.Text, where: tuple[int, int]) -> None:
    """Scroll *text* to what ``_where`` returned for it or for a text with the same lines."""
    line, pixels = where
    text.yview(f"{line}.0")
    if pixels:
        text.yview_scroll(pixels, "pixels")


def _lines_of(rung: ShownRung, short: bool) -> int:
    """Return how many lines *rung* takes in a pane."""
    if rung.more is not None or short:
        return 1
    return rung.text.count("\n") + 1


class _Pane:
    """One side's rungs, drawn as text that does not wrap.

    A gutter on the left holds each rung's number and mark, the bars and the blue edge of
    the current difference. It never scrolls sideways, as in WinMerge. The rungs' text is as
    wide as the longest line of either side. It sits in a frame (``clip``) of the side's
    width, and the view moves it sideways, so the two sides always scroll sideways together.

    The gutter and the text hold the same lines, line for line, with the same heights. Each
    follows the other's scroll up and down.
    """

    def __init__(
        self,
        view: RungPanesView,
        parent: tk.Misc,
        on_gutter: Callable[[int], None],
        on_more: Callable[[MoreRungs], None],
        *,
        bars_take_focus: bool,
    ):
        self._view = view
        self._heading_font = tkfont.nametofont("TkDefaultFont", root=parent).copy()
        self._heading_font.configure(weight="bold")
        self.heading = tk.Label(
            view.headings, anchor="w", justify=tk.LEFT, font=self._heading_font, padx=0, pady=1
        )
        # The pane's frame, with its border: the gutter, then the frame that shows part of the
        # text. The text moves sideways inside that frame.
        self.body = tk.Frame(parent, highlightthickness=1, highlightbackground=_EDGE)
        self._font = tkfont.Font(root=parent, family="Consolas", size=10)
        # A bar is thinner than a line of a rung, so it does not look like one
        self._bar_font = tkfont.nametofont("TkDefaultFont", root=parent).copy()
        self._bar_font.configure(size=8)
        texts = {
            "font": self._font,
            "wrap": tk.NONE,
            "height": 1,
            "state": tk.DISABLED,
            "background": "#ffffff",
            "foreground": _TEXT,
            "borderwidth": 0,
            "highlightthickness": 0,
            "padx": 0,
            "pady": 0,
        }
        # The view sets the body's height, so what it holds does not change it
        self.body.pack_propagate(False)
        self.gutter = tk.Text(self.body, width=_GUTTER, takefocus=False, cursor="arrow", **texts)
        self.gutter.pack(side=tk.LEFT, fill=tk.Y)
        self.clip = tk.Frame(self.body, background="#ffffff")
        self.clip.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        # Tab goes in stacking order, from the bottom: the text first, then the bars in the
        # gutter
        self.gutter.lift(self.clip)
        self.text = tk.Text(self.clip, width=1, takefocus=True, **texts)
        bind_scroll_keys(self.text)
        for sequence, edge in (("<FocusIn>", _FOCUS), ("<FocusOut>", _EDGE)):
            self.text.bind(
                sequence,
                lambda _event, edge=edge: self.body.configure(highlightbackground=edge),
                add="+",
            )
        self.text.place(x=0, y=0, relheight=1, width=1)
        # True while the gutter or the text follows the other's scroll
        self._following = False
        self.gutter.configure(yscrollcommand=lambda *_view: self._follow(self.gutter, self.text))
        for text in (self.gutter, self.text):
            # Tags configured later draw on top, so the word tags come after the line tags
            text.tag_configure("same", foreground=_MUTED)
            text.tag_configure("kept", foreground=_TEXT)
            # The colour of a line also fills the margin at its left
            text.tag_configure("goes", background="#ffeef0", lmargincolor="#ffeef0")
            text.tag_configure("new", background="#e6ffed", lmargincolor="#e6ffed")
            text.tag_configure("goes_gutter", background="#ffdce0")
            text.tag_configure("new_gutter", background="#cdffd8")
            text.tag_configure("goes_word", background="#fdb8c0")
            text.tag_configure("new_word", background="#acf2bd")
            text.tag_configure(
                "skipped", background="#f6f8fa", lmargincolor="#f6f8fa", foreground="#959da5"
            )
            text.tag_configure("filler", background=_FILLER, lmargincolor=_FILLER)
            # The tag covers the bar's line break too, so the grey goes to the right edge
            text.tag_configure(
                "bar",
                background=_BAR_BACKGROUND,
                lmargincolor=_BAR_BACKGROUND,
                font=self._bar_font,
            )
        self.gutter.tag_configure("margin", lmargin1=_MARGIN)
        self.gutter.tag_configure("current", lmargincolor="#0969da")
        self.text.tag_configure("margin", lmargin1=_PAD)
        # The spacers that make each bar's line in the text as high as the bar in the gutter
        self._spacers: list[tk.Frame] = []
        self._on_gutter = on_gutter
        self._on_more = on_more
        self._bars_take_focus = bars_take_focus
        # The bar that shows each MoreRungs
        self._more: dict[MoreRungs, tk.Label] = {}
        # The line range (first, last) of each rung drawn, by its place in the list
        self._lines: list[tuple[int, int]] = []
        self._rungs: Sequence[ShownRung] = ()
        # The number of characters in the longest line drawn
        self.longest = 0
        # Whether the last drawing has one line per rung
        self.short = False

    def winfo_toplevel(self) -> tk.Misc:
        return self.text.winfo_toplevel()

    def update_idletasks(self) -> None:
        self.text.update_idletasks()

    def draw(
        self,
        rows: Sequence[tuple[Sequence[ShownRung], int]],
        *,
        short: bool = False,
        block: int | None = None,
    ) -> None:
        """Draw each row's rungs, then grey lines until the row takes its number of lines.

        If *short* is set, draw one line per rung.
        """
        both = (self.gutter, self.text)
        for label in (*self._more.values(), *self._spacers):
            label.destroy()
        self._more = {}
        self._spacers = []
        for text in both:
            text.configure(state=tk.NORMAL)
            text.delete("1.0", tk.END)
            for tag in text.tag_names():
                if tag.startswith(("block", "press")):
                    text.tag_delete(tag)
        rungs: list[ShownRung] = []
        self._rungs = rungs
        self._lines = []
        self.short = short
        self.longest = 0
        for items, lines in rows:
            used = 0
            for rung in items:
                self._new_line()
                first = int(self.text.index("end-1c").split(".")[0])
                if rung.more is not None:
                    self._draw_bar(rung.more, rung.text)
                else:
                    self._draw_rung(rung, rung.summary if short else rung.text, marked=not short)
                last = int(self.text.index("end-1c").split(".")[0])
                rungs.append(rung)
                self._lines.append((first, last))
                used += last - first + 1
                if block is not None and rung.block == block:
                    self.gutter.tag_add("current", f"{first}.0", f"{last}.end")
            for _ in range(lines - used):
                self._new_line()
                for text in both:
                    start = text.index("end-1c")
                    text.insert(tk.END, " ")
                    text.tag_add("filler", start, f"{start} lineend + 1c")
        for place, (rung, (first, _last)) in enumerate(zip(rungs, self._lines, strict=True)):
            if rung.more is not None:
                for text in both:
                    text.tag_add("bar", f"{first}.0", f"{first + 1}.0")
                    text.tag_add(f"press{place}", f"{first}.0", f"{first + 1}.0")
        for text in both:
            text.tag_lower("margin")
            text.tag_add("margin", "1.0", tk.END)
            text.configure(state=tk.DISABLED)

    def _new_line(self) -> None:
        """Start a new line in the gutter and in the text, unless both are empty."""
        for text in (self.gutter, self.text):
            if text.compare("end-1c", "!=", "1.0"):
                text.insert(tk.END, "\n")

    def _draw_bar(self, more: MoreRungs, shown: str) -> None:
        """Draw a grey bar that shows more rungs. Tab reaches it, and Enter or Space presses it.

        Its label is in the gutter. A spacer of the label's height makes the bar's line in the
        text as high as in the gutter.
        """
        text = self.text
        label = tk.Label(
            self.gutter,
            text=shown,
            font=self._bar_font,
            foreground=_BAR_TEXT,
            background=_BAR_BACKGROUND,
            cursor="hand2",
            takefocus=self._bars_take_focus,
            borderwidth=0,
            highlightthickness=0,
            padx=2,
            pady=0,
        )
        for sequence, fore, back in (
            ("<FocusIn>", "#ffffff", _FOCUS),
            ("<FocusOut>", _BAR_TEXT, _BAR_BACKGROUND),
        ):
            label.bind(
                sequence,
                lambda _event, fore=fore, back=back: label.configure(
                    foreground=fore, background=back
                ),
            )

        def _press(_event: tk.Event) -> str:
            self._on_more(more)
            return "break"  # The bar is gone

        for sequence in _PRESS:
            label.bind(sequence, _press)
        label.bind(
            "<MouseWheel>",
            lambda event: text.event_generate("<MouseWheel>", delta=event.delta),
        )
        place = len(self._lines)
        for widget, cursor in ((text, "xterm"), (self.gutter, "arrow")):
            widget.tag_bind(f"press{place}", "<Button-1>", _press)
            widget.tag_bind(
                f"press{place}", "<Enter>", lambda _e, w=widget: w.configure(cursor="hand2")
            )
            widget.tag_bind(
                f"press{place}", "<Leave>", lambda _e, w=widget, c=cursor: w.configure(cursor=c)
            )
        self.gutter.window_create(tk.END, window=label)
        spacer = tk.Frame(
            text,
            height=label.winfo_reqheight(),
            width=1,
            background=_BAR_BACKGROUND,
            takefocus=False,
        )
        text.window_create(tk.END, window=spacer)
        self._spacers.append(spacer)
        self._more[more] = label

    def _draw_rung(self, rung: ShownRung, shown: str, *, marked: bool) -> None:
        text, gutter = self.text, self.gutter
        if rung.state != "same":
            tag = rung.state
        elif rung.block is None:
            tag = "same"
        else:
            tag = "skipped" if rung.number is None else "kept"
        number_tags: tuple[str, ...] = (tag, f"{tag}_gutter")
        if rung.block is not None:
            bound = f"block{rung.block}"
            number_tags = (*number_tags, bound)
            gutter.tag_bind(
                bound, "<Button-1>", lambda _event, block=rung.block: self._on_gutter(block)
            )
            gutter.tag_bind(bound, "<Enter>", lambda _event: gutter.configure(cursor="hand2"))
            gutter.tag_bind(bound, "<Leave>", lambda _event: gutter.configure(cursor="arrow"))
        for index, line in enumerate(shown.split("\n")):
            if index:
                # The line break takes the line's colour, so the colour goes to the right edge
                text.insert(tk.END, "\n", tag)
                gutter.insert(tk.END, "\n", number_tags)
            number = str(rung.number) if rung.number is not None and not index else ""
            mark = "◀" if rung.rung is None else _MARKS[rung.state]
            gutter.insert(tk.END, f"{number:>5} {mark} ", number_tags)
            column = 0
            for start, end in rung.words.get(index, ()) if marked else ():
                text.insert(tk.END, line[column:start], tag)
                text.insert(tk.END, line[start:end], (tag, f"{tag}_word"))
                column = end
            text.insert(tk.END, line[column:], tag)
            self.longest = max(self.longest, len(line))
        if tag != "same":
            # The last line's colour also goes to the right edge
            text.tag_add(tag, "end-1c")
            gutter.tag_add(f"{tag}_gutter", "end-1c")

    def content_width(self) -> int:
        """Return how many pixels wide the longest line of text is."""
        return _PAD + self._font.measure("0") * (self.longest + 1)

    def numbers(self, line: int) -> str:
        """Return what the gutter shows on *line*: a rung's number and mark, or nothing."""
        return self.gutter.get(f"{line}.0", f"{line}.end")

    def follow_text(self) -> None:
        """Scroll the gutter to the text's place, after the text scrolls."""
        self._follow(self.text, self.gutter)

    def _follow(self, source: tk.Text, target: tk.Text) -> None:
        """Scroll *target* to the line and pixel at the top of *source*.

        Both hold the same lines with the same heights, so they then show the same rows.
        """
        if self._following:
            return
        where = _where(source)
        if _where(target) == where:
            return
        self._following = True
        try:
            _go_to(target, where)
        finally:
            self._following = False

    def set_width(self, width: int, x: int) -> None:
        """Make the text *width* pixels wide, and show it from *x* pixels in."""
        self.text.place_configure(x=-x, width=width)

    def row_height(self) -> int:
        return self._font.metrics("linespace")

    def bar_height(self) -> int:
        """Return how high a bar's line is: the height of its label, or of a line of text."""
        return max(self._bar_font.metrics("linespace"), self.row_height())

    def _pixels(self, start: str, end: str) -> int:
        rows = self.text.tk.call(self.text, "count", "-update", "-ypixels", start, end)
        return int(rows[0] if isinstance(rows, tuple) else rows)

    def needed(self) -> int:
        """Return how many pixels high the body must be to show everything."""
        return self._pixels("1.0", "end") + 2

    def scrolled(self) -> int:
        """Return how many pixels of the text are above the top of the pane."""
        top = self.text.dlineinfo("@0,0")
        return self._pixels("1.0", "@0,0 display linestart") - (top[1] if top else 0)

    def set_height(self, height: int) -> None:
        """Make both panes *height* pixels high. Hide them if that is 0."""
        self._view.set_body_height(height)

    def height(self) -> int:
        """Return how high the panes are, or 0 if they are hidden."""
        return self._view.body_height()

    def where(self) -> tuple[int, int]:
        """Return the line at the top of the pane, and how many of its pixels are above the top."""
        return _where(self.text)

    def go_to(self, where: tuple[int, int]) -> None:
        """Scroll to what ``where`` returned for this pane or the other one."""
        _go_to(self.text, where)

    def scroll_to(self, block: int | None) -> None:
        """Bring the difference *block* to the top, or go to the top if it is not drawn."""
        for rung, (first, _last) in zip(self._rungs, self._lines, strict=True):
            if block is not None and rung.block == block:
                self.text.yview(f"{first}.0")
                return
        self.text.yview_moveto(0)

    def top(self) -> tuple[ShownRung, int, int] | None:
        """Return the rung at the top, and the line and column of it. None if it is not scrolled."""
        if self.text.yview()[0] <= 0:
            return None
        line, column = (int(part) for part in self.text.index("@0,0").split("."))
        found = None
        for rung, (first, _last) in zip(self._rungs, self._lines, strict=True):
            if first > line:
                break
            found = (rung, line - first, column)
        return found

    def scroll_back(self, top: tuple[ShownRung, int, int] | None) -> None:
        """Scroll to what ``top`` returned, if the rung is still drawn."""
        if top is None:
            return
        wanted, line, column = top
        for rung, (first, last) in zip(self._rungs, self._lines, strict=True):
            if rung == wanted:
                self.text.yview(f"{min(first + line, last)}.{column}")
                return

    def focused(self) -> MoreRungs | None:
        """Return the bar that has the keyboard focus, or None."""
        # focus_get raises KeyError while a Combobox's list has the focus
        focus = str(self.text.tk.call("focus"))
        return next((more for more, label in self._more.items() if str(label) == focus), None)

    def focus_again(self, more: MoreRungs | None) -> None:
        """Focus the bar *more* after the pane is drawn again, or the pane if it is not in view."""
        if more is None:
            return
        # The gutter follows the text's scroll at idle time, so it may not have yet
        self.follow_text()
        for again, label in self._more.items():
            if again.place == more.place and self.gutter.dlineinfo(str(label)):
                label.focus_set()
                return
        self.text.focus_set()

    def anchor(self, place: MorePlace) -> tuple[ShownRung, int] | None:
        """Return the rung that stays where it is when the bar at *place* shows more rungs.

        Also return how many pixels below the top of the pane the rung starts. The rung is the
        first rung of a difference that is in view, or the first rung in view. For a bar above
        a difference, rungs below the bar come first. None if no rung is in view.
        """
        bar = next(
            (i for i, rung in enumerate(self._rungs) if rung.more and rung.more.place == place),
            None,
        )
        if bar is None:
            return None
        in_view = []
        for index, (rung, (first, _last)) in enumerate(zip(self._rungs, self._lines, strict=True)):
            info = self.text.dlineinfo(f"{first}.0") if rung.more is None else None
            if info is not None:
                in_view.append((index, rung, info[1]))
        choices = [entry for entry in in_view if entry[1].block is not None] + in_view
        if place[1] == "above":
            choices = [entry for entry in choices if entry[0] > bar] + choices
        if not choices:
            return None
        _index, rung, pixels = choices[0]
        return rung, pixels

    def scroll_to_anchor(self, anchor: tuple[ShownRung, int]) -> None:
        """Scroll so that the rung that ``anchor`` returned is where it was."""
        wanted, pixels = anchor
        for rung, (first, _last) in zip(self._rungs, self._lines, strict=True):
            if rung == wanted:
                self._scroll_from_top(self._pixels("1.0", f"{first}.0") - pixels)
                return

    def grow_above(self, anchor: tuple[ShownRung, int], before: int, free: int) -> int:
        """Grow the panes to show the rungs above *anchor*, and return their height.

        The panes grow by up to *free* pixels, and the rungs in view move down by as much. So
        the bottom of the view stays where it was. They grow only as far as the start of a
        rung, so that the top of a pane is never in the middle of one.
        """
        wanted, pixels = anchor
        place = next((i for i, rung in enumerate(self._rungs) if rung == wanted), None)
        if place is None:
            return before
        # Where the top of the pane would be in the text, if the pane did not grow
        top = self._pixels("1.0", f"{self._lines[place][0]}.0") - pixels
        grow = None
        for first, _last in reversed(self._lines[: place + 1]):
            start = self._pixels("1.0", f"{first}.0")
            if start > top:
                continue
            if top - start > free:
                break
            grow = top - start
        if grow is None:
            # Too little room to show a whole rung above, so the pane does not grow
            self.scroll_to_anchor(anchor)
            self.update_idletasks()
            return self.start_at_a_rung(before)
        self.set_height(before + grow)
        self.update_idletasks()
        self.scroll_to_anchor((wanted, pixels + grow))
        return before + grow

    def start_at_a_rung(self, height: int) -> int:
        """Scroll down to the next rung if part of a rung shows at the top of the pane.

        *height* is the pane's height. If the text ends too soon for the scroll, the pane
        gets lower by the pixels that are missing. So the rungs below the top stay in view,
        and only move up. Return the pane's height.
        """
        line = int(self.text.index("@0,0").split(".")[0])
        place = next(
            (i for i, (first, last) in enumerate(self._lines) if first <= line <= last), None
        )
        if place is None or place + 1 == len(self._lines):
            return height
        if self._pixels("1.0", f"{self._lines[place][0]}.0") == self.scrolled():
            return height
        scrolled = self.scrolled()
        hidden = len(self.out_of_view()[0])
        following = self._pixels("1.0", f"{self._lines[place + 1][0]}.0")
        self._scroll_from_top(following)
        self.update_idletasks()
        # Tk stops short of the next rung if too little text follows it
        missing = following - self.scrolled()
        lower = height
        if 0 < missing < height:
            lower = height - missing
            self.set_height(lower)
            self.update_idletasks()
            self._scroll_from_top(following)
            self.update_idletasks()
        if len(self.out_of_view()[0]) > hidden:
            # The cut rung is one to check, so it stays as it was
            self.set_height(height)
            self.update_idletasks()
            self._scroll_from_top(scrolled)
            return height
        return lower

    def _scroll_from_top(self, pixels: int) -> None:
        # Tk does not scroll a line to the top if too little text follows it, so the scroll
        # starts from the top
        self.text.yview_moveto(0)
        self.text.yview_scroll(pixels, "pixels")

    def _goes_lines(self) -> tuple[int, int] | None:
        """Return the first line of the first rung that goes away and the last line of the last."""
        lines = [
            lines
            for rung, lines in zip(self._rungs, self._lines, strict=True)
            if rung.state == "goes"
        ]
        return (lines[0][0], lines[-1][1]) if lines else None

    def goes_height(self) -> int:
        """Return how many pixels high the body must be to show every rung that goes away."""
        lines = self._goes_lines()
        return self._pixels(f"{lines[0]}.0", f"{lines[1] + 1}.0") + 2 if lines else 0

    def show_goes(self) -> None:
        """Scroll as little as it takes to show every rung that goes away, if they fit."""
        lines = self._goes_lines()
        height = self.text.winfo_height()
        if lines is None or not self.out_of_view()[0] or self.goes_height() - 2 > height:
            return
        top = self.text.dlineinfo(f"{lines[0]}.0")
        if top is None or top[1] < 0:
            self.text.yview(f"{lines[0]}.0")
            return
        bottom = top[1] + self.goes_height() - 2
        if bottom > height:
            self.text.yview_scroll(bottom - height, "pixels")

    def out_of_view(self) -> tuple[list[int], int]:
        """Return the rungs that go away and are not fully in view, and how many go away.

        A rung whose last row is cut in half is not fully in view. Tk gives such a row the
        height of the part that it draws.
        """
        height = self.text.winfo_height()
        whole = self.row_height()
        hidden, count = [], 0
        mapped = self.height() > 0
        for place, (rung, (first, last)) in enumerate(zip(self._rungs, self._lines, strict=True)):
            if rung.state != "goes":
                continue
            count += 1
            for index in (f"{first}.0", f"{last}.end"):
                row = self.text.dlineinfo(index) if mapped else None
                if row is None or row[1] < 0 or row[3] < whole or row[1] + whole > height:
                    hidden.append(place)
                    break
        return hidden, count

    def range_that_goes(self) -> str:
        """Name the rungs that go away, such as ``rungs 7 to 15``."""
        numbers = [rung.number for rung in self._rungs if rung.state == "goes"]
        if not numbers or None in numbers:
            return "every rung that goes away"
        if len(numbers) == 1:
            return f"rung {numbers[0]}"
        return f"rungs {numbers[0]} to {numbers[-1]}"


class RungPanesView(tk.Frame):
    """Draws the two panes side by side in the height that it has.

    "In CLICK now" is on the left and "After the paste" on the right. The two sides hold the
    same lines, line for line. A row that one side has fewer lines for gets grey lines on that
    side. So the two sides scroll together, up and down and sideways. Lines do not wrap.

    The rungs that the user must check come first. With too little room, the view first
    leaves out the unchanged rungs next to the change, then draws one line per rung, then
    leaves out the bars, and then scrolls with the bars back. A yellow strip then says how
    many rungs are out of view.

    Grey bars above and below the rungs show more unchanged rungs. A bar's count includes
    the rungs that the view left out next to it. A press shows them on that side of the
    change, in both panes. After a press, the view leaves out no more rungs and scrolls
    instead, until the window calls ``forget_presses``.
    """

    def __init__(
        self,
        parent: tk.Misc,
        on_toggle: Callable[[int], None],
        on_more: Callable[[MoreRungs], None],
    ):
        super().__init__(parent)
        self._content = PanesContent()
        self._asked = False  # The user pressed a bar
        self._on_more = on_more
        # How many unchanged rungs the panes leave out next to each bar
        self._dropped: dict[MorePlace, int] = {}
        # Whether the panes leave out the unchanged rungs next to the change
        self._folded = False
        # The bars that the user pressed. The view leaves out no rung next to them.
        self._unfolded: set[MorePlace] = set()
        self._fit_timer = LayoutTimer(self, self.fit)
        self._strip_timer = LayoutTimer(self, self._check_strip)
        self._strip_shown = False
        # The pixels that the strip takes from the panes when it shows. 0 if the panes do not
        # scroll, so every rung that goes away is always in view.
        self._strip_room = 0
        # The panes' height while the strip shows
        self._now_height = 0
        # How many pixels the texts are scrolled sideways
        self._x = 0
        # True while one pane follows the other's scroll, so the other does not follow back
        self._following = False
        # The window gives the view its size, and the view fits what it draws into it
        self.grid_propagate(False)
        self.columnconfigure(0, weight=1)
        # The window puts the difference arrows and Take this difference here
        self.tools = ttk.Frame(self)
        self.tools.grid(row=0, column=0, sticky="ew", pady=(0, 2))
        # The headings and the panes have the same columns: two of the same width, then the
        # up and down scroll bar. So each heading sits over its pane, and the panes stay the
        # same width at every window size.
        self.headings = tk.Frame(self)
        self.headings.grid(row=1, column=0, sticky="ew")
        self._sides = tk.Frame(self)
        self._note = tk.Label(self, anchor="w", justify=tk.LEFT, foreground=_MUTED, padx=0)
        self.now = _Pane(self, self._sides, on_toggle, self.press, bars_take_focus=True)
        # The second pane's bars are the first pane's again, so Tab skips them
        self.after_pane = _Pane(self, self._sides, on_toggle, self.press, bars_take_focus=False)
        # A scroll bar asks for more height than a low pane has. In a frame of the panes'
        # height, it cannot make the row of the panes taller.
        self._up_down_box = tk.Frame(self._sides)
        self._up_down_box.pack_propagate(False)
        self._up_down = ttk.Scrollbar(self._up_down_box, orient=tk.VERTICAL, command=self._yview)
        self._up_down.pack(fill=tk.BOTH, expand=True)
        bar_width = self._up_down.winfo_reqwidth()
        self._up_down_box.configure(width=bar_width)
        self._up_down_box.grid(row=0, column=2, sticky="ns")
        for frame in (self.headings, self._sides):
            frame.columnconfigure(0, weight=1, uniform="side")
            frame.columnconfigure(1, weight=1, uniform="side")
            frame.columnconfigure(2, minsize=bar_width)
        self._sides.bind("<Configure>", lambda event: self._even_out(event.width, bar_width))
        self.now.body.grid(row=0, column=0, sticky="ew")
        self.after_pane.body.grid(row=0, column=1, sticky="ew")
        # One sideways bar under both panes, because both scroll sideways together
        self._sideways = ttk.Scrollbar(self._sides, orient=tk.HORIZONTAL, command=self._xview)
        self.now.heading.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.after_pane.heading.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self.strip = tk.Label(
            self,
            anchor="w",
            justify=tk.LEFT,
            background=_STRIP_BACKGROUND,
            foreground=_STRIP_TEXT,
            font=self.now.heading.cget("font"),
            padx=6,
            pady=1,
        )
        for pane, other in ((self.now, self.after_pane), (self.after_pane, self.now)):
            pane.text.configure(
                yscrollcommand=lambda first, last, pane=pane, other=other: self._scrolled(
                    pane, other, first, last
                )
            )
            for sequence, step in (("<Shift-MouseWheel>", None), ("<Left>", -1), ("<Right>", 1)):
                pane.text.bind(sequence, lambda event, step=step: self._sideways_key(event, step))
        self.bind("<Configure>", lambda _event: self._fit_timer.start())

    # ------------------------------------------------------------------
    # Scrolling together
    # ------------------------------------------------------------------

    def _scrolled(self, pane: _Pane, other: _Pane, first: str, last: str) -> None:
        """Move the scroll bar, the gutter and the other pane to the same place, after *pane* scrolls."""
        self._up_down.set(first, last)
        pane.follow_text()
        if not self._following:
            where = pane.where()
            if other.where() != where:
                self._following = True
                try:
                    other.go_to(where)
                finally:
                    self._following = False
        self._update_strip()

    def _yview(self, *args: str) -> None:
        self.now.text.yview(*args)

    def _xview(self, *args: str) -> None:
        """Scroll both texts sideways, as the scroll bar asks."""
        wide = self._wide()
        seen = self.now.clip.winfo_width()
        if args[0] == "moveto":
            x = round(float(args[1]) * wide)
        else:
            step = seen if args[2] == "pages" else _SIDEWAYS_STEP
            x = self._x + int(args[1]) * step
        self._move_sideways(x)

    def _even_out(self, width: int, bar_width: int) -> None:
        """Make both panes the same width, to the pixel.

        Tk can share the width out unevenly between two columns of the same weight. So each
        pane's column gets half of the width as its least size, and the scroll bar's column
        takes the pixel that is left of an odd width.
        """
        half = max((width - bar_width) // 2, 0)
        spare = width - bar_width - 2 * half
        for frame in (self.headings, self._sides):
            if int(frame.grid_columnconfigure(0, "minsize")) != half:
                frame.columnconfigure(0, minsize=half)
                frame.columnconfigure(1, minsize=half)
            if int(frame.grid_columnconfigure(2, "minsize")) != bar_width + spare:
                frame.columnconfigure(2, minsize=bar_width + spare)

    def _sideways_key(self, event: tk.Event, step: int | None) -> str | None:
        if step is None:
            step = -1 if event.delta > 0 else 1
        elif int(event.state) & (_SHIFT | _CONTROL | _ALT):
            return None
        self._move_sideways(self._x + step * _SIDEWAYS_STEP)
        return "break"

    def _wide(self) -> int:
        """Return how wide both texts are: the longest line of either side, or the panes' width."""
        longest = max(self.now.content_width(), self.after_pane.content_width())
        return max(longest, self.now.clip.winfo_width(), 1)

    def _move_sideways(self, x: int) -> None:
        """Show both texts from *x* pixels in, as far as there is text to show."""
        wide = self._wide()
        seen = max(self.now.clip.winfo_width(), 1)
        self._x = max(min(x, wide - seen), 0)
        for pane in (self.now, self.after_pane):
            pane.set_width(wide, self._x)
        self._sideways.set(self._x / wide, min((self._x + seen) / wide, 1.0))

    def scrolled_sideways(self) -> int:
        """Return how many pixels both texts are scrolled sideways."""
        return self._x

    def _place_sideways(self) -> bool:
        """Show the sideways scroll bar if a line is wider than the panes. Return whether it shows."""
        self.update_idletasks()
        wide = self._wide()
        seen = self.now.clip.winfo_width()
        needed = wide > seen > 1
        if needed:
            self._sideways.grid(row=1, column=0, columnspan=2, sticky="ew")
        else:
            self._sideways.grid_remove()
        self._move_sideways(self._x)
        return needed

    # ------------------------------------------------------------------
    # The height of the panes
    # ------------------------------------------------------------------

    def set_body_height(self, height: int) -> None:
        """Make both panes *height* pixels high. Hide them if that is 0."""
        if height > 0:
            for widget in (self.now.body, self.after_pane.body, self._up_down_box):
                widget.configure(height=height)
            self._sides.grid(row=3, column=0, sticky="ew")
        else:
            self._sides.grid_remove()

    def body_height(self) -> int:
        """Return how high the panes are, or 0 if they are hidden."""
        return self.now.body.winfo_height() if self._sides.winfo_manager() else 0

    def _sideways_height(self) -> int:
        """Return how high the sideways scroll bar is, or 0 if it is hidden."""
        return self._sideways.winfo_reqheight() if self._sideways.winfo_manager() else 0

    def show(self, content: PanesContent, *, keep_scroll: bool = False) -> None:
        """Draw *content*. Scroll to its difference unless *keep_scroll* is set.

        Without *keep_scroll*, the texts also start at the left again, as for a new step.
        """
        self._content = content
        if not keep_scroll:
            self._x = 0
        self.fit()
        if not keep_scroll:
            self.now.scroll_to(content.block)
            self.update_idletasks()
            self._check_strip()

    def forget_presses(self) -> None:
        """Forget the bars that the user pressed.

        The window calls this when it forgets how many more rungs the user asked for. So the
        view and the window always agree on what the user asked to see.
        """
        self._asked = False
        self._folded = False
        self._unfolded = set()

    def press(self, more: MoreRungs) -> None:
        """Show the rungs of the bar *more*, which the user pressed.

        Part of the bar's count can be unchanged rungs that the panes left out. The window
        adds the rest to the panes.
        """
        dropped = self._dropped.get(more.place, 0)
        if more.count > dropped:
            self._on_more(replace(more, count=more.count - dropped))
        else:
            self.show_more(self._content, more)

    def show_more(self, content: PanesContent, more: MoreRungs) -> None:
        """Draw *content*, in which the bar *more* that the user pressed shows more rungs.

        The panes grow into free room. For rungs below, the rungs in view stay where they are.
        For rungs above, they move down by as much as the panes grow, so they all stay in
        view. The top of a pane is never in the middle of a rung.

        The panes fill the view even when their text is shorter. So first they shrink to
        their text, and the empty part counts as free room. When the text starts at the top
        after the press, the panes fill the view again, and only the empty part grows.
        """
        pane = self.now
        anchor = pane.anchor(more.place)
        focused = self.now.focused() or self.after_pane.focused()
        full = pane.height()
        free = self._free()
        # All the room that the panes can have
        room = full + free
        blank = max(full - (pane.needed() - pane.scrolled()), 0) if full else 0
        before = full - blank
        if blank:
            pane.set_height(before)
            self.update_idletasks()
            free += blank
        self._content = content
        self._asked = True
        self._unfolded.add(more.place)
        self._draw_rows(trim=self._folded, short=self.now.short)
        self.update_idletasks()
        above = more.place[1] == "above"
        if anchor is not None and not above:
            pane.scroll_to_anchor(anchor)
            self.update_idletasks()
        if before:
            if not above:
                # Tk moves the text down if the pane is higher than the text under its top
                height = max(min(pane.needed() - pane.scrolled(), before + free), before)
                pane.set_height(height)
            elif anchor is not None:
                height = pane.grow_above(anchor, before, free)
            else:
                height = before
            if pane.scrolled() == 0 and height < room:
                # The text starts at the top, so the panes can fill the view again and
                # nothing in them moves
                height = room
                pane.set_height(height)
            self._now_height += height - full
            self.update_idletasks()
        if not self._strip_room and self.now.needed() > self.now.height():
            # The panes scroll from here on, so the strip may have to show
            self._strip_room = self._strip_height()
            self._now_height = max(self.now.height() - self._strip_room, 0)
        self.update_idletasks()
        self._place_sideways()
        self.now.focus_again(focused)
        self._check_strip()

    def _free(self) -> int:
        """Return how many pixels of the view no pane, heading or strip uses."""
        self.update_idletasks()
        rows: dict[int, int] = {}
        for child in self.grid_slaves():
            row = int(child.grid_info()["row"])
            if row != 3:
                rows[row] = max(rows.get(row, 0), child.winfo_reqheight())
        used = sum(rows.values()) + self._sideways_height()
        return max(self.winfo_height() - 2 - used - self.body_height(), 0)

    def destroy(self) -> None:
        self._fit_timer.cancel()
        self._strip_timer.cancel()
        super().destroy()

    def _rows(self, *, trim: bool, bare: bool) -> list[PaneRow]:
        rows = list(self._content.panes.rows)
        self._dropped = {}
        self._folded = trim
        if trim:
            rows = self._trim(rows)
        if bare:
            rows = [row for row in rows if _bar_of(row) is None]
        return rows

    def _draw_rows(self, *, trim: bool = False, short: bool = False, bare: bool = False) -> int:
        """Draw both panes and return how high they must be.

        If *trim* is set, leave out the unchanged rungs. If *short* is set, draw one line per
        rung. If *bare* is set, leave out the bars too.
        """
        rows = self._rows(trim=trim, bare=bare)
        lines = [
            max(sum(_lines_of(rung, short) for rung in side) for side in (row.now, row.after))
            for row in rows
        ]
        block = self._content.block
        self.now.draw(
            [(row.now, count) for row, count in zip(rows, lines, strict=True)],
            short=short,
            block=block,
        )
        self.after_pane.draw(
            [(row.after, count) for row, count in zip(rows, lines, strict=True)],
            short=short,
            block=block,
        )
        if not rows:
            return 0
        return self.now.needed()

    def _trim(self, rows: Sequence[PaneRow]) -> list[PaneRow]:
        """Return *rows* without the unchanged rungs beside a difference.

        The bar next to the rungs that are left out counts them too. Where there is no bar, a
        bar for them alone takes their place.
        """
        kept: list[PaneRow] = []
        start = 0
        while start < len(rows):
            if not _unchanged(rows[start]):
                kept.append(rows[start])
                start += 1
                continue
            end = start
            while end < len(rows) and _unchanged(rows[end]):
                end += 1
            dropped = end - start
            # A difference's bar comes before the unchanged rungs above it, and after those
            # below it
            above = end < len(rows) and _bar_of(rows[end]) is None
            bar = None
            if above and kept and (last := _bar_of(kept[-1])) and last.place[1] == "above":
                kept.pop()
                bar = last
            elif not above and end < len(rows) and _bar_of(rows[end]):
                bar = _bar_of(rows[end])
                end += 1
            if bar is None:
                bar = MoreRungs((-1, "above" if above else "below"), 0)
            # Once the user shows every rung on a side, the model has no bar there
            pressed = bar.place in self._unfolded or (
                bar.place[0] == -1 and any(p[1] == bar.place[1] for p in self._unfolded)
            )
            if pressed:
                # The user pressed this bar, so its rungs stay in view
                if above and bar.count:
                    kept.append(PaneRow((more_bar(bar),), (more_bar(bar),)))
                kept.extend(rows[start:end])
                start = end
                continue
            bar = replace(bar, count=min(bar.count + dropped, MORE_RUNGS))
            self._dropped[bar.place] = dropped
            kept.append(PaneRow((more_bar(bar),), (more_bar(bar),)))
            start = end
        return kept

    def fit(self) -> None:
        """Choose how much to draw for the height and width that the view has.

        The panes keep their scroll positions. If every rung that goes away was in view, the
        panes scroll so that they stay in view, when they fit.
        """
        top = self.now.top()
        focused = (self.now.focused(), self.after_pane.focused())
        in_view = not self.now.out_of_view()[0]
        self._draw()
        self.update_idletasks()
        self.now.scroll_back(top)
        self.now.focus_again(focused[0])
        self.after_pane.focus_again(focused[1])
        self.update_idletasks()
        if in_view:
            self.now.show_goes()
            self.update_idletasks()
        self._check_strip()

    def least(self) -> int:
        """Return the height that shows the headings, two rows and the strip."""
        self.update_idletasks()
        height = self.tools.winfo_reqheight() + self._heading_height()
        return height + self._strip_height() + 2 * self.now.row_height() + 4

    def wanted(self) -> int:
        """Return the height that shows every rung to check in full, with the headings.

        It counts what the panes draw first when the window is too low for every rung: the
        changed rows and the bars, with no unchanged rung. It is ``least`` if the panes show
        nothing to check.
        """
        goes = [rung for rung in self._content.panes.now if rung.state == "goes"]
        if not goes or not self._content.check:
            return self.least()
        rows = list(self._content.panes.rows)
        if self._content.trim:
            # _trim notes the rungs that it leaves out. Keep the notes of what is drawn now.
            dropped = self._dropped
            try:
                rows = self._trim(rows)
            finally:
                self._dropped = dropped
        else:
            rows = [row for row in rows if not _unchanged(row) and _bar_of(row) is None]
        self.update_idletasks()
        # The rows line up, so each row is as tall as its taller side
        rows_height = sum(
            self.now.bar_height()
            if _bar_of(row) is not None
            else max(sum(_lines_of(rung, False) for rung in side) for side in (row.now, row.after))
            * self.now.row_height()
            for row in rows
        )
        height = self.tools.winfo_reqheight() + self._heading_height()
        if self._note.winfo_manager():
            height += self._note.winfo_reqheight() + 2
        height += self._sideways_height()
        return height + rows_height + 4

    def _heading_height(self) -> int:
        return max(self.now.heading.winfo_reqheight(), self.after_pane.heading.winfo_reqheight())

    def _strip_height(self) -> int:
        """Return how high the strip is with its longest text, or 0 if it is not needed."""
        goes = [rung for rung in self._content.panes.now if rung.state == "goes"]
        if not goes or not self._content.check:
            return 0
        shown = self.strip.cget("text")
        self.strip.configure(
            text=self._strip_text(len(goes), len(goes)),
            wraplength=max(self.winfo_width() - 16, 100),
        )
        height = self.strip.winfo_reqheight()
        self.strip.configure(text=shown)
        return height

    def _draw(self) -> None:
        content = self._content
        width = self.winfo_width()
        self._strip_shown = False
        self._strip_room = 0
        self.strip.grid_remove()
        half = max(width // 2 - 8, 100)
        for pane, heading in (
            (self.now, content.now_heading),
            (self.after_pane, content.after_heading),
        ):
            pane.heading.configure(text=heading, wraplength=half)
        self.headings.grid()  # _scroll may have removed them
        if content.note:
            self._note.configure(text=content.note, wraplength=max(width - 8, 100))
            self._note.grid(row=2, column=0, sticky="ew", pady=(0, 2))
        else:
            self._note.grid_remove()
        # The panes must be shown for the text to have its width when it is measured
        self.set_body_height(20)
        now = self._draw_rows(trim=self._asked and self._folded)
        sideways = self._place_sideways()
        self.update_idletasks()
        room = self.winfo_height() - 2 - self.tools.winfo_reqheight() - self._heading_height()
        if content.note:
            room -= self._note.winfo_reqheight() + 2
        if sideways:
            room -= self._sideways.winfo_reqheight()
        if not now:
            self.set_body_height(0)
            return
        goes = any(rung.state == "goes" for rung in content.panes.now)
        # When the rungs fit, the panes still take all the room, so no empty space is left
        # under them
        if not content.check or not any(rung.state != "same" for rung in content.panes.now):
            self.set_body_height(max(room, 0))
            return
        if now <= room:
            self.set_body_height(room)
            return
        # The room without the sideways bar, which can show or hide as the rows change
        bare_room = room + (self._sideways.winfo_reqheight() if sideways else 0)
        if content.trim and not self._asked and goes:
            # Each entry is (leave out the unchanged rungs, one line per rung, leave out the
            # bars). The bars count the unchanged rungs that are left out. The bars go last:
            # the rungs to check come first, and a taller window brings the bars back.
            for trim, short, bare in (
                (True, False, False),
                (True, True, False),
                (True, True, True),
            ):
                now = self._draw_rows(trim=trim, short=short, bare=bare)
                if now <= room:
                    self._place_sideways()
                    self.set_body_height(max(bare_room - self._sideways_height(), now))
                    return
            # The panes scroll anyway, so the bars come back
            now = self._draw_rows(trim=True, short=True)
        elif content.trim and goes:
            # The user pressed a bar. The view leaves out no more rungs than before, and the
            # panes scroll instead.
            left = room - self._strip_height()
            if self.now.goes_height() > left:
                now = self._draw_rows(trim=self._folded, short=True)
        self._place_sideways()
        self._scroll(room, now)

    def _scroll(self, room: int, now: int) -> None:
        """Place the panes when they scroll.

        The strip's room comes from the panes while the strip shows.
        """
        strip = self._strip_height()
        left = room - strip
        two_rows = 2 * self.now.row_height() + 2
        # The strip comes before the headings, because it warns of what is out of view
        if left < two_rows:
            left += self._heading_height()
            # An empty label keeps the height of a line of text, so the headings go
            self.headings.grid_remove()
        if left < self.now.row_height() + 2:
            left = 0
        if strip and now > left + strip:
            self._strip_room = strip
            self._strip_shown = True
            self.strip.configure(
                text=self._strip_text(1, 1), wraplength=max(self.winfo_width() - 16, 100)
            )
            self.strip.grid(row=5, column=0, sticky="ew")
        else:
            left += strip
        self._now_height = left
        self.set_body_height(self._now_height)

    def _check_strip(self) -> None:
        """Show the strip if a rung that goes away is not fully in view, and hide it if not.

        The panes give the strip its room, so the rows above do not move.
        """
        if not self._strip_room:
            return
        hidden, count = self.now.out_of_view()
        if bool(hidden) != self._strip_shown:
            self._strip_shown = bool(hidden)
            if hidden:
                self.strip.grid(row=5, column=0, sticky="ew")
                self.set_body_height(self._now_height)
            else:
                self.strip.grid_remove()
                self.set_body_height(self._now_height + self._strip_room)
            self.update_idletasks()
            hidden, count = self.now.out_of_view()
        if hidden:
            self.strip.configure(
                text=self._strip_text(len(hidden), count),
                wraplength=max(self.winfo_width() - 16, 100),
            )

    def _update_strip(self) -> None:
        """Count the rungs that go away and are out of view, after the panes scroll."""
        if not self._strip_room:
            return
        hidden, count = self.now.out_of_view()
        if bool(hidden) != self._strip_shown:
            # The strip shows or hides from a timer, because it changes the layout
            self._strip_timer.start()
        elif hidden:
            self.strip.configure(text=self._strip_text(len(hidden), count))

    def _strip_text(self, hidden: int, count: int) -> str:
        what = self.now.range_that_goes()
        then = f"before you {self._content.check}."
        if count == 1:
            return f"Scroll to see all of {what} {then}"
        verb = "is" if hidden == 1 else "are"
        return (
            f"{hidden} of {count} rungs to check {verb} not fully in view. "
            f"Scroll to see all of {what} {then}"
        )
