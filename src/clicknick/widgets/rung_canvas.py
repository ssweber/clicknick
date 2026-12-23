"""Paint a laid-out rung on a Tk Canvas.

`ladder/drawing.py` turns a rung into shapes with role names. In this module, `FontSet.metrics()` measures
the Tk fonts for that layout, and `paint` turns each shape into a Canvas item.
"""

from __future__ import annotations

import math
import tkinter as tk
from collections.abc import Iterable
from tkinter import font as tkfont

from ..ladder.drawing import (
    FONTS,
    Arc,
    Line,
    Metrics,
    Oval,
    Poly,
    Rect,
    RungDrawing,
    Shape,
    Text,
)

FAMILY = "Segoe UI"

# Each font role: (size in points, weight)
FONT_SPECS = {
    "addr": (9, "normal"),
    "nick": (9, "normal"),
    "bold": (9, "bold"),
    "small": (7, "normal"),
    "badge": (6, "bold"),
    "comment": (9, "normal"),
    "comment_bold": (9, "bold"),
}

# The badge colours were read from CLICK 4.00 screenshots.
COLORS = {
    "ink": "#000000",
    "nick": "#1a1aff",
    "label": "#000000",
    "comment": "#000000",
    "icon": "#000000",
    "badge.B": "#2f4a46",
    "badge_text.B": "#86e0d4",
    "badge.I": "#5ccf5c",
    "badge_text.I": "#0d3b0d",
    "badge.D": "#1d5c26",
    "badge_text.D": "#9be29b",
    "badge.F": "#e070c8",
    "badge_text.F": "#4a0838",
    "badge.H": "#e86060",
    "badge_text.H": "#4a0505",
    "badge.T": "#f4f2a0",
    "badge_text.T": "#3a3a20",
    "badge.immediate": "#3a78d8",
    "badge_text.immediate": "#ffffff",
    # The word colours of Review Changes' panes: darker than a changed rung's background.
    "mark.goes": "#fdb8c0",
    "mark.new": "#acf2bd",
    # The Why popup: what passes power, and what does not
    "live.on": "#7ee08a",
    "live.off": "#ffc9c9",
}


class FontSet:
    """The Tk fonts of the drawing, one per role, with a cache of measured widths."""

    def __init__(self, root: tk.Misc, scale: float = 1.0) -> None:
        self.fonts: dict[str, tkfont.Font] = {}
        for role in FONTS:
            size, weight = FONT_SPECS[role]
            self.fonts[role] = tkfont.Font(
                root, family=FAMILY, size=max(5, round(size * scale)), weight=weight
            )
        # The painter passes Tk the font's name. Tk then skips the conversion of a Font object on every item.
        self.names = {role: f.name for role, f in self.fonts.items()}
        self.heights = {role: f.metrics("linespace") for role, f in self.fonts.items()}
        self._widths: dict[tuple[str, str], int] = {}

    def measure(self, text: str, role: str) -> int:
        key = (text, role)
        width = self._widths.get(key)
        if width is None:
            width = self._widths[key] = self.fonts[role].measure(text)
        return width

    def metrics(self) -> Metrics:
        return Metrics.from_fonts(self.measure, self.heights)


def line_ends(s: Line) -> tuple[float, float, float, float]:
    """Return the two ends of *s* to give Tk, so that its pixels reach both ends.

    Windows leaves out the last pixel of a line. A wire across or down that should meet another
    wire then stops one pixel short of it, and a corner has a gap. A contact's bars stop one pixel
    short at the bottom, so they reach further above the wire than below it. A line across or
    down runs from its lower end to one pixel past its higher end, whichever way the layout drew it.
    A slanted line goes on one more pixel past its end, in its own direction.
    """
    x1, y1, x2, y2 = s.x1, s.y1, s.x2, s.y2
    if y1 == y2 and x1 != x2:
        return min(x1, x2), y1, max(x1, x2) + 1, y2
    if x1 == x2 and y1 != y2:
        return x1, min(y1, y2), x2, max(y1, y2) + 1
    steps = max(abs(x2 - x1), abs(y2 - y1))
    if steps == 0:
        return x1, y1, x2, y2
    return x1, y1, x2 + (x2 - x1) / steps, y2 + (y2 - y1) / steps


def arc_pixels(s: Arc) -> list[tuple[int, int, int]]:
    """Return the pixels of a 1 px arc, as runs (x, top, bottom) down one column of pixels.

    Windows draws an arc and its mirror image with different pixels, so the two halves of a
    coil's ( ) do not match. Here each point of the arc goes to the pixel a whole number of
    pixels from the centre, counted the same way on every side. An arc and its mirror image
    then have mirrored pixels.
    """
    cx, cy = (s.x1 + s.x2) / 2, (s.y1 + s.y2) / 2
    rx, ry = (s.x2 - s.x1) / 2, (s.y2 - s.y1) / 2
    steps = max(8, math.ceil(abs(s.extent)))
    seen: dict[tuple[int, int], None] = {}
    for i in range(steps + 1):
        angle = math.radians(s.start + s.extent * i / steps)
        dx, dy = rx * math.cos(angle), -ry * math.sin(angle)
        # Rounded first, so that an angle and its mirror image land on the same side of a half pixel
        px = math.floor(cx + math.copysign(math.floor(round(abs(dx), 6) + 0.5), dx))
        py = math.floor(cy + math.copysign(math.floor(round(abs(dy), 6) + 0.5), dy))
        seen[(px, py)] = None
    runs: list[tuple[int, int, int]] = []
    for px, py in sorted(seen):
        if runs and runs[-1][0] == px and runs[-1][2] == py:
            runs[-1] = (px, runs[-1][1], py + 1)
        else:
            runs.append((px, py, py + 1))
    return runs


def paint(
    canvas: tk.Canvas,
    drawing: RungDrawing,
    fonts: FontSet,
    x: float = 0,
    y: float = 0,
    tags: str | tuple[str, ...] = (),
    shapes: Iterable[Shape] | None = None,
) -> None:
    """Draw *drawing* on *canvas* with its top left corner at (*x*, *y*).

    With *shapes*, draw only those shapes of the drawing.
    """
    colors = COLORS
    names = fonts.names
    for s in drawing.shapes if shapes is None else shapes:
        if isinstance(s, Line):
            x1, y1, x2, y2 = line_ends(s)
            canvas.create_line(
                x1 + x,
                y1 + y,
                x2 + x,
                y2 + y,
                fill=colors.get(s.color, s.color),
                width=s.width,
                tags=tags,
            )
        elif isinstance(s, Text):
            canvas.create_text(
                s.x + x,
                s.y + y,
                text=s.text,
                font=names[s.font],
                fill=colors.get(s.color, s.color),
                anchor=s.anchor,
                tags=tags,
            )
        elif isinstance(s, Rect):
            canvas.create_rectangle(
                s.x1 + x,
                s.y1 + y,
                s.x2 + x,
                s.y2 + y,
                outline=colors.get(s.outline, s.outline),
                fill=colors.get(s.fill, s.fill),
                width=1 if s.outline else 0,
                tags=tags,
            )
        elif isinstance(s, Oval):
            canvas.create_oval(
                s.x1 + x,
                s.y1 + y,
                s.x2 + x,
                s.y2 + y,
                outline=colors.get(s.outline, s.outline),
                fill=colors.get(s.fill, s.fill),
                tags=tags,
            )
        elif isinstance(s, Arc) and s.width == 1:
            for px, top, bottom in arc_pixels(s):
                canvas.create_rectangle(
                    px + x,
                    top + y,
                    px + x + 1,
                    bottom + y,
                    fill=colors.get(s.color, s.color),
                    width=0,
                    tags=tags,
                )
        elif isinstance(s, Arc):
            canvas.create_arc(
                s.x1 + x,
                s.y1 + y,
                s.x2 + x,
                s.y2 + y,
                start=s.start,
                extent=s.extent,
                style="arc",
                outline=colors.get(s.color, s.color),
                width=s.width,
                tags=tags,
            )
        elif isinstance(s, Poly):
            points = [p + (x if i % 2 == 0 else y) for i, p in enumerate(s.points)]
            # The outline in the fill's colour gives every edge its pixels. Without it, Windows
            # fills a triangle that points down one pixel narrower on its right than one that
            # points up, and an arrowhead sits off its shaft.
            fill = colors.get(s.fill, s.fill)
            canvas.create_polygon(points, fill=fill, outline=fill, tags=tags)
