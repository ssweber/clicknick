"""What the strip on CLICK's ladder grid says during Review Changes, and where it goes.

At each step of Review Changes that the user does in CLICK, a strip of one line on the
connected CLICK window's ladder grid names the step, the rungs and what to do. Its buttons do
what the card's Load rungs and Next do. The user then need not look back at ClickNick between
the keys. ``views/click_strip.py`` draws the strip.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from ..ladder.program import program_stem

# What a step does in CLICK
StepKind = Literal["replace", "add", "delete"]
# What the user does in ClickNick before CLICK: nothing, Load rungs (it asks about a comment
# that ClickNick could not read), or the card's Delete button (it asks the same)
First = Literal["", "load", "delete"]
# How the strip shows Load rungs: not at all, as the second button, or as the main button
Load = Literal["", "alt", "main"]

MAIN_PROGRAM = "Main Program"
_SEP = " · "
# A subroutine name longer than this is cut in the shortest texts
_SHORT_NAME = 12

# Where CLICK draws the parts of an empty ladder grid at 100% zoom, in pixels at 96 DPI, from
# the top-left corner of the grid's client area. These were measured on screenshots of CLICK
# 2.60, 3.71 and 4.00 at 100% display scaling. Each version drew the same grid. The user can
# zoom the ladder with Ctrl and the mouse wheel, and every part grows or shrinks with the zoom.
# CLICK 4.00 was also observed to widen the AF column to fit the text of the coils. So
# GridMeasure finds the parts in the grid's pixels, and these sizes count only where it cannot.
# The rung-number column, with the line at its right edge
NUMBER_COLUMN = 43
# The row of column letters, above the line under it
LETTER_ROW = 18
# The AF column with the double line at its left, counted from the right edge of the client area.
# No AF column is narrower.
AF_COLUMN = 121
# The gap that the strip leaves before the AF column
_AF_GAP = 4
# A text of the strip or the card marks a key as ⟦Ctrl+V⟧ and a rung number as ⟪19⟫. Each draws
# a key as a key, and a rung number as a box like the rung's number in CLICK's rung-number column.
KEY_OPEN, KEY_CLOSE = "⟦", "⟧"
RUNG_OPEN, RUNG_CLOSE = "⟪", "⟫"
# The strip starts this many pixels right of the rung-number column. GridMeasure finds the column's
# edge by reading the pixel just right of the rail, and the screen capture shows the strip, though it
# is a layered window. On that pixel, the strip would move the edge that it is placed by.
_NUMBER_GAP = 1

# A pixel is as dark as CLICK's lines when its blue, green and red add up to less than this
_DARK = 600
# The column of pixels down the corner cell above the rung numbers that GridMeasure reads, and
# the first row of it that counts
_CORNER_X = 3
_CORNER_TOP = 2
# CLICK draws the letter row 9 pixels high at 50% zoom, its smallest. A dark pixel higher up is
# not the line under the letter row.
_LOWEST_ROW = 6
# The band of rows where GridMeasure looks for the lines that run down the grid. It starts two
# letter rows below the top, clear of a strip that is taller than the letter row, and it is six
# letter rows high.
_BAND_START = 2
_BAND_ROWS = 6
# How many rows from the top of the grid GridMeasure reads, in pixels at 96 DPI. At 150% zoom,
# the band ends 218 rows down.
_READ_ROWS = 240
# How far down the corner cell must show for GridMeasure to read the letter row, in pixels at
# 96 DPI. The letter row was observed to be 27 pixels high at 150% zoom.
_CORNER_ROWS = 60
# GridMeasure reads a grid's pixels at the first call, and again at every fifth call
_EVERY = 5
# How many rows of the band GridMeasure reads, and the share of them where a column of pixels
# must be dark to count as a line
_SAMPLES = 16
_LINE_SHARE = 0.85
# A band of fewer rows shows too little to tell a line from a rung's contact
_FEWEST_ROWS = 4
# The widest gap between the two lines of the AF column's double line
_DOUBLE_GAP = 8
# How far the rung-number column's line may lie from where the height of the letter row puts
# it, as a share. The AF column's double line may lie up to this share nearer the right edge
# than in an empty grid, and any distance farther from it.
_TOLERANCE = 0.25
# GridMeasure forgets the grids that it has read once it has read this many
_REMEMBERED = 64


@dataclass(frozen=True)
class ClickStep:
    """A step of Review Changes that the user carries out in CLICK, for the strip."""

    # CLICK's name for the program, or the stem of its CSV where Review Changes does not know
    # CLICK's name
    program: str
    # Which step of the program this is, and how many steps the program has
    number: int
    total: int
    # CLICK's rungs to select, from the first to the last. For a step that adds rungs, both
    # are the new empty rung.
    first: int
    last: int
    kind: StepKind = "replace"
    # For a step that adds rungs: the rung to click before Insert, and whether the new rung
    # goes after it. None in a program with no rungs, where the user clicks rung 1's number.
    insert_at: int | None = None
    insert_after: bool = True
    first_in_clicknick: First = ""
    load: Load = ""
    # How many new rungs the step pastes. Load rungs reads "Load rung" for one.
    new: int = 0
    # Whether Next shows. It shows only while the card's Next is enabled.
    next: bool = True


@dataclass(frozen=True)
class StripButton:
    """A button at the right end of the strip."""

    label: str
    # What the button does: "load" or "next"
    command: str
    # True for the blue main button, False for the white one
    main: bool


NEXT = "Next ▸"


def load_label(count: int) -> str:
    """Return the label of the button that loads *count* new rungs onto the clipboard."""
    return "Load rung" if count == 1 else "Load rungs"


def strip_buttons(step: ClickStep) -> tuple[StripButton, ...]:
    """Return the buttons that the strip shows for *step*, from the left.

    Load rungs is the main button while the clipboard does not hold the step's new rungs.
    Next is the main button otherwise.
    """
    buttons = []
    if step.load:
        buttons.append(StripButton(load_label(step.new), "load", step.load == "main"))
    if step.next:
        buttons.append(StripButton(NEXT, "next", step.load != "main"))
    return tuple(buttons)


@dataclass(frozen=True)
class StripText:
    """What the strip can say, from the longest text to the shortest.

    *check* is the state of the Ctrl+C check that the strip marks, as the card does. It is empty
    until the check has a result, and when the strip asks the user to open the step's program
    first. The strip then shows no mark.
    """

    texts: tuple[str, ...]
    check: str


@dataclass(frozen=True)
class Room:
    """Where the strip can go on the screen, and how wide it can be at most."""

    x: int
    y: int
    width: int
    height: int


def click_program(name: str, known: str = "") -> str:
    """Return the name that the strip gives the program whose CSV in the folder is *name*.

    ``main.csv`` is the Main Program. *known* is CLICK's name for a subroutine, if Review
    Changes knows it. Otherwise the strip names the subroutine by its CSV's stem, such as
    ``Fill`` for ``subroutines/Fill.csv``.
    """
    if name.casefold() == "main.csv":
        return MAIN_PROGRAM
    return known or PurePosixPath(name).stem


def shows_program(title: str, program: str) -> bool:
    """Return whether CLICK's program window with the title *title* shows *program*.

    *program* is CLICK's name for the program or the stem of its CSV. ``program_save`` drops
    from the stem what Windows refuses in a file name, so the stem of *title* counts too.
    """
    title = title.strip()
    return program.casefold() in (title.casefold(), program_stem(title).casefold())


def step_window(titles: Sequence[str], program: str) -> int:
    """Return which of CLICK's open program windows the strip goes on, by its place in *titles*.

    *titles* are the titles of the program windows, the active one first. The strip goes on
    the window that shows *program*, whether it is active or not. A title that is *program*
    itself comes before a title whose stem is. If no window shows *program*, the strip goes
    on the active window and asks the user to open the program.
    """
    exact = [
        index
        for index, title in enumerate(titles)
        if title.strip().casefold() == program.casefold()
    ]
    shown = [index for index, title in enumerate(titles) if shows_program(title, program)]
    return next(iter(exact + shown), 0)


def _short(program: str) -> str:
    """Return a short name for *program*, for the shortest texts."""
    if program == MAIN_PROGRAM:
        return "Main"
    if len(program) > _SHORT_NAME:
        return f"{program[: _SHORT_NAME - 1]}…"
    return program


def key(name: str) -> str:
    """Return *name*, such as ``Ctrl+V``, marked to show as a key."""
    return f"{KEY_OPEN}{name}{KEY_CLOSE}"


def rung(number: int) -> str:
    """Return *number* marked to show as a box, like CLICK's rung number."""
    return f"{RUNG_OPEN}{number}{RUNG_CLOSE}"


def _boxes(step: ClickStep) -> str:
    """Return the step's rung numbers as boxes: ``⟪5⟫``, ``⟪5⟫⟪6⟫``, or ``⟪5⟫–⟪8⟫`` for more."""
    if step.first == step.last:
        return rung(step.first)
    if step.last == step.first + 1:
        return f"{rung(step.first)}{rung(step.last)}"
    return f"{rung(step.first)}–{rung(step.last)}"


def _key(step: ClickStep) -> str:
    """Return the key that does the step in CLICK."""
    return key("Delete" if step.kind == "delete" else "Ctrl+V")


def _select(step: ClickStep) -> str:
    """Say which rungs to select in CLICK, and for a step that adds rungs, where to insert.

    Each rung shows once. Select stands for the card's lines: a click on the rung's number,
    Shift+Down to the last rung, and Insert with Before Cursor or After Cursor.
    """
    select = f"Select {_boxes(step)}"
    if step.kind == "add" and step.insert_at is not None:
        where = "after" if step.insert_after else "before"
        return f"Insert {where} {rung(step.insert_at)}{_SEP}{select}"
    return select


def _join(*parts: str) -> str:
    return _SEP.join(part for part in parts if part)


def _action(step: ClickStep) -> tuple[str, str]:
    """Return what to do for *step*, in full and as a short key.

    A paste step names Ctrl+V only while the clipboard holds its rungs. Until then, the strip
    says what to select, and Load rungs is its main button. The key is then empty.
    """
    if step.first_in_clicknick == "delete":
        return "Click Delete… in ClickNick first", "Delete… in ClickNick"
    if step.kind != "delete" and step.load == "main":
        return _select(step), ""
    key = _key(step)
    return _join(_select(step), key), key


def _unique(texts: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(texts))


def strip_texts(step: ClickStep, *, check: str, result: str, shown: str) -> StripText:
    """Return what the strip says for *step*.

    The strip names the step and its program, then says what to do, with each rung once.
    *check* and *result* are the state of the Ctrl+C check and the short line that says what it
    found, with each box as its word alone. *result* is empty until the check has a result, and
    after a match. A message of ClickNick's never shows on the strip. *shown* is the title of
    the program window that CLICK shows. If it is another program, the strip asks the user to
    open the step's program first. The shorter texts drop the program's name, then the words,
    and keep the rungs and the key.
    """
    head = f"{step.number}/{step.total}"
    program = step.program
    short = _short(program)
    if not shows_program(shown, program):
        return StripText(
            _unique(
                [
                    f"{head}{_SEP}Open {program} first",
                    f"Open {program} first",
                    f"Open {short} first",
                ]
            ),
            "",
        )
    action, key = _action(step)
    boxes = _boxes(step)
    mark = check if check not in ("", "wait") else ""
    if mark == "match":
        action = _join(f"{boxes} match", key)
    elif mark and result:
        action, key = result, "see ClickNick"
    elif step.first_in_clicknick == "delete":
        action = _join(boxes, action)
    texts = [
        _join(head, program, action),
        _join(head, short, action),
        _join(head, action),
        _join(head, boxes, key),
        _join(boxes, key),
    ]
    return StripText(_unique(texts), mark)


@dataclass(frozen=True)
class GridParts:
    """Where the parts of a ladder grid lie that bound the strip, in pixels of its client area."""

    # The first column of pixels right of the rung-number column
    number: int
    # The height of the row of column letters. The line under it is the next row of pixels.
    letters: int
    # The left line of the AF column's double line, counted from the right edge
    af: int


def parts_at(scale: float) -> GridParts:
    """Return where the parts lie when CLICK draws the grid *scale* times its size at 100% zoom."""
    return GridParts(
        round(NUMBER_COLUMN * scale), round(LETTER_ROW * scale), round(AF_COLUMN * scale)
    )


@dataclass(frozen=True)
class Pixels:
    """A rectangle of pixels from the screen, *width* pixels wide and *height* high.

    *data* holds the rows from the top down. Each pixel is four bytes: blue, green, red and a
    byte that is not used.
    """

    width: int
    height: int
    data: bytes

    def dark(self, x: int, y: int) -> bool:
        """Return whether the pixel at *x*, *y* is as dark as CLICK's lines."""
        at = (y * self.width + x) * 4
        return self.data[at] + self.data[at + 1] + self.data[at + 2] < _DARK

    def dark_row(self, y: int) -> list[bool]:
        """Return which pixels of row *y* are as dark as CLICK's lines, from the left."""
        row = self.data[y * self.width * 4 : (y + 1) * self.width * 4]
        return [
            blue + green + red < _DARK
            for blue, green, red in zip(row[0::4], row[1::4], row[2::4], strict=True)
        ]

    def rows(self, first: int, end: int) -> Pixels:
        """Return the rows from *first* up to *end*, as pixels of their own."""
        end = max(first, min(end, self.height))
        return Pixels(
            self.width, end - first, self.data[first * self.width * 4 : end * self.width * 4]
        )


def letter_row(top: Pixels) -> int | None:
    """Return the height of the letter row, or None if *top* shows no line under it.

    *top* is the top of the grid's client area. The first dark pixel down the corner cell above
    the rung numbers is the line under the letter row.
    """
    if top.width <= _CORNER_X:
        return None
    line = next((y for y in range(_CORNER_TOP, top.height) if top.dark(_CORNER_X, y)), None)
    if line is None or line < _LOWEST_ROW:
        return None
    return line


def _lines(band: Pixels) -> list[tuple[int, int]]:
    """Return the lines that run down *band*, each as its first and last column of pixels."""
    count = min(band.height, _SAMPLES)
    rows = [band.dark_row(band.height * index // count) for index in range(count)]
    need = math.ceil(count * _LINE_SHARE)
    lines: list[tuple[int, int]] = []
    for x, column in enumerate(zip(*rows, strict=True)):
        if sum(column) < need:
            continue
        if lines and lines[-1][1] == x - 1:
            lines[-1] = (lines[-1][0], x)
        else:
            lines.append((x, x))
    return lines


def grid_edges(
    top: Pixels, letters: int, shows: Callable[[int, int], bool] | None = None
) -> tuple[int | None, int | None]:
    """Return where the rung-number column ends and where the AF column starts.

    *top* is the top of the grid's client area, across its full width. The letter row is
    *letters* pixels high. Return the first column of pixels right of the rung-number column,
    and the distance of the AF column's double line from the right edge. Each is None if *top*
    does not show it.

    GridMeasure looks for the lines that run down the grid in a band of rows below the letter
    row. A strip that is taller than the letter row ends above the band. The rung-number column
    ends at the left rail. Of the lines in the band, the one nearest to where the height of the
    letter row puts the rail counts. A selected rung was observed to draw a line just right of
    the rail. So where the letter row shows the edge of the corner cell beside the rail, that
    edge counts. The AF column starts at the rightmost double line that leaves the AF column at
    least about as wide as an empty one. CLICK 4.00 was observed to widen the AF column to fit
    the text of the coils. The cursor box, a selection and the rungs draw lines too, but
    elsewhere.

    *shows* returns whether the grid shows in a range of columns of *top*, given the first and
    the last column. A line in columns where another window lies over the grid does not count.
    """
    start = _BAND_START * letters + 2
    band = top.rows(start, min(top.height, start + _BAND_ROWS * letters))
    if band.height < _FEWEST_ROWS:
        return None, None

    def seen(first: int, last: int) -> bool:
        return shows is None or shows(first, last)

    guess = parts_at(letters / LETTER_ROW)
    lines = _lines(band)
    rail = min(lines, key=lambda line: abs(line[1] + 1 - guess.number), default=None)
    number = None
    if (
        rail is not None
        and abs(rail[1] + 1 - guess.number) <= guess.number * _TOLERANCE
        and seen(rail[0], rail[1] + 1)
    ):
        middle = letters // 2
        edge = next(
            (x for x in range(rail[1] + 1, rail[0] - 1, -1) if top.dark(x, middle)), rail[1]
        )
        number = edge + 1
    af = None
    for line, after in reversed(list(zip(lines, lines[1:], strict=False))):
        distance = band.width - line[0]
        if after[0] - line[1] > _DOUBLE_GAP or distance < guess.af * (1 - _TOLERANCE):
            continue
        if number is not None and line[0] <= number:
            break
        if seen(line[0], after[1]):
            af = distance
        break
    return number, af


def grid_parts(top: Pixels, letters: int) -> GridParts | None:
    """Return where the parts of a ladder grid lie, or None if *top* does not show them all.

    ``grid_edges`` says what *top* and *letters* are.
    """
    number, af = grid_edges(top, letters)
    if number is None or af is None:
        return None
    return GridParts(number, letters, af)


@dataclass
class _Seen:
    """What GridMeasure knows of one grid."""

    width: int
    # What ``GridMeasure.parts`` returned last
    parts: GridParts
    # The calls since GridMeasure last read the grid's pixels
    calls: int = 0
    # The last measure that two reads in a row agreed on
    kept: GridParts | None = None
    # The measure from the last read, if the read before it did not agree
    pending: GridParts | None = None


class GridMeasure:
    """Finds where the parts of CLICK's ladder grids lie, in their pixels on the screen.

    *capture* returns the pixels of a rectangle of the screen as ``Pixels.data``, given its
    left, top, width and height, or None. It must send CLICK no message. A capture waits for
    the screen to be drawn. That took about 17 ms on a 60 Hz display, whatever the size of the
    rectangle. So GridMeasure reads all that it needs in one capture, and it reads a grid's
    pixels only at the first call and at every *every*th call after.

    The height of the letter row in the corner cell tells the zoom. A read can catch CLICK
    halfway through drawing the grid. So GridMeasure keeps a measure only once two reads in a
    row agree on it. Until the next read agrees, GridMeasure returns the measure that it kept,
    and it reads again at the next call. The first read of a grid counts at once.
    """

    def __init__(
        self, capture: Callable[[int, int, int, int], bytes | None], *, every: int = _EVERY
    ) -> None:
        self._capture = capture
        self._every = every
        # What GridMeasure knows of each grid, by its window
        self._grids: dict[int, _Seen] = {}

    def parts(
        self,
        grid: int,
        edges: tuple[int, int, int, int],
        scale: float,
        shows: Callable[[int, int, int, int], bool],
    ) -> GridParts:
        """Return where the parts lie on the grid window *grid*.

        *edges* are the left, top, right and bottom of its client area on the screen. *scale*
        is the display's DPI over 96. *shows* returns whether the grid shows in a rectangle of
        the screen, given its left, top, right and bottom.

        GridMeasure reads only what CLICK's own pixels show. If another window lies over the
        corner cell, or GridMeasure cannot read the pixels, the parts that it returned last
        count. If another window lies over the rail or the AF column's double line, the
        measure that GridMeasure kept counts for that part, grown by the zoom. If it has kept
        none, the size at 100% zoom counts, grown by the zoom. If the pixels show no letter row,
        the parts that it returned last count. Before any read, those are the sizes at 100%
        zoom, grown by *scale*.
        """
        width = edges[2] - edges[0]
        seen = self._grids.get(grid)
        if seen is not None and seen.width == width and seen.calls + 1 < self._every:
            seen.calls += 1
            return seen.parts
        if seen is None:
            if len(self._grids) >= _REMEMBERED:
                self._grids.clear()
            seen = self._grids[grid] = _Seen(width, parts_at(scale))
        seen.width, seen.calls = width, 0
        found = self._read(edges, scale, shows, seen.kept)
        if found is None:
            return seen.parts
        if found == seen.kept:
            seen.pending = None
        elif found == seen.pending:
            seen.kept, seen.pending = found, None
        else:
            # Read again at the next call, but only once. Reads that keep disagreeing wait
            # for every *every*th call, as other reads do.
            if seen.pending is None:
                seen.calls = self._every - 1
            seen.pending = found
            if seen.kept is not None:
                found = seen.kept
        seen.parts = found
        return found

    def _read(
        self,
        edges: tuple[int, int, int, int],
        scale: float,
        shows: Callable[[int, int, int, int], bool],
        kept: GridParts | None,
    ) -> GridParts | None:
        """Return where the grid's pixels put its parts, or None if it cannot read them."""
        left, top, right, bottom = edges
        width = right - left
        high = min(bottom - top, round(_READ_ROWS * scale))
        corner = min(high, round(_CORNER_ROWS * scale))
        if width <= _CORNER_X or high <= 0:
            return None
        if not shows(left, top, left + 2 * _CORNER_X + 1, top + corner):
            return None
        data = self._capture(left, top, width, high)
        if data is None or len(data) < width * high * 4:
            return None
        pixels = Pixels(width, high, data)
        letters = letter_row(pixels)
        if letters is None:
            return None
        start = _BAND_START * letters + 2
        end = min(high, start + _BAND_ROWS * letters)
        number, af = grid_edges(
            pixels,
            letters,
            # The rows of the band, with a margin of two pixels on each side of a line's columns
            lambda first, last: shows(left + first - 2, top + start, left + last + 3, top + end),
        )
        if kept is None:
            base = parts_at(letters / LETTER_ROW)
        else:
            grown = letters / kept.letters
            base = GridParts(round(kept.number * grown), letters, round(kept.af * grown))
        return GridParts(
            base.number if number is None else number, letters, base.af if af is None else af
        )


def strip_room(left: int, top: int, right: int, parts: GridParts) -> Room | None:
    """Return where the strip can go on a ladder grid, or None if the grid has no room.

    *left*, *top* and *right* are the edges of the grid's client area on the screen. *parts*
    says where the grid's parts lie. The strip goes in the row of column letters, right of the
    rung-number column, and ends before the AF column.
    """
    x = left + parts.number + _NUMBER_GAP
    end = right - parts.af - _AF_GAP
    if end <= x:
        return None
    return Room(x, top, end - x, parts.letters)


def fit_text(texts: Sequence[str], width: int, measure: Callable[[str], int]) -> str | None:
    """Return the first of *texts* that *measure* finds no wider than *width*, or None."""
    return next((text for text in texts if measure(text) <= width), None)
