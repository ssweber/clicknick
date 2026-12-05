"""Fit a text into a width: break it into lines between words, or cut it and end it in "…"."""

from __future__ import annotations

import re
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

_ELLIPSIS = "…"
# A line may break after a space or a "/". It breaks after " · " or "/" first, if it can.
_BREAKS = re.compile(r"(?<=/)|(?<= )")
_PARTS = re.compile(r"(?<=/)|(?<= · )")


def shorten(text: str, font: tkfont.Font, room: int) -> str:
    """Return *text* if it fits in *room* pixels, else as much of it as fits, ending in "…".

    The cut goes between two words if at least one word fits. Otherwise it goes inside the
    first word.
    """
    if font.measure(text) <= room:
        return text
    words = [word for word in _BREAKS.split(text) if word]
    kept = ""
    for word in words:
        if font.measure(f"{(kept + word).rstrip(' ·/')}{_ELLIPSIS}") > room:
            break
        kept += word
    kept = kept.rstrip(" ·")
    if kept:
        return f"{kept}{_ELLIPSIS}"
    while text and font.measure(f"{text}{_ELLIPSIS}") > room:
        text = text[:-1]
    return f"{text}{_ELLIPSIS}"


def wrap(text: str, font: tkfont.Font, room: int, *, most: int = 3) -> str:
    """Return *text* broken into lines of at most *room* pixels, joined with newlines.

    A line breaks only after a space or a "/". It breaks after " · " or "/" if the parts then
    fit, so "15 rungs · 4 changed" keeps "4 changed" together. A word wider than *room* ends
    in "…", and so does the last of *most* lines if text is left over.
    """
    whole_parts = _wrap(text, font, room, most, _PARTS)
    if _ELLIPSIS not in whole_parts:
        return whole_parts
    return _wrap(text, font, room, most, _BREAKS)


def _wrap(text: str, font: tkfont.Font, room: int, most: int, breaks: re.Pattern[str]) -> str:
    """Return *text* broken into lines at *breaks*, as `wrap` says."""
    words = [word for word in breaks.split(text) if word]
    # Each line as the words that it holds
    lines: list[list[str]] = []
    line: list[str] = []
    for word in words:
        if font.measure("".join([*line, word]).rstrip()) <= room:
            line.append(word)
            continue
        if line:
            lines.append(line)
        line = [word]
    if line:
        lines.append(line)
    shown = ["".join(held).rstrip() for held in lines]
    if len(lines) > most:
        rest = "".join(word for held in lines[most - 1 :] for word in held)
        shown = [*shown[: most - 1], rest.rstrip()]
    # A word wider than the room, or the rest after the last line, ends in "…"
    return "\n".join(shorten(part, font, room) for part in shown)


class ShortLabel(ttk.Label):
    """A label that shows as much of its text as fits in its width, ending in "…".

    ``configure(text=...)`` sets the whole text, and ``whole`` returns it.
    """

    def __init__(self, parent: tk.Misc, **options) -> None:
        self._whole = str(options.get("text", ""))
        super().__init__(parent, **options)
        self.bind("<Configure>", lambda _event: self._shorten(), add="+")

    @property
    def whole(self) -> str:
        """The whole text, before the label cut it to fit."""
        return self._whole

    @property
    def cut(self) -> bool:
        """True if the label shows only part of its text."""
        return str(self.cget("text")) != self._whole

    def configure(self, cnf=None, **options):  # noqa: ANN001, ANN201 - Tk's signature
        result = super().configure(cnf, **options)
        if "text" in options:
            self._whole = str(options["text"])
            self._shorten()
        return result

    config = configure

    def _shorten(self) -> None:
        width = self.winfo_width()
        if width <= 1:
            return
        name = str(self.cget("font")) or "TkDefaultFont"
        try:
            font = tkfont.nametofont(name, root=self)
        except tk.TclError:
            font = tkfont.Font(root=self, font=name)
        shown = shorten(self._whole, font, width - 4)
        if str(self.cget("text")) != shown:
            super().configure(text=shown)
