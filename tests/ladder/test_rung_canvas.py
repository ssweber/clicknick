"""The rung painter on a hidden Tk root: every shape becomes a Canvas item, and 600 rungs paint quickly."""

from __future__ import annotations

import time
import tkinter as tk

from clicknick.ladder.drawing import Arc, CellMarks, Line, Poly, lay_out_rung
from clicknick.widgets.rung_canvas import COLORS, FontSet, arc_pixels, line_ends, paint

from .drawing_samples import MIX, one_rung, read_rungs


def _items(shape) -> int:
    """Return how many Canvas items *shape* paints as: a 1 px arc paints a rectangle per run."""
    if isinstance(shape, Arc) and shape.width == 1:
        return len(arc_pixels(shape))
    return 1


def test_paint_makes_the_canvas_items_of_each_shape(tk_root):
    fonts = FontSet(tk_root)
    canvas = tk.Canvas(tk_root, width=800, height=400)
    try:
        drawing = lay_out_rung(
            one_rung("out(Y001)", "X001", "DS1>=5"), fonts.metrics(), nicknames={"X001": "Run"}
        )
        paint(canvas, drawing, fonts, 10, 20, tags=("rung",))
        assert len(canvas.find_withtag("rung")) == sum(_items(s) for s in drawing.shapes)
        texts = {
            canvas.itemcget(i, "text")
            for i in canvas.find_withtag("rung")
            if canvas.type(i) == "text"
        }
        assert {"X001", "Run", "DS1", "5", "OUT", "Y001"} <= texts
    finally:
        canvas.destroy()


def test_paint_maps_the_role_colours(tk_root):
    fonts = FontSet(tk_root)
    canvas = tk.Canvas(tk_root)
    try:
        rung = one_rung("out(Y001)", "X001")
        paint(
            canvas,
            lay_out_rung(rung, fonts.metrics(), marks=CellMarks("new", frozenset({(0, 0)}))),
            fonts,
        )
        fills = {
            canvas.itemcget(i, "fill") for i in canvas.find_all() if canvas.type(i) == "rectangle"
        }
        assert COLORS["mark.new"] in fills
    finally:
        canvas.destroy()


def test_600_rungs_lay_out_and_paint_in_time(tk_root):
    """APPROACH.md's bench made 600 rungs in 460 ms. Allow a slow test machine several times that."""
    rungs = read_rungs(MIX) * 120
    fonts = FontSet(tk_root)
    canvas = tk.Canvas(tk_root, width=1200, height=800)
    try:
        start = time.perf_counter()
        metrics = fonts.metrics()
        y = 0.0
        for rung in rungs:
            drawing = lay_out_rung(rung, metrics)
            paint(canvas, drawing, fonts, 0, y)
            y += drawing.height
        elapsed = time.perf_counter() - start
        assert len(rungs) == 600
        assert canvas.find_all()
        assert elapsed < 5.0, f"600 rungs took {elapsed:.2f} s"
    finally:
        canvas.destroy()


def test_a_wire_reaches_the_pixel_at_its_far_end():
    # Windows leaves out the last pixel a line reaches. A wire drawn either way runs from its
    # lower end to one pixel past its higher end, so it inks both ends.
    assert line_ends(Line(10, 5, 20, 5)) == (10, 5, 21, 5)
    assert line_ends(Line(20, 5, 10, 5)) == (10, 5, 21, 5)
    assert line_ends(Line(10, 5, 10, 30)) == (10, 5, 10, 31)
    assert line_ends(Line(10, 30, 10, 5)) == (10, 5, 10, 31)


def test_a_contact_bar_reaches_its_bottom_pixel():
    # The bars of a contact reach as far below the wire as above it
    assert line_ends(Line(96, 70, 96, 88, width=2)) == (96, 70, 96, 89)


def test_a_slanted_line_goes_on_one_pixel_in_its_own_direction():
    assert line_ends(Line(0, 10, 10, 0)) == (0, 10, 11, -1)
    assert line_ends(Line(0, 0, 4, 2)) == (0, 0, 5, 2.5)


def test_a_triangle_is_outlined_in_its_fill_colour(tk_root):
    fonts = FontSet(tk_root)
    canvas = tk.Canvas(tk_root)
    try:
        drawing = lay_out_rung(one_rung("out(Y001)", "X001"), fonts.metrics())
        drawing.shapes[:] = [Poly((10, 10, 16, 10, 13, 17), fill="ink")]
        paint(canvas, drawing, fonts)
        (item,) = canvas.find_all()
        assert canvas.itemcget(item, "outline") == canvas.itemcget(item, "fill")
    finally:
        canvas.destroy()


def _pixels(runs):
    return {(x, y) for x, top, bottom in runs for y in range(top, bottom)}


def test_the_two_halves_of_a_coil_are_mirror_images():
    left = _pixels(arc_pixels(Arc(616, 68, 626, 90, 110, 140)))
    right = _pixels(arc_pixels(Arc(661, 68, 671, 90, -70, 140)))
    # Each half is drawn about its own centre: x 621 on the left and 666 on the right
    assert {(621 - x, y) for x, y in left} == {(x - 666, y) for x, y in right}
    # The top and bottom of each half mirror about the wire at y 79
    assert {(x, 79 - y) for x, y in left} == {(x, y - 79) for x, y in left}


def test_a_coil_half_meets_the_wire_and_has_no_gaps():
    pixels = _pixels(arc_pixels(Arc(616, 68, 626, 90, 110, 140)))
    assert (616, 79) in pixels
    for y in range(min(y for _, y in pixels), max(y for _, y in pixels) + 1):
        assert any(py == y for _, py in pixels), f"no pixel on row {y}"
