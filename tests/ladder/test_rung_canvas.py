"""The rung painter on a hidden Tk root: every shape becomes a Canvas item, and 600 rungs paint quickly."""

from __future__ import annotations

import time
import tkinter as tk

from clicknick.ladder.drawing import CellMarks, lay_out_rung
from clicknick.widgets.rung_canvas import COLORS, FontSet, paint

from .drawing_samples import MIX, one_rung, read_rungs


def test_paint_makes_one_canvas_item_per_shape(tk_root):
    fonts = FontSet(tk_root)
    canvas = tk.Canvas(tk_root, width=800, height=400)
    try:
        drawing = lay_out_rung(
            one_rung("out(Y001)", "X001", "DS1>=5"), fonts.metrics(), nicknames={"X001": "Run"}
        )
        paint(canvas, drawing, fonts, 10, 20, tags=("rung",))
        assert len(canvas.find_withtag("rung")) == len(drawing.shapes)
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
