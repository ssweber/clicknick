"""The two panes of Review Changes: the rungs in CLICK before a paste and after it."""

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
_MARGIN = 5  # Pixels left of the numbers, where the current difference's bar goes
_PREFIX = 8  # Characters before a rung's text: its number and its mark
_MARKS = {"goes": "-", "new": "+", "same": " "}
_NO_ROOM = "(hidden: click to show)"
_PRESS = ("<Button-1>", "<Return>", "<KP_Enter>", "<space>")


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
    # Whether the first pane may close the second one, leave out the unchanged rungs and draw
    # one line per rung when there is little room
    trim: bool = False
    # The difference to scroll to and mark. None if the panes show one difference.
    block: int | None = None
    # Which program and difference the panes show
    about: object = None


def _unchanged(rung: ShownRung) -> bool:
    """Return whether *rung* is an unchanged rung beside a difference, which a pane may leave out."""
    return rung.more is None and rung.state == "same" and rung.block is None


class _Pane(tk.Frame):
    """One list of rungs, drawn as text."""

    def __init__(
        self,
        parent: tk.Misc,
        on_gutter: Callable[[int], None],
        on_scroll: Callable[[], None],
        on_more: Callable[[MoreRungs], None],
        on_heading: Callable[[], None] | None = None,
    ):
        super().__init__(parent)
        self._heading_font = tkfont.nametofont("TkDefaultFont", root=self).copy()
        self._heading_font.configure(weight="bold")
        self.heading = tk.Label(
            self, anchor="w", justify=tk.LEFT, font=self._heading_font, padx=0, pady=1
        )
        if on_heading is not None:
            self.heading.configure(cursor="hand2", highlightthickness=1)
            for sequence in _PRESS:
                self.heading.bind(sequence, lambda _event: on_heading())
        self.heading.pack(fill=tk.X)
        # The body has the height that the panes' view gives it
        self.body = tk.Frame(self, highlightthickness=1, highlightbackground=_EDGE)
        self.body.pack_propagate(False)
        self._font = tkfont.Font(root=self, family="Consolas", size=10)
        # A bar is thinner than a line of a rung, so it does not look like one
        self._bar_font = tkfont.nametofont("TkDefaultFont", root=self).copy()
        self._bar_font.configure(size=8)
        self.text = tk.Text(
            self.body,
            font=self._font,
            wrap=tk.WORD,
            height=1,
            width=1,
            state=tk.DISABLED,
            takefocus=True,
            background="#ffffff",
            foreground=_TEXT,
            borderwidth=0,
            highlightthickness=0,
            padx=0,
            pady=0,
        )
        bind_scroll_keys(self.text)
        for sequence, edge in (("<FocusIn>", _FOCUS), ("<FocusOut>", _EDGE)):
            self.text.bind(
                sequence,
                lambda _event, edge=edge: self.body.configure(highlightbackground=edge),
                add="+",
            )
        self._scroll = ttk.Scrollbar(self.body, orient=tk.VERTICAL, command=self.text.yview)

        def _scrolled(first: str, last: str) -> None:
            self._scroll.set(first, last)
            on_scroll()

        self.text.configure(yscrollcommand=_scrolled)
        self._scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        # Tags configured later draw on top, so the word tags come after the line tags
        self.text.tag_configure("same", foreground=_MUTED)
        self.text.tag_configure("kept", foreground=_TEXT)
        self.text.tag_configure("goes", background="#ffeef0")
        self.text.tag_configure("new", background="#e6ffed")
        self.text.tag_configure("goes_gutter", background="#ffdce0")
        self.text.tag_configure("new_gutter", background="#cdffd8")
        self.text.tag_configure("goes_word", background="#fdb8c0")
        self.text.tag_configure("new_word", background="#acf2bd")
        self.text.tag_configure("skipped", background="#f6f8fa", foreground="#959da5")
        self.text.tag_configure("note", foreground=_MUTED, font="TkDefaultFont")
        self.text.tag_configure("margin", lmargin1=_MARGIN, lmargin2=_MARGIN)
        self.text.tag_configure("current", lmargincolor="#0969da")
        # The tag covers the bar's line break too, so the grey goes to the right edge
        self.text.tag_configure(
            "bar", background=_BAR_BACKGROUND, lmargincolor=_BAR_BACKGROUND, font=self._bar_font
        )
        self._on_gutter = on_gutter
        self._on_more = on_more
        # The bar that shows each MoreRungs
        self._more: dict[MoreRungs, tk.Label] = {}
        # The line range (first, last) of each rung drawn, by its place in the list
        self._lines: list[tuple[int, int]] = []
        self._rungs: Sequence[ShownRung] = ()
        # Whether the last drawing has one line per rung
        self.short = False

    def draw(
        self,
        rungs: Sequence[ShownRung],
        *,
        short: bool = False,
        block: int | None = None,
        note: str = "",
    ) -> None:
        """Draw *rungs*, and *note* above them. If *short* is set, draw one line per rung."""
        text = self.text
        text.configure(state=tk.NORMAL)
        for label in self._more.values():
            label.destroy()
        self._more = {}
        text.delete("1.0", tk.END)
        for tag in text.tag_names():
            if tag.startswith(("block", "indent", "press")):
                text.tag_delete(tag)
        if note:
            text.insert(tk.END, note, "note")
        self._rungs = rungs
        self._lines = []
        self.short = short
        for rung in rungs:
            if text.compare("end-1c", "!=", "1.0"):
                text.insert(tk.END, "\n")
            first = int(text.index("end-1c").split(".")[0])
            if rung.more is not None:
                self._draw_bar(rung.more, rung.text)
            else:
                self._draw_rung(rung, rung.summary if short else rung.text, marked=not short)
            last = int(text.index("end-1c").split(".")[0])
            self._lines.append((first, last))
            if block is not None and rung.block == block:
                text.tag_add("current", f"{first}.0", f"{last}.end")
        for place, (rung, (first, _last)) in enumerate(zip(rungs, self._lines, strict=True)):
            if rung.more is not None:
                text.tag_add("bar", f"{first}.0", f"{first + 1}.0")
                text.tag_add(f"press{place}", f"{first}.0", f"{first + 1}.0")
        text.tag_lower("margin")
        text.tag_add("margin", "1.0", tk.END)
        text.configure(state=tk.DISABLED)

    def _draw_bar(self, more: MoreRungs, shown: str) -> None:
        """Draw a grey bar that shows more rungs. Tab reaches it, and Enter or Space presses it."""
        text = self.text
        label = tk.Label(
            text,
            text=shown,
            font=self._bar_font,
            foreground=_BAR_TEXT,
            background=_BAR_BACKGROUND,
            cursor="hand2",
            takefocus=True,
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
        text.tag_bind(f"press{place}", "<Button-1>", _press)
        text.tag_bind(f"press{place}", "<Enter>", lambda _event: text.configure(cursor="hand2"))
        text.tag_bind(f"press{place}", "<Leave>", lambda _event: text.configure(cursor="xterm"))
        text.window_create(tk.END, window=label)
        self._more[more] = label

    def _draw_rung(self, rung: ShownRung, shown: str, *, marked: bool) -> None:
        text = self.text
        if rung.state != "same":
            tag = rung.state
        elif rung.block is None:
            tag = "same"
        else:
            tag = "skipped" if rung.number is None else "kept"
        gutter: tuple[str, ...] = (tag, f"{tag}_gutter")
        if rung.block is not None:
            bound = f"block{rung.block}"
            gutter = (*gutter, bound)
            text.tag_bind(
                bound, "<Button-1>", lambda _event, block=rung.block: self._on_gutter(block)
            )
            text.tag_bind(bound, "<Enter>", lambda _event: text.configure(cursor="hand2"))
            text.tag_bind(bound, "<Leave>", lambda _event: text.configure(cursor="xterm"))
        for index, line in enumerate(shown.split("\n")):
            if index:
                text.insert(tk.END, "\n")
            number = str(rung.number) if rung.number is not None and not index else ""
            mark = "◀" if rung.rung is None else _MARKS[rung.state]
            deep = _PREFIX + len(line) - len(line.lstrip(" "))
            indent = f"indent{deep}"
            # A long line wraps under its own first character
            text.tag_configure(indent, lmargin2=_MARGIN + self._font.measure("0") * deep)
            text.insert(tk.END, f"{number:>5} {mark} ", (*gutter, indent))
            column = 0
            for start, end in rung.words.get(index, ()) if marked else ():
                text.insert(tk.END, line[column:start], (tag, indent))
                text.insert(tk.END, line[start:end], (tag, f"{tag}_word", indent))
                column = end
            text.insert(tk.END, line[column:], (tag, indent))

    def row_height(self) -> int:
        return self._font.metrics("linespace")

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
        """Make the body *height* pixels high. Hide it if that is 0."""
        if height > 0:
            self.body.configure(height=height)
            self.body.pack(fill=tk.X)
        else:
            self.body.pack_forget()

    def height(self) -> int:
        """Return how high the body is, or 0 if it is hidden."""
        return self.body.winfo_height() if self.body.winfo_manager() else 0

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
        for rung, (first, last) in zip(self._rungs, self._lines, strict=True):
            if first <= line <= last:
                return rung, line - first, column
        return None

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
        focus = str(self.tk.call("focus"))
        return next((more for more, label in self._more.items() if str(label) == focus), None)

    def focus_again(self, more: MoreRungs | None) -> None:
        """Focus the bar *more* after the pane is drawn again, or the pane if it is not in view."""
        if more is None:
            return
        for again, label in self._more.items():
            if again.place == more.place and self.text.dlineinfo(str(label)):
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
        if place[2] == "above":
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
                # Tk does not scroll a line to the top if too little text follows it, so the
                # scroll starts from the top
                self.text.yview_moveto(0)
                self.text.yview_scroll(self._pixels("1.0", f"{first}.0") - pixels, "pixels")
                return

    def grow_above(self, anchor: tuple[ShownRung, int], before: int, free: int) -> int:
        """Grow the pane to show the rungs above *anchor*, and return the pane's height.

        The pane grows by up to *free* pixels, and the rungs in view move down by as much. So
        the bottom of the view stays where it was. The pane grows only as far as the start
        of a rung, so that the top of the pane is never in the middle of one.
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
        mapped = self.body.winfo_manager() != ""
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
    """Draws the two panes in the height that it has.

    The rungs that the user must check come first. With too little room, the view first
    leaves out the unchanged rungs next to the change and keeps both panes open. Then it
    closes the second pane, then leaves out the unchanged rungs, then draws one line per
    rung, then leaves out the bars, and then scrolls with the bars back. A yellow strip then
    says how many rungs are out of view.

    Grey bars above and below the rungs show more unchanged rungs. A bar's count includes
    the rungs that the view left out next to it. A press shows them on that side only. After
    a press, the view keeps the second pane as it was and scrolls instead, until the window
    calls ``forget_presses``.
    """

    def __init__(
        self,
        parent: tk.Misc,
        on_toggle: Callable[[int], None],
        on_more: Callable[[MoreRungs], None],
    ):
        super().__init__(parent)
        self._content = PanesContent()
        self._opened = False  # The user opened the second pane although it has no room
        self._closed = False
        self._asked = False  # The user pressed a bar
        self._on_more = on_more
        # How many unchanged rungs the first pane leaves out next to each bar
        self._dropped: dict[MorePlace, int] = {}
        # Whether the first pane leaves out the unchanged rungs next to the change
        self._folded = False
        # The bars that the user pressed. The view leaves out no rung next to them.
        self._unfolded: set[MorePlace] = set()
        self._fit_timer = LayoutTimer(self, self.fit)
        self._strip_timer = LayoutTimer(self, self._check_strip)
        self._strip_shown = False
        # The pixels that the strip takes from the first pane when it shows. 0 if the first
        # pane does not scroll, so every rung that goes away is always in view.
        self._strip_room = 0
        # The first pane's height while the strip shows
        self._now_height = 0
        self.now = _Pane(self, on_toggle, self._update_strip, self.press)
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
        self.after_pane = _Pane(self, on_toggle, lambda: None, self.press, self._flip_after)
        self.now.pack(fill=tk.X)
        self.after_pane.pack(fill=tk.X)
        self.bind("<Configure>", lambda _event: self._fit_timer.start())

    def show(self, content: PanesContent, *, keep_scroll: bool = False) -> None:
        """Draw *content*. Scroll to its difference unless *keep_scroll* is set."""
        if content != self._content:
            self._opened = False
        self._content = content
        self.fit()
        if not keep_scroll:
            self.now.scroll_to(content.block)
            self.after_pane.scroll_to(content.block)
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

        Part of the bar's count can be unchanged rungs that the first pane left out. The
        window adds the rest to the panes.
        """
        dropped = self._dropped.get(more.place, 0)
        if more.count > dropped:
            self._on_more(replace(more, count=more.count - dropped))
        else:
            self.show_more(self._content, more)

    def show_more(self, content: PanesContent, more: MoreRungs) -> None:
        """Draw *content*, in which the bar *more* that the user pressed shows more rungs.

        Only the bar's pane is drawn again, and the pane grows into free room. For rungs below,
        the rungs in view stay where they are. For rungs above, they move down by as much as
        the pane grows, so they all stay in view. The top of the pane is never in the middle
        of a rung.
        """
        pane = self.now if more.place[0] == "now" else self.after_pane
        anchor = pane.anchor(more.place)
        focused = pane.focused()
        before = pane.height()
        free = self._free()
        self._content = content
        self._asked = True
        self._unfolded.add(more.place)
        # More rungs in the first pane do not close the second one
        self._opened = self._opened or not self._closed
        if pane is self.now:
            self._draw_now(trim=self._folded, short=self.now.short)
        else:
            self.after_pane.draw(content.panes.after, block=content.block)
        self.update_idletasks()
        above = more.place[2] == "above"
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
            if pane is self.now:
                self._now_height += height - before
            self.update_idletasks()
        if pane is self.now and not self._strip_room and self.now.needed() > self.now.height():
            # The first pane scrolls from here on, so the strip may have to show
            self._strip_room = self._strip_height()
            self._now_height = max(self.now.height() - self._strip_room, 0)
        self.update_idletasks()
        pane.focus_again(focused)
        self._check_strip()

    def _free(self) -> int:
        """Return how many pixels of the view no pane, heading or strip uses."""
        used = sum(
            part.winfo_reqheight()
            for part in (self.now, self.strip, self.after_pane)
            if part.winfo_manager()
        )
        return max(self.winfo_height() - 2 - used, 0)

    def _flip_after(self) -> None:
        if self._closed or self._opened:
            self._opened = not self._opened
            self.fit()

    def destroy(self) -> None:
        self._fit_timer.cancel()
        self._strip_timer.cancel()
        super().destroy()

    def _heading_height(self, pane: _Pane) -> int:
        return pane.heading.winfo_reqheight() if pane.heading.cget("text") else 0

    def _draw_now(self, *, trim: bool = False, short: bool = False, bare: bool = False) -> int:
        """Draw the first pane and return how high it must be.

        If *trim* is set, leave out the unchanged rungs. If *short* is set, draw one line per
        rung. If *bare* is set, leave out the bars too.
        """
        content = self._content
        self._dropped = {}
        self._folded = trim
        rungs = self._trim(content.panes.now) if trim else content.panes.now
        if bare:
            rungs = [rung for rung in rungs if rung.more is None]
        if not rungs and not content.note:
            self.now.draw(())
            return 0
        self.now.draw(rungs, short=short, block=content.block, note=content.note)
        return self.now.needed()

    def _trim(self, rungs: Sequence[ShownRung]) -> list[ShownRung]:
        """Return *rungs* without the unchanged rungs beside a difference.

        The bar next to the rungs that are left out counts them too. Where there is no bar, a
        bar for them alone takes their place.
        """
        kept: list[ShownRung] = []
        start = 0
        while start < len(rungs):
            if not _unchanged(rungs[start]):
                kept.append(rungs[start])
                start += 1
                continue
            end = start
            while end < len(rungs) and _unchanged(rungs[end]):
                end += 1
            dropped = end - start
            # A difference's bar comes before the unchanged rungs above it, and after those
            # below it
            above = end < len(rungs) and rungs[end].more is None
            bar = None
            if above and kept and kept[-1].more and kept[-1].more.place[2] == "above":
                bar = kept.pop().more
            elif not above and end < len(rungs) and rungs[end].more:
                bar = rungs[end].more
                end += 1
            if bar is None:
                bar = MoreRungs(("now", -1, "above" if above else "below"), 0)
            # Once the user shows every rung on a side, the model has no bar there
            pressed = bar.place in self._unfolded or (
                bar.place[1] == -1
                and any(p[0] == bar.place[0] and p[2] == bar.place[2] for p in self._unfolded)
            )
            if pressed:
                # The user pressed this bar, so its rungs stay in view
                if above and bar.count:
                    kept.append(more_bar(bar))
                kept.extend(rungs[start:end])
                start = end
                continue
            bar = replace(bar, count=min(bar.count + dropped, MORE_RUNGS))
            self._dropped[bar.place] = dropped
            kept.append(more_bar(bar))
            start = end
        return kept

    def fit(self) -> None:
        """Choose how much to draw for the height and width that the view has.

        The panes keep their scroll positions. If every rung that goes away was in view, the
        first pane scrolls so that they stay in view, when they fit.
        """
        tops = [(pane, pane.top(), pane.focused()) for pane in (self.now, self.after_pane)]
        in_view = not self.now.out_of_view()[0]
        self._draw()
        self.update_idletasks()
        for pane, top, focused in tops:
            pane.scroll_back(top)
            pane.focus_again(focused)
        self.update_idletasks()
        if in_view:
            self.now.show_goes()
            self.update_idletasks()
        self._check_strip()

    def least(self) -> int:
        """Return the height that shows the headings, two rows and the strip."""
        height = self._heading_height(self.now) + self._heading_height(self.after_pane)
        return height + self._strip_height() + 2 * self.now.row_height() + 4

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
        self._closed = False
        self._strip_shown = False
        self._strip_room = 0
        self.strip.pack_forget()
        self.now.pack(fill=tk.X)
        self.after_pane.pack(fill=tk.X, after=self.now)
        self.after_pane.heading.configure(takefocus=False)
        for pane, heading in (
            (self.now, content.now_heading),
            (self.after_pane, content.after_heading),
        ):
            pane.heading.configure(text=heading, wraplength=max(width - 8, 100))
            if heading:
                pane.heading.pack(
                    fill=tk.X, before=pane.body if pane.body.winfo_manager() else None
                )
            else:
                pane.heading.pack_forget()
        self.after_pane.draw(content.panes.after, block=content.block)
        # The bodies must be packed for the text to have its width when it is measured
        for pane in (self.now, self.after_pane):
            pane.set_height(20)
        self.update_idletasks()
        room = self.winfo_height() - 2
        room -= self._heading_height(self.now) + self._heading_height(self.after_pane)
        after = self.after_pane.needed() if content.panes.after else 0
        # After a press, the sides that the user did not press stay folded
        now = self._draw_now(trim=self._asked and self._folded)
        if not content.check or not any(rung.state != "same" for rung in content.panes.now):
            self._share(room, now, after)
            return
        if now + after <= room:
            self._place(now, after)
            return
        goes = any(rung.state == "goes" for rung in content.panes.now)
        if content.trim and not self._asked:
            # Each entry is (keep the second pane open, leave out the unchanged rungs, one line
            # per rung, leave out the bars). The bars count the unchanged rungs that are left
            # out, so the user loses less when they go than when the second pane closes. The
            # bars go last: the rungs to check come first, and a taller window brings the
            # bars back.
            levels = [(False, False, False, False)]
            if goes:
                levels = [
                    (True, True, False, False),
                    *levels,
                    (False, True, False, False),
                    (False, True, True, False),
                    (False, True, True, True),
                ]
            for open_after, trim, short, bare in levels:
                now = self._draw_now(trim=trim, short=short, bare=bare)
                if open_after and now + after <= room:
                    self._place(now, after)
                    return
                if not open_after and now <= room and not self._opened:
                    self._place(now, 0)
                    self._close_after(after)
                    return
            if goes:
                # The pane scrolls anyway, so the bars come back
                now = self._draw_now(trim=True, short=True)
        elif content.trim:
            # The user pressed a bar. The view leaves out no more rungs than before, and the
            # pane scrolls instead.
            for short in (False, True) if goes else (False,):
                if short:
                    now = self._draw_now(trim=self._folded, short=True)
                if now <= room and not self._opened:
                    self._place(now, 0)
                    self._close_after(after)
                    return
                left, lower = self._shares(room, now, after, open_after=self._opened)
                if self.now.goes_height() <= left - lower:
                    break
        self._scroll(room, now, after, open_after=self._opened or not content.trim)

    def _shares(self, room: int, now: int, after: int, *, open_after: bool) -> tuple[int, int]:
        """Return the room left for the panes when the strip shows, and the second pane's part."""
        left = room - self._strip_height()
        two_rows = 2 * self.now.row_height() + 2
        lower = 0
        if after and open_after:
            lower = max(min(after, max(room // 2, left - now), left - two_rows), 0)
        return left, lower

    def _scroll(self, room: int, now: int, after: int, *, open_after: bool) -> None:
        """Place the panes when the first one scrolls.

        The strip's room comes from the first pane while the strip shows.
        """
        left, lower = self._shares(room, now, after, open_after=open_after)
        strip = room - left
        two_rows = 2 * self.now.row_height() + 2
        if not lower:
            self._close_after(after)
        left -= lower
        # The strip comes before the headings, because it warns of what is out of view
        for pane in (self.after_pane, self.now):
            if left < two_rows and not (pane is self.after_pane and lower):
                left += self._heading_height(pane)
                pane.heading.pack_forget()
        if left < self.now.row_height() + 2:
            left = 0
        if strip and now > left + strip:
            self._strip_room = strip
            self._strip_shown = True
            self.strip.configure(
                text=self._strip_text(1, 1), wraplength=max(self.winfo_width() - 16, 100)
            )
            self.strip.pack(fill=tk.X, after=self.now)
        else:
            left += strip
        self._now_height = min(now, left)
        self._place(self._now_height, lower)

    def _close_after(self, after: int) -> None:
        if after:
            self._closed = True
            self.after_pane.heading.configure(takefocus=True)
            self.after_pane.heading.configure(text=f"{self._content.after_heading} {_NO_ROOM}")

    def _place(self, now: int, after: int) -> None:
        for pane, height in ((self.now, now), (self.after_pane, after)):
            pane.set_height(height)
            if height <= 0 and not pane.heading.winfo_manager():
                # A frame with no child left would keep its old height
                pane.pack_forget()

    def _share(self, room: int, now: int, after: int) -> None:
        """Give both panes what they need, or share the room between them."""
        if now + after > room:
            if now <= room // 2:
                after = room - now
            elif after <= room // 2:
                now = room - after
            else:
                now, after = room // 2, room - room // 2
        self._place(max(now, 0), max(after, 0))

    def _check_strip(self) -> None:
        """Show the strip if a rung that goes away is not fully in view, and hide it if not.

        The first pane gives the strip its room, so the rows above do not move.
        """
        if not self._strip_room:
            return
        hidden, count = self.now.out_of_view()
        if bool(hidden) != self._strip_shown:
            self._strip_shown = bool(hidden)
            if hidden:
                if self.now.winfo_manager():
                    self.strip.pack(fill=tk.X, after=self.now)
                else:
                    self.strip.pack(fill=tk.X, before=self.after_pane)
                self.now.set_height(self._now_height)
            else:
                self.strip.pack_forget()
                self.now.set_height(min(self.now.needed(), self._now_height + self._strip_room))
            self.update_idletasks()
            hidden, count = self.now.out_of_view()
        if hidden:
            self.strip.configure(
                text=self._strip_text(len(hidden), count),
                wraplength=max(self.winfo_width() - 16, 100),
            )

    def _update_strip(self) -> None:
        """Count the rungs that go away and are out of view, after the first pane scrolls."""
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
