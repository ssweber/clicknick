"""Paint a laid-out rung on a Tk Canvas.

`ladder/drawing.py` turns a rung into shapes with role names. In this module, `FontSet.metrics()` measures
the Tk fonts for that layout, and `paint` turns each shape into a Canvas item.
"""

from __future__ import annotations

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
            canvas.create_line(
                s.x1 + x,
                s.y1 + y,
                s.x2 + x,
                s.y2 + y,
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
            canvas.create_polygon(points, fill=colors.get(s.fill, s.fill), outline="", tags=tags)
