"""The two panes of Review Changes: the rungs in CLICK before a paste and after it, side by side.

Each pane draws its rungs as CLICK draws them (`ladder/drawing.py`), on a Tk Canvas.
"""

from __future__ import annotations

import bisect
import tkinter as tk
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from tkinter import font as tkfont
from tkinter import ttk

from laddercodec import Coil, Rung

from ..ladder.drawing import (
    WIRE_MARK_PAD,
    CellMarks,
    Line,
    Metrics,
    Rect,
    RungDrawing,
    Shape,
    Text,
    bbox,
    column_widths,
    lay_out_rung,
)
from ..services.rung_diff import (
    MORE_RUNGS,
    MorePlace,
    MoreRungs,
    PaneRow,
    RungPanes,
    ShownRung,
    compare_key,
    more_bar,
)
from ..widgets.rung_canvas import FontSet, paint
from .review_notice import LayoutTimer

# GitHub Desktop's light diff colours
_TEXT = "#24292e"
_MUTED = "#586069"
_STRIP_BACKGROUND = "#fff3cd"
_STRIP_TEXT = "#664d03"
_EDGE = "#a0a0a0"
_FOCUS = "#0067b8"
_BAR_BACKGROUND = "#e8ebef"
_BAR_TEXT = "#4d5761"
# The grey that fills a side opposite rungs that only the other side has
_FILLER = "#f3f4f6"
# The background of a rung that goes away, of a new rung, and of a rung that is not pasted
_BAND = {"goes": "#ffeef0", "new": "#e6ffed", "skipped": "#f6f8fa"}
_GUTTER_BAND = {"goes": "#ffdce0", "new": "#cdffd8"}
# The line under each rung
_RUNG_EDGE = "#d8dee4"
# The grey line before the output column, as in CLICK
_DIVIDER = "#b4b4b4"
_DIVIDER_WIDTH = 3
# The bar behind each pane's heading, and the dark line between the two panes. Each pane
# gives _SPLIT pixels to the line.
_HEADING = "#dde3ea"
_PANE_SPLIT = "#57606a"
_SPLIT = 3
# The row of column letters over each pane: its background, and the line between two columns
_LETTERS = "#f0f0f0"
_LETTER_EDGE = "#c8c8c8"
# The letters of the condition columns, A to AE, then the output column's
_COLUMN_LETTERS = [*"ABCDEFGHIJKLMNOPQRSTUVWXYZ", "AA", "AB", "AC", "AD", "AE"]
# A box may take 40% of a pane's width, but never less than this many pixels (ladder/AGENTS.md)
_BOX_LEAST = 210
# The output column never takes the last pixels of a pane: the condition columns keep these
_CONDITIONS_LEAST = 40
# The edge at the left of the gutter that marks the current difference
_CURRENT = "#0969da"
# Pixels on each side of a rung's number and mark. The current difference's edge goes in the
# pixels on the left.
_MARGIN = 5
_PAD = 4  # Pixels between the gutter and a rung's drawing
# The pixels that a bar's label leaves on each side of its text
_BAR_PADX = 2
# The blank cell over the gutter is this many pixels wider than the gutter. Its last pixel is
# the line left of column A. A rung's drawing puts the left rail at x 1. So the line sits on
# the rail. CLICK puts the line there too.
_LETTERS_IN = _PAD + 2
# The choice on each pane's heading. "Keep as is" skips what the panes show, so CLICK keeps
# its rungs. "Use change" takes it.
KEEP_AS_IS = "Keep as is"
USE_CHANGE = "Use change"
_MARKS = {"goes": "-", "new": "+", "same": " "}
_PRESS = ("<Button-1>", "<Return>", "<KP_Enter>", "<space>")
# Pixels that one step of the sideways scroll bar's arrows, or of Shift and the wheel, moves
_SIDEWAYS_STEP = 40
# Pixels that an arrow key or one step of the up and down scroll bar moves
_STEP = 30
# Pixels that one notch of the mouse wheel moves
_WHEEL = 90
# How far to the right a band or a bar reaches, past the widest drawing
_FAR = 100_000
# Milliseconds that the pointer rests on a rung before its pyrung text shows
_TIP_DELAY = 500
# Bits that are set in an event's state while a key is down
_SHIFT, _CONTROL, _ALT = 0x1, 0x4, 0x20000

# The drawings of one pane, by the rung's id: the rung, its marks and its drawing
type _Drawings = dict[int, tuple[Rung, CellMarks | None, RungDrawing]]
# A mark that the user may have seen: its pane (0 or 1), its rung, what the rung holds, and
# where the mark starts and ends. The rung is its number in the pane, or its place in the
# pane if it has no number. What the rung holds is its compare_key, so a rung that changed
# in CLICK, or a rung that moved onto a seen rung's number, has to be seen again.
type _MarkKey = tuple[int, int | tuple[str, int], tuple[Hashable, ...], tuple[float, float]]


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
    # Whether the panes may leave out the unchanged rungs and the bars when there is little
    # room
    trim: bool = False
    # The difference to scroll to and mark. None if the panes show one difference.
    block: int | None = None
    # Which program and difference the panes show
    about: object = None
    # The nickname of each address, drawn above it. The first pane shows CLICK's nicknames.
    # The second shows the ones the user has after the paste.
    now_nicknames: Mapping[str, str] = field(default_factory=dict)
    after_nicknames: Mapping[str, str] = field(default_factory=dict)
    # Every rung the panes can show in this step, those behind the bars too: CLICK's rungs,
    # then the proposed ones. The columns are measured over them. A press on a bar then does
    # not change how wide the columns are.
    rungs: tuple[tuple[Rung, ...], tuple[Rung, ...]] = ((), ())
    # The largest rung number that either pane can show at this step, after any number of
    # presses on the bars. The place for a new empty rung counts too. The gutters are made
    # wide enough for this number, so they never get wider while the user stays on the step.
    last_number: int = 0


@dataclass
class _Entry:
    """One rung or bar of a pane, and where it is: *top* and *height* in pixels."""

    shown: ShownRung
    top: int
    height: int
    # None for a bar, and for the place where the user inserts an empty rung
    drawing: RungDrawing | None


@dataclass
class _Row:
    """The rungs that stand opposite each other, and the height that both sides share."""

    top: int
    height: int
    now: list[_Entry]
    after: list[_Entry]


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


def _program_of(content: PanesContent) -> object:
    """Return the program that *content* shows. ``about`` is ``(name, block)`` or ``name``."""
    about = content.about
    return about[0] if isinstance(about, tuple) else about


def _conditions(drawing: RungDrawing) -> list[Shape]:
    """Return the shapes of *drawing* that are not in its output column.

    These go on the canvas that scrolls sideways: the condition columns, the wires to the
    output column, the left rail and the comment.
    """
    outputs = {id(shape) for shape in drawing.outputs}
    return [shape for shape in drawing.shapes if id(shape) not in outputs]


def _fit_comment(
    shapes: list[Shape], drawing: RungDrawing, room: float | None, metrics: Metrics
) -> list[Shape]:
    """Return *shapes*, with each line of the rung's comment cut to end within *room* pixels.

    A cut line ends in "…". A comment may always reach as far as the condition columns do.
    The mark behind a changed comment ends where the comment ends. With *room* None, nothing
    is cut.
    """
    if room is None:
        return shapes
    end = max(room, drawing.output_x)
    fitted: list[Shape] = []
    cut: set[float] = set()  # The lines that end in "…", by their height
    for shape in shapes:
        if (
            isinstance(shape, Rect)
            and shape.fill.startswith("mark.")
            and shape.y2 <= drawing.first_wire
        ):
            shape = replace(shape, x2=min(shape.x2, end))
        elif (
            isinstance(shape, Text)
            and shape.font in ("comment", "comment_bold")
            and shape.y < drawing.first_wire
        ):
            if shape.y in cut:
                continue  # The rest of a line that is already cut
            if shape.x + metrics.width(shape.text, shape.font) > end:
                cut.add(shape.y)
                text = shape.text
                while text and shape.x + metrics.width(text + "…", shape.font) > end:
                    text = text[:-1]
                shape = replace(shape, text=text + "…")
        fitted.append(shape)
    return fitted


def _lead_to_output(shapes: list[Shape], drawing: RungDrawing) -> list[Shape]:
    """Return the shapes that carry each wire into the output column on to the right edge.

    The canvas of the condition columns can be wider than the drawing, and the output column
    sits at the right edge of the pane. Without these shapes, a wire into the output column
    would stop where the drawing's last column ends.

    If the wire itself changed, its band goes on with it: the thin mark along the wire, as
    wide as the wire plus WIRE_MARK_PAD pixels on each side. A changed contact's mark fills
    its own cell only, so it does not go on. The rung's own *shapes* stay as they are.
    """
    end = drawing.output_x
    # The layout marks each row whose wire goes on into the output column with a line that
    # ends at output_x: an empty line there, or the whole wire of an empty rung.
    wires = {
        shape.y1
        for shape in shapes
        if isinstance(shape, Line)
        and shape.y1 == shape.y2
        and shape.x2 == end
        and shape.x1 in (end, 1)
    }
    if not wires:
        return []
    # The bands go first, so the wires are drawn over them. A band runs along the wire from
    # WIRE_MARK_PAD pixels above it to WIRE_MARK_PAD pixels below it (a wire is 1 pixel high).
    bands = {(wire - WIRE_MARK_PAD, wire + WIRE_MARK_PAD + 1) for wire in wires}
    lead: list[Shape] = [
        replace(shape, x1=end, x2=_FAR)
        for shape in shapes
        if isinstance(shape, Rect)
        and shape.fill.startswith("mark.")
        and shape.x2 >= end
        and (shape.y1, shape.y2) in bands
    ]
    lead.extend(Line(end, wire, _FAR, wire) for wire in sorted(wires))
    return lead


def _output_width(drawing: RungDrawing, metrics: Metrics) -> float:
    """Return how wide the output column must be for *drawing*'s instructions.

    A long comment does not count. It is drawn with the condition columns.
    """
    if not drawing.outputs:
        return 0
    # The drawing ends half a line after its last shape (lay_out_rung)
    return bbox(drawing.outputs, metrics)[2] - drawing.output_x + round(0.5 * metrics.line)


def _conditions_width(drawing: RungDrawing, metrics: Metrics, room: float | None) -> float:
    """Return how wide the part of *drawing* left of its output column is.

    A long comment can reach past the start of the output column, up to *room* pixels.
    """
    shapes = _fit_comment(_conditions(drawing), drawing, room, metrics)
    return max(drawing.output_x, bbox(shapes, metrics)[2])


def _cell_marks(drawing: RungDrawing) -> list[tuple[float, float]]:
    """Return where each marked cell of *drawing* starts and ends, in the pane.

    Only the marks in the condition columns count, because only they scroll out of view to
    the side. The marks in the output column are always in view. The mark behind a changed
    comment is left out too. It sits above the first wire.
    """
    return [
        (_PAD + shape.x1, _PAD + shape.x2)
        for shape in _conditions(drawing)
        if isinstance(shape, Rect)
        and shape.fill.startswith("mark.")
        and shape.y2 > drawing.first_wire
    ]


def _stay(rows: Sequence[PaneRow], back: int) -> dict[int, int]:
    """Return how many rungs stay in each run of unchanged rungs, by the run's first row.

    The *back* rungs nearest to a difference stay. The first is the rung just above the
    difference, the second the rung just below it, the third the next rung above, and so on.
    """
    # Each run of unchanged rungs: its first row, its length, and whether a difference is
    # under it
    runs: list[tuple[int, int, bool]] = []
    start = 0
    while start < len(rows):
        if not _unchanged(rows[start]):
            start += 1
            continue
        end = start
        while end < len(rows) and _unchanged(rows[end]):
            end += 1
        runs.append((start, end - start, end < len(rows) and _bar_of(rows[end]) is None))
        start = end
    stay = {first: 0 for first, _length, _above in runs}
    # In each round, a run above a difference takes its rung before a run below one
    runs.sort(key=lambda run: not run[2])
    while back > 0 and any(stay[first] < length for first, length, _above in runs):
        for first, length, _above in runs:
            if back > 0 and stay[first] < length:
                stay[first] += 1
                back -= 1
    return stay


def _band(rung: ShownRung) -> str:
    """Return the name of the background of *rung*: goes, new, skipped, kept or same."""
    if rung.state != "same":
        return rung.state
    if rung.block is None:
        return "same"
    return "skipped" if rung.number is None else "kept"


def _gutter_text(shown: ShownRung) -> str:
    """Return the number and mark that the gutter shows beside *shown*, a rung.

    The place where the user inserts an empty rung has no rung. Its mark is ◀.
    """
    number = "" if shown.number is None else str(shown.number)
    mark = "◀" if shown.rung is None else _MARKS[shown.state]
    return f"{number} {mark}"


def _in_full(drawing: RungDrawing) -> str:
    """Return the lines that add the whole text of each name that *drawing* cuts or wraps.

    A nickname, a field name or a title that is too long ends in "…", or goes on two lines.
    The pyrung code does not hold them. Return "" if *drawing* has none.
    """
    names = dict.fromkeys(
        shape.full for shape in drawing.shapes if isinstance(shape, Text) and shape.full
    )
    if not names:
        return ""
    return "\n\nIn full:\n" + "\n".join(names)


class _RungTip:
    """Shows a drawn rung's pyrung text while the pointer rests on the rung."""

    def __init__(self, pane: _Pane):
        self._pane = pane
        self._entry: _Entry | None = None
        self._job = ""
        self._tip: tk.Toplevel | None = None
        for canvas in (pane.canvas, pane.output):
            canvas.bind("<Motion>", self._moved, add="+")
            for sequence in ("<Leave>", "<ButtonPress>", "<MouseWheel>"):
                canvas.bind(sequence, lambda _event: self.hide(), add="+")

    def _moved(self, event: tk.Event) -> None:
        canvas = self._pane.canvas
        # Both canvases of the rungs are scrolled to the same height
        entry = self._pane.entry_at(round(event.widget.canvasy(event.y)))
        if entry is self._entry:
            return
        self.hide()
        if entry is None or entry.drawing is None:
            return
        self._entry = entry
        text = entry.shown.text + _in_full(entry.drawing)
        self._job = canvas.after(_TIP_DELAY, lambda: self._show(text, event.x_root, event.y_root))

    def _show(self, text: str, x: int, y: int) -> None:
        self._job = ""
        canvas = self._pane.canvas
        tip = self._tip = tk.Toplevel(canvas)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tip.attributes("-disabled", True)
        tk.Label(
            tip,
            text=text,
            background="#ffffe0",
            foreground="black",
            font=("Consolas", 9),
            justify=tk.LEFT,
            padx=6,
            pady=3,
            borderwidth=1,
            relief=tk.SOLID,
        ).pack()
        tip.update_idletasks()
        x = min(x + 12, canvas.winfo_screenwidth() - tip.winfo_reqwidth() - 4)
        if y + 12 + tip.winfo_reqheight() > canvas.winfo_screenheight():
            y -= tip.winfo_reqheight() + 4
        else:
            y += 12
        tip.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    def hide(self) -> None:
        """Hide the tip, and forget the rung under the pointer."""
        self._entry = None
        if self._job:
            self._pane.canvas.after_cancel(self._job)
            self._job = ""
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None


class _Pane:
    """One side's rungs, drawn on three Canvases that scroll up and down together.

    A gutter on the left holds each rung's number and mark, the bars and the blue edge of
    the current difference. It never scrolls sideways, as in WinMerge. The output column
    (AF) is on the right, behind a grey line, and never scrolls sideways either, as in CLICK.
    Between them, the condition columns scroll sideways. All three canvases scroll up and
    down together, and both panes too, because the view moves them all to the same place.
    """

    def __init__(
        self,
        view: RungPanesView,
        parent: tk.Misc,
        on_gutter: Callable[[int], None],
        on_more: Callable[[MoreRungs], None],
        *,
        choice: str,
        bars_take_focus: bool,
    ):
        self._view = view
        self._heading_font = tkfont.nametofont("TkDefaultFont", root=parent).copy()
        self._heading_font.configure(weight="bold")
        # The pane's heading is a coloured bar: the choice (*choice*, such as "Use change"),
        # then the heading's text
        self.heading_bar = tk.Frame(view.headings, background=_HEADING, padx=4, pady=3)
        self.keep = tk.Radiobutton(
            self.heading_bar,
            text=choice,
            font=self._heading_font,
            background=_HEADING,
            activebackground=_HEADING,
            highlightthickness=1,
            highlightbackground=_HEADING,
            padx=0,
            pady=0,
        )
        self.heading = tk.Label(
            self.heading_bar,
            anchor="w",
            justify=tk.LEFT,
            font=self._heading_font,
            background=_HEADING,
            padx=0,
            pady=1,
        )
        self.heading.pack(side=tk.RIGHT, fill=tk.X, expand=True)
        # The pane's frame, with its border: the gutter, then the rungs
        self.body = tk.Frame(parent, highlightthickness=1, highlightbackground=_EDGE)
        self._font = tkfont.Font(root=parent, family="Consolas", size=10)
        # A bar is thinner than a rung, so it does not look like one
        self._bar_font = tkfont.nametofont("TkDefaultFont", root=parent).copy()
        self._bar_font.configure(size=8)
        # The view sets the width from what the gutter holds (`set_gutter_width`)
        self.gutter_width = self.number_width("1 -")
        canvases = {
            "background": "#ffffff",
            "borderwidth": 0,
            "highlightthickness": 0,
            "confine": False,
            "height": 1,
        }
        # The view sets the body's height, so what it holds does not change it
        self.body.pack_propagate(False)
        self.gutter = tk.Canvas(
            self.body, width=self.gutter_width, takefocus=False, cursor="arrow", **canvases
        )
        self.gutter.pack(side=tk.LEFT, fill=tk.Y)
        # The output column, then the grey line before it. They are packed before the
        # condition columns, so they keep their width when the pane is narrow.
        self.output = tk.Canvas(self.body, width=1, takefocus=False, **canvases)
        self.output.pack(side=tk.RIGHT, fill=tk.Y)
        self._divider = tk.Frame(self.body, width=_DIVIDER_WIDTH, background=_DIVIDER)
        self._divider.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas = tk.Canvas(self.body, width=1, takefocus=True, **canvases)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        # The row of column letters over the pane, as CLICK has. It is packed as the body is,
        # so its parts line up with the body's.
        self._letter_font = tkfont.nametofont("TkDefaultFont", root=parent)
        letter_height = self._letter_font.metrics("linespace") + 4
        self.letters = tk.Frame(
            parent, height=letter_height + 2, highlightthickness=1, highlightbackground=_EDGE
        )
        self.letters.pack_propagate(False)
        letter_parts = {**canvases, "background": _LETTERS, "height": letter_height}
        # A blank cell over the gutter, as far as the left rail, with the same line on its
        # right as between two letters. CLICK has the same corner over its rung numbers.
        self.corner = tk.Frame(
            self.letters, width=self.gutter_width + _LETTERS_IN, background=_LETTERS
        )
        self.corner.pack_propagate(False)
        self.corner.pack(side=tk.LEFT, fill=tk.Y)
        tk.Frame(self.corner, width=1, background=_LETTER_EDGE).pack(side=tk.RIGHT, fill=tk.Y)
        # The letters over the output column, and over the condition columns
        self.output_letter = tk.Canvas(self.letters, width=1, takefocus=False, **letter_parts)
        self.output_letter.pack(side=tk.RIGHT, fill=tk.Y)
        tk.Frame(self.letters, width=_DIVIDER_WIDTH, background=_DIVIDER).pack(
            side=tk.RIGHT, fill=tk.Y
        )
        self.column_letters = tk.Canvas(self.letters, width=1, takefocus=False, **letter_parts)
        self.column_letters.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        # Tab goes in stacking order, from the bottom: the rungs first, then the bars in the
        # gutter
        # A Canvas's own lift raises its items, so this calls the window's lift
        tk.Misc.lift(self.gutter, self.canvas)
        for sequence, edge in (("<FocusIn>", _FOCUS), ("<FocusOut>", _EDGE)):
            self.canvas.bind(
                sequence,
                lambda _event, edge=edge: self.body.configure(highlightbackground=edge),
                add="+",
            )
        # A click on a rung gives the pane the keyboard, as a click in a text does
        for canvas in (self.canvas, self.output):
            canvas.bind("<Button-1>", lambda _event: self.canvas.focus_set(), add="+")
        self._on_gutter = on_gutter
        self._on_more = on_more
        self._bars_take_focus = bars_take_focus
        # The label of each bar
        self._more: dict[MoreRungs, tk.Label] = {}
        # Each rung and bar drawn, from the top
        self._entries: list[_Entry] = []
        self._rungs: list[ShownRung] = []
        # The tops of the rows, and the entries of each row, to find what is in view
        self._row_tops: list[int] = []
        self._row_entries: list[tuple[int, list[_Entry]]] = []
        # The rows whose items the canvases hold
        self._painted: set[int] = set()
        self._block: int | None = None
        # How many pixels wide the widest drawing's condition columns are, and its output
        self.widest = 0
        self.widest_output = 0
        # How far right a rung's comment may reach before it is cut. The view sets it.
        self.comment_room: float | None = None
        self.tip = _RungTip(self)
        for canvas in (self.canvas, self.output):
            canvas.bind("<Button-3>", self._open_menu, add="+")

    def winfo_toplevel(self) -> tk.Misc:
        return self.canvas.winfo_toplevel()

    def update_idletasks(self) -> None:
        self.canvas.update_idletasks()

    @property
    def rungs(self) -> list[ShownRung]:
        """The rungs and bars that the pane draws, from the top."""
        return list(self._rungs)

    # ------------------------------------------------------------------
    # Drawing
    # ------------------------------------------------------------------

    def draw(self, rows: Sequence[tuple[int, int, list[_Entry]]], *, block: int | None) -> None:
        """Draw each row's rungs: *rows* holds each row's top, height and entries.

        The items of a rung are made when the rung comes into view (``paint``). The bars are
        made at once, because the keyboard reaches them.
        """
        self.tip.hide()
        for label in self._more.values():
            label.destroy()
        self._more = {}
        for canvas in (self.gutter, self.canvas, self.output):
            canvas.delete("all")
        self._painted = set()
        self._block = block
        self._row_tops = [top for top, _height, _entries in rows]
        self._row_entries = [(top + height, entries) for top, height, entries in rows]
        self._entries = [entry for _top, _height, entries in rows for entry in entries]
        self._rungs = [entry.shown for entry in self._entries]
        drawings = [entry.drawing for entry in self._entries if entry.drawing]
        metrics = self._view.metrics
        self.widest_output = max(
            (round(_output_width(drawing, metrics)) for drawing in drawings), default=0
        )
        self.measure(self.comment_room)
        for place, entry in enumerate(self._entries):
            if entry.shown.more is not None:
                self._draw_bar(place, entry)
            elif entry.shown.block is not None:
                bound = f"block{entry.shown.block}"
                self.gutter.tag_bind(
                    bound,
                    "<Button-1>",
                    lambda _event, block=entry.shown.block: self._on_gutter(block),
                )
                self.gutter.tag_bind(
                    bound, "<Enter>", lambda _event: self.gutter.configure(cursor="hand2")
                )
                self.gutter.tag_bind(
                    bound, "<Leave>", lambda _event: self.gutter.configure(cursor="arrow")
                )

    def measure(self, comment_room: float | None) -> None:
        """Set how wide the widest drawing's condition columns are, with its comment cut to fit.

        *comment_room* is how far right a comment may reach (`_fit_comment`).
        """
        self.comment_room = comment_room
        metrics = self._view.metrics
        self.widest = max(
            (
                round(_conditions_width(entry.drawing, metrics, comment_room))
                for entry in self._entries
                if entry.drawing
            ),
            default=0,
        )

    def number_width(self, text: str) -> int:
        """Return how wide the gutter must be for *text*, a rung's number and mark."""
        return _MARGIN + self._font.measure(text) + _MARGIN

    def gutter_needs(self, rungs: Iterable[ShownRung]) -> int:
        """Return how wide the gutter must be for the number and mark or the bar of each of *rungs*."""
        widths = [self.number_width("1 -")]
        for shown in rungs:
            if shown.more is not None:
                widths.append(self._bar_font.measure(shown.text) + 2 * _BAR_PADX)
            else:
                widths.append(self.number_width(_gutter_text(shown)))
        return max(widths)

    def set_gutter_width(self, width: int) -> None:
        """Make the gutter *width* pixels wide, and the blank cell over it in the letter row."""
        if width == self.gutter_width:
            return
        self.gutter_width = width
        self.gutter.configure(width=width)
        self.corner.configure(width=width + _LETTERS_IN)

    def draw_letters(self, widths: Sequence[float], output: int) -> None:
        """Draw the column letters: one over each condition column, and AF over the output column.

        *widths* holds the width of each condition column that the rungs draw, from A. The
        output column is *output* pixels wide.
        """
        height = int(self.column_letters.cget("height"))
        font = self._letter_font
        canvas = self.column_letters
        canvas.delete("all")
        # The columns start where a rung's drawing starts them: 1 pixel in, after the padding
        x = _PAD + 1
        for letter, width in zip(_COLUMN_LETTERS, widths, strict=False):
            canvas.create_text(x + width / 2, height / 2, text=letter, font=font)
            canvas.create_line(x + width, 0, x + width, height, fill=_LETTER_EDGE)
            x += width
        if int(self.output_letter.cget("width")) != output:
            self.output_letter.configure(width=output)
        self.output_letter.delete("all")
        self.output_letter.create_text(output / 2, height / 2, text="AF", font=font)

    def paint(self, top: int, bottom: int) -> None:
        """Make the items of every row between *top* and *bottom* pixels that has none yet."""
        first = max(bisect.bisect_right(self._row_tops, top) - 1, 0)
        for index in range(first, len(self._row_tops)):
            if self._row_tops[index] >= bottom:
                break
            if index in self._painted:
                continue
            self._painted.add(index)
            row_bottom, entries = self._row_entries[index]
            used = self._row_tops[index]
            for entry in entries:
                if entry.shown.more is None:
                    self._paint_entry(entry)
                used = entry.top + entry.height
            if used < row_bottom:
                # The other side has more in this row, so grey fills the rest of it
                for canvas, right in self._across():
                    canvas.create_rectangle(
                        0, used, right, row_bottom, fill=_FILLER, outline="", tags=("filler",)
                    )

    def _across(self) -> tuple[tuple[tk.Canvas, int], ...]:
        """Return each canvas of the pane with how far right a band across a rung reaches."""
        return ((self.canvas, _FAR), (self.output, _FAR), (self.gutter, self.gutter_width))

    def _paint_entry(self, entry: _Entry) -> None:
        shown, top, bottom = entry.shown, entry.top, entry.top + entry.height
        band = _band(shown)
        number_tags: tuple[str, ...] = ("number",)
        if shown.block is not None:
            number_tags = (*number_tags, f"block{shown.block}")
        if band in _BAND:
            for canvas in (self.canvas, self.output):
                canvas.create_rectangle(0, top, _FAR, bottom, fill=_BAND[band], outline="")
        # A rectangle with no fill takes no clicks, so the gutter's white is a fill too
        gutter_fill = _GUTTER_BAND.get(band, "#ffffff")
        self.gutter.create_rectangle(
            0, top, self.gutter_width, bottom, fill=gutter_fill, outline="", tags=number_tags
        )
        if self._block is not None and shown.block == self._block:
            self.gutter.create_rectangle(
                0, top, _MARGIN - 2, bottom, fill=_CURRENT, outline="", tags=number_tags
            )
        drawing = entry.drawing
        if drawing is None:
            # The place where the user inserts an empty rung
            middle = top + entry.height / 2
            self.canvas.create_text(
                _PAD, middle, text=shown.text, anchor="w", fill=_MUTED, font=self._bar_font
            )
            wire = middle
        else:
            fonts = self._view.fonts
            metrics = self._view.metrics
            shapes = _fit_comment(_conditions(drawing), drawing, self.comment_room, metrics)
            paint(self.canvas, drawing, fonts, _PAD, top, ("rung",), shapes)
            # The wires into the output column, drawn on across the gap to it
            lead = _lead_to_output(shapes, drawing)
            paint(self.canvas, drawing, fonts, _PAD, top, ("lead",), lead)
            # The output column's canvas starts where the output column starts
            left = -drawing.output_x
            paint(self.output, drawing, fonts, left, top, ("rung",), drawing.outputs)
            if band == "skipped":
                # The rungs that are not pasted look faded
                for canvas in (self.canvas, self.output):
                    canvas.create_rectangle(
                        0, top, _FAR, bottom, fill=_BAND["skipped"], outline="", stipple="gray50"
                    )
            wire = top + drawing.first_wire
        # The numbers end at the same place, so their digits line up, and so do the marks
        self.gutter.create_text(
            self.gutter_width - _MARGIN,
            wire,
            text=_gutter_text(shown),
            anchor="e",
            font=self._font,
            fill=_MUTED if band == "same" else _TEXT,
            tags=number_tags,
        )
        for canvas, right in self._across():
            canvas.create_line(0, bottom - 1, right, bottom - 1, fill=_RUNG_EDGE)

    def _draw_bar(self, place: int, entry: _Entry) -> None:
        """Draw a grey bar that shows more rungs. Tab reaches it, and Enter or Space presses it.

        Its label is in the gutter, and its grey goes on across the rungs.
        """
        more = entry.shown.more
        assert more is not None
        label = tk.Label(
            self.gutter,
            text=entry.shown.text,
            font=self._bar_font,
            foreground=_BAR_TEXT,
            background=_BAR_BACKGROUND,
            cursor="hand2",
            takefocus=self._bars_take_focus,
            borderwidth=0,
            highlightthickness=0,
            anchor="w",
            padx=_BAR_PADX,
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
        label.bind("<MouseWheel>", self._view.wheel)
        self.gutter.create_window(
            0,
            entry.top,
            window=label,
            anchor="nw",
            width=self.gutter_width,
            height=entry.height,
        )
        tag = f"press{place}"
        for canvas in (self.canvas, self.output):
            canvas.create_rectangle(
                0,
                entry.top,
                _FAR,
                entry.top + entry.height,
                fill=_BAR_BACKGROUND,
                outline="",
                tags=("bar", tag),
            )
            canvas.tag_bind(tag, "<Button-1>", _press)
            canvas.tag_bind(
                tag, "<Enter>", lambda _e, canvas=canvas: canvas.configure(cursor="hand2")
            )
            canvas.tag_bind(tag, "<Leave>", lambda _e, canvas=canvas: canvas.configure(cursor=""))
        self._more[more] = label

    def bar_height(self) -> int:
        """Return how high a bar is: the height of its label."""
        return self._bar_font.metrics("linespace")

    def place_height(self) -> int:
        """Return how high the place is where the user inserts an empty rung."""
        return 2 * self._bar_font.metrics("linespace")

    # ------------------------------------------------------------------
    # What is in view
    # ------------------------------------------------------------------

    def _open_menu(self, event: tk.Event) -> None:
        """Open the menu of the drawn rung under the pointer.

        The menu copies the rung's pyrung code. On a rung of a difference, it can also copy
        the whole difference.
        """
        entry = self.entry_at(round(event.widget.canvasy(event.y)))
        if entry is None or entry.drawing is None:
            return
        text = entry.shown.text
        menu = tk.Menu(self.canvas, tearoff=False)
        menu.add_command(label="Copy pyrung code", command=lambda: self._copy(text))
        block, copy_difference = entry.shown.block, self._view.on_copy_difference
        can_copy = self._view.can_copy_difference
        if (
            block is not None
            and copy_difference is not None
            and (can_copy is None or can_copy(block))
        ):
            menu.add_command(label="Copy this difference", command=lambda: copy_difference(block))
        menu.tk_popup(event.x_root, event.y_root)

    def _copy(self, text: str) -> None:
        """Put *text* on the clipboard."""
        self.canvas.clipboard_clear()
        self.canvas.clipboard_append(text)

    def entry_at(self, y: int) -> _Entry | None:
        """Return the rung or bar at *y* pixels from the top of the rungs, or None."""
        for entry in self._entries:
            if entry.top <= y < entry.top + entry.height:
                return entry
        return None

    def needed(self) -> int:
        """Return how many pixels high the body must be to show everything."""
        return self._view.total() + 2

    def scrolled(self) -> int:
        """Return how many pixels of the rungs are above the top of the pane."""
        return self._view.y()

    def seen(self) -> int:
        """Return how many pixels high the part of the rungs in view is."""
        return self._view.seen()

    def set_height(self, height: int) -> None:
        """Make both panes *height* pixels high. Hide them if that is 0."""
        self._view.set_body_height(height)

    def height(self) -> int:
        """Return how high the panes are, or 0 if they are hidden."""
        return self._view.body_height()

    def scroll_to(self, block: int | None) -> None:
        """Bring the difference *block* to the top, or go to the top if it is not drawn."""
        for entry in self._entries:
            if block is not None and entry.shown.block == block:
                self._view.move_to(entry.top)
                return
        self._view.move_to(0)

    def top(self) -> tuple[ShownRung, int] | None:
        """Return the rung at the top, and how many of its pixels are above the top. None if not scrolled."""
        y = self._view.y()
        if y <= 0:
            return None
        found = None
        for entry in self._entries:
            if entry.top > y:
                break
            found = (entry.shown, y - entry.top)
        return found

    def scroll_back(self, top: tuple[ShownRung, int] | None) -> None:
        """Scroll to what ``top`` returned, if the rung is still drawn."""
        if top is None:
            return
        wanted, pixels = top
        for entry in self._entries:
            if entry.shown == wanted:
                self._view.move_to(entry.top + min(pixels, entry.height - 1))
                return

    def focused(self) -> MoreRungs | None:
        """Return the bar that has the keyboard focus, or None."""
        # focus_get raises KeyError while a Combobox's list has the focus
        focus = str(self.canvas.tk.call("focus"))
        return next((more for more, label in self._more.items() if str(label) == focus), None)

    def bar_in_view(self, more: MoreRungs) -> bool:
        """Return whether any part of the bar *more* is in view."""
        y, seen = self._view.y(), self.seen()
        return any(
            entry.shown.more == more and entry.top < y + seen and entry.top + entry.height > y
            for entry in self._entries
        )

    def focus_again(self, more: MoreRungs | None) -> None:
        """Focus the bar *more* after the pane is drawn again, or the pane if the bar is gone.

        If the bar is out of view, the pane scrolls just far enough to show it. So a key that
        presses a bar leaves the focus on that bar, and the next key presses it again.
        """
        if more is None:
            return
        for again, label in self._more.items():
            if again.place != more.place:
                continue
            if not self.bar_in_view(again):
                self._scroll_to_bar(again)
            label.focus_set()
            return
        self.canvas.focus_set()

    def _scroll_to_bar(self, more: MoreRungs) -> None:
        """Scroll the pane, as little as it can, so that the bar *more* is in full view."""
        y, seen = self._view.y(), self.seen()
        for entry in self._entries:
            if entry.shown.more != more:
                continue
            if entry.top < y:
                self._view.move_to(entry.top)
            elif entry.top + entry.height > y + seen:
                self._view.move_to(max(entry.top + entry.height - seen, 0))
            return

    def _starts(self) -> list[int]:
        """Return where each rung, bar and row starts, from the top, in pixels."""
        return sorted({*self._row_tops, *(entry.top for entry in self._entries)})

    def anchor(self, place: MorePlace) -> tuple[ShownRung, int] | None:
        """Return the rung that stays where it is when the bar at *place* shows more rungs.

        Also return how many pixels below the top of the pane the rung starts. The rung is the
        first rung of a difference that is in view, or the first rung in view. For a bar above
        a difference, rungs below the bar come first. None if no rung is in view.
        """
        bar = next(
            (
                i
                for i, entry in enumerate(self._entries)
                if entry.shown.more and entry.shown.more.place == place
            ),
            None,
        )
        if bar is None:
            return None
        y, seen = self._view.y(), self.seen()
        in_view = [
            (index, entry.shown, entry.top - y)
            for index, entry in enumerate(self._entries)
            if entry.shown.more is None and entry.top < y + seen and entry.top + entry.height > y
        ]
        choices = [entry for entry in in_view if entry[1].block is not None] + in_view
        if place[1] == "above":
            choices = [entry for entry in choices if entry[0] > bar] + choices
        if not choices:
            return None
        _index, rung, pixels = choices[0]
        return rung, pixels

    def _top_of(self, wanted: ShownRung) -> int | None:
        return next((entry.top for entry in self._entries if entry.shown == wanted), None)

    def scroll_to_anchor(self, anchor: tuple[ShownRung, int]) -> None:
        """Scroll so that the rung that ``anchor`` returned is where it was."""
        wanted, pixels = anchor
        top = self._top_of(wanted)
        if top is not None:
            self._view.move_to(top - pixels)

    def grow_above(self, anchor: tuple[ShownRung, int], before: int, free: int) -> int:
        """Grow the panes to show the rungs above *anchor*, and return their height.

        The panes grow by up to *free* pixels, and the rungs in view move down by as much. So
        the bottom of the view stays where it was. They grow only as far as the start of a
        rung, so that the top of a pane is never in the middle of one.
        """
        wanted, pixels = anchor
        start_of_anchor = self._top_of(wanted)
        if start_of_anchor is None:
            return before
        # Where the top of the pane would be, if the pane did not grow
        top = start_of_anchor - pixels
        grow = None
        for start in reversed(self._starts()):
            if start > top:
                continue
            if top - start > free:
                break
            grow = top - start
        if grow is None:
            # Too little room to show a whole rung above, so the pane does not grow
            self.scroll_to_anchor(anchor)
            return self.start_at_a_rung(before)
        self.set_height(before + grow)
        self.scroll_to_anchor((wanted, pixels + grow))
        return before + grow

    def start_at_a_rung(self, height: int) -> int:
        """Scroll down to the next rung if part of a rung shows at the top of the pane.

        *height* is the pane's height. If the rungs end too soon for the scroll, the pane gets
        lower by the pixels that are missing. So the rungs below the top stay in view, and
        only move up. Return the pane's height.
        """
        y = self._view.y()
        starts = self._starts()
        if y in starts:
            return height
        following = next((start for start in starts if start > y), None)
        if following is None:
            return height
        hidden = len(self.out_of_view()[0])
        self._view.move_to(following)
        # The view stops short of the next rung if too little follows it
        missing = following - self._view.y()
        lower = height
        if 0 < missing < height:
            lower = height - missing
            self.set_height(lower)
            self._view.move_to(following)
        if len(self.out_of_view()[0]) > hidden:
            # The cut rung is one to check, so it stays as it was
            self.set_height(height)
            self._view.move_to(y)
            return height
        return lower

    def _goes(self) -> list[_Entry]:
        return [entry for entry in self._entries if entry.shown.state == "goes"]

    def goes_height(self) -> int:
        """Return how many pixels high the body must be to show every rung that goes away."""
        goes = self._goes()
        if not goes:
            return 0
        return goes[-1].top + goes[-1].height - goes[0].top + 2

    def show_goes(self) -> None:
        """Scroll as little as it takes to show every rung that goes away, if they fit."""
        goes = self._goes()
        seen = self.seen()
        if not goes or not self.out_of_view()[0] or self.goes_height() - 2 > seen:
            return
        y = self._view.y()
        top, bottom = goes[0].top, goes[-1].top + goes[-1].height
        if top < y:
            self._view.move_to(top)
        elif bottom > y + seen:
            self._view.move_to(bottom - seen)

    def out_of_view(self) -> tuple[list[int], int]:
        """Return the rungs that go away and are not fully in view, and how many go away."""
        y, seen = self._view.y(), self.seen()
        mapped = self.height() > 0
        hidden, count = [], 0
        for place, entry in enumerate(self._entries):
            if entry.shown.state != "goes":
                continue
            count += 1
            if not mapped or entry.top < y or entry.top + entry.height > y + seen:
                hidden.append(place)
        return hidden, count

    def seen_width(self) -> int:
        """Return how many pixels of the condition columns are in view. 0 if Tk does not show them."""
        return self.canvas.winfo_width() if self.canvas.winfo_ismapped() else 0

    def marks_in_view(self, side: int) -> list[tuple[_MarkKey, bool]]:
        """Return each mark of the changed rungs in view up and down, and whether it is in view.

        A changed rung is one that goes away or one that is new. *side* is 0 for the first
        pane and 1 for the second. A mark counts as in view if it is in view sideways, or if
        it is wider than the pane and fills it. This only reads the view.
        """
        if not self.height():
            return []
        x, wide = self._view.x(), self.seen_width()
        y, high = self._view.y(), self.seen()
        marks = []
        for place, entry in enumerate(self._entries):
            if entry.shown.state == "same" or entry.drawing is None or entry.shown.rung is None:
                continue
            if entry.top + entry.height <= y or entry.top >= y + high:
                continue  # Out of view up or down
            number = entry.shown.number
            rung = number if number is not None else ("place", place)
            holds = compare_key(entry.shown.rung)
            for left, right in _cell_marks(entry.drawing):
                inside = wide > 1 and (
                    (left >= x and right <= x + wide) or (left <= x and right >= x + wide)
                )
                marks.append(((side, rung, holds, (left, right)), inside))
        return marks

    def has_marks(self) -> bool:
        """Return whether a changed rung has a marked cell or instruction."""
        return any(
            entry.shown.state != "same" and entry.drawing is not None and _cell_marks(entry.drawing)
            for entry in self._entries
        )

    def first_change(self) -> tuple[float, float] | None:
        """Return where the first marked cell of the difference starts and ends, or None.

        That is the first mark of the top rung that has one, from the left.
        """
        block = self._view.current_block()
        for entry in self._entries:
            if entry.shown.state == "same" or entry.drawing is None:
                continue
            if block is not None and entry.shown.block != block:
                continue
            spans = _cell_marks(entry.drawing)
            if spans:
                return min(spans)
        return None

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

    "In CLICK now" is on the left and "After the paste" on the right. Each rung is drawn as
    CLICK draws it. The rungs that stand opposite each other share a row, as tall as its
    taller side. Grey fills the rest of the shorter side. So the two sides scroll together, up
    and down and sideways.

    The rungs that the user must check come first. With too little room, the view first
    leaves out the unchanged rungs next to the change, then leaves out the bars, and then
    scrolls with the bars back. A yellow strip then says how many rungs are out of view.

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
        on_copy_difference: Callable[[int], None] | None = None,
        can_copy_difference: Callable[[int], bool] | None = None,
        on_keep: Callable[[], None] | None = None,
        on_room: Callable[[], None] | None = None,
    ):
        super().__init__(parent)
        # Called when the panes have empty room under their rows and a bar still has rungs.
        # The window can then add rungs at the bars (see `blank`).
        self._on_room = on_room
        # Which side the user keeps: True for the right pane (after the paste), False for
        # the left pane (CLICK as it is). The Keep buttons on the headings set it, and then
        # call on_keep.
        self.keep = tk.BooleanVar(self, value=True)
        self._on_keep = on_keep
        self._content = PanesContent()
        self._asked = False  # The user pressed a bar
        self._on_more = on_more
        # Copies the difference of a rung, from the rung's right-click menu. The menu offers
        # it only if can_copy_difference says yes.
        self.on_copy_difference = on_copy_difference
        self.can_copy_difference = can_copy_difference
        self.fonts = FontSet(self)
        self._metrics = self.metrics = self.fonts.metrics()
        small = Rung(conditions=[["-"] * 31], instructions=[Coil("Y001")], comment=None)
        self._small_rung = round(lay_out_rung(small, self._metrics).height)
        # Each rung's drawing in each pane, by the rung's id: the rung, its marks and the
        # drawing. Building the panes again keeps the same rung objects, so a press on a bar
        # lays out only the rungs that it adds. Each pane has its own nicknames, so each has
        # its own drawings.
        self._drawings: tuple[_Drawings, _Drawings] = ({}, {})
        self._drawn_names: list[Mapping[str, str]] = [{}, {}]
        # How wide a box may be, with its labels and outputs. _fit_boxes sets it from the
        # pane's width.
        self._box_max = _BOX_LEAST
        # The width of each condition column, the same in both panes. show() measures it.
        self._columns: list[float] = []
        # How many unchanged rungs the panes leave out next to each bar
        self._dropped: dict[MorePlace, int] = {}
        # How many of the unchanged rungs nearest to the change stay when the panes leave
        # out the others (_trim)
        self._back = 0
        # Whether the panes leave out the unchanged rungs next to the change
        self._folded = False
        # The bars that the user pressed. The view leaves out no rung next to them.
        self._unfolded: set[MorePlace] = set()
        # The marks that have been in view at this step (_note_seen). The strip does not ask
        # the user to scroll to these again.
        self._seen_marks: set[_MarkKey] = set()
        # Whether the strip's room was kept only for the sideways warning (_keep_strip_room)
        self._aside_room = False
        self._fit_timer = LayoutTimer(self, self.fit)
        self._strip_timer = LayoutTimer(self, self._check_strip)
        # Notes the marks in view once the panes stop moving (_note_seen)
        self._seen_timer = LayoutTimer(self, self._note_seen)
        self._room_timer = LayoutTimer(self, self._tell_room)
        self._strip_shown = False
        # The pixels that the strip takes from the panes when it shows. 0 if the panes do not
        # scroll, so every rung that goes away is always in view.
        self._strip_room = 0
        # The panes' height while the strip shows
        self._now_height = 0
        # The height of the panes as the view set it, border included. 0 while they are hidden.
        self._body = 0
        # How many pixels the rungs are scrolled down and sideways
        self._y = 0
        self._x = 0
        # How wide the gutters are at this difference. `show` sets it once for the whole
        # difference (`_step_gutter`). A layout widens it only if it planned too little room.
        self._gutter = 0
        # How many pixels high all the rows are
        self._total = 0
        # The window gives the view its size, and the view fits what it draws into it
        self.grid_propagate(False)
        self.columnconfigure(0, weight=1)
        # The headings and the panes have the same columns: two of the same width, then the
        # up and down scroll bar. So each heading sits over its pane, and the panes stay the
        # same width at every window size. The frames' dark background shows in the gap
        # between the two panes, as a line from the headings down.
        self.headings = tk.Frame(self, background=_PANE_SPLIT)
        self.headings.grid(row=1, column=0, sticky="ew")
        self._sides = tk.Frame(self, background=_PANE_SPLIT)
        self._note = tk.Label(self, anchor="w", justify=tk.LEFT, foreground=_MUTED, padx=0)
        self.now = _Pane(
            self, self._sides, on_toggle, self.press, choice=KEEP_AS_IS, bars_take_focus=True
        )
        # The second pane's bars are the first pane's again, so Tab skips them
        self.after_pane = _Pane(
            self, self._sides, on_toggle, self.press, choice=USE_CHANGE, bars_take_focus=False
        )
        # A scroll bar asks for more height than a low pane has. In a frame of the panes'
        # height, it cannot make the row of the panes taller.
        self._up_down_box = tk.Frame(self._sides)
        self._up_down_box.pack_propagate(False)
        self._up_down = ttk.Scrollbar(self._up_down_box, orient=tk.VERTICAL, command=self._yview)
        self._up_down.pack(fill=tk.BOTH, expand=True)
        bar_width = self._up_down.winfo_reqwidth()
        self._up_down_box.configure(width=bar_width)
        self._up_down_box.grid(row=1, column=2, sticky="ns")
        for frame in (self.headings, self._sides):
            frame.columnconfigure(0, weight=1, uniform="side")
            frame.columnconfigure(1, weight=1, uniform="side")
            frame.columnconfigure(2, minsize=bar_width)
        self._sides.bind("<Configure>", lambda event: self._even_out(event.width, bar_width))
        for column, pane in enumerate((self.now, self.after_pane)):
            gap = (0, _SPLIT) if column == 0 else (_SPLIT, 0)
            pane.heading_bar.grid(row=0, column=column, sticky="nsew", padx=gap)
            pane.letters.grid(row=0, column=column, sticky="ew", padx=gap)
            pane.body.grid(row=1, column=column, sticky="ew", padx=gap)
            pane.keep.configure(variable=self.keep, value=column == 1, command=self._kept)
        # The heading bars run on over the scroll bar's column
        tk.Frame(self.headings, background=_HEADING).grid(row=0, column=2, sticky="nsew")
        # One sideways bar under both panes, because both scroll sideways together
        self._sideways = ttk.Scrollbar(self._sides, orient=tk.HORIZONTAL, command=self._xview)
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
        for pane in (self.now, self.after_pane):
            self._bind_keys(pane.canvas)
            for canvas in (pane.canvas, pane.gutter, pane.output):
                canvas.bind("<MouseWheel>", self.wheel)
                canvas.bind("<Shift-MouseWheel>", lambda event: self._sideways_key(event, None))
            # A pane that gets larger shows more of the rungs, and they must be painted
            pane.canvas.bind("<Configure>", self._resized, add="+")
        self.bind("<Configure>", lambda _event: self._fit_timer.start())

    def _bind_keys(self, canvas: tk.Canvas) -> None:
        """Make the arrow and page keys scroll both panes.

        Alt with an arrow is only for the window, so the window's bindings run before the
        canvas's own, and a key with Shift, Ctrl or Alt does nothing here.
        """
        own, kind, window, everything = canvas.bindtags()
        canvas.bindtags((own, window, kind, everything))

        def _bind(key: str, scroll: Callable[[], object]) -> None:
            def _on_key(event: tk.Event) -> str | None:
                if int(event.state) & (_SHIFT | _CONTROL | _ALT):
                    return None
                scroll()
                return "break"

            canvas.bind(f"<{key}>", _on_key)

        _bind("Up", lambda: self.move_to(self._y - _STEP))
        _bind("Down", lambda: self.move_to(self._y + _STEP))
        _bind("Prior", lambda: self.move_to(self._y - self._page()))
        _bind("Next", lambda: self.move_to(self._y + self._page()))
        _bind("Home", lambda: self.move_to(0))
        _bind("End", lambda: self.move_to(self._total))
        _bind("Left", lambda: self._move_sideways(self._x - _SIDEWAYS_STEP))
        _bind("Right", lambda: self._move_sideways(self._x + _SIDEWAYS_STEP))

    # ------------------------------------------------------------------
    # Drawings
    # ------------------------------------------------------------------

    def _drawing(self, shown: ShownRung, side: int) -> RungDrawing:
        """Return the drawing of *shown* in pane *side* (0 or 1), laid out once.

        A drawing is laid out again when its rung's marks change, or when the pane's
        nicknames change.
        """
        content = self._content
        names = (content.now_nicknames, content.after_nicknames)[side]
        if names is not self._drawn_names[side]:
            if names != self._drawn_names[side]:
                self._drawings[side].clear()
            self._drawn_names[side] = names
        rung = shown.rung
        assert rung is not None
        drawings = self._drawings[side]
        found = drawings.get(id(rung))
        if found is not None and found[0] is rung and found[1] == shown.marks:
            return found[2]
        drawing = lay_out_rung(
            rung,
            self._metrics,
            nicknames=names,
            marks=shown.marks,
            columns=self._columns,
            box_max=self._box_max,
        )
        drawings[id(rung)] = (rung, shown.marks, drawing)
        return drawing

    def _measure_columns(self, content: PanesContent) -> None:
        """Measure how wide each condition column is at this step, and keep it for both panes.

        The table fits every rung that the panes can show, in either pane, with the nicknames
        that it draws. If the table changes, the drawings are laid out again.
        """
        before, after = content.rungs
        now_names, after_names = content.now_nicknames, content.after_nicknames
        shown = [
            (rung.rung, names)
            for row in content.panes.rows
            for side, names in ((row.now, now_names), (row.after, after_names))
            for rung in side
            if rung.rung is not None
        ]
        columns = column_widths(
            [
                *shown,
                *((rung, now_names) for rung in before),
                # The second pane shows CLICK's rungs that the step leaves alone, too
                *((rung, after_names) for rung in before),
                *((rung, after_names) for rung in after),
            ],
            self._metrics,
        )
        if columns != self._columns:
            self._columns = columns
            for drawings in self._drawings:
                drawings.clear()

    def _letter_widths(self) -> list[float]:
        """Return the width of each condition column that the drawn rungs have, from A.

        Every rung draws the columns of the table (`_measure_columns`). A rung that uses more
        columns adds them, each ``metrics.cell`` wide. Columns that no rung draws get no letter.
        """
        drawn = max(
            (
                entry.drawing.used
                for pane in (self.now, self.after_pane)
                for entry in pane._entries
                if entry.drawing is not None
            ),
            default=0,
        )
        table = list(self._columns)
        return [table[c] if c < len(table) else float(self._metrics.cell) for c in range(drawn)]

    def _fit_boxes(self) -> None:
        """Set how wide a box may be: 40% of a pane, at least _BOX_LEAST pixels.

        The width moves in steps of 10 pixels, so a small resize does not lay out every rung
        again. If the width changes, the drawings are laid out again.
        """
        pane = self.now.body.winfo_width()
        if pane <= 1:
            pane = self.winfo_width() // 2
        box_max = max(_BOX_LEAST, 10 * round(0.04 * pane))
        if box_max != self._box_max:
            self._box_max = box_max
            for drawings in self._drawings:
                drawings.clear()

    def _entry_height(self, shown: ShownRung, side: int) -> int:
        if shown.more is not None:
            return self.now.bar_height()
        if shown.rung is None:
            return self.now.place_height()
        return round(self._drawing(shown, side).height)

    def _row_height(self, row: PaneRow) -> int:
        """Return how high *row* is: the height of its taller side."""
        return max(
            sum(self._entry_height(shown, side) for shown in shown_side)
            for side, shown_side in enumerate((row.now, row.after))
        )

    def row_height(self) -> int:
        """Return how high the drawing of a rung with one row and no comment is."""
        return self._small_rung

    # ------------------------------------------------------------------
    # Scrolling together
    # ------------------------------------------------------------------

    def y(self) -> int:
        """Return how many pixels of the rungs are above the top of the panes."""
        return self._y

    def x(self) -> int:
        """Return how many pixels of the rungs are left of the panes' left edge."""
        return self._x

    def current_block(self) -> int | None:
        """Return the difference that the panes scroll to, or None if they show one difference."""
        return self._content.block

    def total(self) -> int:
        """Return how many pixels high all the rows are."""
        return self._total

    def seen(self) -> int:
        """Return how many pixels high the part of the rungs in view is."""
        return max(self._body - 2, 0)

    def _page(self) -> int:
        return max(self.seen() - _STEP, _STEP)

    def move_to(self, y: int) -> None:
        """Scroll both panes and both gutters so that *y* pixels of the rungs are above the top.

        The panes stop where the last row is at the bottom.
        """
        seen = self.seen()
        self._y = max(min(y, self._total - seen), 0)
        region = max(self._total, 1)
        for pane in (self.now, self.after_pane):
            for canvas in (pane.gutter, pane.canvas, pane.output):
                canvas.yview_moveto(self._y / region)
            pane.tip.hide()
        if self._total:
            self._up_down.set(self._y / region, min((self._y + seen) / region, 1.0))
        else:
            self._up_down.set(0, 1)
        self._paint_in_view()
        self._update_strip()
        self._seen_timer.start()

    def _paint_in_view(self) -> None:
        """Make the items of the rows in view, and of the rows half a pane above and below."""
        seen = max(self.seen(), 1)
        for pane in (self.now, self.after_pane):
            pane.paint(self._y - seen // 2, self._y + seen + seen // 2)

    def _resized(self, _event: tk.Event) -> None:
        """Keep the sideways place in range, and paint the rows that came into view."""
        self._move_sideways(self._x)
        self._paint_in_view()

    def wheel(self, event: tk.Event) -> str:
        """Scroll both panes up or down, after a turn of the mouse wheel."""
        self.move_to(self._y - round(event.delta / 120 * _WHEEL))
        return "break"

    def _yview(self, *args: str) -> None:
        """Scroll both panes up or down, as the scroll bar asks."""
        if args[0] == "moveto":
            self.move_to(round(float(args[1]) * self._total))
        else:
            step = self._page() if args[2] == "pages" else _STEP
            self.move_to(self._y + int(args[1]) * step)

    def _xview(self, *args: str) -> None:
        """Scroll both panes sideways, as the scroll bar asks."""
        wide = self._wide()
        seen = self.now.seen_width()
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

    def _sideways_key(self, event: tk.Event, step: int | None) -> str:
        if step is None:
            step = -1 if event.delta > 0 else 1
        self._move_sideways(self._x + step * _SIDEWAYS_STEP)
        return "break"

    def _wide(self) -> int:
        """Return how wide the rungs are: the widest drawing of either side, or the panes' width."""
        widest = max(self.now.widest, self.after_pane.widest)
        return max(widest + 2 * _PAD if widest else 0, self.now.seen_width(), 1)

    def _move_sideways(self, x: int) -> None:
        """Show both panes from *x* pixels in, as far as there are rungs to show."""
        wide = self._wide()
        seen = max(self.now.seen_width(), 1)
        self._x = max(min(x, wide - seen), 0)
        for pane in (self.now, self.after_pane):
            pane.canvas.configure(scrollregion=(0, 0, wide, max(self._total, 1)))
            pane.canvas.xview_moveto(self._x / wide)
            # The letters' Canvas starts _LETTERS_IN pixels right of the rungs' Canvas. So its
            # view starts _LETTERS_IN pixels further in, and each letter stays over its column.
            pane.column_letters.xview_moveto((self._x + _LETTERS_IN) / wide)
        self._sideways.set(self._x / wide, min((self._x + seen) / wide, 1.0))
        self._update_strip()
        self._seen_timer.start()

    def _place_sideways(self) -> bool:
        """Show the sideways scroll bar if a rung is wider than the panes. Return whether it shows."""
        self.update_idletasks()
        wide = self._wide()
        seen = self.now.seen_width()
        needed = wide > seen > 1
        if needed:
            self._sideways.grid(row=2, column=0, columnspan=2, sticky="ew")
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
            self._body = height
        else:
            self._sides.grid_remove()
            self._body = 0
        self.move_to(self._y)

    def body_height(self) -> int:
        """Return how high the panes are, or 0 if they are hidden."""
        return self._body if self._sides.winfo_manager() else 0

    def _sideways_height(self) -> int:
        """Return how high the sideways scroll bar is, or 0 if it is hidden."""
        return self._sideways.winfo_reqheight() if self._sideways.winfo_manager() else 0

    @property
    def content(self) -> PanesContent:
        """What the panes show now."""
        return self._content

    def show(self, content: PanesContent, *, keep_scroll: bool = False) -> None:
        """Draw *content*. Scroll to its difference unless *keep_scroll* is set.

        Without *keep_scroll*, the panes start at the left again, as for a new step. If the
        first marked cell of the difference is then out of view, both panes scroll sideways
        until it is in view.
        """
        program = _program_of(content)
        if program != _program_of(self._content):
            # The drawings of another program are not needed again soon
            for drawings in self._drawings:
                drawings.clear()
        other = content.about != self._content.about
        self._content = content
        # Only here: a press on a bar (show_more) keeps the columns as they are
        self._measure_columns(content)
        if not keep_scroll:
            # A new step: the user has seen none of its marks yet
            self._x = 0
            self._seen_marks = set()
        # The gutter's width also stays the same until the panes show another difference
        widest = self._step_gutter(content)
        self._gutter = widest if other or not keep_scroll else max(self._gutter, widest)
        self.fit()
        if not keep_scroll:
            self.now.scroll_to(content.block)
            self._show_first_change()
            self.update_idletasks()
            self._check_strip()
            self._spare_the_rungs_to_check()

    def _step_gutter(self, content: PanesContent) -> int:
        """Return how wide the gutters must be for any number and bar that *content*'s step can show.

        The widest number is ``last_number`` with the widest mark. It does not depend on
        which rungs are in view. So a press on a bar or the fill cannot bring in a wider
        number. A bar counts at most ``MORE_RUNGS`` rungs. So if the step can show bars, the
        gutter makes room for the widest label of ``MORE_RUNGS``, such as "↕ 5 more".
        """
        number = content.last_number
        widths = [self.now.number_width(f"{number} {mark}") for mark in ("-", "+", "◀")]
        rows = content.panes.rows
        if content.trim or any(_bar_of(row) is not None for row in rows):
            bars = [
                more_bar(MoreRungs((-1, end), MORE_RUNGS, between))
                for end in ("above", "below")
                for between in (False, True)
            ]
            widths.append(self.now.gutter_needs(bars))
        return max(widths)

    def _show_first_change(self) -> None:
        """Scroll sideways so that the first marked cell of the difference is in view.

        The first pane's marks come first. A new rung that replaces nothing has its marks
        only in the second pane. Up to one cell stays in view left of the mark.
        """
        span = self.now.first_change() or self.after_pane.first_change()
        if span is None:
            return
        left, right = span
        seen = self.now.seen_width()
        if right > self._x + seen:
            # Up to one cell stays in view left of the mark, while all of the mark fits
            spare = max(min(seen - (right - left), self._metrics.cell), 0)
            self._move_sideways(round(left - spare))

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

        The panes fill the view even when their rungs are shorter. So first they shrink to
        their rungs, and the empty part counts as free room. When the rungs start at the top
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
            free += blank
        self._content = content
        self._asked = True
        self._unfolded.add(more.place)
        self._draw_rows(trim=self._folded)
        above = more.place[1] == "above"
        if anchor is not None and not above:
            pane.scroll_to_anchor(anchor)
        if before:
            if not above:
                # The view moves the rungs down if the pane is higher than the rungs under
                # its top
                height = max(min(pane.needed() - pane.scrolled(), before + free), before)
                pane.set_height(height)
            elif anchor is not None:
                height = pane.grow_above(anchor, before, free)
            else:
                height = before
            if pane.scrolled() == 0 and height < room:
                # The rungs start at the top, so the panes can fill the view again and
                # nothing in them moves
                height = room
                pane.set_height(height)
            self._now_height += height - full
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
        # The panes' row holds the letters, the panes and the sideways bar
        letters = self._letters_height() if self._sides.winfo_manager() else 0
        used = sum(rows.values()) + letters + self._sideways_height()
        return max(self.winfo_height() - 2 - used - self.body_height(), 0)

    def destroy(self) -> None:
        self._fit_timer.cancel()
        self._strip_timer.cancel()
        self._seen_timer.cancel()
        self._room_timer.cancel()
        for pane in (self.now, self.after_pane):
            pane.tip.hide()
        super().destroy()

    def _rows(self, *, trim: bool, bare: bool) -> list[PaneRow]:
        rows = list(self._content.panes.rows)
        self._dropped = {}
        self._folded = trim
        if trim:
            rows, self._dropped = self._trim(rows, self._back)
        if bare:
            rows = [row for row in rows if _bar_of(row) is None]
        return rows

    def _draw_rows(self, *, trim: bool = False, bare: bool = False) -> int:
        """Draw both panes and return how high they must be.

        If *trim* is set, leave out the unchanged rungs. If *bare* is set, leave out the bars
        too.
        """
        rows = self._rows(trim=trim, bare=bare)
        laid: list[_Row] = []
        top = 0
        for row in rows:
            sides = []
            for side, shown_side in enumerate((row.now, row.after)):
                entries, y = [], top
                for shown in shown_side:
                    height = self._entry_height(shown, side)
                    drawing = (
                        self._drawing(shown, side)
                        if shown.more is None and shown.rung is not None
                        else None
                    )
                    entries.append(_Entry(shown, y, height, drawing))
                    y += height
                sides.append(entries)
            height = self._row_height(row)
            laid.append(_Row(top, height, *sides))
            top += height
        self._total = top
        # `show` sizes the gutters for the whole step. They only grow here if this layout
        # holds a wider number or bar than it planned for, so nothing in them is ever cut.
        shown = [shown for row in rows for shown in (*row.now, *row.after)]
        self._gutter = max(self._gutter, self.now.gutter_needs(shown))
        for pane in (self.now, self.after_pane):
            pane.set_gutter_width(self._gutter)
        block = self._content.block
        self.now.draw([(row.top, row.height, row.now) for row in laid], block=block)
        self.after_pane.draw([(row.top, row.height, row.after) for row in laid], block=block)
        # Both output columns are as wide as the widest output on either side. They leave
        # the condition columns some width, so that Tk always shows them.
        output = max(self.now.widest_output, self.after_pane.widest_output, 1)
        body = self.now.body.winfo_width()
        comment_room = None
        if body > 1:
            room = body - 2 - self.now.gutter_width - _DIVIDER_WIDTH - _CONDITIONS_LEAST
            output = max(min(output, room), 1)
            # A comment ends a little before the grey line, at the panes' left end
            seen = body - 2 - self.now.gutter_width - _DIVIDER_WIDTH - output
            comment_room = seen - 2 * _PAD
        for pane in (self.now, self.after_pane):
            if pane.comment_room != comment_room:
                pane.measure(comment_room)
        letters = self._letter_widths()
        for pane in (self.now, self.after_pane):
            if int(pane.output.cget("width")) != output:
                pane.output.configure(width=output)
            pane.draw_letters(letters, output)
            pane.column_letters.configure(
                scrollregion=(0, 0, self._wide(), int(pane.column_letters.cget("height")))
            )
            for canvas, width in (
                (pane.gutter, pane.gutter_width),
                (pane.canvas, self._wide()),
                (pane.output, output),
            ):
                canvas.configure(scrollregion=(0, 0, width, max(top, 1)))
        self._move_sideways(self._x)
        self.move_to(self._y)
        if not rows:
            return 0
        return self.now.needed()

    def _trim(
        self, rows: Sequence[PaneRow], back: int = 0
    ) -> tuple[list[PaneRow], dict[MorePlace, int]]:
        """Return *rows* without the unchanged rungs beside a difference, and what is left out.

        The bar next to the rungs that are left out counts them too. Where there is no bar, a
        bar for them alone takes their place. The second value is how many rungs each bar
        stands for that *rows* has.

        *back* is how many unchanged rungs stay in all the same. They are the ones nearest to
        a difference: first the rung above it, then the rung below it, then the next rung
        above, and so on. A bar does not count a rung that stays.
        """
        kept: list[PaneRow] = []
        dropped_by_bar: dict[MorePlace, int] = {}
        stay = _stay(rows, back)
        start = 0
        while start < len(rows):
            if not _unchanged(rows[start]):
                kept.append(rows[start])
                start += 1
                continue
            end = start
            while end < len(rows) and _unchanged(rows[end]):
                end += 1
            # A difference's bar comes before the unchanged rungs above it, and after those
            # below it
            above = end < len(rows) and _bar_of(rows[end]) is None
            # The rungs that stay are the ones next to the difference
            near = stay.get(start, 0)
            staying = rows[end - near : end] if above else rows[start : start + near]
            dropped = end - start - near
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
            dropped_by_bar[bar.place] = dropped
            if not above:
                kept.extend(staying)
            if bar.count:
                kept.append(PaneRow((more_bar(bar),), (more_bar(bar),)))
            if above:
                kept.extend(staying)
            start = end
        return kept, dropped_by_bar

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
        if in_view:
            self.now.show_goes()
        self._check_strip()
        self._spare_the_rungs_to_check()
        self._seen_timer.start()
        if self._on_room is not None and self.bars() and self.blank() >= self._small_rung:
            self._room_timer.start()

    def _tell_room(self) -> None:
        if self._on_room is not None and self.winfo_exists():
            self._on_room()

    def blank(self) -> int:
        """Return how many pixels under the last row of the panes are empty.

        Return 0 if the panes scroll, leave out rungs next to the change, or are hidden.
        """
        if self._folded or self.body_height() == 0 or self._total > self.seen():
            return 0
        return self.seen() - self._total

    def bars(self) -> list[MoreRungs]:
        """Return the bars that the panes draw, from the top."""
        return [more for shown in self.now.rungs if (more := shown.more) is not None]

    def rows_height(self, content: PanesContent) -> int:
        """Return how high the rows of *content* are, with no rung left out."""
        return sum(self._row_height(row) for row in content.panes.rows)

    def least(self) -> int:
        """Return the height that shows the headings, the drawing of a small rung and the strip."""
        self.update_idletasks()
        height = self._heading_height() + self._letters_height()
        return height + self._strip_height() + self.row_height() + 4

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
            rows, _dropped = self._trim(rows)
        else:
            rows = [row for row in rows if not _unchanged(row) and _bar_of(row) is None]
        self.update_idletasks()
        # The rows line up, so each row is as tall as its taller side
        rows_height = sum(self._row_height(row) for row in rows)
        height = self._heading_height() + self._letters_height()
        if self._note.winfo_manager():
            height += self._note.winfo_reqheight() + 2
        height += self._sideways_height()
        return height + rows_height + 4

    def _letters_height(self) -> int:
        """Return how high the row of column letters over the panes is."""
        return self.now.letters.winfo_reqheight()

    def _heading_height(self) -> int:
        """Return how high the heading bars are, or 0 if they are hidden."""
        if not self.headings.winfo_manager():
            return 0
        return max(
            self.now.heading_bar.winfo_reqheight(), self.after_pane.heading_bar.winfo_reqheight()
        )

    def _kept(self) -> None:
        """Tell the window that the user picked Keep on one of the headings."""
        if self._on_keep is not None:
            self._on_keep()

    def show_keep(self, keep_after: bool | None, *, enabled: bool = True) -> None:
        """Show the Keep choice on both headings, or hide it if *keep_after* is None.

        *keep_after* is True when the right pane (after the paste) is the side kept. If
        *enabled* is False, the user cannot change the choice.
        """
        shown = keep_after is not None
        if keep_after is not None:
            self.keep.set(keep_after)
        state = tk.NORMAL if enabled else tk.DISABLED
        changed = False
        for pane in (self.now, self.after_pane):
            pane.keep.configure(state=state)
            if shown != bool(pane.keep.winfo_manager()):
                changed = True
                if shown:
                    pane.keep.pack(side=tk.LEFT, anchor="n", padx=(0, 8), before=pane.heading)
                else:
                    pane.keep.pack_forget()
        if changed:
            self._fit_timer.start()

    def keep_shown(self) -> bool:
        """Return whether the headings show the Keep choice."""
        return bool(self.now.keep.winfo_manager())

    def _strip_height(self) -> int:
        """Return how high the strip is with its longest text, or 0 if it is not needed."""
        goes = [rung for rung in self._content.panes.now if rung.state == "goes"]
        if not goes or not self._content.check:
            return 0
        shown = self.strip.cget("text")
        self.strip.configure(
            text=self._strip_text(len(goes), len(goes), aside=True),
            wraplength=max(self.winfo_width() - 16, 100),
        )
        height = self.strip.winfo_reqheight()
        self.strip.configure(text=shown)
        return height

    def _draw(self) -> None:
        self._lay_out()
        if not self._strip_room:
            self._keep_strip_room()

    def _keep_strip_room(self) -> None:
        """Keep room under the panes for the strip if a changed rung is wider than the panes.

        A marked cell of that rung, in either pane, can then be out of view to the side, and
        the strip says so. While nothing is out of view, the panes have the room
        (``_check_strip``).

        The warning must never cost a rung to check. So the view keeps the room only if every
        rung that goes away still fits in the panes with the strip under them.
        """
        if not self._content.check or not self._sideways.winfo_manager():
            return
        if not (self.now.has_marks() or self.after_pane.has_marks()):
            return
        strip, body = self._strip_height(), self.body_height()
        if not strip or body - strip < max(self.row_height() + 2, self.now.goes_height()):
            return
        self._strip_room = strip
        self._now_height = body - strip
        self._strip_shown = False
        self._aside_room = True

    def _spare_the_rungs_to_check(self) -> None:
        """Make sure that the room kept for the sideways warning hides no rung to check.

        First the panes scroll as little as it takes to show every rung that goes away. They
        do this only when they show one difference, because then nothing else chose where
        they scroll. If a rung that goes away is still not fully in view, the panes take the
        room back, and the warning goes.
        """
        if not self._aside_room or not self.now.out_of_view()[0]:
            return
        if self._content.block is None:
            self.now.show_goes()
            self.update_idletasks()
            if not self.now.out_of_view()[0]:
                self._check_strip()
                return
        body = self._now_height + self._strip_room
        self._strip_room = 0
        self._aside_room = False
        self._strip_shown = False
        self.strip.grid_remove()
        self.set_body_height(body)
        self.update_idletasks()

    def _lay_out(self) -> None:
        content = self._content
        width = self.winfo_width()
        self._strip_shown = False
        self._strip_room = 0
        self._aside_room = False
        self.strip.grid_remove()
        keep = self.keep_shown()
        half = width // 2 - 16
        if keep:
            half -= self.now.keep.winfo_reqwidth() + 8
        for pane, heading in (
            (self.now, content.now_heading),
            (self.after_pane, content.after_heading),
        ):
            pane.heading.configure(text=heading, wraplength=max(half, 100))
        if keep or content.now_heading or content.after_heading:
            self.headings.grid()  # _scroll may have removed them
        else:
            self.headings.grid_remove()
        if content.note:
            self._note.configure(text=content.note, wraplength=max(width - 8, 100))
            self._note.grid(row=2, column=0, sticky="ew", pady=(0, 2))
        else:
            self._note.grid_remove()
        # The panes must be shown for the rungs to have their width when it is measured
        self.set_body_height(20)
        self._fit_boxes()
        now = self._draw_rows(trim=self._asked and self._folded)
        sideways = self._place_sideways()
        self.update_idletasks()
        room = self.winfo_height() - 2 - self._heading_height()
        room -= self._letters_height()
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
            # Each entry is (leave out the unchanged rungs, leave out the bars). The bars
            # count the unchanged rungs that are left out. The bars go last: the rungs to
            # check come first, and a taller window brings the bars back.
            self._back = 0
            for trim, bare in ((True, False), (True, True)):
                now = self._draw_rows(trim=trim, bare=bare)
                if now <= room:
                    if not bare and self._add_back(room):
                        now = self._draw_rows(trim=True)
                    self._place_sideways()
                    self.set_body_height(max(bare_room - self._sideways_height(), now))
                    return
            # The panes scroll anyway, so the bars come back
            now = self._draw_rows(trim=True)
        self._place_sideways()
        self._scroll(room, now)

    def _add_back(self, room: int) -> bool:
        """Keep as many of the unchanged rungs nearest to the change as fit in *room*.

        Return whether any rung comes back. The panes then hold the rungs to check, the bars,
        and the nearest unchanged rungs, which take turns above and below the change.
        """
        rows = list(self._content.panes.rows)
        back = 0
        # How many unchanged rungs are still left out
        left = sum(self._trim(rows)[1].values())
        while left:
            trimmed, dropped = self._trim(rows, back + 1)
            # The panes are 2 pixels higher than their rows (_Pane.needed)
            if sum(self._row_height(row) for row in trimmed) + 2 > room:
                break
            back += 1
            left = sum(dropped.values())
        self._back = back
        return back > 0

    def _scroll(self, room: int, now: int) -> None:
        """Place the panes when they scroll.

        The strip's room comes from the panes while the strip shows.
        """
        strip = self._strip_height()
        left = room - strip
        # The strip comes before the headings, because it warns of what is out of view
        if left < self.row_height() + 2:
            left += self._heading_height()
            # An empty label keeps the height of a line of text, so the headings go
            self.headings.grid_remove()
        if left < self.now.bar_height() + 2:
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
        aside = self._changes_aside()
        if bool(hidden or aside) != self._strip_shown:
            self._strip_shown = bool(hidden or aside)
            if self._strip_shown:
                self.strip.grid(row=5, column=0, sticky="ew")
                self.set_body_height(self._now_height)
            else:
                self.strip.grid_remove()
                self.set_body_height(self._now_height + self._strip_room)
            self.update_idletasks()
            hidden, count = self.now.out_of_view()
            aside = self._changes_aside()
        if hidden or aside:
            self.strip.configure(
                text=self._strip_text(len(hidden), count, aside=aside),
                wraplength=max(self.winfo_width() - 16, 100),
            )

    def _update_strip(self) -> None:
        """Say again what is out of view, after the panes scroll."""
        if not self._strip_room:
            return
        aside = self._changes_aside()
        hidden, count = self.now.out_of_view()
        if bool(hidden or aside) != self._strip_shown:
            # The strip shows or hides from a timer, because it changes the layout
            self._strip_timer.start()
        elif hidden or aside:
            self.strip.configure(text=self._strip_text(len(hidden), count, aside=aside))

    def _changes_aside(self) -> bool:
        """Return whether a mark the user has not seen yet is out of view to the side.

        Both panes count, because the user reads both before a paste. This only reads the
        view. Only ``_note_seen`` adds to ``_seen_marks``.
        """
        return any(
            not inside and key not in self._seen_marks
            for side, pane in enumerate((self.now, self.after_pane))
            for key, inside in pane.marks_in_view(side)
        )

    def _note_seen(self) -> None:
        """Note the marks in view as seen, then say again what is out of view.

        This is the only code that adds to ``_seen_marks``. Only ``_seen_timer`` runs it, so it
        runs from the event loop, after the panes stop moving. A step can scroll the panes
        several times before the user sees them. The places on the way do not count.
        """
        if self._fit_timer.pending:
            return  # The fit starts this timer again when it is done
        for side, pane in enumerate((self.now, self.after_pane)):
            self._seen_marks.update(key for key, inside in pane.marks_in_view(side) if inside)
        self._update_strip()

    def _strip_text(self, hidden: int, count: int, *, aside: bool = False) -> str:
        """Return what the strip says.

        *hidden* of the *count* rungs that go away are not fully in view, up or down. If
        *aside* is set, a marked cell of a changed rung in either pane is out of view to the
        side.
        """
        what = self.now.range_that_goes()
        then = f"before you {self._content.check}."
        if not hidden:
            return f"Some changes are out of view to the side. Scroll sideways to see them {then}"
        also = " Some changes are also out of view to the side." if aside else ""
        if count == 1:
            return f"Scroll to see all of {what} {then}{also}"
        verb = "is" if hidden == 1 else "are"
        return (
            f"{hidden} of {count} rungs to check {verb} not fully in view. "
            f"Scroll to see all of {what} {then}{also}"
        )
