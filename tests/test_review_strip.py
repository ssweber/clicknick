"""The strip that Review Changes shows on CLICK's ladder grid: its text, its place and its window."""

from __future__ import annotations

import struct
import zlib
from dataclasses import replace
from pathlib import Path

import pytest

from clicknick.detection import ladder_grid
from clicknick.detection.ladder_grid import Cover, LadderGrid, cover
from clicknick.services.review_strip import (
    AF_COLUMN,
    LETTER_ROW,
    NUMBER_COLUMN,
    ClickStep,
    GridMeasure,
    GridParts,
    Pixels,
    Room,
    click_program,
    fit_text,
    grid_edges,
    grid_parts,
    letter_row,
    parts_at,
    shows_program,
    step_window,
    strip_buttons,
    strip_room,
    strip_texts,
)
from clicknick.views.click_strip import ClickStrip
from clicknick.views.review_step_card import StepCard, plain

MAIN = ClickStep("Main Program", 2, 5, 5, 8)


def _texts(step: ClickStep = MAIN, *, check: str = "wait", result: str = "", shown: str = ""):
    """Return what the strip says, with each rung number's box as the number in brackets."""
    said = strip_texts(step, check=check, result=result, shown=shown or step.program)
    return replace(said, texts=tuple(plain(text) for text in said.texts))


# ---------------------------------------------------------------------------
# The text
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "program"),
    [
        ("main.csv", "Main Program"),
        ("Main.CSV", "Main Program"),
        ("subroutines/Fill Tank.csv", "Fill Tank"),
        ("other.csv", "other"),
    ],
)
def test_the_program_has_its_name_in_click(name: str, program: str) -> None:
    assert click_program(name) == program


def test_a_subroutine_has_its_name_in_click_where_review_changes_knows_it() -> None:
    assert click_program("subroutines/Fill Tank.csv", "Fill: Tank?") == "Fill: Tank?"
    assert click_program("main.csv", "Main") == "Main Program"


def test_the_window_title_names_the_program_in_any_case() -> None:
    assert shows_program("Main Program", "Main Program")
    assert shows_program("main program ", "Main Program")
    assert not shows_program("Fill", "Main Program")


def test_a_title_that_a_file_name_cannot_hold_shows_the_program_of_its_csv() -> None:
    """``program_save`` names the CSV of the subroutine "Fill: Tank?" ``Fill Tank.csv``."""
    assert shows_program("Fill: Tank?", "Fill Tank")
    assert shows_program("Fill: Tank?", "Fill: Tank?")
    assert not shows_program("Fill: Tank?", "Fill")


def test_the_strip_goes_on_the_window_of_the_steps_program_active_or_not() -> None:
    assert step_window(["Main Program", "Fill"], "Fill") == 1
    assert step_window(["Fill", "Main Program"], "Fill") == 0
    assert step_window(["Main Program", "Fill"], "Drain") == 0  # The strip asks to open Drain


def test_a_title_that_is_the_program_comes_before_a_title_whose_stem_is() -> None:
    assert step_window(["Main Program", "Fill?", "Fill"], "Fill") == 2
    assert step_window(["Main Program", "Fill?"], "Fill") == 1


def test_a_step_that_replaces_rungs_says_to_select_them_and_paste() -> None:
    said = _texts()

    assert said.check == ""
    assert said.texts == (
        "2/5 · Main Program · Select [5]–[8] · [Ctrl+V]",
        "2/5 · Main · Select [5]–[8] · [Ctrl+V]",
        "2/5 · Select [5]–[8] · [Ctrl+V]",
        "2/5 · [5]–[8] · [Ctrl+V]",
        "[5]–[8] · [Ctrl+V]",
    )


@pytest.mark.parametrize(
    ("first", "last", "boxes"),
    [(3, 3, "[3]"), (15, 16, "[15][16]"), (5, 8, "[5]–[8]")],
)
def test_the_strip_names_each_rung_once(first: int, last: int, boxes: str) -> None:
    said = _texts(ClickStep("Main Program", 1, 1, first, last))

    assert said.texts[0] == f"1/1 · Main Program · Select {boxes} · [Ctrl+V]"


@pytest.mark.parametrize(
    ("insert_at", "after", "select"),
    [
        (9, True, "Insert after [9] · Select [10]"),
        (10, False, "Insert before [10] · Select [10]"),
        (None, True, "Select [10]"),  # A program with no rungs has one empty rung
    ],
)
def test_a_step_that_adds_rungs_says_where_to_insert_the_empty_rung(
    insert_at: int | None, after: bool, select: str
) -> None:
    step = ClickStep(
        "Main Program", 2, 3, 10, 10, kind="add", insert_at=insert_at, insert_after=after
    )

    assert _texts(step).texts[0] == f"2/3 · Main Program · {select} · [Ctrl+V]"


def test_a_step_that_deletes_rungs_ends_with_the_delete() -> None:
    said = _texts(ClickStep("Main Program", 3, 3, 14, 16, kind="delete"))

    assert said.texts[0] == "3/3 · Main Program · Select [14]–[16] · [Delete]"
    assert said.texts[-1] == "[14]–[16] · [Delete]"


def test_a_paste_step_names_ctrl_v_only_while_its_rungs_are_loaded() -> None:
    loaded = _texts(ClickStep("Main Program", 2, 5, 5, 8, load="alt"))
    not_loaded = _texts(ClickStep("Main Program", 2, 5, 5, 8, load="main"))

    assert loaded.texts[0] == "2/5 · Main Program · Select [5]–[8] · [Ctrl+V]"
    assert not_loaded.texts[0] == "2/5 · Main Program · Select [5]–[8]"
    assert not_loaded.texts[-1] == "[5]–[8]"


def test_a_load_that_asks_first_names_no_ctrl_v() -> None:
    step = ClickStep("Main Program", 2, 5, 5, 5, first_in_clicknick="load", load="main", new=1)

    assert not any("Ctrl+V" in text for text in _texts(step).texts)


def test_a_delete_that_asks_first_sends_the_user_to_clicknick() -> None:
    step = ClickStep("Main Program", 2, 5, 5, 8, kind="delete", first_in_clicknick="delete")

    said = _texts(step)

    assert said.texts[0] == "2/5 · Main Program · [5]–[8] · Click Delete… in ClickNick first"
    assert said.texts[-1] == "[5]–[8] · Delete… in ClickNick"


@pytest.mark.parametrize(("kind", "key"), [("replace", "[Ctrl+V]"), ("delete", "[Delete]")])
def test_a_match_says_what_to_press(kind: str, key: str) -> None:
    step = ClickStep("Main Program", 2, 5, 5, 8, kind=kind)  # type: ignore[arg-type]

    said = _texts(step, check="match")

    assert said.check == "match"
    assert said.texts[0] == f"2/5 · Main Program · [5]–[8] match · {key}"
    assert said.texts[-1] == f"[5]–[8] · {key}"


def test_a_copy_that_differs_shows_the_result_in_place_of_what_to_do() -> None:
    result = "You copied rungs 4 to 8: one rung too many. Select rungs 5 to 8."

    said = _texts(check="differs", result=result)

    assert said.check == "differs"
    assert said.texts == (
        f"2/5 · Main Program · {result}",
        f"2/5 · Main · {result}",
        f"2/5 · {result}",
        "2/5 · [5]–[8] · see ClickNick",
        "[5]–[8] · see ClickNick",
    )


@pytest.mark.parametrize("check", ["elsewhere", "pasted", "unknown"])
def test_a_result_to_read_in_clicknick_sends_the_user_there_when_it_does_not_fit(
    check: str,
) -> None:
    said = _texts(check=check, result="ClickNick cannot read this copy.")

    assert said.check == check
    assert said.texts[-1] == "[5]–[8] · see ClickNick"


def test_the_strip_marks_no_check_until_it_has_a_result() -> None:
    assert _texts(check="wait").check == ""


def test_another_program_in_click_asks_the_user_to_open_the_steps_program() -> None:
    said = _texts(check="match", shown="Fill")

    assert said.check == ""
    assert said.texts == (
        "2/5 · Open Main Program first",
        "Open Main Program first",
        "Open Main first",
    )


def test_a_long_subroutine_name_is_cut_in_the_shorter_texts() -> None:
    step = ClickStep("Fill_Tank_Sequence", 1, 1, 2, 2)

    said = _texts(step)

    assert said.texts[:2] == (
        "1/1 · Fill_Tank_Sequence · Select [2] · [Ctrl+V]",
        "1/1 · Fill_Tank_S… · Select [2] · [Ctrl+V]",
    )


@pytest.mark.parametrize(
    ("step", "buttons"),
    [
        (
            ClickStep("Main Program", 1, 1, 2, 2, load="alt"),
            [("Load rungs", False), ("Next ▸", True)],
        ),
        (
            ClickStep("Main Program", 1, 1, 2, 2, load="main"),
            [("Load rungs", True), ("Next ▸", False)],
        ),
        (ClickStep("Main Program", 1, 1, 2, 2, load="main", next=False), [("Load rungs", True)]),
        (
            ClickStep("Main Program", 1, 1, 2, 2, load="main", next=False, new=1),
            [("Load rung", True)],
        ),
        (ClickStep("Main Program", 1, 1, 2, 2, kind="delete"), [("Next ▸", True)]),
        (ClickStep("Main Program", 1, 1, 2, 2, kind="delete", next=False), []),
    ],
)
def test_load_rungs_is_the_main_button_only_while_the_clipboard_lacks_the_rungs(
    step: ClickStep, buttons: list[tuple[str, bool]]
) -> None:
    assert [(button.label, button.main) for button in strip_buttons(step)] == buttons


def test_the_first_text_that_fits_is_shown() -> None:
    texts = ("a long text", "short", "s")

    assert fit_text(texts, 20, lambda text: 4 * len(text)) == "short"
    assert fit_text(texts, 60, lambda text: 4 * len(text)) == "a long text"
    assert fit_text(texts, 3, lambda text: 4 * len(text)) is None


# ---------------------------------------------------------------------------
# The place
# ---------------------------------------------------------------------------


def test_the_strip_goes_in_the_row_of_column_letters_right_of_the_rung_numbers() -> None:
    room = strip_room(293, 232, 293 + 1148, parts_at(1.0))

    assert room == Room(
        293 + NUMBER_COLUMN + 1, 232, 1148 - NUMBER_COLUMN - 1 - AF_COLUMN - 4, LETTER_ROW
    )


def test_the_place_of_the_strip_grows_with_the_display_scale() -> None:
    room = strip_room(0, 0, 1000, parts_at(1.5))

    assert room is not None
    assert (room.x, room.height) == (round(NUMBER_COLUMN * 1.5) + 1, round(LETTER_ROW * 1.5))
    assert room.x + room.width == 1000 - round(AF_COLUMN * 1.5) - 4


def test_a_grid_too_narrow_for_the_strip_has_no_room() -> None:
    assert strip_room(0, 0, NUMBER_COLUMN + AF_COLUMN, parts_at(1.0)) is None


# ---------------------------------------------------------------------------
# The parts of the grid at each zoom
# ---------------------------------------------------------------------------

_WHITE = b"\xff\xff\xff\x00"
_LINE = b"\x40\x40\x40\x00"

# What CLICK 4.00 was observed to draw at 50%, 100% and 150% zoom on a grid 1148 pixels wide
AT_50 = GridParts(22, 9, 63)
AT_100 = GridParts(43, 18, 121)
AT_150 = GridParts(64, 27, 178)


def _draw(width: int, height: int, parts: GridParts, *, lines: bool = True) -> bytes:
    """Return the pixels of a ladder grid that CLICK draws with *parts*.

    The grid has the edge of the corner cell in the letter row, the line under the letter row, a
    rung every 2.5 letter rows, the cursor box on the first rung, and the lines that run down
    it: the rung-number column's right edge, the left rail and the AF column's double line. With
    *lines* False, the lines that run down the grid are missing, as if another window lay over
    them.
    """
    rung = parts.letters * 5 // 2
    border = parts.number * 3 // 4
    rail = (parts.number - 2, parts.number - 1)
    double = (width - parts.af, width - parts.af + 5)
    box_x = (parts.number + 1, parts.number + 2, parts.number + 3 * parts.letters)
    box_y = range(parts.letters + 4, parts.letters + 4 + rung)
    rows = []
    for y in range(height):
        below = y - parts.letters
        if below == 0 or (below > 0 and below % rung == rung // 2):
            rows.append(_LINE * width)
            continue
        row = bytearray(_WHITE * width)
        down: tuple[int, ...] = ()
        if below < 0:
            down += (parts.number - 1,)
        if below > 0 and lines:
            down += (border, *rail, *double)
        if y in box_y:
            down += box_x
        for x in down:
            row[x * 4 : x * 4 + 4] = _LINE
        rows.append(bytes(row))
    return b"".join(rows)


def _crop(screen: bytes, width: int, left: int, top: int, wide: int, high: int) -> bytes:
    """Return the pixels of a rectangle of *screen*, an image *width* pixels wide."""
    return b"".join(
        screen[((top + y) * width + left) * 4 : ((top + y) * width + left + wide) * 4]
        for y in range(high)
    )


class _Screen:
    """A screen that shows one ladder grid at its top-left corner, and counts its captures."""

    def __init__(self, parts: GridParts | None, *, width: int = 1148, height: int = 677) -> None:
        self.width, self.height = width, height
        self.pixels = None if parts is None else _draw(width, height, parts)
        self.captures: list[tuple[int, int, int, int]] = []

    def capture(self, left: int, top: int, width: int, height: int) -> bytes | None:
        self.captures.append((left, top, width, height))
        if self.pixels is None:
            return None
        return _crop(self.pixels, self.width, left, top, width, height)


def _parts(
    measure: GridMeasure, *, width: int = 1148, scale: float = 1.0, shows: bool = True
) -> GridParts:
    """Return the parts that *measure* finds on a grid at the top-left corner of the screen."""
    return measure.parts(1, (0, 0, width, 677), scale, lambda *_edges: shows)


@pytest.mark.parametrize("parts", [AT_50, AT_100, AT_150])
def test_the_parts_of_the_grid_are_found_in_its_pixels_at_each_zoom(parts: GridParts) -> None:
    screen = _Screen(parts)

    assert _parts(GridMeasure(screen.capture)) == parts


def _corner(*pixels: bytes) -> Pixels:
    """Return the top of a grid four pixels wide, with *pixels* down it from the top."""
    return Pixels(4, len(pixels), b"".join(pixel * 4 for pixel in pixels))


def test_the_letter_row_is_the_first_dark_pixel_down_the_corner_cell() -> None:
    assert letter_row(_corner(*[_WHITE] * 18, _LINE, *[_WHITE] * 11)) == 18


def test_a_corner_cell_with_no_line_or_a_line_too_high_shows_no_letter_row() -> None:
    assert letter_row(_corner(*[_WHITE] * 30)) is None
    # CLICK was observed to draw a dark patch there for a moment while it painted the grid
    assert letter_row(_corner(*[_WHITE] * 2, *[_LINE] * 5, *[_WHITE] * 23)) is None


def test_a_grid_with_no_lines_down_it_shows_no_parts() -> None:
    top = Pixels(1148, 240, _WHITE * 1148 * 240)

    assert grid_parts(top, 18) is None


def test_a_rail_far_from_where_the_letter_row_puts_it_does_not_count() -> None:
    # The lines of the grid at 150% under a letter row as high as at 50%
    top = Pixels(1148, 100, _draw(1148, 100, AT_150))

    number, _af = grid_edges(top, 9)

    assert number is None


def test_an_af_column_narrower_than_an_empty_one_does_not_count() -> None:
    # The double line of the grid at 50% beside the letter row of the grid at 150%
    top = Pixels(1148, 240, _draw(1148, 240, GridParts(64, 27, 63)))

    assert grid_edges(top, 27) == (64, None)


# Captures of the top 240 rows of the ladder grid of CLICK 4.00, 1148 pixels wide, in a project
# that a test script made. In "branch" and "selected", rung 1 has two contacts and a branch to
# four coils. Its vertical line runs down the band of rows that GridMeasure reads. In
# "selected", rung 1 is selected. CLICK widened the AF column to fit the coils' text.
_CAPTURES = Path(__file__).parent / "fixtures" / "ladder_grid"


def _read_png(path: Path) -> Pixels:
    """Return the pixels of a PNG that ``devtools`` wrote: RGB, one IDAT chunk, filter 0."""
    data = path.read_bytes()
    at, packed, width, height = 8, b"", 0, 0
    while at < len(data):
        (size,) = struct.unpack(">I", data[at : at + 4])
        kind, body = data[at + 4 : at + 8], data[at + 8 : at + 8 + size]
        if kind == b"IHDR":
            width, height = struct.unpack(">II", body[:8])
        elif kind == b"IDAT":
            packed += body
        at += 12 + size
    raw = zlib.decompress(packed)
    out = bytearray(width * height * 4)
    for y in range(height):
        row = raw[y * (width * 3 + 1) + 1 : (y + 1) * (width * 3 + 1)]
        start, end = y * width * 4, (y + 1) * width * 4
        # Blue, green, red, as a screen capture holds them
        out[start:end:4], out[start + 1 : end : 4], out[start + 2 : end : 4] = (
            row[2::3],
            row[1::3],
            row[0::3],
        )
    return Pixels(width, height, bytes(out))


@pytest.mark.parametrize(
    ("capture", "parts"),
    [
        ("empty-50", AT_50),
        ("empty-100", AT_100),
        ("empty-150", AT_150),
        ("branch-100", GridParts(43, 18, 190)),
        ("selected-50", GridParts(22, 9, 103)),
        ("selected-100", GridParts(43, 18, 190)),
        ("selected-150", GridParts(64, 27, 277)),
    ],
)
def test_the_parts_are_found_in_a_capture_of_click(capture: str, parts: GridParts) -> None:
    top = _read_png(_CAPTURES / f"{capture}.png")

    assert letter_row(top) == parts.letters
    assert grid_parts(top, parts.letters) == parts
    measure = GridMeasure(lambda left, x, width, height: top.data, every=1)
    assert measure.parts(1, (0, 0, top.width, 677), 1.0, lambda *_edges: True) == parts


def test_with_no_pixels_the_parts_at_100_percent_zoom_count_grown_by_the_display_scale() -> None:
    measure = GridMeasure(lambda left, top, width, height: None)

    assert _parts(measure, scale=1.5) == parts_at(1.5)


def test_with_no_lines_the_parts_at_100_percent_zoom_count_grown_by_the_letter_row() -> None:
    screen = _Screen(None)
    screen.pixels = _draw(1148, 677, AT_150, lines=False)

    assert _parts(GridMeasure(screen.capture)) == parts_at(27 / LETTER_ROW)


def test_the_measure_reads_the_pixels_at_one_call_in_five() -> None:
    screen = _Screen(AT_100)
    measure = GridMeasure(screen.capture)

    for _ in range(6):
        assert _parts(measure) == AT_100
    # One capture reads the corner cell and the band below the letter row. The second read
    # agrees with the first.
    assert screen.captures == [(0, 0, 1148, 240)] * 2

    screen.pixels = _draw(1148, 677, AT_150)

    # The zoom counts once the next read agrees, at the next call
    assert _parts(measure) == AT_100
    assert _parts(measure) == AT_150
    assert len(screen.captures) == 4


def test_a_read_that_the_next_read_does_not_agree_with_does_not_count() -> None:
    screen = _Screen(AT_100)
    measure = GridMeasure(screen.capture, every=1)
    _parts(measure)
    _parts(measure)

    # A read that catches the grid halfway through being drawn
    screen.pixels = _draw(1148, 677, GridParts(33, 18, 121))
    assert _parts(measure) == AT_100
    screen.pixels = _draw(1148, 677, AT_100)
    assert _parts(measure) == AT_100
    screen.pixels = _draw(1148, 677, GridParts(33, 18, 121))
    assert _parts(measure) == AT_100


def test_the_measure_reads_the_pixels_at_once_when_the_grid_changes_width() -> None:
    screen = _Screen(AT_100)
    measure = GridMeasure(screen.capture)
    _parts(measure)
    screen.width, screen.pixels = 1000, _draw(1000, 677, AT_150)

    assert _parts(measure, width=1000) == AT_150
    assert [width for _left, _top, width, _height in screen.captures] == [1148, 1000]


def test_the_measure_reads_no_pixels_where_another_window_lies_over_the_corner_cell() -> None:
    screen = _Screen(AT_150)
    measure = GridMeasure(screen.capture, every=1)
    _parts(measure)
    screen.pixels = _draw(1148, 677, AT_50)

    # The parts that the grid showed last count
    assert _parts(measure, shows=False) == AT_150
    assert len(screen.captures) == 1


def _shows_left_of(x: int):
    """Return a *shows* for a window that lies over the grid right of *x* on the screen."""
    return lambda left, top, right, bottom: right <= x


def test_a_window_over_the_right_edge_of_the_grid_leaves_the_parts_that_show() -> None:
    screen = _Screen(AT_150)
    measure = GridMeasure(screen.capture, every=1)
    # Review Changes lies over the right 60 pixels of the grid
    shows = _shows_left_of(1148 - 60)

    assert measure.parts(1, (0, 0, 1148, 677), 1.0, shows) == AT_150
    assert measure.parts(1, (0, 0, 1148, 677), 1.0, shows) == AT_150


def test_a_window_over_the_af_column_leaves_the_kept_af_column_grown_by_the_zoom() -> None:
    # CLICK widened the AF column to fit the coils' text
    wide = GridParts(43, 18, 190)
    screen = _Screen(wide)
    measure = GridMeasure(screen.capture, every=1)
    _parts(measure)
    _parts(measure)
    screen.pixels = _draw(1148, 677, GridParts(64, 27, 285))
    shows = _shows_left_of(1148 - 300)

    assert measure.parts(1, (0, 0, 1148, 677), 1.0, shows) == wide
    assert measure.parts(1, (0, 0, 1148, 677), 1.0, shows) == GridParts(64, 27, 285)


def test_a_window_over_the_af_column_of_a_grid_not_read_before_leaves_the_size_at_the_zoom() -> (
    None
):
    screen = _Screen(GridParts(64, 27, 285))

    parts = GridMeasure(screen.capture).parts(1, (0, 0, 1148, 677), 1.0, _shows_left_of(800))

    assert parts == GridParts(64, 27, parts_at(27 / LETTER_ROW).af)


# ---------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------

CLICK = 0x1234
CARD = StepCard("Replace rungs 5 to 8 in CLICK", check="wait", click=MAIN)
SUB1 = StepCard("Replace rung 3 in CLICK", check="wait", click=ClickStep("sub1", 1, 1, 3, 3))


MAIN_GRID = 0x51
SUB_GRID = 0x52


class _Desktop:
    """A desktop with one CLICK window, whose ladder grids a test can move, add or cover."""

    def __init__(self) -> None:
        # The active program window comes first
        self.grids: list[LadderGrid] = [LadderGrid("Main Program", 300, 200, 1400, 900, MAIN_GRID)]
        # What lies over each grid, by its window. A grid that is not here shows.
        self.over: dict[int, Cover] = {}
        self.asked: list[int] = []
        # Where CLICK draws the parts of every grid, or None to show no pixels of the grids
        self.zoom: GridParts | None = None
        # The windows that each look for a cover was told to skip
        self.skipped: list[tuple[int, ...]] = []

    @property
    def grid(self) -> LadderGrid:
        return self.grids[0]

    @grid.setter
    def grid(self, grid: LadderGrid | None) -> None:
        self.grids = [] if grid is None else [grid]

    def find_grids(self, hwnd: int) -> list[LadderGrid]:
        self.asked.append(hwnd)
        return self.grids

    def find_cover(
        self, grid: int, left: int, top: int, right: int, bottom: int, *, skip=()
    ) -> Cover:
        self.skipped.append(tuple(skip))
        return self.over.get(grid, "")

    def capture(self, left: int, top: int, width: int, height: int) -> bytes | None:
        if self.zoom is None:
            return None
        grid = next(
            grid
            for grid in self.grids
            if grid.left <= left < grid.right and grid.top <= top < grid.bottom
        )
        wide = grid.right - grid.left
        pixels = _draw(wide, grid.bottom - grid.top, self.zoom)
        return _crop(pixels, wide, left - grid.left, top - grid.top, width, height)


# What the strips' buttons were pressed for
_make_pressed: list[str] = []


@pytest.fixture
def desktop() -> _Desktop:
    return _Desktop()


@pytest.fixture
def connected() -> list[int | None]:
    """The connected CLICK window, as a list that a test can change."""
    return [CLICK]


@pytest.fixture
def make_strip(tk_root, desktop: _Desktop, connected: list[int | None]):
    """Return a function that makes a strip on the fake desktop, as a Review window does."""
    made: list[ClickStrip] = []
    _make_pressed.clear()
    pressed = _make_pressed

    def _make() -> ClickStrip:
        strip = ClickStrip(
            tk_root,
            lambda: connected[0],
            on_press=pressed.append,
            find_grids=desktop.find_grids,
            find_cover=desktop.find_cover,
            capture=desktop.capture,
        )
        made.append(strip)
        return strip

    yield _make
    for strip in made:
        strip.close()


@pytest.fixture
def strip(make_strip) -> ClickStrip:
    return make_strip()


def test_the_strip_shows_the_longest_text_that_fits_on_the_connected_window(
    strip, desktop: _Desktop
) -> None:
    strip.show(CARD)

    assert strip.shown is not None
    check, text, place = strip.shown
    assert check == ""
    assert plain(text) == "2/5 · Main Program · Select [5]–[8] · [Ctrl+V]"
    assert (place.x, place.y) == (300 + NUMBER_COLUMN + 1, 200)
    assert desktop.asked == [CLICK]


def test_a_narrow_grid_shortens_the_strip_rather_than_cover_the_af_column(
    strip, desktop: _Desktop
) -> None:
    desktop.grid = LadderGrid(
        "Main Program", 300, 200, 300 + NUMBER_COLUMN + AF_COLUMN + 150, 900, MAIN_GRID
    )

    strip.show(CARD)

    assert strip.shown is not None
    _check, text, place = strip.shown
    assert plain(text) != "2/5 · Main Program · Select [5]–[8] · [Ctrl+V]"
    assert place.x + place.width <= desktop.grid.right - AF_COLUMN


def test_the_strip_follows_the_zoom_of_the_grid(strip, desktop: _Desktop) -> None:
    desktop.zoom = AT_100
    strip.show(CARD)
    assert strip.shown is not None
    assert strip.shown[2].x == 300 + AT_100.number + 1

    desktop.zoom = AT_150
    # The strip reads the grid's pixels at one tick in five
    for _ in range(5):
        strip.update()

    assert strip.shown is not None
    _check, _text, place = strip.shown
    assert (place.x, place.y, place.height) == (300 + AT_150.number + 1, 200, AT_150.letters)
    assert place.x + place.width <= desktop.grid.right - AT_150.af - 4


def test_at_a_small_zoom_the_strip_is_taller_than_the_letter_row(strip, desktop: _Desktop) -> None:
    desktop.zoom = AT_50

    strip.show(CARD)

    assert strip.shown is not None
    _check, _text, place = strip.shown
    assert (place.x, place.y) == (300 + AT_50.number + 1, 200)
    # The smallest font is taller than 7 pixels, the room inside the border
    assert place.height > AT_50.letters
    assert place.x + place.width <= desktop.grid.right - AT_50.af - 4


def test_the_strip_follows_the_grid(strip, desktop: _Desktop) -> None:
    strip.show(CARD)
    desktop.grid = LadderGrid("Main Program", 500, 260, 1600, 960, MAIN_GRID)

    strip.update()

    assert strip.shown is not None
    assert (strip.shown[2].x, strip.shown[2].y) == (500 + NUMBER_COLUMN + 1, 260)


def test_the_strip_goes_on_the_grid_of_the_steps_program_in_tiled_windows(
    strip, desktop: _Desktop
) -> None:
    """CLICK tiles two program windows. The user works in Main Program, the step is in sub1."""
    desktop.grids = [
        LadderGrid("Main Program", 301, 610, 1450, 918, MAIN_GRID),
        LadderGrid("sub1", 301, 263, 1450, 571, SUB_GRID),
    ]

    strip.show(SUB1)

    assert strip.shown is not None
    _check, text, place = strip.shown
    assert plain(text) == "1/1 · sub1 · Select [3] · [Ctrl+V]"
    assert (place.x, place.y) == (301 + NUMBER_COLUMN + 1, 263)

    strip.show(CARD)

    assert strip.shown is not None
    assert (strip.shown[2].x, strip.shown[2].y) == (301 + NUMBER_COLUMN + 1, 610)


def test_with_no_window_of_the_steps_program_the_strip_asks_on_the_active_grid(
    strip, desktop: _Desktop
) -> None:
    desktop.grids = [
        LadderGrid("sub1", 301, 263, 1450, 571, SUB_GRID),
        LadderGrid("sub2", 301, 610, 1450, 918, MAIN_GRID),
    ]

    strip.show(CARD)

    assert strip.shown is not None
    check, text, place = strip.shown
    assert (check, text) == ("", "2/5 · Open Main Program first")
    assert (place.x, place.y) == (301 + NUMBER_COLUMN + 1, 263)


def test_a_program_behind_a_maximised_program_window_is_asked_for_on_the_shown_grid(
    strip, desktop: _Desktop
) -> None:
    """Main Program fills CLICK's program area. sub1 is open behind it, with the same title."""
    desktop.grids = [
        LadderGrid("Main Program", 301, 263, 1450, 918, MAIN_GRID),
        LadderGrid("sub1", 301, 263, 1450, 918, SUB_GRID),
    ]
    desktop.over = {SUB_GRID: "click"}

    strip.show(SUB1)

    assert strip.shown is not None
    check, text, place = strip.shown
    assert (check, text) == ("", "1/1 · Open sub1 first")
    assert (place.x, place.y) == (301 + NUMBER_COLUMN + 1, 263)


def test_a_cascaded_window_over_the_steps_grid_makes_the_strip_ask_on_the_active_grid(
    strip, desktop: _Desktop
) -> None:
    desktop.grids = [
        LadderGrid("sub1", 330, 290, 1480, 600, SUB_GRID),
        LadderGrid("Main Program", 301, 263, 1450, 571, MAIN_GRID),
    ]
    desktop.over = {MAIN_GRID: "click"}

    strip.show(CARD)

    assert strip.shown is not None
    _check, text, place = strip.shown
    assert text == "2/5 · Open Main Program first"
    assert (place.x, place.y) == (330 + NUMBER_COLUMN + 1, 290)


def test_the_strip_hides_when_another_program_covers_the_grid_of_the_steps_program(
    strip, desktop: _Desktop
) -> None:
    desktop.grids = [
        LadderGrid("Main Program", 301, 610, 1450, 918, MAIN_GRID),
        LadderGrid("sub1", 301, 263, 1450, 571, SUB_GRID),
    ]
    desktop.over = {SUB_GRID: "other"}

    strip.show(SUB1)

    assert strip.shown is None


def test_the_strip_hides_when_a_window_of_click_covers_the_active_grid(
    strip, desktop: _Desktop
) -> None:
    desktop.over = {MAIN_GRID: "click"}  # A dialog of CLICK, for one

    strip.show(CARD)

    assert strip.shown is None


@pytest.mark.parametrize(("skip", "covered"), [((), "other"), ((77,), "")])
def test_the_buttons_of_the_strip_never_count_as_a_cover(monkeypatch, skip, covered) -> None:
    """Windows finds the window of the strip's buttons, because it takes clicks."""
    gui = ladder_grid.win32gui
    monkeypatch.setattr(gui, "GetAncestor", lambda hwnd, _flag: {MAIN_GRID: CLICK}.get(hwnd, hwnd))
    monkeypatch.setattr(gui, "WindowFromPoint", lambda point: 77 if point[0] > 500 else MAIN_GRID)
    monkeypatch.setattr(gui, "IsChild", lambda _parent, _child: False)

    assert cover(MAIN_GRID, 300, 200, 700, 220, skip=skip) == covered


@pytest.mark.parametrize("hide", ["no grid", "covered", "not connected"])
def test_the_strip_hides_when_it_has_no_place_to_show(
    strip, desktop: _Desktop, connected: list[int | None], hide: str
) -> None:
    strip.show(CARD)
    assert strip.shown is not None

    if hide == "no grid":
        desktop.grid = None  # CLICK is minimised, or shows no ladder grid
    elif hide == "covered":
        desktop.over = {MAIN_GRID: "other"}
    else:
        connected[0] = None
    strip.update()

    assert strip.shown is None
    assert not strip._top.winfo_viewable()


def test_the_strip_hides_when_the_card_has_no_step_for_click(strip) -> None:
    strip.show(CARD)

    strip.show(StepCard("Paste main.csv into CLICK"))

    assert strip.shown is None


def test_the_strip_hides_while_its_window_asks_a_question(strip) -> None:
    strip.show(CARD)

    strip.pause()
    strip.update()

    assert strip.shown is None

    strip.resume()

    assert strip.shown is None  # Until the next tick, so the window can change the step first
    strip.update()
    assert strip.shown is not None


def test_only_the_strip_of_the_window_that_the_user_works_in_shows(make_strip) -> None:
    first, second = make_strip(), make_strip()
    other = StepCard(
        "Replace rung 3 in CLICK", check="wait", click=ClickStep("Main Program", 1, 1, 3, 3)
    )

    first.show(CARD)
    second.show(other)

    assert first.shown is None
    assert second.shown is not None

    first.claim()

    assert first.shown is not None
    assert second.shown is None

    first.show(StepCard("Paste main.csv into CLICK"))

    assert second.shown is not None

    first.show(CARD)
    second.close()

    assert first.shown is not None


def test_the_strip_marks_a_match_as_the_card_does(strip) -> None:
    strip.show(StepCard("Replace rungs 5 to 8 in CLICK", check="match", click=MAIN))

    assert strip.shown is not None
    assert strip.shown[0] == "match"
    assert strip._mark.cget("text") == "✓"


def test_the_strip_lets_the_mouse_through_and_never_activates(strip) -> None:
    import win32con
    import win32gui

    strip.show(CARD)

    hwnd = int(strip._top.wm_frame(), 16)
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
    for flag in (
        win32con.WS_EX_TRANSPARENT,
        win32con.WS_EX_LAYERED,
        win32con.WS_EX_NOACTIVATE,
        # Above CLICK, even while CLICK is the active window
        win32con.WS_EX_TOPMOST,
    ):
        assert style & flag


def test_a_message_of_clicknicks_never_takes_the_place_of_the_step(strip) -> None:
    strip.show(
        StepCard(
            "Replace rungs 5 to 8 in CLICK",
            status="ClickNick could not read the clipboard.",
            check="wait",
            click=MAIN,
        )
    )

    assert strip.shown is not None
    assert plain(strip.shown[1]).startswith("2/5 · Main Program · Select [5]–[8]")


def test_the_buttons_take_clicks_and_never_activate(strip) -> None:
    import win32con
    import win32gui

    strip.show(CARD)

    assert [button.label for button in strip.buttons] == ["Next ▸"]
    assert strip._button_top is not None
    assert strip._button_top.winfo_viewable()
    style = win32gui.GetWindowLong(strip._button_hwnd, win32con.GWL_EXSTYLE)
    assert style & win32con.WS_EX_NOACTIVATE
    assert style & win32con.WS_EX_TOPMOST
    assert not style & win32con.WS_EX_TRANSPARENT


def test_a_look_for_a_cover_skips_the_buttons_of_the_strip(strip, desktop: _Desktop) -> None:
    strip.show(CARD)
    strip.update()

    assert desktop.skipped[-1] == (strip._button_hwnd,)


def test_a_press_does_only_what_a_shown_button_does(strip) -> None:
    strip.show(
        StepCard(
            "Replace rungs 5 to 8 in CLICK",
            click=ClickStep("Main Program", 2, 5, 5, 8, load="main", next=False),
        )
    )
    assert [(button.label, button.main) for button in strip.buttons] == [("Load rungs", True)]

    strip.press("next")
    strip.press("load")

    assert _make_pressed == ["load"]


def test_with_no_room_for_any_text_the_strip_still_shows_its_buttons(
    strip, desktop: _Desktop
) -> None:
    desktop.grid = LadderGrid(
        "Main Program", 300, 200, 300 + NUMBER_COLUMN + AF_COLUMN + 90, 900, MAIN_GRID
    )

    strip.show(CARD)

    assert strip.shown is not None
    assert strip.shown[1] == ""
    assert [button.label for button in strip.buttons] == ["Next ▸"]


def test_closing_removes_the_window_and_stops_following_the_grid(tk_root, strip) -> None:
    strip.show(CARD)
    top = strip._top
    timer = strip._timer
    assert timer in tk_root.tk.splitlist(tk_root.tk.call("after", "info"))

    buttons = strip._button_top
    assert buttons is not None

    strip.close()
    strip.close()

    assert strip.shown is None
    assert not top.winfo_exists()
    assert not buttons.winfo_exists()
    assert timer not in tk_root.tk.splitlist(tk_root.tk.call("after", "info"))
