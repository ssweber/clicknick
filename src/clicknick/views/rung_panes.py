"""The two panes of Review Changes: the rungs in CLICK before a paste and after it."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from tkinter import font as tkfont
from tkinter import ttk

from ..services.rung_diff import MoreRungs, RungPanes, ShownRung
from .review_notice import LayoutTimer, bind_scroll_keys

# GitHub Desktop's light diff colours
_TEXT = "#24292e"
_MUTED = "#586069"
_STRIP_BACKGROUND = "#fff3cd"
_STRIP_TEXT = "#664d03"
_EDGE = "#a0a0a0"
_FOCUS = "#0067b8"
_MARGIN = 5  # Pixels left of the numbers, where the current difference's bar goes
_PREFIX = 8  # Characters before a rung's text: its number and its mark
_MARKS = {"goes": "-", "new": "+", "same": " "}
_LINK, _LINK_BACKGROUND = "#0366d6", "#f1f8ff"
_LEFT_OUT = "(click to show more rungs)"
_NO_ROOM = "(hidden: click to show)"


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


_PRESS = ("<Button-1>", "<Return>", "<KP_Enter>", "<space>")


class _Pane(tk.Frame):
    """One list of rungs, drawn as text."""

    def __init__(
        self,
        parent: tk.Misc,
        on_gutter: Callable[[int], None],
        on_scroll: Callable[[], None],
        on_heading: Callable[[], None],
        on_more: Callable[[MoreRungs], None],
    ):
        super().__init__(parent)
        self._heading_font = tkfont.nametofont("TkDefaultFont", root=self).copy()
        self._heading_font.configure(weight="bold")
        self.heading = tk.Label(
            self, anchor="w", justify=tk.LEFT, font=self._heading_font, padx=0, pady=1
        )
        self.heading.configure(highlightthickness=1)
        for sequence in _PRESS:
            self.heading.bind(sequence, lambda _event: on_heading())
        self.heading.pack(fill=tk.X)
        # The body has the height that the panes' view gives it
        self.body = tk.Frame(self, highlightthickness=1, highlightbackground=_EDGE)
        self.body.pack_propagate(False)
        self._font = tkfont.Font(root=self, family="Consolas", size=10)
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
        self._on_gutter = on_gutter
        self._on_more = on_more
        # The rows that show more rungs
        self._more: dict[MoreRungs, tk.Label] = {}
        # The line range (first, last) of each rung drawn, by its place in the list
        self._lines: list[tuple[int, int]] = []
        self._rungs: Sequence[ShownRung] = ()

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
            if tag.startswith(("block", "indent")):
                text.tag_delete(tag)
        if note:
            text.insert(tk.END, note, "note")
        self._rungs = rungs
        self._lines = []
        for rung in rungs:
            if text.compare("end-1c", "!=", "1.0"):
                text.insert(tk.END, "\n")
            first = int(text.index("end-1c").split(".")[0])
            self._draw_rung(rung, rung.summary if short else rung.text, marked=not short)
            last = int(text.index("end-1c").split(".")[0])
            self._lines.append((first, last))
            if block is not None and rung.block == block:
                text.tag_add("current", f"{first}.0", f"{last}.end")
        text.tag_lower("margin")
        text.tag_add("margin", "1.0", tk.END)
        text.configure(state=tk.DISABLED)

    def _draw_more(self, more: MoreRungs, shown: str) -> None:
        """Draw a row that shows more rungs. Tab reaches it, and Enter or Space presses it."""
        text = self.text
        text.insert(tk.END, " " * _PREFIX)
        label = tk.Label(
            text,
            text=shown,
            font=self._font,
            foreground=_LINK,
            background=_LINK_BACKGROUND,
            cursor="hand2",
            takefocus=True,
            borderwidth=0,
            highlightthickness=0,
            padx=4,
            pady=0,
        )
        for sequence, fore, back in (
            ("<FocusIn>", _LINK_BACKGROUND, _LINK),
            ("<FocusOut>", _LINK, _LINK_BACKGROUND),
        ):
            label.bind(
                sequence,
                lambda _event, fore=fore, back=back: label.configure(
                    foreground=fore, background=back
                ),
            )

        def _press(_event: tk.Event) -> str:
            self._on_more(more)
            return "break"  # The label is gone

        for sequence in _PRESS:
            label.bind(sequence, _press)
        label.bind(
            "<MouseWheel>",
            lambda event: text.event_generate("<MouseWheel>", delta=event.delta),
        )
        text.window_create(tk.END, window=label)
        self._more[more] = label

    def _draw_rung(self, rung: ShownRung, shown: str, *, marked: bool) -> None:
        if rung.more is not None:
            self._draw_more(rung.more, shown)
            return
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

    def needed(self) -> int:
        """Return how many pixels high the body must be to show everything."""
        rows = self.text.tk.call(self.text, "count", "-update", "-ypixels", "1.0", "end")
        rows = rows[0] if isinstance(rows, tuple) else rows
        return int(rows) + 2

    def set_height(self, height: int) -> None:
        """Make the body *height* pixels high. Hide it if that is 0."""
        if height > 0:
            self.body.configure(height=height)
            self.body.pack(fill=tk.X)
        else:
            self.body.pack_forget()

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
        """Return the row that shows more rungs and has the keyboard focus."""
        # focus_get raises KeyError while a Combobox's list has the focus
        focus = str(self.tk.call("focus"))
        return next((more for more, label in self._more.items() if str(label) == focus), None)

    def focus_again(self, more: MoreRungs | None) -> None:
        """Focus the row *more* after the pane is drawn again, or the pane if it is not in view."""
        if more is None:
            return
        for again, label in self._more.items():
            if again.place == more.place and self.text.dlineinfo(str(label)):
                label.focus_set()
                return
        self.text.focus_set()

    def anchor(self, more: MoreRungs) -> tuple[ShownRung | None, str, int] | None:
        """Return what must stay where it is when the row *more* shows its rungs.

        That is the first rung in view below an upward row, and where it is. For another row, or
        if no such rung is in view, it is the line at the top. None if the pane does not have the
        row.
        """
        if more not in self._more:
            return None
        if more.place[2] == "above":
            place = next(i for i, rung in enumerate(self._rungs) if rung.more == more)
            for rung, (first, _last) in zip(
                self._rungs[place + 1 :], self._lines[place + 1 :], strict=True
            ):
                info = self.text.dlineinfo(f"{first}.0")
                if info is not None and rung.more is None:
                    return rung, "", info[1]
        top = self.text.index("@0,0")
        info = self.text.dlineinfo(top)
        return None, top, info[1] if info is not None else 0

    def scroll_to_anchor(self, anchor: tuple[ShownRung | None, str, int]) -> None:
        """Scroll so that what ``anchor`` returned is where it was."""
        wanted, index, pixels = anchor
        if wanted is not None:
            for rung, (first, _last) in zip(self._rungs, self._lines, strict=True):
                if rung == wanted:
                    index = f"{first}.0"
                    break
        self.text.yview(index or "1.0")
        self.text.yview_scroll(-pixels, "pixels")

    def out_of_view(self) -> tuple[list[int], int]:
        """Return the rungs that go away and are not fully in view, and how many go away.

        A rung whose last row is cut in half is not fully in view. Tk gives such a row the
        height of the part that it draws.
        """
        height = self.text.winfo_height()
        whole = self.row_height()
        hidden, count = [], 0
        for place, (rung, (first, last)) in enumerate(zip(self._rungs, self._lines, strict=True)):
            if rung.state != "goes":
                continue
            count += 1
            for index in (f"{first}.0", f"{last}.end"):
                row = self.text.dlineinfo(index)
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

    The rungs that the user must check come first. With too little room, the view leaves out
    the rows that show more rungs, closes the second pane, leaves out the unchanged rungs,
    draws one line per rung, and then scrolls. A yellow strip then says how many rungs are out
    of view. Once the user asks for more rungs, the view leaves out nothing and scrolls.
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
        self._asked = False  # The user asked for more rungs
        self._left_out = False
        self._fit_timer = LayoutTimer(self, self.fit)
        self._strip_shown = False
        self.now = _Pane(self, on_toggle, self._update_strip, self._on_heading, on_more)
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
        self.after_pane = _Pane(self, on_toggle, lambda: None, self._flip_after, on_more)
        self.now.pack(fill=tk.X)
        self.after_pane.pack(fill=tk.X)
        self.bind("<Configure>", lambda _event: self._fit_timer.start())

    def show(self, content: PanesContent, *, keep_scroll: bool = False) -> None:
        """Draw *content*. Scroll to its difference unless *keep_scroll* is set."""
        if content != self._content:
            self._opened = False
            self._asked = False
        self._content = content
        self.fit()
        if not keep_scroll:
            self.now.scroll_to(content.block)
            self.after_pane.scroll_to(content.block)
        self._update_strip()

    def show_more(self, content: PanesContent, more: MoreRungs) -> None:
        """Draw *content*, which shows the rungs of the row *more* that the user pressed."""
        pane = self.now if more.place[0] == "now" else self.after_pane
        anchor = pane.anchor(more)
        focused = pane.focused()
        self._content = content
        self._ask()
        if anchor is not None:
            pane.scroll_to_anchor(anchor)
            self.update_idletasks()
        pane.focus_again(focused)
        self._update_strip()

    def _ask(self) -> None:
        """Leave out nothing from here on, and scroll if there is too little room."""
        self._asked = True
        # More rungs in the first pane do not close the second one
        self._opened = self._opened or not self._closed
        self.fit()

    def _on_heading(self) -> None:
        if self._left_out:
            self._ask()

    def _flip_after(self) -> None:
        if self._closed or self._opened:
            self._opened = not self._opened
            self.fit()

    def destroy(self) -> None:
        self._fit_timer.cancel()
        super().destroy()

    def _heading_height(self, pane: _Pane) -> int:
        return pane.heading.winfo_reqheight() if pane.heading.cget("text") else 0

    def _draw_now(self, *, rows: bool, trim: bool = False, short: bool = False) -> int:
        """Draw the first pane and return how high it must be.

        If *rows* is False, leave out the rows that show more rungs. If *trim* is set, leave out
        the unchanged rungs too.
        """
        content = self._content
        rungs = [
            rung
            for rung in content.panes.now
            if (rows or rung.more is None)
            and (not trim or rung.state != "same" or rung.block is not None)
        ]
        if not rungs and not content.note:
            self.now.draw(())
            return 0
        self.now.draw(rungs, short=short, block=content.block, note=content.note)
        return self.now.needed()

    def _draw_after(self, *, rows: bool) -> int:
        """Draw the second pane and return how high it must be.

        If *rows* is False, leave out the rows that show more rungs.
        """
        content = self._content
        rungs = [rung for rung in content.panes.after if rows or rung.more is None]
        self.after_pane.draw(rungs, block=content.block)
        return self.after_pane.needed() if rungs else 0

    def fit(self) -> None:
        """Choose how much to draw for the height and width that the view has.

        The panes keep their scroll positions.
        """
        tops = [(pane, pane.top(), pane.focused()) for pane in (self.now, self.after_pane)]
        self._draw()
        self.update_idletasks()
        for pane, top, focused in tops:
            pane.scroll_back(top)
            pane.focus_again(focused)
        self.update_idletasks()
        self._update_strip()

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
        self._left_out = False
        self._strip_shown = False
        self.strip.pack_forget()
        self.now.pack(fill=tk.X)
        self.after_pane.pack(fill=tk.X, after=self.now)
        self.now.heading.configure(takefocus=False, cursor="")
        self.after_pane.heading.configure(takefocus=False, cursor="")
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
        # The bodies must be packed for the text to have its width when it is measured
        for pane in (self.now, self.after_pane):
            pane.set_height(20)
        self.update_idletasks()
        room = self.winfo_height() - 2
        room -= self._heading_height(self.now) + self._heading_height(self.after_pane)
        after = self._draw_after(rows=True)
        now = self._draw_now(rows=True)
        if not content.check or not any(rung.state != "same" for rung in content.panes.now):
            self._share(room, now, after)
            return
        if now + after <= room:
            self._place(now, after)
            return
        goes = any(rung.state == "goes" for rung in content.panes.now)
        if content.trim and not self._asked:
            all_rows = now
            whole, room = room, room - self._show_left_out()
            after = self._draw_after(rows=False)
            if now + after <= room:
                self._place(now, after)
                return
            # Each entry is (leave out the unchanged rungs, one line per rung)
            levels = [(False, False)]
            if goes:
                levels += [(True, False), (True, True)]
            for trim, short in levels:
                now = self._draw_now(rows=False, trim=trim, short=short)
                if now + after <= room and not (trim or short):
                    self._place(now, after)
                    return
                if self._opened:
                    continue
                if all_rows <= whole and not (trim or short):
                    self._hide_left_out()
                    now, room = self._draw_now(rows=True), whole
                if now <= room:
                    self._place(now, 0)
                    self._close_after(after)
                    return
        elif content.trim and now <= room and not self._opened:
            self._place(now, 0)
            self._close_after(after)
            return
        # The strip keeps its place while the user scrolls, so the rows do not jump
        left = room - self._strip_height()
        two_rows = 2 * self.now.row_height() + 2
        lower = 0
        if after and (self._opened or not content.trim):
            lower = max(min(after, max(room // 2, left - now), left - two_rows), 0)
        if not lower:
            self._close_after(after)
        left -= lower
        # The strip comes before the headings, because it warns of what is out of view
        for pane in (self.after_pane, self.now):
            if left < two_rows and not (pane is self.after_pane and lower):
                left += self._heading_height(pane)
                pane.heading.pack_forget()
        self._strip_shown = goes
        if goes:
            self.strip.configure(text=self._strip_text(1, 1), wraplength=max(width - 16, 100))
            self.strip.pack(fill=tk.X, after=self.now)
        if left < self.now.row_height() + 2:
            left = 0
        self._place(min(now, left), lower)

    def _show_left_out(self) -> int:
        """Say on the first heading that the panes leave something out.

        Return how many pixels the heading grows.
        """
        content = self._content
        if not content.now_heading or not any(
            rung.block is None for rung in (*content.panes.now, *content.panes.after)
        ):
            return 0
        before = self._heading_height(self.now)
        self._left_out = True
        self.now.heading.configure(
            text=f"{content.now_heading} {_LEFT_OUT}", takefocus=True, cursor="hand2"
        )
        return self._heading_height(self.now) - before

    def _hide_left_out(self) -> None:
        self._left_out = False
        self.now.heading.configure(text=self._content.now_heading, takefocus=False, cursor="")

    def _close_after(self, after: int) -> None:
        if after:
            self._closed = True
            self.after_pane.heading.configure(takefocus=True, cursor="hand2")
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

    def _update_strip(self) -> None:
        """Say how many of the rungs that go away are not fully in view."""
        if not self._strip_shown:
            return
        hidden, count = self.now.out_of_view()
        self.strip.configure(text=self._strip_text(len(hidden), count))

    def _strip_text(self, hidden: int, count: int) -> str:
        what = self.now.range_that_goes()
        then = f"before you {self._content.check}."
        if not hidden:
            verb = "is" if count == 1 else "are"
            return f"All of {what} {verb} in view. Check each one {then}"
        if count == 1:
            return f"Scroll to see all of {what} {then}"
        verb = "is" if hidden == 1 else "are"
        return (
            f"{hidden} of {count} rungs to check {verb} not fully in view. "
            f"Scroll to see all of {what} {then}"
        )
