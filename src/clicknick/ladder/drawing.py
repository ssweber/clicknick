"""Lay out a CLICK rung as shapes, the way CLICK's Print Preview draws it.

The layout is laddercodec's grid. Each condition token sits in its own column, as in the CSV. Like Print
Preview, only the columns that a rung uses are drawn, and the instruction follows them. `lay_out_rung()`
returns plain shapes. Each shape names its font and colour by a role, such as "nick", and not by a Tk value.
The caller passes in `Metrics`, which holds the function that measures text. This module never imports Tk,
so the tests run without a window. `widgets/rung_canvas.py` paints the shapes on a Tk Canvas.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from laddercodec import (
    Break,
    Call,
    Coil,
    CompareContact,
    Contact,
    Continue,
    End,
    Next,
    OutVariant,
    Return,
    Rung,
    Tee,
)
from pyclickplc import BANKS, DataType

from .boxes import (
    COMPARE_SIGNS,
    OUT_MODE_ICONS,
    PIN_LABELS,
    Bit,
    BoxSpec,
    Columns,
    Field,
    Info,
    Numbered,
    Pattern,
    Plain,
    Word,
    box_rows,
    box_spec,
)

# ---------------------------------------------------------------- shapes


@dataclass(frozen=True, slots=True)
class Line:
    x1: float
    y1: float
    x2: float
    y2: float
    color: str = "ink"
    width: int = 1


@dataclass(frozen=True, slots=True)
class Rect:
    x1: float
    y1: float
    x2: float
    y2: float
    outline: str = ""
    fill: str = ""


@dataclass(frozen=True, slots=True)
class Oval:
    x1: float
    y1: float
    x2: float
    y2: float
    outline: str = "ink"
    fill: str = ""


@dataclass(frozen=True, slots=True)
class Arc:
    """An arc of the ellipse in the box, from *start* degrees (3 o'clock is 0) through *extent*."""

    x1: float
    y1: float
    x2: float
    y2: float
    start: float
    extent: float
    color: str = "ink"
    width: int = 1


@dataclass(frozen=True, slots=True)
class Poly:
    points: tuple[float, ...]
    fill: str = "ink"


@dataclass(frozen=True, slots=True)
class Text:
    """Text at (x, y). *anchor* is a Tk anchor. *full* is the whole text when *text* was cut short.

    *address* is the CLICK address that the text shows, without a live value beside it. *reach*
    is how far the contact or coil of that address goes down below the text's line.
    """

    x: float
    y: float
    text: str
    font: str = "addr"
    color: str = "ink"
    anchor: str = "w"
    full: str = ""
    address: str = ""
    reach: float = 0


Shape = Line | Rect | Oval | Arc | Poly | Text

#: The font roles that `Metrics.measure` and the painter know.
FONTS = ("addr", "nick", "bold", "small", "badge", "comment", "comment_bold")

# ---------------------------------------------------------------- metrics


@dataclass(frozen=True)
class Metrics:
    """The sizes that the layout uses, all derived from the measured fonts.

    *measure* returns the width in pixels of a text in a font role. *heights* holds the line height of
    each font role.
    """

    measure: Callable[[str, str], int]
    heights: Mapping[str, int]
    line: int
    badge: int
    gap: int
    bar: int
    wire: int
    row: int
    cell: int

    @classmethod
    def from_fonts(cls, measure: Callable[[str, str], int], heights: Mapping[str, int]) -> Metrics:
        """Return the metrics for fonts whose widths *measure* returns and whose line heights are *heights*."""
        line = heights["addr"]
        badge = max(7, round(0.62 * line))
        gap = max(4, round(0.5 * line))
        bar = max(5, round(0.6 * line))
        # Above each wire: two lines of nickname, one line of address, a gap and half a contact. Below
        # it: half a coil, which is 2 px taller than a contact. That is 67 px with 15 px text. CLICK's
        # rows are 61 px apart, but there a two-line nickname reaches over the coil in the row above.
        wire = 3 * line + bar + 2
        row = wire + bar + 2
        one = badge + 3 + measure("DS0000", "addr")
        # CLICK's columns are about 13.5 lines of address text wide: 204 px for 15 px text.
        cell = max(2 * one + line, measure("Start_Button__", "nick"), round(13.5 * line))
        return cls(measure, dict(heights), line, badge, gap, bar, wire, row, cell)

    def width(self, text: str, font: str = "addr") -> int:
        return self.measure(text, font) if text else 0

    def height(self, font: str) -> int:
        return self.heights.get(font, self.line)


# ---------------------------------------------------------------- what goes in and out


@dataclass(frozen=True)
class CellMarks:
    """The parts of one rung that changed, for Review Changes.

    *side* is ``"goes"`` (a rung that goes away, red) or ``"new"`` (a new rung, green). *cells* holds the
    ``(row, column)`` condition cells that changed, and *rows* the rows whose instruction changed as a
    whole. *comment* is set when the rung's comment changed. *values* holds ``(row, field)`` pairs. Each
    one names a value in the box of that row's instruction that changed, such as ``(0, "preset")``.
    The rest of the box has no mark.
    """

    side: str
    cells: frozenset[tuple[int, int]] = frozenset()
    rows: frozenset[int] = frozenset()
    comment: bool = False
    values: frozenset[tuple[int, str]] = frozenset()


@dataclass(frozen=True)
class CellLive:
    """What one contact did in a scan: whether it passed power, and the values that it compared.

    *on* is None when nobody can tell. *values* maps an address of the contact to its value.
    """

    on: bool | None
    values: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RungLive:
    """One rung as a scan solved it, for the Simulator's Why popup.

    *cells* holds the ``(row, column)`` contacts whose state is known. *rows* says whether the
    instruction in a row had power. *values* maps a row to the values that its instruction read,
    by address. A cell or a row that is missing draws as usual.
    """

    cells: Mapping[tuple[int, int], CellLive] = field(default_factory=dict)
    rows: Mapping[int, bool | None] = field(default_factory=dict)
    values: Mapping[int, Mapping[str, str]] = field(default_factory=dict)


#: The colour role behind a contact or an instruction, by whether it passes power.
_LIVE_FILL = {True: "live.on", False: "live.off", None: ""}


@dataclass
class RungDrawing:
    """One rung, laid out: its shapes and its size in pixels.

    *first_wire* is the height of the first row's wire, where a pane puts the rung number. *used* is the
    number of condition columns that the drawing shows. *output_x* is where the output column (AF)
    starts. *outputs* holds the shapes of the instructions in that column. They are in *shapes* too.
    """

    width: float
    height: float
    shapes: list[Shape]
    first_wire: float
    used: int
    row_tops: list[float] = field(default_factory=list)
    output_x: float = 0
    outputs: list[Shape] = field(default_factory=list)


# ---------------------------------------------------------------- addresses and their badges

# The longest bank names come first, so that CTD matches before CT and C.
_BANK_NAMES = "|".join(sorted(BANKS, key=len, reverse=True))
_ADDRESS = re.compile(rf"^({_BANK_NAMES})(\d+)(u?)(\[[A-Z]+\d+\])?$")
# The letter that CLICK draws on the badge of each data type
_TYPE_BADGE = {
    DataType.BIT: "B",
    DataType.INT: "I",
    DataType.INT2: "D",
    DataType.FLOAT: "F",
    DataType.HEX: "H",
    DataType.TXT: "T",
}
_BANK_BADGE = {name: _TYPE_BADGE[bank.data_type] for name, bank in BANKS.items()}


@dataclass(frozen=True, slots=True)
class Spot:
    """The part of a drawing that shows one address: its nickname, its text and its contact or coil."""

    x1: float
    y1: float
    x2: float
    y2: float
    address: str


def address_spots(drawing: RungDrawing, metrics: Metrics) -> list[Spot]:
    """Return a spot for each address that *drawing* shows, so a view can tell which one is under the pointer."""
    shown = [s for s in drawing.shapes if isinstance(s, Text) and s.address]
    spots = []
    half = metrics.line / 2
    for s in shown:
        if s.font == "nick":
            continue
        x1, y1 = s.x - metrics.badge - 6, s.y - half - 1
        x2, y2 = s.x + metrics.width(s.text, s.font) + 3, s.y + half + s.reach
        # A nickname sits right above its address, on one line or two.
        above = y1
        for name in shown:
            near = above - half <= name.y <= above + half and x1 <= name.x <= x2
            if name.font == "nick" and name.address == s.address and near:
                wide = metrics.width(name.text, "nick") / 2 + 3
                x1, x2 = min(x1, name.x - wide), max(x2, name.x + wide)
                above = name.y - metrics.height("nick")
        spots.append(Spot(x1, above - 1, x2, y2, s.address))
    return spots


def is_address(text: str) -> bool:
    """Return True if *text* is a CLICK address, such as ``X001``, ``DS1`` or the pointer ``DS[DS1]``."""
    return bool(_ADDRESS.match(text)) or bool(re.match(r"^(DS|DD|DH|DF|TXT)\[DS\d+\]$", text))


def badge_letter(text: str, partner: str = "") -> str:
    """Return the letter of the type badge that CLICK draws before *text*.

    A constant takes the badge of *partner*, the address that it goes with, when there is one. CLICK was
    observed to do this for compares (``DF1 >= 1.5`` shows F on both) and for Copy sources.
    """
    match = _ADDRESS.match(text)
    if match:
        return _BANK_BADGE[match.group(1)]
    pointer = re.match(r"^(DS|DD|DH|DF|TXT)\[", text)
    if pointer:
        return _BANK_BADGE[pointer.group(1)]
    if partner:
        partner_match = _ADDRESS.match(partner) or re.match(r"^(DS|DD|DH|DF|TXT)\[", partner)
        if partner_match:
            return _BANK_BADGE[partner_match.group(1)]
    if text[:1] in ("'", '"'):
        return "T"
    if text.lower().endswith("h"):
        return "H"
    if "." in text or "e" in text.lower():
        return "F"
    return "I"


# ---------------------------------------------------------------- the layout

# The space between a box's edge and its text, in pixels
_BOX_PAD = 3
# How far a changed wire's mark reaches past the wire on each side, in pixels
WIRE_MARK_PAD = 4
# With a width limit for a box, the nickname of an output wraps at this share of the limit
_OUTPUT_NICK_SHARE = 0.25
# The tokens of a Math formula: spaces, MOD, a number (with its exponent), an operator, a
# bracket, a comma, or a name such as DS1 or SQRT
_FORMULA_TOKEN = re.compile(
    r"\s+|\bMOD\b|\d+(?:\.\d*)?(?:[eE][-+]?\d+)?|[-+*/^,()]|[^\s\-+*/^,()]+", re.IGNORECASE
)


def _is_operator(token: str) -> bool:
    """Return whether a line of a formula may end after *token*."""
    return token in ("+", "-", "*", "/", "^", ",") or token.upper() == "MOD"


class _Layout:
    """Builds the shapes of one rung. One instance lays out one rung."""

    def __init__(
        self,
        rung: Rung,
        m: Metrics,
        nicknames: Mapping[str, str],
        marks: CellMarks | None,
        columns: Sequence[float] | None = None,
        box_max: float | None = None,
        live: RungLive | None = None,
    ) -> None:
        self.rung = rung
        self.m = m
        self.nicknames = nicknames
        self.marks = marks
        self.columns = columns
        self.live = live or RungLive()
        # The live values of the contact or the instruction that is being drawn, by address
        self._now: Mapping[str, str] = {}
        # How wide an instruction may be, with its input labels and its outputs (fit_lines)
        self.box_max = box_max
        # The lines of each box, fitted to box_max, by the token's id
        self._fitted: dict[int, list] = {}
        self.shapes: list[Shape] = []
        # Where each condition column starts, and how wide it is (run)
        self.lefts: list[float] = []
        self.widths: list[float] = []
        # Where each row ends, for the mark of a changed contact (run)
        self.row_bottoms: list[float] = []
        # The marks of changed contacts, and the bands along changed wires that run down (mark_cell)
        self._cell_boxes: list[Rect] = []
        self._down_bands: list[Rect] = []
        # The instruction rows whose changed values the box could not mark one by one (box)
        self._whole: set[int] = set()

    # ------------------------------------------------------------ small helpers

    def fit(self, text: str, font: str, room: float) -> str:
        """Return *text*, cut with an ellipsis to fit in *room* pixels."""
        if self.m.width(text, font) <= room:
            return text
        while text and self.m.width(text + "…", font) > room:
            text = text[:-1]
        return text + "…"

    def fitted_text(
        self, x: float, y: float, text: str, font: str, anchor: str, room: float
    ) -> Text:
        """Return *text* in black, cut with "…" to fit in *room*.

        When the text is cut, its `full` holds the whole text. The rung's tooltip shows it.
        """
        shown = self.fit(text, font, room)
        return Text(x, y, shown, font, "ink", anchor, text if shown != text else "")

    def with_value(self, text: str) -> str:
        """Return the address *text* with its live value, such as ``DS1 = 5``, if it has one."""
        value = self._now.get(text)
        return text if value is None else f"{text} = {value}"

    def operand_width(self, text: str) -> float:
        return self.m.badge + 3 + self.m.width(self.with_value(text), "addr")

    def operand(
        self,
        out: list[Shape],
        x: float,
        mid: float,
        text: str,
        partner: str = "",
        reach: float = 0,
    ) -> float:
        """Draw *text* with its type badge, starting at *x*, centred on the height *mid*. Return the end."""
        if not text:
            return x
        m = self.m
        letter = badge_letter(text, partner)
        b = m.badge
        out.append(Rect(x, mid - b / 2, x + b, mid + b / 2, outline="ink", fill=f"badge.{letter}"))
        out.append(Text(x + b / 2 + 0.5, mid, letter, "badge", f"badge_text.{letter}", "center"))
        x += b + 3
        address = text if is_address(text) else ""
        text = self.with_value(text)
        out.append(Text(x, mid, text, "addr", "ink", "w", address=address, reach=reach))
        return x + m.width(text, "addr")

    def label(
        self,
        out: list[Shape],
        cx: float,
        bottom: float,
        text: str,
        lo: float,
        hi: float,
        partner: str = "",
        most: int = 2,
    ) -> None:
        """Draw an operand centred on *cx*, its line ending at *bottom*, with its nickname above it.

        Like CLICK, a long nickname wraps onto a second line, breaking between any two characters. A
        one-line nickname sits on the lower line. The nickname stays between *lo* and *hi*, the space
        that belongs to this operand. A nickname that would cross an edge moves away from it. A nickname
        too long for *most* lines is cut with "…".
        """
        if not text:
            return
        m = self.m
        mid = bottom - m.line / 2
        # Every label sits just above the symbol of its contact or coil.
        reach = 2 * m.bar + 4
        self.operand(out, cx - self.operand_width(text) / 2, mid, text, partner, reach)
        self.nickname(out, text, cx, bottom - m.line, lo, hi, self.nick_width(), most)

    def nickname(
        self,
        out: list[Shape],
        address: str,
        cx: float,
        bottom: float,
        lo: float,
        hi: float,
        room: float,
        most: int = 2,
    ) -> None:
        """Draw the nickname of *address* centred on *cx*, its lower line ending at *bottom*.

        The nickname wraps onto at most *most* lines at *room*, and stays between *lo* and *hi*.
        """
        nickname = self.nicknames.get(address, "")
        if not nickname:
            return
        m = self.m
        lo = max(lo, 4)
        lines = self.wrap(nickname, "nick", min(room, hi - lo), most)
        half = max(m.width(line, "nick") for line in lines) / 2
        nx = min(max(cx, lo + half), hi - half)
        # Each line keeps the whole name, for the tooltip, when the name is not on one line.
        full = nickname if lines != [nickname] else ""
        for i, line in enumerate(reversed(lines)):
            y = bottom - i * m.height("nick")
            out.append(Text(nx, y, line, "nick", "nick", "s", full, address))

    def nick_width(self) -> float:
        """Return the width at which a nickname wraps: CLICK wraps at 86 px of a 204 px column."""
        return round(0.43 * self.m.cell)

    def output_nick_width(self) -> float:
        """Return the width at which a box output's nickname wraps.

        CLICK wraps it at about 120 px of a 204 px column. With a width limit for the box, it
        wraps at a quarter of the limit at most. This leaves the box room for its fields. A
        nickname that is too long for two lines ends in "…".
        """
        width = round(0.6 * self.m.cell)
        if self.box_max is None:
            return width
        return min(width, round(_OUTPUT_NICK_SHARE * self.box_max))

    def wrap(self, text: str, font: str, room: float, most: int = 2) -> list[str]:
        """Return *text* as at most *most* lines that each fit in *room*, the last cut with "…" if needed."""
        lines: list[str] = []
        rest = text
        while rest and len(lines) < most - 1 and self.m.width(rest, font) > room:
            n = len(rest)
            while n > 1 and self.m.width(rest[:n], font) > room:
                n -= 1
            lines.append(rest[:n])
            rest = rest[n:]
        lines.append(self.fit(rest, font, room))
        return lines

    def mark(self, out: list[Shape]) -> list[Shape]:
        """Return *out* with the darker mark colour behind its whole extent."""
        if not out or self.marks is None:
            return out
        x1, y1, x2, y2 = bbox(out, self.m)
        return [Rect(x1 - 2, y1 - 1, x2 + 2, y2 + 1, fill=f"mark.{self.marks.side}"), *out]

    def changed_values(self, row: int) -> set[str]:
        """Return the fields of the instruction in *row* whose values changed (`CellMarks.values`)."""
        if self.marks is None:
            return set()
        return {key for r, key in self.marks.values if r == row}

    def mark_values(
        self, out: list[Shape], pieces: Sequence[tuple[str, list[Shape], tuple[float, float]]]
    ) -> None:
        """Put a mark behind each changed value of a box, at the front of *out*.

        Each piece is a field's name, the shapes of its value with any nickname, and the top and
        bottom of the mark. A mark starts and ends on whole pixels, 2 px out from the value's text.
        """
        if self.marks is None:
            return
        fill = f"mark.{self.marks.side}"
        marks: list[Shape] = []
        for _key, shapes, (top, bottom) in pieces:
            x1, _y1, x2, _y2 = bbox(shapes, self.m)
            marks.append(
                Rect(
                    math.floor(x1) - 2,
                    math.floor(top),
                    math.ceil(x2) + 2,
                    math.ceil(bottom),
                    fill=fill,
                )
            )
        out[:0] = marks

    # ------------------------------------------------------------ the whole rung

    def run(self) -> RungDrawing:
        rung, m = self.rung, self.m
        comment_lines = comment_runs(rung.comment)
        comment_h = len(comment_lines) * m.height("comment") + (
            round(0.3 * m.line) if comment_lines else 0
        )
        top = round(0.3 * m.line) + comment_h
        rows = len(rung.conditions)
        self.widths = self.column_table(max(1, used_columns(rung)))
        used = len(self.widths)
        self.lefts = [1 + sum(self.widths[:c]) for c in range(used)]
        x_af = 1 + sum(self.widths)

        plans = self.plan_instructions(used)
        heights = [float(m.row)] * rows
        for r0, r1, need in ((p[0], p[1], p[2]) for p in plans.values()):
            have = sum(heights[r0 : r1 + 1])
            if need > have:
                heights[r1] += need - have
        tops = []
        y = top
        for h in heights:
            tops.append(y)
            y += h
        bottom = y
        wires = [t + m.wire for t in tops]
        self.row_bottoms = [t + h for t, h in zip(tops, heights, strict=True)]

        # Comment
        cy = round(0.3 * m.line)
        comment: list[Shape] = []
        for runs in comment_lines:
            x = 1 + round(0.6 * m.line)
            for text, bold in runs:
                font = "comment_bold" if bold else "comment"
                comment.append(Text(x, cy, text, font, "comment", "nw"))
                x += m.width(text, font)
            cy += m.height("comment")
        if self.marks is not None and self.marks.comment:
            comment = self.mark(comment)
        self.shapes.extend(comment)

        # Conditions
        reaches: set[int] = set()
        # An empty rung has no tokens at all. Its first row still draws a wire to the NOP.
        empty = not any(t for row in rung.conditions for t in row)
        for r, row in enumerate(rung.conditions):
            for c in range(used):
                self.condition(row[c] if c < len(row) else "", r, c, wires, tops)
            tail = row[used] if used < len(row) else ""
            if used >= len(row):
                tail = "-" if row and row[-1] not in ("", "|") else ""
            if tail == "-" or (r == 0 and empty):
                reaches.add(r)
                # An empty rung has nothing in column A, so its wire starts at the rail.
                start = 1 if empty else x_af
                self.shapes.append(Line(start, wires[r], x_af, wires[r]))

        # Instructions
        covered: set[int] = set()
        outputs: list[Shape] = []
        for r, (r0, r1, _need, kind) in sorted(plans.items()):
            covered.update(range(r0, r1 + 1))
            out: list[Shape] = []
            self._now = self.live.values.get(r, {}) if kind == "box" else {}
            self.instruction(
                out, rung.instructions[r], kind, r0, r1, x_af, wires, tops, heights, reaches
            )
            self._now = {}
            # Only a box marks its changed values one by one. Any other instruction is marked whole.
            whole = r in self._whole or (kind != "box" and bool(self.changed_values(r)))
            if self.marks is not None and (r in self.marks.rows or whole):
                out = self.mark(out)
            self.shapes.extend(out)
            outputs.extend(out)

        self.square_marks()
        # The left rail runs the full height, comment included, so stacked rungs show one rail.
        height = bottom + round(0.4 * m.line)
        self.shapes.insert(0, Line(1, 0, 1, height))
        if self.marks is not None:
            # Marks go first, behind everything else.
            marked = [s for s in self.shapes if isinstance(s, Rect) and s.fill.startswith("mark.")]
            rest = [
                s for s in self.shapes if not (isinstance(s, Rect) and s.fill.startswith("mark."))
            ]
            self.shapes = marked + rest
        x1, _y1, x2, _y2 = bbox(self.shapes, m)
        return RungDrawing(
            width=max(x2, x_af) + round(0.5 * m.line),
            height=height,
            shapes=self.shapes,
            first_wire=wires[0] if wires else top,
            used=used,
            row_tops=tops,
            output_x=x_af,
            outputs=outputs,
        )

    # ------------------------------------------------------------ conditions

    def condition(self, token: Any, r: int, c: int, wires: list[float], tops: list[float]) -> None:
        x, wide = self.lefts[c], self.widths[c]
        y = wires[r]
        out: list[Shape] = []
        down: Line | None = None
        if isinstance(token, str):
            if token in ("-", "T"):
                out.append(Line(x, y, x + wide, y))
            if token in ("T", "|") and r + 1 < len(wires):
                down = Line(x, y, x, wires[r + 1])
                out.append(down)
        else:
            if isinstance(token, Tee):
                if r + 1 < len(wires):
                    down = Line(x, y, x, wires[r + 1])
                    out.append(down)
                token = token.contact
            live = self.live.cells.get((r, c), CellLive(None))
            self._now = live.values
            self.contact(out, token, x, y, wide, _LIVE_FILL[live.on])
            self._now = {}
        if self.marks is not None and (r, c) in self.marks.cells:
            out = self.mark_cell(out, token, down, x, wide, tops[r], self.row_bottoms[r])
        self.shapes.extend(out)

    def mark_cell(
        self,
        out: list[Shape],
        token: Any,
        down: Line | None,
        x: float,
        wide: float,
        top: float,
        bottom: float,
    ) -> list[Shape]:
        """Return *out*, the shapes of one changed condition cell, with its mark behind them.

        A contact's mark fills its cell: the column's width and the row's height. The marks of
        neighbouring cells then line up. A wire's mark is a band along the wire. A contact's wire
        down to the next row gets a band too.
        """
        if not out or self.marks is None:
            return out
        fill = f"mark.{self.marks.side}"
        # A wire of 1 px covers the pixels from y to y + 1. Its band has *pad* pixels on each side.
        pad = WIRE_MARK_PAD
        marks: list[Shape] = []
        if isinstance(token, str):
            for line in out:
                if not isinstance(line, Line):
                    continue
                if line.y1 == line.y2:
                    band = Rect(line.x1, line.y1 - pad, line.x2, line.y1 + pad + 1, fill=fill)
                else:
                    band = Rect(
                        line.x1 - pad,
                        line.y1 - pad,
                        line.x1 + pad + 1,
                        line.y2 + pad + 1,
                        fill=fill,
                    )
                    self._down_bands.append(band)
                marks.append(band)
        else:
            box = Rect(x, top, x + wide, bottom, fill=fill)
            self._cell_boxes.append(box)
            marks.append(box)
            if down is not None:
                band = Rect(x - pad, down.y1, x + pad + 1, down.y2 + pad + 1, fill=fill)
                self._down_bands.append(band)
                marks.append(band)
        return [*marks, *out]

    def square_marks(self) -> None:
        """Widen a changed contact's mark to the outer edge of a band that runs down along its side.

        A band along a wire down a column's edge reaches *pad* pixels into the cells on both sides.
        Without this, the edge of a contact's mark next to the band would have a step in it.
        """
        swaps: dict[int, Rect] = {}
        for box in self._cell_boxes:
            x1, x2 = box.x1, box.x2
            for band in self._down_bands:
                if band.y1 >= box.y2 or band.y2 <= box.y1:
                    continue
                if band.x1 < x2 < band.x2:
                    x2 = band.x2
                if band.x1 < x1 < band.x2:
                    x1 = band.x1
            if (x1, x2) != (box.x1, box.x2):
                swaps[id(box)] = replace(box, x1=x1, x2=x2)
        if swaps:
            self.shapes = [swaps.get(id(s), s) for s in self.shapes]

    def contact(
        self, out: list[Shape], token: Any, x: float, y: float, wide: float, fill: str = ""
    ) -> None:
        """Draw the contact *token* in a column that starts at *x* and is *wide* pixels wide.

        *fill* is the colour role between its bars, or empty.
        """
        m = self.m
        # The middle is a whole pixel. Tk rounds a half pixel one way for a line and another way for
        # text, and the bars, the arrow and the sign must all start from the same pixel.
        cx = math.floor(x + wide / 2)
        g, h = m.gap / 2 + 2, m.bar
        if fill:
            out.append(Rect(cx - g, y - h, cx + g + 1, y + h + 1, fill=fill))
        out.append(Line(x, y, cx - g, y))
        # A 2 px line at x covers the pixels x - 1 and x, and a 1 px line at cx covers the pixel cx.
        # The right bar sits one pixel further out, so each bar is as far from the pixel at cx.
        out.append(Line(cx + g + 1, y, x + wide, y))
        out.append(Line(cx - g, y - h, cx - g, y + h, width=2))
        out.append(Line(cx + g + 1, y - h, cx + g + 1, y + h, width=2))
        label_bottom = y - h - 2
        if isinstance(token, CompareContact):
            out.append(
                Text(cx + 0.5, y, COMPARE_SIGNS.get(token.op, token.op), "addr", "ink", "center")
            )
            quarter = wide / 4
            lo, hi = x + 2, x + wide - 2
            # Each nickname keeps to its own half of the cell, even when the other side is a number.
            self.label(out, cx - quarter, label_bottom, token.left, lo, cx - 2, token.right)
            self.label(out, cx + quarter, label_bottom, token.right, cx + 2, hi, token.left)
            return
        if not isinstance(token, Contact):
            out.append(Text(cx, y, "?", "bold", "ink", "center"))
            out.append(
                Text(
                    cx,
                    label_bottom,
                    self.fit(type(token).__name__, "addr", wide - 4),
                    "addr",
                    "ink",
                    "s",
                )
            )
            return
        a = max(2, round(0.2 * m.line))
        if token.kind == "nc":
            out.append(Line(cx - g - 2, y + h - 1, cx + g + 2, y - h + 1))
        elif token.kind == "rise":
            out.append(Line(cx, y + h - 2, cx, y - h + 2))
            out.append(Poly((cx - a, y - h + 2 + 2 * a, cx + a, y - h + 2 + 2 * a, cx, y - h + 1)))
        elif token.kind == "fall":
            out.append(Line(cx, y - h + 2, cx, y + h - 2))
            out.append(Poly((cx - a, y + h - 2 - 2 * a, cx + a, y + h - 2 - 2 * a, cx, y + h - 1)))
        if token.immediate:
            out.append(Text(cx, y, "I", "addr", "ink", "center"))
        self.label(out, cx, label_bottom, token.operand, x + 2, x + wide - 2)

    def column_table(self, used: int) -> list[float]:
        """Return the width of each condition column that this rung draws.

        Without a table from the caller, the rung draws its *used* columns, each one
        ``m.cell`` wide. With a table, it draws every column of the table. A column past the
        end of the table is ``m.cell`` wide.
        """
        if self.columns is None:
            return [float(self.m.cell)] * used
        table = [float(width) for width in self.columns]
        return table + [float(self.m.cell)] * (used - len(table))

    def wire_width(self) -> float:
        """Return how wide a column is that holds only a wire."""
        return 2.0 * self.m.line

    def need(self, token: Any) -> float:
        """Return how wide a column must be to show *token* in full.

        A contact needs room for its address and badge, and for each line of its nickname.
        A compare contact needs room for two of them, one on each side of its sign.
        """
        m = self.m
        pad = 2 * m.gap
        if isinstance(token, Tee):
            token = token.contact
        if isinstance(token, str):
            return self.wire_width()
        if isinstance(token, CompareContact):
            sides = [token.left, token.right]
            # The widest address and the widest nickname line of the two sides
            address = max((self.operand_width(text) for text in sides if text), default=0)
            name = max(self.nick_line_width(text) for text in sides)
            sign = m.width(COMPARE_SIGNS.get(token.op, token.op))
            return max(2 * address + 2 * sign + 8, 2 * name + 8, self.wire_width()) + pad
        if isinstance(token, Contact):
            text = token.operand
            least = max(self.operand_width(text), self.nick_line_width(text)) + 4
            return max(least, self.wire_width()) + pad
        return max(m.width(type(token).__name__) + 4, self.wire_width()) + pad

    def nick_line_width(self, address: str) -> float:
        """Return how wide the widest line of the nickname of *address* is, once wrapped."""
        nickname = self.nicknames.get(address, "")
        if not nickname:
            return 0
        lines = self.wrap(nickname, "nick", self.nick_width())
        return max(self.m.width(line, "nick") for line in lines)

    # ------------------------------------------------------------ instructions

    def plan_instructions(self, used: int) -> dict[int, tuple[int, int, float, str]]:
        """Return, for each row that holds an instruction, the rows it covers, the height it needs and its kind."""
        rung = self.rung
        plans: dict[int, tuple[int, int, float, str]] = {}
        rows = len(rung.instructions)
        skip: set[int] = set()
        for r, token in enumerate(rung.instructions):
            if r in skip:
                continue
            if isinstance(token, str):
                if token == "NOP" or (token == "" and r == 0 and not _has_instruction(rung)):
                    plans[r] = (r, r, 0, "nop")
                continue
            kind = _kind(token)
            if kind != "box":
                plans[r] = (r, r, 0, kind)
                continue
            spec = box_spec(token)
            # laddercodec decides the rows a box covers. Everything on those rows belongs to the box,
            # such as the NOP on a down counter's main-input row, so none of it is laid out on its own.
            last = min(r + box_rows(token), rows) - 1
            skip.update(range(r + 1, last + 1))
            self._now = self.live.values.get(r, {})
            plans[r] = (r, last, self.box_height(token, spec), "box")
            self._now = {}
        return plans

    def instruction(
        self,
        out: list[Shape],
        token: Any,
        kind: str,
        r0: int,
        r1: int,
        x: float,
        wires: list[float],
        tops: list[float],
        heights: list[float],
        reaches: set[int],
    ) -> None:
        m = self.m
        y = wires[r0]
        lead = round(0.6 * m.line)
        fill = _LIVE_FILL[self.live.rows.get(r0)]
        if kind == "nop":
            self.coil_shape(out, x, y, "NOP", lead)
        elif kind == "coil":
            self.coil(out, token, x, y, lead, fill)
        elif kind == "toggle":
            self.coil_shape(
                out,
                x,
                y,
                "OUT",
                lead,
                address=token.operand,
                second="Toggle",
                immediate=token.immediate,
                icon="toggle",
                fill=fill,
            )
        elif kind == "end":
            self.coil_shape(out, x, y, "END", lead)
        elif kind == "return":
            self.coil_shape(out, x, y, "RET", lead)
        elif kind in ("next", "break", "continue"):
            self.word_box(out, x + lead, tops[r0], y, kind.upper(), lead)
        elif kind == "call":
            self.call(out, token, x, y, fill)
        else:
            self.box(out, token, r0, r1, x, wires, tops, heights, reaches)

    def coil(
        self, out: list[Shape], token: Coil, x: float, y: float, lead: float, fill: str = ""
    ) -> None:
        word = {"out": "OUT", "latch": "SET", "reset": "RST"}.get(token.kind, token.kind.upper())
        self.coil_shape(
            out,
            x,
            y,
            word,
            lead,
            address=token.operand,
            range_end=token.range_end or "",
            immediate=token.immediate,
            oneshot=token.oneshot,
            fill=fill,
        )

    def coil_shape(
        self,
        out: list[Shape],
        x: float,
        y: float,
        word: str,
        lead: float,
        *,
        address: str = "",
        range_end: str = "",
        second: str = "",
        immediate: bool = False,
        oneshot: bool = False,
        icon: str = "",
        fill: str = "",
    ) -> float:
        """Draw ``( WORD )`` with its address above it, starting at *x*. Return the right end."""
        m = self.m
        inner = max(m.width(word, "addr"), m.width(second, "addr"), round(2.4 * m.line))
        if range_end:
            # The two addresses sit over the two brackets, so the coil must be as wide as both of them.
            inner = max(
                inner, (self.operand_width(address) + self.operand_width(range_end)) / 2 + m.line
            )
        rx = max(3, round(0.35 * m.line))
        ry = m.bar + 2
        if range_end:
            # The first nickname of a range gets the space from the wire's start to the coil's middle.
            # A longer wire before the coil makes that space half a column, as CLICK does.
            coil_w = inner + 2 * rx + round(0.6 * m.line)
            lead = max(lead, m.cell / 2 + 4 - coil_w / 2)
        left = x + lead
        right = left + inner + 2 * rx + round(0.6 * m.line)
        cx = (left + right) / 2
        if fill:
            out.append(Rect(left + rx, y - ry, right - rx, y + ry + 1, fill=fill))
        out.append(Line(x, y, left, y))
        out.append(Arc(left, y - ry, left + 2 * rx, y + ry, 110, 140))
        out.append(Arc(right - 2 * rx, y - ry, right, y + ry, -70, 140))
        # The address sits at a contact's height, so every label on a row has the same top.
        bottom = y - m.bar - 2
        # A nickname may take two lines, except over a Toggle coil, as explained below.
        most = 2
        if second:
            # As in CLICK, OUT sits on the wire and Toggle hangs below it, at the coil's bottom so it
            # stays in its row. OUT then reaches above the coil, so the address sits on OUT, and the
            # nickname gets one line to keep the label inside the row.
            out.append(Text(cx, y, word, "addr", "ink", "s"))
            out.append(Text(cx, y + ry, second, "addr", "ink", "s"))
            bottom = y - m.height("addr")
            most = 1
        else:
            out.append(Text(cx, y, word, "addr", "ink", "center"))
        # A coil's space starts where its wire starts, so its nickname never reaches the last contact.
        # Nothing sits right of a coil at the height of its nickname, so a long nickname runs right.
        if range_end:
            first, last = left + rx, right - rx
            self.label(out, first, bottom, address, x + 2, cx - 2, most=most)
            self.label(
                out, last, bottom, range_end, cx + 2, last + max(last - cx, m.cell / 2), most=most
            )
        elif address:
            self.label(
                out, cx, bottom, address, x + 2, max(cx + (cx - x), x + m.cell) - 2, most=most
            )
        end = right
        if immediate:
            # The badge sits just below the wire, but its letter must end by the coil's bottom, which
            # is the row's bottom. When the letter is taller than the badge, the badge moves up.
            b = m.badge
            top = min(y + 1, y + ry - (b + m.height("badge")) / 2)
            end = self.small_badge(out, right + 1, top, "I", "badge.immediate") + 1
        if oneshot:
            # CLICK puts the one-shot mark at the coil's upper right.
            end = self.pulse(out, end + 1, y - ry)
        if icon:
            # CLICK puts the Toggle icon at the coil's lower right.
            end = self.icon(out, icon, end + round(0.8 * m.line), y + ry / 2)
        return end

    def small_badge(self, out: list[Shape], x: float, top: float, letter: str, fill: str) -> float:
        b = self.m.badge
        out.append(Rect(x, top, x + b, top + b, outline="ink", fill=fill))
        out.append(
            Text(x + b / 2 + 0.5, top + b / 2, letter, "badge", "badge_text.immediate", "center")
        )
        return x + b

    def pulse(self, out: list[Shape], x: float, top: float) -> float:
        """Draw CLICK's one-shot mark: a small square with a pulse in it. Return its right edge."""
        b = self.m.badge
        out.append(Rect(x, top, x + b, top + b, outline="ink"))
        q = b / 4
        out.append(Line(x + 1, top + b - 2, x + q + 0.5, top + b - 2))
        out.append(Line(x + q + 0.5, top + b - 2, x + q + 0.5, top + 2))
        out.append(Line(x + q + 0.5, top + 2, x + 3 * q - 0.5, top + 2))
        out.append(Line(x + 3 * q - 0.5, top + 2, x + 3 * q - 0.5, top + b - 2))
        out.append(Line(x + 3 * q - 0.5, top + b - 2, x + b - 1, top + b - 2))
        return x + b

    def icon_size(self, name: str = "") -> int:
        """Return the width of an Out mode's icon. The Toggle icon is about as tall as a capital letter."""
        if name == "toggle":
            return max(7, round(0.6 * self.m.line))
        return max(12, round(1.2 * self.m.line))

    def icon(self, out: list[Shape], name: str, x: float, y: float) -> float:
        """Draw the small symbol of an Out mode with its left edge at *x*, centred on *y*. Return its right.

        The shapes copy the look of CLICK 4.00's icons. They are drawn from lines, arcs and polygons.
        """
        s = self.icon_size(name)
        color = "icon"
        if name == "wave":
            # A tall hump, a short hump, and an arrowhead that points down at the short hump's right foot
            foot = y + s * 0.2
            out.append(Arc(x, y - s * 0.3, x + s * 0.45, foot + s * 0.5, 0, 180, color, 2))
            out.append(Line(x, foot - s * 0.05, x, foot + s * 0.15, color, 2))
            out.append(
                Arc(x + s * 0.45, y - s * 0.05, x + s * 0.78, foot + s * 0.25, 0, 180, color, 2)
            )
            tip = x + s * 0.78
            a = max(3, s * 0.18)
            out.append(
                Poly((tip, foot + a, tip - a, foot - a * 0.2, tip + a, foot - a * 0.2), color)
            )
        elif name == "beacon":
            # A filled dome on a base bar, with rays around the top
            cx = x + s / 2
            out.append(Rect(x + s * 0.12, y + s * 0.3, x + s * 0.88, y + s * 0.42, "ink", "ink"))
            out.append(Rect(x + s * 0.3, y - s * 0.02, x + s * 0.7, y + s * 0.3, "ink", "ink"))
            out.append(Oval(x + s * 0.3, y - s * 0.2, x + s * 0.7, y + s * 0.16, "ink", "ink"))
            hub = y - s * 0.02
            for degrees in (0, 30, 60, 90, 120, 150, 180):
                angle = math.radians(degrees)
                dx, dy = math.cos(angle), -math.sin(angle)
                out.append(
                    Line(
                        cx + dx * s * 0.28,
                        hub + dy * s * 0.28,
                        cx + dx * s * 0.56,
                        hub + dy * s * 0.56,
                        color,
                        2,
                    )
                )
        elif name == "clock":
            # A thick circle with a gap at the top left, an arrowhead at the gap, and one hand
            cx, r = x + s / 2, s * 0.42
            out.append(Arc(cx - r, y - r, cx + r, y + r, 135, 315, color, 2))
            a = max(2, s * 0.18)
            top = y - r
            out.append(Poly((cx - a, top, cx + a * 0.3, top - a, cx + a * 0.3, top + a), color))
            hand = math.radians(120)
            out.append(
                Line(cx, y, cx + math.cos(hand) * r * 0.55, y - math.sin(hand) * r * 0.55, color, 2)
            )
        elif name == "toggle":
            # Two thin upright arrows side by side: the left one points up, the right one points down
            h = s * 0.6
            a = max(3, s * 0.3)
            up, down = x + s * 0.2, x + s * 0.8
            out.append(Line(up, y + h, up, y - h + a, color))
            out.append(Poly((up, y - h, up - a, y - h + a, up + a, y - h + a), color))
            out.append(Line(down, y - h, down, y + h - a, color))
            out.append(Poly((down, y + h, down - a, y + h - a, down + a, y + h - a), color))
        else:
            return x
        return x + s

    def word_box(
        self, out: list[Shape], x: float, top: float, y: float, word: str, lead: float
    ) -> None:
        """Draw a small box with one bold word in its top left corner, as CLICK draws NEXT."""
        m = self.m
        out.append(Line(x - lead, y, x, y))
        w = max(m.width(word, "bold") + m.line, round(2.6 * m.line))
        box_top = y - round(0.8 * m.line)
        out.append(Rect(x, box_top, x + w, y + round(0.9 * m.line), outline="ink"))
        out.append(Text(x + 3, box_top + 1, word, "bold", "ink", "nw"))

    def call(self, out: list[Shape], token: Call, x: float, y: float, fill: str = "") -> None:
        m = self.m
        tip = x + 3 * m.line
        if fill:
            name_w = m.width(token.subroutine, "addr")
            out.append(Rect(tip, y + 1, tip + name_w + 4, y + 1 + m.line, fill=fill))
        a = max(3, round(0.3 * m.line))
        out.append(Line(x, y, tip, y))
        out.append(Line(tip - a, y - a, tip, y))
        out.append(Line(tip - a, y + a, tip, y))
        out.append(Text(tip - 2, y - 1, "Call", "addr", "ink", "se"))
        out.append(Text(tip + 2, y + 1, token.subroutine, "addr", "ink", "nw"))

    # ------------------------------------------------------------ boxes

    def _lines(self, token: Any, spec: BoxSpec) -> list:
        """Return the lines of a box, fitted to the room that ``box_max`` leaves it."""
        lines = self._fitted.get(id(token))
        if lines is None:
            lines = list(spec.lines(token))
            room = self.box_room(token, spec)
            if room is not None:
                lines = self.fit_lines(lines, room - 2 * _BOX_PAD)
            self._fitted[id(token)] = lines
        return lines

    def box_labels(self, token: Any, spec: BoxSpec) -> list[str | None]:
        """Return the label of each input of a box, from the top. None for an input with no label."""
        labels: list[str | None] = list(spec.inputs(token))
        if hasattr(token, "pin_rows"):
            for name, text in zip(token.pin_names(), token.pin_labels(), strict=False):
                labels.append(
                    PIN_LABELS.get(name, name.strip(".").capitalize()) if text is not None else None
                )
        return labels

    def box_lead(self, labels: Sequence[str | None]) -> float:
        """Return how far a box sits right of its column's start: room for its input labels."""
        m = self.m
        return max([m.width(label or "", "small") for label in labels] + [round(0.6 * m.line)]) + 4

    def outputs_width(self, token: Any, spec: BoxSpec) -> float:
        """Return how far the outputs of a box reach right of its right edge."""
        drawn: list[Shape] = []
        self.outputs(drawn, token, spec, 0, 0)
        return bbox(drawn, self.m)[2] if drawn else 0

    def box_room(self, token: Any, spec: BoxSpec) -> float | None:
        """Return how wide the box itself may be, or None if any width is fine."""
        if self.box_max is None:
            return None
        lead = self.box_lead(self.box_labels(token, spec))
        # The drawing ends half a line after its last shape (run)
        margin = round(0.5 * self.m.line)
        return self.box_max - lead - self.outputs_width(token, spec) - margin

    def fit_lines(self, lines: Sequence[Any], room: float) -> list:
        """Return a box's *lines*, changed so that each one fits in *room* pixels where it can.

        - A line with a name and a text puts the text on a line of its own, under the name.
        - When the value columns are too wide, each value goes on a line of its own, under its
          field's name, with the heading of its column.
        - A formula wraps after an operator, as CLICK wraps it.
        - Numbered slots take fewer columns and more lines.
        - A Drum's steps keep the squares that fit, and end in "…".
        """
        m = self.m
        gap = round(0.8 * m.line)
        # A narrow box draws each nickname across the box's width, so only the values count here
        name_w, cols = self.box_columns(lines, nicknames=False)
        stack = name_w + gap + sum(cols) + gap * max(0, len(cols) - 1) > room
        heads: tuple[str, ...] = ()
        fitted: list = []
        for line in lines:
            if isinstance(line, Columns):
                heads = line.names
                if not stack:
                    fitted.append(line)
            elif isinstance(line, Field) and stack:
                if line.name:
                    fitted.append(Info(line.name, ""))
                for i, value in enumerate(line.values):
                    head = heads[i] if i < len(heads) else ""
                    keys = line.keys[i : i + 1]
                    fitted.append(Field(head, (value,), line.partner, keys))
            elif isinstance(line, Info) and line.name and line.text:
                badge = m.badge + 3 if line.badge else 0
                wide = m.width(line.name, "bold") + m.line + badge + m.width(line.text, "addr")
                if wide > room:
                    fitted += [Info(line.name, ""), Info("", line.text, line.badge, line.key)]
                else:
                    fitted.append(line)
            elif isinstance(line, Plain):
                fitted += [Plain(text) for text in self.wrap_formula(line.text, room)]
            elif isinstance(line, Numbered) and self.numbered_width(line) > room:
                slot = self.numbered_slot_width(line)
                if self.numbered_indent(line) + slot > room:
                    # Not even one column fits beside the name, so the slots go under it
                    fitted.append(Info(line.name, ""))
                    line = replace(line, name="")
                columns = max(int((room - self.numbered_indent(line)) // slot), 1)
                fitted.append(replace(line, per_column=-(-len(line.items) // columns)))
            elif isinstance(line, Pattern) and self.pattern_width(line) > room:
                square = m.badge + 4
                spare = room - (self.pattern_width(replace(line, rows=())) + m.width("…", "small"))
                keep = max(int(spare // square), 1)
                rows = tuple(row[:keep] for row in line.rows)
                fitted.append(replace(line, rows=rows, cut=True))
            else:
                fitted.append(line)
        return fitted

    def wrap_formula(self, text: str, room: float) -> list[str]:
        """Return *text* as lines that each fit in *room*, broken after an operator or a comma.

        An operator stays at the end of a line, as in CLICK. MOD is an operator too. The sign of
        a number, as in "* -5", is not, so a line never ends between a sign and its number. A
        piece too wide for a line of its own is cut with "…".
        """
        m = self.m
        pieces: list[str] = []  # Each piece ends where a line may end
        piece = ""
        before = ""  # The last token that is not a space
        for token in _FORMULA_TOKEN.findall(text):
            piece += token
            if token.isspace():
                continue
            # A + or - after an operator, after "(" or at the start is a number's sign
            sign = token in "+-" and (not before or before == "(" or _is_operator(before))
            if _is_operator(token) and not sign:
                pieces.append(piece)
                piece = ""
            before = token
        pieces.append(piece)
        lines: list[str] = []
        line = ""
        for piece in pieces:
            # The spaces after an operator are at the start of the next piece. A new line drops them.
            if line and m.width((line + piece).rstrip(), "addr") > room:
                lines.append(line.rstrip())
                line = piece.lstrip()
            else:
                line = line + piece if line else piece.lstrip()
        if line.strip():
            lines.append(line.rstrip())
        return [self.fit(line, "addr", room) for line in lines] or [""]

    def box_columns(
        self, lines: Sequence[Any], nicknames: bool = True
    ) -> tuple[float, list[float]]:
        """Return the width of the name column and of each value column of a box's `Field` lines.

        With *nicknames* False, a column leaves out the nicknames above its values.
        """
        m = self.m
        name_w = 0.0
        cols: list[float] = []
        for line in lines:
            if isinstance(line, Field):
                name_w = max(name_w, m.width(line.name, "bold"))
                for i, value in enumerate(line.values):
                    w = self.operand_width(value)
                    nick = self.nicknames.get(value, "") if nicknames else ""
                    w = max(w, min(m.width(nick, "nick"), m.line * 10.5))
                    if i >= len(cols):
                        cols.append(0.0)
                    cols[i] = max(cols[i], w)
            elif isinstance(line, Columns):
                for i, name in enumerate(line.names):
                    if i >= len(cols):
                        cols.append(0.0)
                    cols[i] = max(cols[i], m.width(name, "bold"))
        return name_w, cols

    def line_height(self, line: Any) -> float:
        m = self.m
        if isinstance(line, Field):
            return 2 * m.line
        if isinstance(line, Pattern):
            return (len(line.steps) + 1) * m.height("small") + 2
        if isinstance(line, Columns):
            return m.height("bold")
        if isinstance(line, Numbered):
            return line.per_column * m.line
        return m.line

    def numbered_slot_width(self, line: Numbered) -> float:
        """Return the width of one column of numbered slots, with a gap after it."""
        m = self.m
        slots = [f"{i + 1}={item}" for i, item in enumerate(line.items)]
        return max(m.width(s, "addr") for s in slots) + m.line

    def numbered_width(self, line: Numbered) -> float:
        columns = -(-len(line.items) // line.per_column)
        return self.numbered_indent(line) + columns * self.numbered_slot_width(line)

    def numbered_indent(self, line: Numbered) -> float:
        """Return how far the first column of slots sits right of the name's start."""
        return self.m.width(line.name, "bold") + self.m.line if line.name else 0

    def numbered(self, out: list[Shape], line: Numbered, x: float, y: float) -> None:
        """Draw the bold name, then the slots in columns, numbered down each column from 1."""
        m = self.m
        out.append(Text(x, y, line.name, "bold", "ink", "nw"))
        left = x + self.numbered_indent(line)
        step = self.numbered_slot_width(line)
        for i, item in enumerate(line.items):
            column, row = divmod(i, line.per_column)
            out.append(
                Text(left + column * step, y + row * m.line, f"{i + 1}={item}", "addr", "ink", "nw")
            )

    def box_height(self, token: Any, spec: BoxSpec) -> float:
        """Return the height that the rows of a box must give it: its lines, outputs and margins."""
        m = self.m
        lines = self._lines(token, spec)
        content = m.line + sum(self.line_height(line) for line in lines) + round(0.5 * m.line)
        outputs = list(spec.outputs(token))
        # Each output takes one row.
        out_h = len(outputs) * self.output_step()
        top_margin = m.wire - round(1.4 * m.line)
        return max(top_margin + content + round(0.3 * m.line), out_h)

    def output_step(self) -> float:
        """Return the distance between two outputs of a box: one row, as in CLICK."""
        return self.m.row

    def box(
        self,
        out: list[Shape],
        token: Any,
        r0: int,
        r1: int,
        x: float,
        wires: list[float],
        tops: list[float],
        heights: list[float],
        reaches: set[int],
    ) -> None:
        m = self.m
        spec = box_spec(token)
        lines = self._lines(token, spec)

        # Input slots: the rows and their labels
        slot_rows = [r0]
        if hasattr(token, "pin_rows"):
            slot_rows += [r0 + p for p in token.pin_rows]
        labels = self.box_labels(token, spec)
        lead = self.box_lead(labels)

        bx = x + lead
        top = wires[r0] - round(1.4 * m.line)
        bottom = tops[r1] + heights[r1] - round(0.3 * m.line)

        # The box's width
        room = self.box_room(token, spec)
        pad = _BOX_PAD
        title = spec.title(token)
        # CLICK draws the name in bold and the part in brackets in the plain font: Timer(ON Delay).
        cut = title.find("(")
        bold, plain = (title, "") if cut < 0 else (title[:cut], title[cut:])
        corner = spec.corner(token)
        pulse_w = m.badge + 4 if spec.oneshot and getattr(token, "oneshot", False) else 0
        beside = pulse_w + m.line + m.width(corner, "addr")
        if (
            room is not None
            and m.width(bold, "bold") + m.width(plain, "addr") + beside > room - 2 * pad
        ):
            # A narrow box cuts the part in brackets first, then the name
            left = room - 2 * pad - beside
            bold = self.fit(bold, "bold", left)
            plain = self.fit(plain, "addr", left - m.width(bold, "bold")) if plain else ""
            plain = "" if plain == "…" and bold.endswith("…") else plain
        title_w = m.width(bold, "bold") + m.width(plain, "addr")
        name_w, cols = self.box_columns(lines)
        col_gap = round(0.8 * m.line)
        fields_w = name_w + col_gap + sum(cols) + col_gap * max(0, len(cols) - 1)
        # A narrow box draws each nickname across its whole width, not only over its value's column
        narrow = room is not None and fields_w > room - 2 * pad
        if narrow:
            name_w, cols = self.box_columns(lines, nicknames=False)
            fields_w = name_w + col_gap + sum(cols) + col_gap * max(0, len(cols) - 1)
        least = m.line * spec.min_lines
        widths = [
            title_w + beside,
            fields_w,
            least if room is None else min(least, room - 2 * pad),
        ]
        for line in lines:
            if isinstance(line, Info):
                badge_w = m.badge + 3 if line.badge else 0
                widths.append(
                    m.width(line.name, "bold") + m.line + badge_w + m.width(line.text, "addr")
                )
            elif isinstance(line, Plain):
                widths.append(m.width(line.text, "addr"))
            elif isinstance(line, Pattern):
                widths.append(self.pattern_width(line))
            elif isinstance(line, Numbered):
                widths.append(self.numbered_width(line))
        w = max(widths) + 2 * pad
        if room is not None and w > room:
            # Text that still does not fit, such as one long name, is cut with "…" below
            w = max(room, 4 * m.line)
            rest = col_gap + sum(cols) + col_gap * max(0, len(cols) - 1)
            name_w = min(name_w, max(w - 2 * pad - rest, 2 * m.line))
        fill = _LIVE_FILL[self.live.rows.get(r0)]
        if fill:
            out.append(Rect(bx, top, bx + w, top + m.line + 1, fill=fill))
        out.append(Rect(bx, top, bx + w, bottom, outline="ink"))

        # Wires into the slots, and their labels
        for row, label in zip(
            slot_rows, labels + [None] * (len(slot_rows) - len(labels)), strict=False
        ):
            if row in reaches:
                out.append(Line(x, wires[row], bx, wires[row]))
            if label:
                out.append(Text(bx - 2, wires[row] + 1, label, "small", "label", "ne"))

        # Title line
        ty = top + 1
        out.append(
            Text(bx + pad, ty, bold, "bold", "ink", "nw", title if bold + plain != title else "")
        )
        if plain:
            out.append(Text(bx + pad + m.width(bold, "bold"), ty, plain, "addr", "ink", "nw"))
        if spec.oneshot and getattr(token, "oneshot", False):
            self.pulse(out, bx + pad + title_w + 3, ty + (m.line - m.badge) / 2)
        # The values that changed: each one's field, its shapes, and the top and bottom of its mark
        wanted = self.changed_values(r0)
        pieces: list[tuple[str, list[Shape], tuple[float, float]]] = []
        if corner:
            out.append(Text(bx + w - pad, ty, corner, "addr", "ink", "ne"))
            if spec.corner_key in wanted:
                pieces.append((spec.corner_key, out[-1:], self.band(out[-1:])))

        # Lines
        y = ty + m.line
        # CLICK centres the values in the room right of the names, so spread the spare width between them.
        value_x = bx + pad + name_w + col_gap
        spare = max(0.0, (bx + w - pad) - value_x - sum(cols) - col_gap * max(0, len(cols) - 1))
        step = spare / (len(cols) + 1) if cols else 0.0
        col_x = [value_x + step]
        for c in cols[:-1]:
            col_x.append(col_x[-1] + c + col_gap + step)
        for line in lines:
            h = self.line_height(line)
            if isinstance(line, Field):
                mid = y + 1.5 * m.line
                out.append(self.fitted_text(bx + pad, mid, line.name, "bold", "w", name_w))
                # Each value's field and its shapes, its nickname included
                values: list[tuple[str, list[Shape]]] = []
                for i, value in enumerate(line.values):
                    if not value:
                        continue
                    start = len(out)
                    cx = col_x[i] + cols[i] / 2
                    vw = self.operand_width(value)
                    self.operand(out, cx - vw / 2, mid, value, line.partner)
                    nickname = self.nicknames.get(value, "")
                    if nickname:
                        inside = w - 2 * pad
                        shown = self.fit(
                            nickname, "nick", inside if narrow else max(cols[i], m.line * 10.5)
                        )
                        # Keep the nickname inside the box
                        half = m.width(shown, "nick") / 2
                        nx = min(max(cx, bx + pad + half), bx + w - pad - half) if narrow else cx
                        out.append(
                            Text(
                                nx,
                                mid - m.line / 2,
                                shown,
                                "nick",
                                "nick",
                                "s",
                                nickname if shown != nickname else "",
                            )
                        )
                    values.append((line.keys[i] if i < len(line.keys) else "", out[start:]))
                # The marks of the values on one line share their top and bottom
                band = self.band([s for _key, shapes in values for s in shapes])
                pieces += [(key, shapes, band) for key, shapes in values if key in wanted]
            elif isinstance(line, Info):
                out.append(self.fitted_text(bx + pad, y, line.name, "bold", "nw", w - 2 * pad))
                first = len(out)
                if not line.text:
                    pass  # A narrow box puts the text on the next line
                elif line.badge:
                    # The text ends at the box's right edge, with its type badge just before it.
                    start = bx + w - pad - self.operand_width(line.text)
                    self.operand(out, start, y + m.line / 2, line.text)
                else:
                    out.append(
                        Text(
                            bx + w - pad,
                            y,
                            self.fit(line.text, "addr", w - 3 * pad - m.width(line.name, "bold")),
                            "addr",
                            "ink",
                            "ne",
                        )
                    )
                if line.key in wanted and out[first:]:
                    pieces.append((line.key, out[first:], self.band(out[first:])))
            elif isinstance(line, Plain):
                out.append(
                    Text(bx + pad, y, self.fit(line.text, "addr", w - 2 * pad), "addr", "ink", "nw")
                )
            elif isinstance(line, Columns):
                for i, name in enumerate(line.names):
                    if i < len(cols):
                        out.append(Text(col_x[i] + cols[i] / 2, y, name, "bold", "ink", "n"))
            elif isinstance(line, Pattern):
                self.pattern(out, line, bx + pad, y)
            elif isinstance(line, Numbered):
                self.numbered(out, line, bx + pad, y)
            y += h

        addresses = self.outputs(out, token, spec, bx + w, wires[r0])
        pieces += [(key, shapes, self.band(shapes)) for key, shapes in addresses if key in wanted]
        if not wanted:
            return
        if wanted <= {key for key, _shapes, _band in pieces}:
            self.mark_values(out, pieces)
        else:
            # The box does not show one of the changed values on its own, so the whole box is marked
            self._whole.add(r0)

    def band(self, shapes: Sequence[Shape]) -> tuple[float, float]:
        """Return the top and bottom of the mark behind *shapes*: 1 px out from them."""
        _x1, y1, _x2, y2 = bbox(shapes, self.m)
        return y1 - 1, y2 + 1

    def outputs(
        self, out: list[Shape], token: Any, spec: BoxSpec, x: float, y: float
    ) -> list[tuple[str, list[Shape]]]:
        """Draw the outputs of a box whose right edge is at *x* and whose first wire is at *y*.

        Return the field of each output and the shapes of its address and nickname.
        """
        m = self.m
        icon = spec.icon(token)
        # Like CLICK, the first output is on the box's first wire and each next one is a row lower. A
        # nickname keeps right of the label under the wire above it.
        above = ""
        addresses: list[tuple[str, list[Shape]]] = []
        for i, output in enumerate(spec.outputs(token)):
            lo = x + (m.width(above, "small") + 4 if above else 2)
            shapes = self.output(
                out, output, x, y + i * self.output_step(), icon if i == 0 else "", lo
            )
            addresses.append((output.key, shapes))
            above = output.label
        return addresses

    def output(
        self, out: list[Shape], output: Any, x: float, y: float, icon: str, lo: float
    ) -> list[Shape]:
        """Draw one output of a box on its wire at *y*. Its nickname stays right of *lo*.

        Return the shapes of the output's address and nickname.
        """
        m = self.m
        # The label sits under the wire, so the wire is at least as long as the label.
        stub = max(round(2.4 * m.line), m.width(output.label, "small") + 4)
        out.append(Line(x, y, x + stub, y))
        out.append(Text(x + 2, y + 1, output.label, "small", "label", "nw"))
        if isinstance(output, Bit):
            r = round(0.45 * m.line)
            cx = x + stub + r
            out.append(Oval(x + stub, y - r, x + stub + 2 * r, y + r))
            bottom = y - r - 1
            first = len(out)
            self.operand(
                out,
                cx - self.operand_width(output.address) / 2,
                bottom - m.line / 2,
                output.address,
            )
            self.nickname(
                out, output.address, cx, bottom - m.line, lo, cx + m.cell, self.output_nick_width()
            )
            address = out[first:]
            if icon:
                # CLICK draws the icon of an Out mode under the circle.
                size = self.icon_size(icon)
                self.icon(out, icon, x + stub + r - size / 2, y + r + 4 + size / 2)
            return address
        if isinstance(output, Word):
            bracket = round(0.5 * m.line)
            out.append(Line(x + stub, y - bracket, x + stub, y + bracket))
            out.append(Line(x + stub, y - bracket, x + stub + 3, y - bracket))
            out.append(Line(x + stub, y + bracket, x + stub + 3, y + bracket))
            first = len(out)
            end = self.operand(out, x + stub + 3, y, output.address) + 2
            address = out[first:]
            out.append(Line(end + 2, y - bracket, end + 2, y + bracket))
            out.append(Line(end + 2, y - bracket, end - 1, y - bracket))
            out.append(Line(end + 2, y + bracket, end - 1, y + bracket))
            # CLICK puts the nickname of a word output above its bracket, as on a Search's Result.
            cx = (x + stub + end + 2) / 2
            first = len(out)
            self.nickname(
                out, output.address, cx, y - bracket - 1, lo, cx + m.cell, self.output_nick_width()
            )
            return address + out[first:]
        return []

    def pattern_width(self, line: Pattern) -> float:
        m = self.m
        steps_w = max([m.width(s, "small") for s in line.steps] + [m.width(line.heading, "small")])
        outputs = max((len(r) for r in line.rows), default=0)
        cut = m.width("…", "small") if line.cut else 0
        return m.width("Step  ", "small") + steps_w + m.line + outputs * (m.badge + 4) + cut

    def pattern(self, out: list[Shape], line: Pattern, x: float, y: float) -> None:
        """Draw a Drum's steps: the step number, its event or duration, and a square per output."""
        m = self.m
        lh = m.height("small")
        step_w = m.width("Step  ", "small")
        steps_w = max([m.width(s, "small") for s in line.steps] + [m.width(line.heading, "small")])
        grid_x = x + step_w + steps_w + m.line
        out.append(Text(x, y, "Step", "small", "label", "nw"))
        out.append(Text(x + step_w, y, line.heading, "small", "label", "nw"))
        outputs = max((len(r) for r in line.rows), default=0)
        for k in range(outputs):
            out.append(
                Text(grid_x + k * (m.badge + 4) + m.badge / 2, y, str(k + 1), "small", "label", "n")
            )
        for i, step in enumerate(line.steps):
            sy = y + (i + 1) * lh
            out.append(Text(x, sy, str(i + 1), "small", "ink", "nw"))
            out.append(Text(x + step_w, sy, step, "small", "ink", "nw"))
            row = line.rows[i] if i < len(line.rows) else ()
            if line.cut:
                # The box is too narrow for every output's square
                out.append(Text(grid_x + outputs * (m.badge + 4), sy, "…", "small", "ink", "nw"))
            for k, on in enumerate(row):
                sx = grid_x + k * (m.badge + 4)
                top = sy + (lh - m.badge) / 2
                out.append(
                    Rect(
                        sx,
                        top,
                        sx + m.badge,
                        top + m.badge,
                        outline="ink",
                        fill="ink" if on else "",
                    )
                )


def _kind(token: Any) -> str:
    if isinstance(token, Coil):
        return "coil"
    if isinstance(token, OutVariant) and token.kind == "toggle":
        return "toggle"
    for cls, name in (
        (End, "end"),
        (Return, "return"),
        (Next, "next"),
        (Break, "break"),
        (Continue, "continue"),
        (Call, "call"),
    ):
        if isinstance(token, cls):
            return name
    return "box"


def _has_instruction(rung: Rung) -> bool:
    return any(not isinstance(t, str) or t == "NOP" for t in rung.instructions)


# ---------------------------------------------------------------- public helpers


def used_columns(rung: Rung) -> int:
    """Return the number of condition columns that Print Preview shows: up to the last that holds more than a wire."""
    used = 0
    for row in rung.conditions:
        for c, token in enumerate(row):
            if not (isinstance(token, str) and token in ("-", "")):
                used = max(used, c + 1)
    return used


def is_box(token: object) -> bool:
    """Return True if the instruction *token* draws as a box.

    These are not boxes: a coil, Out (Toggle), End, Return, Next, Break, Continue and Call. Every other
    instruction is a box, such as a Timer or a Copy.
    """
    return not isinstance(token, str) and _kind(token) == "box"


def has_box(rung: Rung) -> bool:
    """Return True if the output column of *rung* holds an instruction box (`is_box`)."""
    return any(is_box(token) for token in rung.instructions)


def comment_runs(comment: str | None) -> list[list[tuple[str, bool]]]:
    """Return each line of *comment* as runs of ``(text, bold)``. ``**`` starts and ends bold text."""
    if not comment:
        return []
    lines = []
    for raw in comment.split("\n"):
        runs: list[tuple[str, bool]] = []
        for i, part in enumerate(raw.split("**")):
            if part:
                runs.append((part, i % 2 == 1))
        lines.append(runs or [("", False)])
    return lines


def text_box(shape: Text, m: Metrics) -> tuple[float, float, float, float]:
    """Return the box that *shape* covers, from its anchor and its measured size."""
    w = m.width(shape.text, shape.font)
    h = m.height(shape.font)
    # Tk's "center" holds an "e", so it is checked first.
    anchor = "" if shape.anchor == "center" else shape.anchor
    if "w" in anchor:
        x1 = shape.x
    elif "e" in anchor:
        x1 = shape.x - w
    else:
        x1 = shape.x - w / 2
    if anchor.startswith("n"):
        y1 = shape.y
    elif anchor.startswith("s"):
        y1 = shape.y - h
    else:
        y1 = shape.y - h / 2
    return x1, y1, x1 + w, y1 + h


def bbox(shapes: Iterable[Shape], m: Metrics) -> tuple[float, float, float, float]:
    """Return the box (x1, y1, x2, y2) that *shapes* cover."""
    xs: list[float] = []
    ys: list[float] = []
    for s in shapes:
        if isinstance(s, Text):
            x1, y1, x2, y2 = text_box(s, m)
            xs += [x1, x2]
            ys += [y1, y2]
        elif isinstance(s, Poly):
            xs += list(s.points[0::2])
            ys += list(s.points[1::2])
        else:
            xs += [s.x1, s.x2]
            ys += [s.y1, s.y2]
    if not xs:
        return 0, 0, 0, 0
    return min(xs), min(ys), max(xs), max(ys)


def lay_out_rung(
    rung: Rung,
    metrics: Metrics,
    *,
    nicknames: Mapping[str, str] | None = None,
    marks: CellMarks | None = None,
    columns: Sequence[float] | None = None,
    box_max: float | None = None,
    live: RungLive | None = None,
) -> RungDrawing:
    """Return the shapes of *rung*, drawn as CLICK's Print Preview draws it.

    *nicknames* maps an address to its nickname. *marks* names the cells, instruction rows and box values
    that changed.
    *columns* holds the width of each condition column, from ``column_widths``. Without it, the rung draws
    the columns that it uses, each ``metrics.cell`` wide. *box_max* is how wide a box may be, with its
    input labels and its outputs. A box wider than that stacks its fields and wraps its text. Without it, a
    box is as wide as CLICK draws it. *live* adds what a scan did: a colour behind each contact and
    instruction that passed power or did not, and the values that they read.
    """
    return _Layout(rung, metrics, nicknames or {}, marks, columns, box_max, live).run()


def column_widths(
    rungs: Iterable[tuple[Rung, Mapping[str, str]]], metrics: Metrics, live: RungLive | None = None
) -> list[float]:
    """Return how wide each condition column must be for every rung of *rungs* to fit in it.

    *rungs* holds each rung with the nicknames that it draws. Each column is as wide as the widest
    thing in it: a nickname line, an address with its badge, or a compare contact. A column that
    holds only wires gets a small width. The table ends at the last column that a rung uses. With
    *live*, the state of the one rung in *rungs*, the columns have room for its values.
    """
    widths: list[float] = []
    for rung, nicknames in rungs:
        layout = _Layout(rung, metrics, nicknames, None, live=live)
        used = used_columns(rung)
        widths += [layout.wire_width()] * (used - len(widths))
        for r, row in enumerate(rung.conditions):
            for c, token in enumerate(row[:used]):
                layout._now = layout.live.cells.get((r, c), CellLive(None)).values
                widths[c] = max(widths[c], layout.need(token))
    return widths


__all__ = [
    "FONTS",
    "OUT_MODE_ICONS",
    "Arc",
    "CellLive",
    "CellMarks",
    "Line",
    "Metrics",
    "Oval",
    "Poly",
    "Rect",
    "RungDrawing",
    "RungLive",
    "Shape",
    "Text",
    "badge_letter",
    "bbox",
    "column_widths",
    "comment_runs",
    "is_address",
    "is_box",
    "lay_out_rung",
    "used_columns",
]
