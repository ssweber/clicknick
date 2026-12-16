"""Check the layout of Review Changes with real Tk widgets that the user does not see.

A user checks CLICK's rungs against the first pane before a paste or a delete, so these tests
measure what is in view.
"""

from __future__ import annotations

import copy
import re
import time
import tkinter as tk
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from tkinter import font as tkfont
from types import SimpleNamespace

import pytest
from laddercodec import Coil, Rung, read_csv, write_csv

from clicknick.connection_session import SavedProgram
from clicknick.ladder.drawing import Text
from clicknick.services.rung_diff import MoreRungs, PaneRow, RungPanes, ShownRung, more_bar
from clicknick.views.fit_text import ShortLabel, wrap
from clicknick.views.review_changes_window import (
    _LIST_LEAST,
    _RIGHT_LEAST,
    _SASH,
    ProposalSource,
    ReviewChangesWindow,
    _frame,
    _open_geometry,
)
from clicknick.views.review_step_card import CardLine, StepCard, StepCardView
from clicknick.views.rung_panes import _MARGIN, PanesContent, RungPanesView, _cell_marks

MODULE = "clicknick.views.review_changes_window"
_SIZES = ("760x480", "900x480", "900x720")
# The list of files sits left of the card and the panes, and takes this much width at least
_LIST_ROOM = _LIST_LEAST + _SASH


def _hide(window: tk.Toplevel, size: str) -> None:
    """Map *window* outside the screen, see-through and without a taskbar button.

    For Review Changes, *size* is the size that the window would have without the list of
    files. The window gets _LIST_ROOM more width, so that the card and the panes get the width
    of *size*. The tests of their layout then stay the same.
    """
    window.overrideredirect(True)
    window.attributes("-alpha", 0)
    if isinstance(window, ReviewChangesWindow):
        wide, high = size.split("x")
        size = f"{int(wide) + _LIST_ROOM}x{high}"
    tk.Wm.geometry(window, f"{size}+-9000+-9000")


def _settle(window: tk.Misc) -> None:
    for _ in range(6):
        window.update()


@pytest.fixture
def no_fill(monkeypatch) -> None:
    """Keep the panes from filling their empty room with unchanged rungs.

    The tests of a press on a bar need the room under the rungs to stay empty until the press.
    test_the_panes_fill_their_empty_room_with_unchanged_rungs tests the filling.
    """
    monkeypatch.setattr(ReviewChangesWindow, "_fill_panes", lambda _self: None)


def _fit_now(window: ReviewChangesWindow) -> None:
    """Ask for a layout, and let Tk run until the layout has run.

    The layout waits on a 1 ms timer. A few quick calls to update() can end before it fires.
    """
    window._fit_later()
    end = time.monotonic() + 2
    while window._fit_timer.pending and time.monotonic() < end:
        window.update()
    assert not window._fit_timer.pending
    _settle(window)


def _coil(out: str, *conditions: str, comment: str | None = None) -> Rung:
    row = [*conditions, *(["-"] * (31 - len(conditions)))]
    return Rung(conditions=[row], instructions=[Coil(out)], comment=comment)


def _coils(first: int, last: int) -> list[Rung]:
    return [_coil(f"C{n}") for n in range(first, last + 1)]


# ---------------------------------------------------------------------------
# The whole window
# ---------------------------------------------------------------------------


@pytest.fixture
def review(tk_root, monkeypatch, tmp_path: Path) -> Iterator[Callable[..., ReviewChangesWindow]]:
    """Return a function that opens Review Changes on CLICK's rungs and the folder's."""
    made: list[ReviewChangesWindow] = []
    errors: list[object] = []
    monkeypatch.setattr(
        tk_root, "report_callback_exception", lambda _kind, error, _trace: errors.append(error)
    )
    # Tk reports an error outside a Python callback here
    tk_root.tk.createcommand("bgerror", lambda *error: errors.append(error))
    monkeypatch.setattr(ReviewChangesWindow, "_show_first_time_tips", lambda _self: None)

    def _open(
        size: str,
        click: Sequence[Rung],
        folder: Sequence[Rung],
        click_only: dict[str, Sequence[Rung]] | None = None,
        *,
        fit_list: bool = False,
        **programs: Sequence[Rung],
    ) -> ReviewChangesWindow:
        """Open the window. *programs* are subroutines in the folder, *click_only* in CLICK.

        The list of files keeps its least width, as if the user dragged it there. So the card
        and the panes get the width of *size*, as _hide says. With *fit_list*, the list is as
        wide as the window makes it for its files.
        """

        class Hidden(ReviewChangesWindow):
            def geometry(self, newGeometry=None):  # noqa: N803 - Tk's name
                _hide(self, size)
                return size

        before, after = tmp_path / "click", tmp_path / "folder"
        for place, rungs in ((before, click), (after, folder)):
            (place / "subroutines").mkdir(parents=True)
            write_csv(place / "main.csv", list(rungs))
        for name, rungs in programs.items():
            write_csv(after / "subroutines" / f"{name}.csv", list(rungs))
        for name, rungs in (click_only or {}).items():
            write_csv(before / "subroutines" / f"{name}.csv", list(rungs))
        saved = SavedProgram(object(), generation=1, csv_dir=before, note="")
        window = Hidden(
            tk_root,
            after,
            get_mdb_path=lambda: None,
            get_click_hwnd=lambda: None,
            get_saved_program=lambda: saved,
            get_project_store=lambda: None,
            open_staged_nicknames=lambda: None,
            source=ProposalSource("bundle"),
        )
        if not fit_list:
            window._list_width = _LIST_LEAST
        made.append(window)
        _settle(window)
        return window

    yield _open
    for window in made:
        window.destroy()
    _settle(tk_root)
    tk_root.tk.deletecommand("bgerror")
    assert errors == []


def _bottom(widget: tk.Misc) -> int:
    return widget.winfo_rooty() + widget.winfo_height()


def _assert_card_uncut(window: ReviewChangesWindow) -> None:
    """Check that the toolbar row, and the full card if it shows, are drawn in full."""
    card = window._card_view
    assert card.winfo_height() >= card.winfo_reqheight()
    assert _bottom(card) <= _bottom(window._lower)
    bar = card._bar
    for widget in (card._mark, card._title, *card.buttons, card._steps_btn):
        assert widget.winfo_height() >= widget.winfo_reqheight()
    for widget in (*card.buttons, card._steps_btn):
        assert widget.winfo_width() >= widget.winfo_reqwidth(), widget.cget("text")
        assert widget.winfo_rootx() + widget.winfo_width() <= bar.winfo_rootx() + bar.winfo_width()
    if not card.is_open:
        return
    left = list(card._lines.winfo_children())
    while left:
        widget = left.pop()
        left += widget.winfo_children()
        if isinstance(widget, tk.Label) or widget.winfo_class() == "TButton":
            assert widget.winfo_height() >= widget.winfo_reqheight(), widget.cget("text")
            assert widget.winfo_width() >= widget.winfo_reqwidth(), widget.cget("text")
    # Each line's text wraps in a Text widget. Its last character must be in sight.
    assert card.line_texts
    for text in card.line_texts:
        words = text.get("1.0", "end-1c")
        assert text.winfo_height() >= text.winfo_reqheight(), words
        rows = text.count("1.0", "end", "displaylines")
        assert int(text.cget("height")) >= (rows[0] if rows else 1), words
        last = text.dlineinfo("end-1c")
        assert last is not None, words
        assert last[1] + last[3] <= text.winfo_height(), words


def _in_full_rows(window: ReviewChangesWindow) -> set[int | None]:
    """Return the numbers of the red rungs whose whole drawing is inside the window."""
    pane = window._panes.now
    if not pane.canvas.winfo_ismapped():
        return set()
    shown = set()
    y = pane.scrolled()
    top = pane.canvas.winfo_rooty()
    low = min(_bottom(pane.canvas), _bottom(window._panes), _bottom(window._lower))
    for entry in pane._entries:
        if entry.shown.state != "goes" or entry.top < y:
            continue
        if top + entry.top - y + entry.height <= low:
            shown.add(entry.shown.number)
    return shown


def _strip(window: ReviewChangesWindow) -> str:
    """Return the yellow strip's text, or an empty string if it is not shown."""
    strip = window._panes.strip
    if not strip.winfo_ismapped():
        return ""
    assert _bottom(strip) <= _bottom(window._lower)
    assert strip.winfo_height() >= strip.winfo_reqheight()
    return strip.cget("text")


def _assert_told_of_every_red_rung(window: ReviewChangesWindow) -> None:
    """Check that each red rung is in view, or that the strip counts it as out of view."""
    goes = [rung.number for rung in window._panes._content.panes.now if rung.state == "goes"]
    shown = _in_full_rows(window)
    out = len(goes) - len(shown)
    if not out:
        return
    text = _strip(window)
    if len(goes) == 1:
        assert text.startswith(f"Scroll to see all of rung {goes[0]} before you ")
    else:
        assert text.startswith(f"{out} of {len(goes)} rungs to check ")
        assert f"Scroll to see all of rungs {goes[0]} to {goes[-1]} before you " in text


@pytest.mark.parametrize("size", _SIZES)
@pytest.mark.parametrize("count", [1, 2, 4, 9, 25])
@pytest.mark.parametrize("new", [0, 1, 3])
def test_every_rung_to_check_is_in_view_or_counted(review, size, count: int, new: int) -> None:
    click = _coils(1, count + 2)
    folder = [click[0], *_coils(40, 39 + new), click[-1]]
    window = review(size, click, folder)

    _assert_card_uncut(window)
    _assert_told_of_every_red_rung(window)
    if new:
        window._copied = True  # The paste's line is the current one
        window._update_card()
        _settle(window)
        _assert_card_uncut(window)
        _assert_told_of_every_red_rung(window)


@pytest.mark.parametrize("size", ["760x480", "900x480"])
def test_a_low_window_shows_three_rungs_to_replace_in_full(review, size) -> None:
    """The size of the approved layout: three rungs that a paste of two replaces."""
    click = _coils(1, 5)
    window = review(size, click, [click[0], *_coils(40, 41), click[-1]])

    assert _in_full_rows(window) == {2, 3, 4}
    assert _strip(window) == ""


def test_closing_the_window_removes_its_strip_on_clicks_ladder_grid(review, tk_root) -> None:
    click = _coils(1, 5)
    window = review("900x480", click, [click[0], *_coils(40, 41), click[-1]])
    strip = window._click_strip
    assert strip in strip._claims

    window.destroy()

    assert strip not in strip._claims
    assert not strip._timer


def test_a_taller_window_brings_the_bars_back(review, tk_root, no_fill) -> None:
    """A window too low for the rungs to check and the bars leaves the bars out."""
    click = _coils(1, 60)
    # The row of column letters is one line of the default font high, plus 6 pixels
    letters = tkfont.nametofont("TkDefaultFont", root=tk_root).metrics("linespace") + 6
    # 4 red rungs and the row of letters fit, but not with the bars
    window = review(f"760x{480 + letters}", click, [*click[:20], *_coils(90, 91), *click[24:]])
    assert window._panes._letters_height() == letters
    red = set(range(21, 25))
    assert _bars(window._panes.now) == []
    assert _in_full_rows(window) == red
    assert _strip(window) == ""

    _hide(window, f"760x{500 + letters}")
    _settle(window)

    assert [text for text, _label in _bars(window._panes.now)] == ["▲ 5 more", "▼ 5 more"]
    assert _in_full_rows(window) == red
    assert _strip(window) == ""


def test_scrolling_to_the_end_keeps_the_count_right(review) -> None:
    click = _coils(1, 30)
    window = review("760x480", click, [click[0], click[-1]])
    assert _in_full_rows(window) < set(range(2, 30))

    for place in (0.2, 0.5, 1.0):
        window._panes._yview("moveto", str(place))
        _settle(window)
        _assert_told_of_every_red_rung(window)
    assert 29 in _in_full_rows(window)


def test_the_strip_names_the_rungs_and_the_delete(review) -> None:
    click = _coils(1, 30)
    window = review("760x480", click, [click[0], click[-1]])

    out = 28 - len(_in_full_rows(window))
    assert _strip(window) == (
        f"{out} of 28 rungs to check are not fully in view. "
        "Scroll to see all of rungs 2 to 29 before you delete."
    )


def _marked_spans(pane) -> list[tuple[float, float]]:
    """Return where each marked cell of the red rungs of *pane* starts and ends, in the pane."""
    return [
        span
        for entry in pane._entries
        if entry.shown.state == "goes" and entry.drawing is not None
        for span in _cell_marks(entry.drawing)
    ]


def test_a_step_scrolls_sideways_to_its_first_change(review, tmp_path: Path) -> None:
    (long,) = _wide(tmp_path, "X001", range(2, 3))
    (changed,) = _wide(tmp_path, "X001", range(2, 3), last="C1599")
    click = [_coil("Y001"), long, _coil("Y003")]
    # Only the contact in column AE, at the right end of the long rung, changes
    window = review("760x480", click, [click[0], changed, click[-1]])
    panes = window._panes
    seen = panes.now.canvas.winfo_width()

    (left, right), *_ = _marked_spans(panes.now)
    assert panes._x > 0
    assert panes._x <= left and right <= panes._x + seen
    assert _strip(window) == ""

    # The change was in view when the step opened, so the strip stays quiet at the left end
    panes._move_sideways(0)
    _settle(window)
    assert _strip(window) == ""


def test_the_output_column_stays_at_the_right_while_the_conditions_scroll(
    review, tmp_path: Path
) -> None:
    (long,) = _wide(tmp_path, "X001", range(2, 3))
    click = [_coil("Y001"), long, _coil("Y003")]
    # Only the coil of the long rung changes. It is in the output column, as in CLICK.
    window = review(
        "760x480", click, [click[0], replace(long, instructions=[Coil("Y009")]), click[-1]]
    )
    panes = window._panes
    for pane in (panes.now, panes.after_pane):
        # The output column ends at the pane's right edge, and the conditions end before it
        assert pane.output.winfo_ismapped()
        edge = pane.body.winfo_rootx() + pane.body.winfo_width() - 1
        assert pane.output.winfo_rootx() + pane.output.winfo_width() == edge
        assert pane.canvas.winfo_rootx() + pane.canvas.winfo_width() < pane.output.winfo_rootx()
        # The coil and its mark are drawn there
        texts = {
            pane.output.itemcget(item, "text")
            for item in pane.output.find_withtag("rung")
            if pane.output.type(item) == "text"
        }
        assert "OUT" in texts
    # The coil's mark is always in view, so the step does not scroll, and the strip stays quiet
    assert panes._x == 0
    assert _marked_spans(panes.now) == []
    assert _strip(window) == ""

    # A scroll moves the conditions only
    panes._move_sideways(panes._wide())
    _settle(window)
    assert panes._x > 0
    for pane in (panes.now, panes.after_pane):
        assert pane.canvas.canvasx(0) == panes._x
        assert pane.output.canvasx(0) == 0


_DRUM = (
    "event_drum(outputs=[C101,C102],events=[C111,C112],pattern=[[1,0],[0,1]],current_step=DS120,"
    "completion_flag=C120)"
)
_LONG_MATH = "math(DS1 + DS2 + DS3 + DS4 + DS5 + DS6 + DS7 + DS8 + DS9 + DS10 + DS11 + DS12,DS100)"


def _box_rung(folder: Path, contact: str, box: str, *pins: tuple[str, str]) -> Rung:
    """Return a rung with *contact* in column A and *box* in the output column.

    Each pin is a contact and the pin's name, on a row of its own under the box.
    """
    path = folder / f"box-{contact}-{len(pins)}.csv"
    wires = ",".join(["-"] * 30)
    rows = [f'R,{contact},{wires},"{box}"']
    rows += [f",{pin},{wires},{name}" for pin, name in pins]
    path.write_text("\n".join(["marker," + ",".join(_COLUMNS), *rows]) + "\n", encoding="utf-8")
    (rung,) = read_csv(path)
    return rung


@pytest.mark.parametrize(("box", "pins"), [(_DRUM, [("C1", ".reset()")]), (_LONG_MATH, [])])
def test_a_wide_box_leaves_the_changed_contact_in_view(
    review, tmp_path: Path, box: str, pins: list[tuple[str, str]]
) -> None:
    click = [_coil("Y001"), _box_rung(tmp_path, "X001", box, *pins), _coil("Y003")]
    # Only the contact in column A changes
    changed = _box_rung(tmp_path, "X002", box, *pins)
    window = review("760x480", click, [click[0], changed, click[-1]])
    panes = window._panes
    assert panes._box_max == 210
    for pane in (panes.now, panes.after_pane):
        # The output column is at most as wide as a box may be. The conditions stay in view.
        assert pane.output.winfo_width() <= panes._box_max
        assert pane.canvas.winfo_ismapped()
        assert pane.seen_width() > 1
        # The box is drawn whole: nothing reaches past the output column
        for entry in pane._entries:
            if entry.drawing is not None:
                assert entry.drawing.width - entry.drawing.output_x <= pane.output.winfo_width()
    seen = panes.now.seen_width()
    spans = _marked_spans(panes.now)
    assert spans
    assert all(panes._x <= left and right <= panes._x + seen for left, right in spans)
    # A narrow Drum box is taller than these panes, so the strip may ask for a scroll up
    # and down, but never sideways
    assert "side" not in _strip(window)


_ASIDE = "Some changes are out of view to the side. Scroll sideways to see them before you paste."


def test_the_strip_says_when_a_change_in_the_after_pane_is_out_of_view(
    review, tmp_path: Path
) -> None:
    names = [f"X{n:03d}" for n in range(1, 17)] + [f"C{n}" for n in range(101, 113)]
    click = [_coil("Y001"), _coil("Y005"), _coil("Y003")]
    # A short rung becomes a long one. The red rung's changed coil is in view, but the new
    # contacts reach past the right edge of the second pane.
    window = review("760x480", click, [click[0], _series(tmp_path, names), click[-1]])
    panes = window._panes
    seen = panes.now.canvas.winfo_width()
    assert all(right <= panes._x + seen for _left, right in _marked_spans(panes.now))

    assert _strip(window) == _ASIDE

    panes._move_sideways(panes._wide())
    _settle(window)
    assert _strip(window) != ""


def _wide(folder: Path, first: str, numbers: range, last: str = "C1500") -> list[Rung]:
    """Return rungs with a contact in each of the 31 columns, then a coil C1, C2 and so on.

    *first* is in column A and *last* in column AE. The rungs are much wider than a pane.
    """
    path = folder / f"wide-{first}-{last}-{numbers.start}.csv"
    cells = ",".join([first, *(f"C{n}" for n in range(1001, 1030)), last])
    header = "marker," + ",".join(_COLUMNS)
    rows = [f"R,{cells},out(C{n})" for n in numbers]
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return list(read_csv(path))


# The columns of a ladder CSV, A to AF
_COLUMNS = [*"ABCDEFGHIJKLMNOPQRSTUVWXYZ", "AA", "AB", "AC", "AD", "AE", "AF"]


def test_the_sideways_warning_never_cuts_off_a_rung_to_check(review, tmp_path: Path) -> None:
    click = _wide(tmp_path, "X001", range(1, 41))
    # Three rungs change the contacts in columns A and AE. The two marks are farther apart
    # than a pane is wide.
    changed = _wide(tmp_path, "X009", range(17, 20), last="C1599")
    window = review("760x480", click, [*click[:16], *changed, *click[19:]])

    assert window._panes.now.out_of_view()[0] == []
    _assert_told_of_every_red_rung(window)


def test_the_sideways_warning_clears_once_every_change_was_in_view(review, tmp_path: Path) -> None:
    click = _wide(tmp_path, "X001", range(1, 41))
    changed = _wide(tmp_path, "X009", range(17, 18), last="C1599")
    window = review("760x480", click, [*click[:16], *changed, *click[17:]])
    panes = window._panes
    # The step opens on the contact in column A. The one in column AE is out of view.
    assert _strip(window) == _ASIDE

    for x in range(0, panes._wide(), _SIDEWAYS):
        panes._move_sideways(x)
        _settle(window)
    assert _strip(window) == ""

    # Every change was in view, so going back does not bring the warning back
    panes._move_sideways(0)
    _settle(window)
    assert _strip(window) == ""


_SIDEWAYS = 40
_STEP_DOWN = 40


def _last_then_first(review, tmp_path: Path, size: str) -> ReviewChangesWindow:
    """Open a step in which rung 17 changes only its last contact and rung 18 its first."""
    click = _wide(tmp_path, "X001", range(1, 41))
    folder = list(click)
    (folder[16],) = _wide(tmp_path, "X001", range(17, 18), last="C1599")
    (folder[17],) = _wide(tmp_path, "X009", range(18, 19))
    return review(size, click, folder)


def _sweep(window: ReviewChangesWindow) -> None:
    """Scroll across the panes from the left end to the right end, as a user does."""
    panes = window._panes
    for x in range(0, panes._wide(), _SIDEWAYS):
        panes._move_sideways(x)
        _settle(window)


@pytest.mark.parametrize("size", ["760x480", "900x600"])
def test_a_mark_counts_as_seen_only_once_it_was_on_the_screen(
    review, tmp_path: Path, size: str
) -> None:
    window = _last_then_first(review, tmp_path, size)
    panes = window._panes
    # The step opens on rung 17's contact in column AE, at the right. Rung 18's contact in
    # column A was never on the screen, though the panes started at the left before they scrolled.
    assert panes._x > 0
    assert _strip(window) == _ASIDE

    _sweep(window)
    assert _strip(window) == ""


def test_seen_marks_stay_seen_when_the_panes_are_drawn_again(review, tmp_path: Path) -> None:
    window = _last_then_first(review, tmp_path, "760x480")
    panes = window._panes
    _sweep(window)
    assert _strip(window) == ""

    # CLICK is read again during the step: equal rungs with the same numbers, but new objects
    panes.show(copy.deepcopy(panes._content), keep_scroll=True)
    _settle(window)
    assert _strip(window) == ""


def _series(folder: Path, names: list[str]) -> Rung:
    """Return a rung with the contacts *names* in series."""
    path = folder / "series.csv"
    write_csv(path, [_coil("Y002")])
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace(",-" * len(names), "," + ",".join(names), 1), encoding="utf-8")
    (rung,) = read_csv(path)
    return rung


def test_a_long_rung_scrolls_sideways_and_keeps_every_condition(review, tmp_path: Path) -> None:
    names = [f"X{n:03d}" for n in range(1, 17)] + [f"C{n}" for n in range(101, 113)]
    click = [_coil("Y001"), _series(tmp_path, names), _coil("Y003")]
    window = review("760x480", click, [click[0], _coil("C40"), click[-1]])
    panes = window._panes

    canvas = panes.now.canvas
    drawn = {
        canvas.itemcget(item, "text")
        for item in canvas.find_withtag("rung")
        if canvas.type(item) == "text"
    }
    for name in names:
        assert name in drawn
    _assert_told_of_every_red_rung(window)

    # Both panes move sideways together, as far as the end of the longest rung
    panes._xview("moveto", "1.0")
    _settle(window)
    x = panes._x
    assert x > 0
    for pane in (panes.now, panes.after_pane):
        assert pane.canvas.canvasx(0) == x
    right = max(canvas.bbox("rung")[2], panes.after_pane.canvas.bbox("rung")[2])
    assert right <= x + canvas.winfo_width()
    # The gutter stays put, so the rung numbers, the marks and the bars stay in view
    for pane in (panes.now, panes.after_pane):
        assert pane.gutter.winfo_x() == int(pane.body.cget("highlightthickness"))
        assert pane.gutter.winfo_ismapped()
        assert pane.gutter.canvasx(0) == 0
        assert any(number.strip() for number in _gutter_numbers(pane))


def _letters(canvas: tk.Canvas) -> dict[str, float]:
    """Return each letter that *canvas* draws, with the x of its middle."""
    return {
        canvas.itemcget(item, "text"): canvas.coords(item)[0]
        for item in canvas.find_all()
        if canvas.type(item) == "text"
    }


def test_each_column_has_its_letter_over_it_and_the_letters_scroll_with_it(
    review, tmp_path: Path
) -> None:
    names = [f"X{n:03d}" for n in range(1, 17)] + [f"C{n}" for n in range(101, 113)]
    click = [_coil("Y001"), _series(tmp_path, names), _coil("Y003")]
    window = review("760x480", click, [click[0], _coil("C40"), click[-1]])
    panes = window._panes
    canvas = panes.now.canvas
    middles = {
        canvas.itemcget(item, "text"): (canvas.bbox(item)[0], canvas.bbox(item)[2])
        for item in canvas.find_withtag("rung")
        if canvas.type(item) == "text" and canvas.itemcget(item, "text") in names
    }

    for pane in (panes.now, panes.after_pane):
        letters = _letters(pane.column_letters)
        # 28 columns hold a contact, so A to AB have a letter and the columns after them none
        assert list(letters) == [*"ABCDEFGHIJKLMNOPQRSTUVWXYZ", "AA", "AB"]
        for letter, name in zip(letters, names, strict=True):
            left, right = middles[name]
            assert left <= letters[letter] <= right
        assert list(_letters(pane.output_letter)) == ["AF"]
        assert pane.output_letter.winfo_width() == pane.output.winfo_width()

    def origin(canvas: tk.Canvas) -> float:
        """Return where x 0 of *canvas* is on the screen."""
        return canvas.winfo_rootx() - canvas.canvasx(0)

    for pane in (panes.now, panes.after_pane):
        assert origin(pane.column_letters) == origin(pane.canvas)
    panes._xview("moveto", "1.0")
    _settle(window)
    for pane in (panes.now, panes.after_pane):
        # Each letter stays over its column while the columns scroll sideways
        assert panes._x > 0
        assert origin(pane.column_letters) == origin(pane.canvas)
        # The row of letters stays over the rungs while they scroll up and down
        assert pane.letters.winfo_y() < pane.body.winfo_y()


@pytest.mark.parametrize("size", ["760x480", "900x600", "1280x800"])
def test_both_panes_have_the_same_width_and_share_one_sideways_bar(
    review, tmp_path: Path, size: str
) -> None:
    names = [f"X{n:03d}" for n in range(1, 17)] + [f"C{n}" for n in range(101, 113)]
    click = [_coil("Y001"), _series(tmp_path, names), _coil("Y003")]
    window = review(size, click, [click[0], _coil("C40"), click[-1]])
    panes = window._panes
    now, after = panes.now, panes.after_pane

    def check() -> None:
        assert now.body.winfo_width() == after.body.winfo_width()
        assert now.canvas.winfo_width() == after.canvas.winfo_width()
        # Each heading bar runs over its own pane, from edge to edge
        for pane in (now, after):
            assert pane.heading_bar.winfo_rootx() == pane.body.winfo_rootx()
            assert pane.heading_bar.winfo_width() == pane.body.winfo_width()
        # One bar runs under both panes, and the panes fill the view's width
        bar = panes._sideways
        right = after.body.winfo_rootx() + after.body.winfo_width()
        assert bar.winfo_ismapped()
        assert bar.winfo_rootx() == now.body.winfo_rootx()
        assert bar.winfo_rootx() + bar.winfo_width() == right
        assert right <= panes.winfo_rootx() + panes.winfo_width()
        # At the far right, the right edge of each pane is the right edge of the rungs
        panes._xview("moveto", "1.0")
        _settle(window)
        for pane in (now, after):
            assert pane.canvas.canvasx(pane.canvas.winfo_width()) == panes._wide()

    check()
    # The panes stay the same width when the window gets narrower or wider
    for other in ("761x481", "1001x600"):
        _hide(window, other)
        _settle(window)
        check()


def test_a_long_comment_ends_in_an_ellipsis_before_the_grey_line(review) -> None:
    comment = "Fill the main tank until the high level switch closes, then wait for the mixer " * 3
    click = [_coil("Y001"), _coil("Y002", comment=comment), _coil("Y003")]
    window = review("760x480", click, [click[0], _coil("Y009", comment=comment), click[2]])
    panes = window._panes
    for pane in (panes.now, panes.after_pane):
        texts = [
            item
            for item in pane.canvas.find_withtag("rung")
            if pane.canvas.type(item) == "text" and "tank" in pane.canvas.itemcget(item, "text")
        ]
        assert texts
        for item in texts:
            assert pane.canvas.itemcget(item, "text").endswith("…")
            # The text ends inside the part of the pane in view, left of the grey line
            assert pane.canvas.bbox(item)[2] <= pane.seen_width()


def test_the_mark_behind_a_changed_long_comment_ends_where_the_comment_ends(review) -> None:
    before = "Fill the main tank until the high level switch closes, then wait for the mixer " * 3
    after = "Fill the spare tank until the high level switch closes, then wait for the mixer " * 3
    click = [_coil("Y001"), _coil("Y002", comment=before), _coil("Y003")]
    window = review("760x480", click, [click[0], _coil("Y002", comment=after), click[2]])
    panes = window._panes

    # The rung is no wider than the panes, so nothing scrolls sideways
    assert not panes._sideways.winfo_ismapped()
    for pane in (panes.now, panes.after_pane):
        canvas = pane.canvas
        (comment,) = [
            item
            for item in canvas.find_withtag("rung")
            if canvas.type(item) == "text" and "tank" in canvas.itemcget(item, "text")
        ]
        assert canvas.itemcget(comment, "text").endswith("…")
        left, top, right, bottom = canvas.bbox(comment)
        # The rectangles behind the comment, but not the band across the whole rung
        behind = [
            item
            for item in canvas.find_overlapping(left, top, right, bottom)
            if canvas.type(item) == "rectangle" and canvas.coords(item)[0] > 0
        ]
        # The mark is behind the comment
        assert any(canvas.coords(item)[0] <= left + 2 for item in behind)
        for item in behind:
            assert canvas.coords(item)[2] <= pane.seen_width()


def test_the_columns_fit_only_the_rungs_that_the_step_can_show(review, tmp_path: Path) -> None:
    # A contact in column A, wider than a wire
    contact = _series(tmp_path, ["X001"])
    click = [*_coils(1, 5), contact]
    # Two differences: C2 becomes C9, and C4 becomes C8. The contact is below the second.
    folder = [_coil("C1"), _coil("C9"), _coil("C3"), _coil("C8"), *click[4:]]
    window = review("1280x800", click, folder)
    panes = window._panes
    wire = 2 * panes._metrics.line

    # The first step can show C1 to C3, which hold only wires. No column is wider than a wire.
    assert max(panes._columns, default=wire) <= wire

    window._go_to_difference(1)
    _settle(window)
    assert panes._columns[0] > wire


def test_the_next_difference_starts_at_the_left(review, tmp_path: Path) -> None:
    names = [f"X{n:03d}" for n in range(1, 17)]
    long = _series(tmp_path, names)
    click = [_coil("Y001"), long, *_coils(3, 12), long]
    window = review("900x600", click, [click[0], _coil("C40"), *click[2:-1], _coil("C41")])
    panes = window._panes
    panes._xview("moveto", "1.0")
    _settle(window)
    assert panes._x > 0

    window._go_to_difference(1)
    _settle(window)

    assert panes._x == 0
    edge = int(panes.now.body.cget("highlightthickness"))
    assert panes.now.canvas.canvasx(0) == panes.after_pane.canvas.canvasx(0) == 0
    assert panes.now.gutter.winfo_x() == edge


@pytest.mark.parametrize("size", _SIZES)
def test_the_notice_and_many_files_leave_the_step_uncut(review, size) -> None:
    click = _coils(1, 12)
    subs = {name: _coils(1, 2) for name in ("Pump", "Tank", "Motor", "Fill", "Drain", "Reset")}
    window = review(size, click, [click[0], *_coils(40, 41), click[-1]], **subs)
    window._select_row(len(subs))  # main.csv
    window._notice = "Two lines of notice. The first one is long. " * 6
    window._show_notice()
    window._fit_later()
    _settle(window)

    _assert_card_uncut(window)
    _assert_told_of_every_red_rung(window)
    bar = window._notice_bar
    if size.endswith("480"):
        assert bar.shown == "Two lines of notice. (click to read the rest)"
        window._on_notice()
        _settle(window)
        assert bar.shown == window._notice
        _assert_card_uncut(window)
        _assert_told_of_every_red_rung(window)
    else:
        assert bar.shown == window._notice


_NOTICE = (
    "ClickNick rebuilt the workspace because CLICK saved the project. Check the steps again.\n"
    "ClickNick left out Pump.csv, Tank.csv and Motor.csv because it cannot read them. Open "
    "each file in ClickNick and correct it."
)
_NOTES = (
    "CLICK's rung 9 has an End instruction without a condition. Check that you want to remove it.",
    "The paste changes the spacing of the comments on rungs 3 and 4.",
)
_MESSAGE = (
    "Could not add the addresses X001, C40 and C41 to the project. Close the Address Picker in "
    "CLICK and try again."
)


# 760x420 stands for the smallest size on a scaled screen that is too low for 480
@pytest.mark.parametrize("size", ["760x420", "760x480", "760x520", "900x480", "900x720"])
@pytest.mark.parametrize("new", [0, 2])
@pytest.mark.parametrize("length", [1, 12])
@pytest.mark.parametrize("notice", ["none", "closed", "open"])
def test_no_text_hides_a_rung_to_check_without_a_warning(
    review, monkeypatch, size, new: int, length: int, notice: str
) -> None:
    click = _coils(1, 10)
    window = review(size, click, [click[0], *_coils(40, 39 + new), click[-1]])
    if notice != "none":
        window._notice = "\n".join([_NOTICE] * length)
        window._notice_open = notice == "open"
        window._show_notice()
    monkeypatch.setattr(window, "_update_notice", lambda: None)
    for notes, message in (((), ""), (_NOTES, ""), ((), _MESSAGE), (_NOTES, _MESSAGE)):
        monkeypatch.setattr(window, "_end_notes", lambda *_a, notes=notes: notes * length)
        window._message = " ".join([message] * length).strip()
        window._update_card()
        window._fit_later()
        _settle(window)
        _assert_card_uncut(window)
        _assert_told_of_every_red_rung(window)
        assert _bottom(window._panes) <= _bottom(window)
        assert window._notice_bar.winfo_ismapped() == (notice != "none")


# ---------------------------------------------------------------------------
# More unchanged rungs
# ---------------------------------------------------------------------------


def _bars(pane) -> list[tuple[str, tk.Label]]:
    """Return the text and the label of each bar of *pane* that shows more rungs."""
    return [(label.cget("text"), label) for label in pane._more.values()]


def _bar(pane, text: str) -> tk.Label:
    return next(label for shown, label in _bars(pane) if shown == text)


def _see(label: tk.Misc) -> None:
    """Scroll as little as it takes to bring the bar *label* into full view."""
    view = label.master
    while not isinstance(view, RungPanesView):
        view = view.master
    pane = next(pane for pane in (view.now, view.after_pane) if label in pane._more.values())
    more = next(more for more, again in pane._more.items() if again is label)
    entry = next(entry for entry in pane._entries if entry.shown.more == more)
    y, seen = view.y(), view.seen()
    if entry.top < y:
        view.move_to(entry.top)
    elif entry.top + entry.height > y + seen:
        view.move_to(entry.top + entry.height - seen)
    label.update_idletasks()


def _click(widget: tk.Misc) -> None:
    if isinstance(widget.master, tk.Canvas):
        # Tk sends no events to a bar that was never in view
        _see(widget)
    widget.event_generate("<Button-1>")


def _show_bar(window: tk.Misc, label: tk.Misc) -> None:
    """Scroll *label* into full view, as a user does before a click on it.

    The strip shows or hides from a timer after a scroll, and can cut the bar off again.
    """
    for _ in range(3):
        _see(label)
        _settle(window)
        time.sleep(0.01)
        _settle(window)


def _numbers(pane) -> list[int | None]:
    return [rung.number for rung in pane._rungs if rung.more is None]


def _gutter_numbers(pane) -> list[str]:
    """Return what the gutter shows beside each painted rung, top to bottom: number and mark."""
    gutter = pane.gutter
    items = sorted(gutter.find_withtag("number"), key=lambda item: gutter.coords(item)[1])
    return [gutter.itemcget(item, "text") for item in items if gutter.type(item) == "text"]


def _red_places(window: ReviewChangesWindow) -> dict[int | None, int]:
    """Return how far down the screen each red rung starts, for the red rungs whose top is in view."""
    pane = window._panes.now
    y, seen = pane.scrolled(), pane.seen()
    return {
        entry.shown.number: pane.canvas.winfo_rooty() + entry.top - y
        for entry in pane._entries
        if entry.shown.state == "goes" and y <= entry.top < y + seen
    }


def _starts_at_a_rung(pane) -> bool:
    """Return whether the top of *pane* is the start of a rung or a bar, and not part of one."""
    return pane.scrolled() in pane._starts()


def _near_the_end(pane) -> bool:
    """Return whether less than one rung's height is below the view, so it cannot scroll down."""
    below = pane._view.total() - pane.scrolled() - pane.seen()
    return below < pane._view.row_height()


def _moved_together(before: dict, after: dict) -> bool:
    """Return whether the red rungs in view before and after all moved by the same pixels."""
    both = set(before) & set(after)
    return bool(both) == bool(before) and len({after[n] - before[n] for n in both}) <= 1


@pytest.mark.parametrize("size", ["760x420", "760x480", "760x520", "900x480", "900x720"])
@pytest.mark.parametrize(("count", "new"), [(0, 2), (1, 1), (3, 2), (3, 0), (12, 0), (25, 3)])
@pytest.mark.parametrize("notice", ["none", "closed", "open"])
def test_more_rungs_never_hide_a_rung_to_check_without_a_warning(
    review, monkeypatch, size, count: int, new: int, notice: str
) -> None:
    click = _coils(1, 30 + count)
    window = review(size, click, [*click[:15], *_coils(90, 89 + new), *click[15 + count :]])
    if notice != "none":
        window._notice = _NOTICE
        window._notice_open = notice == "open"
        window._show_notice()
    monkeypatch.setattr(window, "_update_notice", lambda: None)
    window._fit_later()
    _settle(window)
    card = window._card_view._card

    def _check() -> None:
        _assert_card_uncut(window)
        _assert_told_of_every_red_rung(window)
        assert window._card_view._card == card

    _check()
    panes = window._panes
    if not _bars(panes.now):
        # The window is too low for the rungs to check and the bars, so it leaves the bars
        # out. Every rung to check is still in view, or the strip says which ones are not.
        for other in ("760x420", "900x720", "1300x620", size):
            _hide(window, other)
            _settle(window)
            _check()
        return
    for pane in (panes.now, panes.after_pane, panes.now, panes.now):
        for mark in ("▲", "▼"):
            found = [label for text, label in _bars(pane) if text.startswith(mark)]
            if found:
                _show_bar(window, found[0])
                places, strip = _red_places(window), _strip(window)
                _click(found[0])
                _settle(window)
                _check()
                # The red rungs stay in view, so the click alone brings up no strip.
                # A bar on either side shows the rungs in both panes.
                if mark == "▼":
                    assert {n: _red_places(window).get(n) for n in places} == places
                else:
                    assert _moved_together(places, _red_places(window))
                    # Only a pane that cannot scroll further keeps part of a rung at its top.
                    # Scrolling up would push a red rung out at the bottom.
                    assert _starts_at_a_rung(panes.now) or _near_the_end(panes.now)
                assert bool(_strip(window)) <= bool(strip)
    shown = _numbers(panes.now)
    assert len(shown) > count + 20
    for other in ("760x420", "900x720", "1300x620", size):
        _hide(window, other)
        _settle(window)
        _check()
        # A layout does not take back what the user asked for
        assert _numbers(panes.now) == shown
    for place in (0.0, 0.3, 1.0):
        panes._yview("moveto", str(place))
        _settle(window)
        # The strip waits for a timer after a scroll
        time.sleep(0.01)
        _settle(window)
        _check()


def test_bars_show_more_rungs_until_none_are_left(review) -> None:
    click = _coils(1, 20)
    window = review("900x720", click, [*click[:8], *_coils(90, 91), *click[8:]])
    panes = window._panes
    assert [text for text, _label in _bars(panes.now)] == ["▲ 5 more", "▼ 5 more"]

    _click(_bar(panes.now, "▲ 5 more"))
    _settle(window)
    assert _numbers(panes.now) == [3, 4, 5, 6, 7, 8, None, 9]
    _click(_bar(panes.now, "▲ 2 more"))
    _settle(window)
    assert _numbers(panes.now) == [1, 2, 3, 4, 5, 6, 7, 8, None, 9]
    assert [text for text, _label in _bars(panes.now)] == ["▼ 5 more"]
    # The other pane shows the same unchanged rungs, with the numbers after the paste
    assert _numbers(panes.after_pane) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]
    _click(_bar(panes.now, "▼ 5 more"))
    _settle(window)
    # A click grows both panes, so they stay lined up
    assert _numbers(panes.now) == [1, 2, 3, 4, 5, 6, 7, 8, None, 9, 10, 11, 12, 13, 14]
    assert _numbers(panes.after_pane)[-1] == 16
    _click(_bar(panes.after_pane, "▼ 5 more"))
    _settle(window)
    assert _numbers(panes.now)[-1] == 19
    assert _numbers(panes.after_pane)[-1] == 21
    _click(_bar(panes.after_pane, "▼ 1 more"))
    _settle(window)
    assert _numbers(panes.now)[-1] == 20
    assert _numbers(panes.after_pane)[-1] == 22
    assert _bars(panes.now) == [] == _bars(panes.after_pane)


def test_the_two_panes_line_up_row_by_row(review) -> None:
    click = _coils(1, 20)
    # Rungs 9 to 11 go, and 2 new rungs take their place
    window = review("1280x800", click, [*click[:8], *_coils(90, 91), *click[11:]])
    panes = window._panes
    now, after = panes.now, panes.after_pane

    assert now._row_tops == after._row_tops
    # Rung 12 in CLICK is rung 11 after the paste, at the same height in each pane
    tops = {entry.shown.number: entry.top for entry in now._entries if entry.shown.number}
    after_tops = {entry.shown.number: entry.top for entry in after._entries if entry.shown.number}
    assert tops[12] == after_tops[11]
    assert tops[8] == after_tops[8]
    # The paste has one rung fewer, so grey fills its place
    assert after.canvas.find_withtag("filler")
    assert not now.canvas.find_withtag("filler")


def test_a_scroll_of_either_pane_moves_the_other(review) -> None:
    click = _coils(1, 40)
    window = review("760x480", click, [click[0], click[-1]])
    panes = window._panes
    canvases = [
        canvas for pane in (panes.now, panes.after_pane) for canvas in (pane.canvas, pane.gutter)
    ]
    for canvas in canvases:
        for delta in (-240, 120):
            before = panes.y()
            # A turn of the mouse wheel over any part of either pane
            canvas.event_generate("<MouseWheel>", delta=delta)
            _settle(window)
            assert panes.y() != before
            assert {other.canvasy(0) for other in canvases} == {panes.y()}


def test_a_bar_is_a_thin_grey_line_across_the_pane(review) -> None:
    click = _coils(1, 20)
    window = review("900x720", click, [*click[:8], *_coils(90, 91), *click[8:]])
    pane = window._panes.now
    text, label = _bars(pane)[0]
    entry = pane._entries[0]

    assert entry.shown.more is not None
    assert text == "▲ 5 more"
    assert entry.height < window._panes.row_height() / 2
    # The label fills the gutter beside the bar
    assert label.winfo_width() == pane.gutter_width
    assert label.winfo_height() == entry.height
    # The grey goes on from the gutter to the right edge
    (grey,) = [item for item in pane.canvas.find_withtag("bar") if pane.canvas.coords(item)[1] == 0]
    left, top, right, bottom = pane.canvas.coords(grey)
    assert (left, top, bottom) == (0, 0, entry.height)
    assert right >= window._panes._wide()
    assert pane.canvas.itemcget(grey, "fill") == label.cget("background")


@pytest.mark.parametrize("mark", ["▲", "▼"])
def test_more_rungs_leave_the_others_where_they_are(review, mark: str) -> None:
    click = _coils(1, 60)
    window = review("760x480", click, [*click[:30], *_coils(90, 91), *click[32:]])
    pane = window._panes.now
    place = next(i for i, rung in enumerate(pane._rungs) if rung.state == "goes")
    wanted = pane._rungs[place]

    def _top() -> int:
        return next(entry.top for entry in pane._entries if entry.shown == wanted)

    def _where() -> int:
        return _top() - pane.scrolled()

    def _used() -> int:
        """Return how much of the pane the rungs fill. The pane fills the view, even below them."""
        return min(pane.height(), pane.needed() - pane.scrolled())

    for _ in range(3):
        # Part of the rung above the wanted one shows at the top
        window._panes.move_to(_top() - 20)
        _settle(window)
        before = _where()
        end = "above" if mark == "▲" else "below"
        grown = _used()
        window._panes.press(next(more for more in pane._more if more.place[1] == end))
        _settle(window)
        grown = _used() - grown
        if mark == "▼":
            assert _where() == before
        else:
            # The rung moves down as far as the rungs grow in the pane, less the part of a
            # rung at the top
            row = window._panes.row_height()
            assert before + grown - row < _where() <= before + grown
            assert _starts_at_a_rung(pane) or _near_the_end(pane)


def test_a_bar_in_view_keeps_the_rung_below_it_in_view(review) -> None:
    click = _coils(1, 60)
    window = review("760x480", click, [*click[:30], *_coils(90, 91), *click[36:]])
    pane = window._panes.now
    for _ in range(3):
        window._panes.move_to(0)
        _settle(window)
        below = pane._rungs[1]
        _click(next(label for text, label in _bars(pane) if text.startswith("▲")))
        _settle(window)
        entry = next(entry for entry in pane._entries if entry.shown == below)
        assert pane.scrolled() <= entry.top
        assert entry.top + entry.height <= pane.scrolled() + pane.seen()
        assert _starts_at_a_rung(pane)


@pytest.mark.parametrize("size", ["900x720", "900x480"])
def test_more_rungs_keep_the_red_rungs_in_view_and_bring_up_no_strip(review, size) -> None:
    """Each press adds rungs above or below the red rungs, which stay in full view.

    The bars are pressed where they are, so that no scroll moves the red rungs. A press below
    leaves them where they are. A press above moves them down as far as the pane grows.
    """
    click = _coils(1, 60)
    window = review(size, click, [*click[:30], *_coils(90, 91), *click[33:]])
    panes = window._panes
    assert sorted(_red_places(window)) == [31, 32, 33]
    after_open = panes.after_pane.canvas.winfo_ismapped()
    for _ in range(4):
        for end in ("above", "below"):
            places = _red_places(window)
            panes.press(next(more for more in panes.now._more if more.place[1] == end))
            _settle(window)
            time.sleep(0.01)
            _settle(window)
            if end == "below":
                assert _red_places(window) == places
            else:
                assert _moved_together(places, _red_places(window))
                assert _starts_at_a_rung(panes.now)
            assert _in_full_rows(window) >= {31, 32, 33}
            assert _strip(window) == ""

    assert _numbers(panes.now)[0] < 31 - 15
    assert _numbers(panes.now)[-1] > 33 + 15
    assert panes.after_pane.canvas.winfo_ismapped() == after_open


def test_an_upward_press_moves_the_rungs_down_into_the_empty_part_of_the_pane(
    review, no_fill
) -> None:
    click = _coils(1, 12)
    window = review("900x900", click, [*click[:2], *_coils(90, 91), *click[5:]])
    panes = window._panes
    before = panes.now.height()
    # The pane fills the view, and its rungs end above the bottom of the pane
    assert panes._free() == 0
    assert panes.now.needed() < before
    places = _red_places(window)

    _click(_bar(panes.now, "▲ 1 more"))
    _settle(window)

    # The rungs still fit, so the pane keeps its height, and the rungs move down
    assert panes.now.needed() <= before
    assert panes.now.height() == before
    moved = {_red_places(window)[n] - places[n] for n in places}
    assert len(moved) == 1 and moved.pop() > 0
    assert _starts_at_a_rung(panes.now)
    assert _in_full_rows(window) >= {3, 4, 5}
    assert _strip(window) == ""


@pytest.mark.parametrize("change", ["difference", "toggle", "save", "comparison"])
def test_a_choice_or_a_new_comparison_starts_from_one_rung_again(
    review, monkeypatch, no_fill, change: str
) -> None:
    click = _coils(1, 40)
    folder = [*click[:10], *_coils(90, 91), *click[12:30], *_coils(92, 93), *click[32:]]
    window = review("900x720", click, folder)
    panes = window._panes
    first = _numbers(panes.now)
    _click(_bar(panes.now, "▲ 5 more"))
    _settle(window)
    assert len(_numbers(panes.now)) == len(first) + 5

    if change == "difference":
        window._on_difference_key(1)
        window._on_difference_key(-1)
    elif change == "toggle":
        window._panes.now.keep.invoke()  # Keep CLICK's rungs
        window._panes.after_pane.keep.invoke()  # Take the difference again
    elif change == "save":
        saved = window._saved_program
        again = SavedProgram(
            saved.session, generation=saved.generation + 1, csv_dir=saved.csv_dir, note=""
        )
        monkeypatch.setattr(window, "_get_saved_program", lambda: again)
        window._follow_saved_program()
    else:
        window._compare_with_click()
        window._show_diff()
    _settle(window)

    assert _numbers(panes.now) == first


def test_the_next_step_starts_from_one_rung_also_if_its_rungs_look_the_same(
    review, no_fill
) -> None:
    click = _coils(1, 12)
    folder = [*click[:6], _coil("C90"), *click[6:]]
    window = review("900x720", click, folder)
    _click(_bar(window._panes.now, "▲ 5 more"))
    _settle(window)

    window._current_idx = None  # The window looks at the same difference, but not as a step
    window._show_diff()
    _settle(window)

    assert _numbers(window._panes.now) == [6, None, 7]


def test_the_same_panes_drawn_again_keep_the_rungs_and_the_scroll_position(review) -> None:
    click = _coils(1, 60)
    window = review("760x480", click, [*click[:30], *_coils(90, 91), *click[32:]])
    pane = window._panes.now
    _click(next(label for text, label in _bars(pane) if text.startswith("▲")))
    _settle(window)
    shown = _numbers(pane)
    window._panes.move_to(pane._entries[3].top + 10)
    _settle(window)
    top = pane.top()

    window._show_diff(keep_scroll=True)
    _settle(window)

    assert _numbers(pane) == shown
    assert top is not None
    assert pane.top() == top


@pytest.mark.parametrize("key", ["<Return>", "<KP_Enter>", "<space>"])
def test_the_keyboard_reaches_a_bar_and_keeps_the_focus(
    review, monkeypatch, no_fill, key: str
) -> None:
    """Run the key's binding directly, because another program can have the keyboard focus."""
    click = _coils(1, 40)
    # High enough that the bar below is still in view after the press
    window = review("900x1100", click, [*click[:20], *_coils(90, 91), *click[20:]])
    pane = window._panes.now
    label = _bar(pane, "▼ 5 more")
    more = next(more for more, again in pane._more.items() if again is label)
    assert str(label.cget("takefocus")) == "1"
    command = re.search(r"\[(\S+) ", label.bind(key))
    assert command is not None

    # The bar would have the focus, so the press passes the focus on to the bar again
    monkeypatch.setattr(pane, "focused", lambda: more)
    assert label.tk.call(command.group(1), "") == "break"
    monkeypatch.undo()
    _settle(window)

    assert len(_numbers(pane)) == 8
    assert window.focus_lastfor() in {again for _text, again in _bars(pane)}


def test_a_key_on_a_bar_keeps_the_focus_on_it_after_the_fill(review, monkeypatch) -> None:
    """The fill has used the empty room, so the press makes the panes scroll."""
    click = _coils(1, 40)
    window = review("900x1100", click, [*click[:20], *_coils(90, 91), *click[20:]])
    pane = window._panes.now
    label = next(label for text, label in _bars(pane) if text.startswith("▼"))
    more = next(more for more, again in pane._more.items() if again is label)
    command = re.search(r"\[(\S+) ", label.bind("<Return>"))
    assert command is not None

    monkeypatch.setattr(pane, "focused", lambda: more)
    assert label.tk.call(command.group(1), "") == "break"
    monkeypatch.undo()
    _settle(window)

    below = [again for again in pane._more if again.place == more.place]
    assert below, "the pane has more rungs below, so the bar stays"
    assert window.focus_lastfor() is pane._more[below[0]]
    assert pane.bar_in_view(below[0])


def _wires_to_edge(canvas: tk.Canvas) -> list[float]:
    """Return the height of each flat black line that reaches the right edge of *canvas*."""
    right = canvas.canvasx(canvas.winfo_width())
    wires = []
    for item in canvas.find_all():
        if canvas.type(item) != "line" or canvas.itemcget(item, "fill") != "#000000":
            continue
        x1, y1, x2, y2 = canvas.coords(item)
        if y1 == y2 and max(x1, x2) >= right:
            wires.append(y1)
    return wires


def _marks_to_edge(canvas: tk.Canvas, colour: str) -> list[tuple[float, float]]:
    """Return the top and bottom of each *colour* box that reaches the right edge in view."""
    right = canvas.canvasx(canvas.winfo_width())
    return [
        (canvas.coords(item)[1], canvas.coords(item)[3])
        for item in canvas.find_all()
        if canvas.type(item) == "rectangle"
        and canvas.itemcget(item, "fill") == colour
        and canvas.coords(item)[2] >= right
    ]


def _short(folder: Path, name: str, rungs: Sequence[Sequence[Sequence[str]]]) -> list[Rung]:
    """Return a rung for each of *rungs*, which holds the rung's rows of cells from column A.

    The first row has a wire after its cells, up to a coil in the output column. The rows
    under it have nothing after their cells.
    """
    path = folder / f"{name}.csv"
    header = "marker," + ",".join(_COLUMNS)
    lines = []
    for n, rows in enumerate(rungs, 1):
        first, *rest = rows
        lines.append("R," + ",".join([*first, *(["-"] * (31 - len(first)))]) + f",out(C{n})")
        lines += ["," + ",".join([*cells, *([""] * (32 - len(cells)))]) for cells in rest]
    path.write_text("\n".join([header, *lines]) + "\n", encoding="utf-8")
    return list(read_csv(path))


_GOES, _NEW = "#fdb8c0", "#acf2bd"


@pytest.mark.parametrize("size", ["900x600", "1600x600"])
@pytest.mark.parametrize(
    ("before", "after", "banded"),
    [
        # The contact in column B, the last column the rungs use, changes on both sides
        ([["X003", "X004"]], [["X003", "X006"]], (False, False)),
        # In CLICK, column B holds the top of an OR ("T"). In the folder, it is a plain wire.
        ([["X003", "T"], ["X004", ""]], [["X003", "-"]], (True, True)),
    ],
)
def test_each_wire_into_the_output_column_reaches_it(
    review,
    tmp_path: Path,
    size: str,
    before: list[list[str]],
    after: list[list[str]],
    banded: tuple[bool, bool],
) -> None:
    """Every wire reaches the output column. Past the drawing, only a changed wire is marked.

    The rungs use columns A and B at most, so each drawing ends long before the output column.
    """
    click = _short(tmp_path, "click", [[["X001"]], [["X002"]], before, [["X005"]]])
    folder = _short(tmp_path, "folder", [[["X001"]], [["X002"]], after, [["X005"]]])
    window = review(size, click, folder)
    panes = window._panes
    for pane, colour, band in zip(
        (panes.now, panes.after_pane), (_GOES, _NEW), banded, strict=True
    ):
        canvas = pane.canvas
        assert canvas.winfo_width() > 100
        for scroll in (0.0, 1.0):
            canvas.xview_moveto(scroll)
            # Every rung in the pane has its wire drawn to the right edge
            wires = _wires_to_edge(canvas)
            assert len(wires) >= len(_numbers(pane))
            marks = _marks_to_edge(canvas, colour)
            if band:
                # The changed wire's thin band goes on along it
                assert len(marks) == 1
                top, bottom = marks[0]
                assert any(top < wire < bottom for wire in wires)
                assert bottom - top < 12
            else:
                # A changed contact's mark stays in its own cell
                assert marks == []


def test_tab_reaches_each_bar_in_turn(review) -> None:
    click = _coils(1, 40)
    window = review("900x720", click, [*click[:20], *_coils(90, 91), *click[20:]])
    panes = window._panes
    order = []
    widget = panes.now.canvas
    for _ in range(8):
        widget = widget.tk_focusNext()
        order.append(widget)

    # The second pane's bars are the first pane's again, so Tab skips them
    bars = [label for _text, label in _bars(panes.now)]
    assert [widget for widget in order if widget in bars] == bars
    assert not {label for _text, label in _bars(panes.after_pane)} & set(order)


@pytest.mark.parametrize("mark", ["▲", "▼"])
def test_a_bar_that_is_pressed_passes_the_focus_on(review, monkeypatch, mark: str) -> None:
    """Pretend that the bar has the focus, because another program can have it."""
    click = _coils(1, 60)
    window = review("900x720", click, [*click[:30], *_coils(90, 91), *click[30:]])
    pane = window._panes.now
    for _ in range(6):
        more = next((more for more, label in pane._more.items() if label["text"][0] == mark), None)
        if more is None:
            break
        _see(pane._more[more])
        _settle(window)
        monkeypatch.setattr(pane, "focused", lambda more=more: more)
        window._panes.press(more)
        monkeypatch.undo()
        _settle(window)
        in_view = [
            label
            for again, label in pane._more.items()
            if label["text"][0] == mark and pane.bar_in_view(again)
        ]
        # A bar that is out of view gives the focus to its pane, which the arrow keys scroll
        assert window.focus_lastfor() is (in_view[0] if in_view else pane.canvas)


def test_a_low_window_folds_the_unchanged_rungs_into_the_bars(review) -> None:
    click = _coils(1, 40)
    window = review("760x476", click, [*click[:20], *_coils(90, 91), *click[23:]])
    panes = window._panes
    assert _numbers(panes.now) == [21, 22, 23]
    # Each bar counts the rung beside the change that the pane leaves out
    assert [text for text, _label in _bars(panes.now)] == ["▲ 5 more", "▼ 5 more"]

    _click(_bar(panes.now, "▲ 5 more"))
    _settle(window)

    # The click shows 5 rungs above. The rung below stays in the bar below.
    assert _numbers(panes.now) == [16, 17, 18, 19, 20, 21, 22, 23]
    assert [text for text, _label in _bars(panes.now)] == ["▲ 5 more", "▼ 5 more"]
    _assert_told_of_every_red_rung(window)

    _click(_bar(panes.now, "▼ 5 more"))
    _settle(window)

    assert _numbers(panes.now) == [16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28]
    _assert_told_of_every_red_rung(window)
    assert _strip(window) == ""


def test_a_fold_keeps_the_nearest_unchanged_rungs_that_fit(review) -> None:
    click = _coils(1, 40)
    window = review("900x520", click, [*click[:16], *_coils(90, 91), *click[19:]])
    panes = window._panes
    pane = panes.now
    numbers = [number for number in _numbers(pane) if number is not None]

    # The panes fold: bars stand for the unchanged rungs that are left out
    assert [text[0] for text, _label in _bars(pane)] == ["▲", "▼"]
    # The rungs in the pane are one run around rungs 17 to 19, which go. The unchanged rungs
    # take turns above and below, so one side has at most one more than the other.
    assert numbers == list(range(numbers[0], numbers[-1] + 1))
    above, below = 17 - numbers[0], numbers[-1] - 19
    assert above >= 1
    assert above - below in (0, 1)
    # The room under the rungs is too low for one more rung
    assert pane.height() - pane.needed() < panes.row_height()
    # Each bar counts only the rungs that the pane leaves out
    for place, dropped in panes._dropped.items():
        shown = above if place[1] == "above" else below
        assert dropped == len(_run(panes, place)) - shown
    _assert_told_of_every_red_rung(window)


def _run(panes, place) -> list:
    """Return the unchanged rows on the side *place* of the change, as the window gives them."""
    rows = list(panes._content.panes.rows)
    changed = [i for i, row in enumerate(rows) if row.now and row.now[0].state != "same"]
    side = rows[: changed[0]] if place[1] == "above" else rows[changed[-1] + 1 :]
    return [row for row in side if row.now and row.now[0].more is None]


def test_a_press_in_the_second_pane_shows_the_rungs_in_both(review) -> None:
    click = _coils(1, 40)
    window = review("900x720", click, [*click[:20], *_coils(90, 91), *click[23:]])
    panes = window._panes
    before = len(_numbers(panes.now))

    _click(_bar(panes.after_pane, "▲ 5 more"))
    _settle(window)

    assert len(_numbers(panes.now)) == before + 5
    assert panes.now._row_tops == panes.after_pane._row_tops
    assert [text for text, _l in _bars(panes.now)] == [text for text, _l in _bars(panes.after_pane)]


@pytest.mark.parametrize("size", ["760x500", "760x540", "900x720"])
def test_a_longer_card_after_a_press_keeps_every_red_rung_told(review, size: str) -> None:
    """The check of a copy in CLICK puts its result on the card through ``_say``, as here."""
    click = _coils(1, 40)
    window = review(size, click, [*click[:20], *_coils(90, 91), *click[23:]])
    panes = window._panes
    for mark in ("▲", "▼"):
        _click(next(label for text, label in _bars(panes.now) if text.startswith(mark)))
        _settle(window)
    shown = _numbers(panes.now)

    window._say("The copy did not reach the clipboard. " * 6)
    _settle(window)

    _assert_card_uncut(window)
    _assert_told_of_every_red_rung(window)
    # A layout does not take back what the user asked for
    assert _numbers(panes.now) == shown


def test_a_bar_stands_for_a_lone_rung_that_the_pane_leaves_out(hidden) -> None:
    pressed = []
    window = hidden("600x140")
    view = RungPanesView(window, lambda _block: None, pressed.append)
    view.pack(fill=tk.BOTH, expand=True)
    view.pack_propagate(False)
    _settle(window)
    view.show(_content(2, 1, lines=3))
    _settle(window)
    assert 1 not in _numbers(view.now)
    assert [text for text, _label in _bars(view.now)] == ["▲ 1 more", "▼ 1 more"]

    _click(_bar(view.now, "▲ 1 more"))
    _settle(window)

    # The window has no more rungs to add, so the view shows the rung by itself. The rung
    # below stays in its bar.
    assert pressed == []
    assert 1 in _numbers(view.now)
    assert [text for text, _label in _bars(view.now)] == ["▼ 1 more"]


def test_a_whole_copy_has_bars_between_its_differences(review) -> None:
    click = _coils(1, 40)
    folder = [*click[:10], *_coils(90, 91), *click[12:30], *_coils(92, 93), *click[32:]]
    window = review("900x720", click, folder)
    window._copy_whole_var.set(True)
    window._show_diff()
    _settle(window)
    panes = window._panes
    assert len(_bars(panes.now)) == len(_bars(panes.after_pane)) == 4

    _click([label for text, label in _bars(panes.now) if text.startswith("▼")][0])
    _settle(window)

    assert _numbers(panes.now)[3:10] == [13, 14, 15, 16, 17, 18, 30]
    assert len(_bars(panes.after_pane)) == 4
    _assert_told_of_every_red_rung(window)


def test_a_program_of_600_rungs_is_drawn_quickly(review) -> None:
    """The limits are generous, because other programs can use the computer."""
    click = _coils(1, 600)
    window = review("900x720", click, [*click[:300], *_coils(900, 901), *click[302:]])
    panes = window._panes
    slowest = 0.0
    for pane, count in ((panes.now, 600), (panes.after_pane, 600)):
        while pane._more:
            start = time.perf_counter()
            panes.press(next(iter(pane._more)))
            slowest = max(slowest, time.perf_counter() - start)
        assert len(_numbers(pane)) == count

    assert slowest < 2
    start = time.perf_counter()
    window._show_diff(keep_scroll=True)
    assert time.perf_counter() - start < 3


def test_no_layout_runs_inside_another_while_the_size_changes(review, monkeypatch) -> None:
    """Change the size and the notice before the last layout is drawn, as a drag does."""
    running: list[str] = []
    nested: list[list[str]] = []

    def _watch(owner: type, name: str) -> None:
        real = getattr(owner, name)

        def _run(self, *args, **options):
            # show calls fit, and each of them checks the strip, all as one layout
            inside = {"fit": ("show",), "_check_strip": ("show", "show_more", "fit")}
            if running and running[-1] not in inside.get(name, ()):
                nested.append([*running, name])
            running.append(name)
            try:
                return real(self, *args, **options)
            finally:
                running.pop()

        monkeypatch.setattr(owner, name, _run)

    _watch(RungPanesView, "fit")
    _watch(RungPanesView, "show")
    _watch(RungPanesView, "show_more")
    _watch(RungPanesView, "_check_strip")
    _watch(ReviewChangesWindow, "_fit")
    click = _coils(1, 60)
    window = review("760x480", click, [*click[:20], *_coils(90, 91), *click[28:]])
    monkeypatch.setattr(window, "_update_notice", lambda: None)
    window._notice = _NOTICE
    sizes = [
        f"{width}x{height}" for height in (440, 480, 520, 620, 720) for width in (760, 900, 1300)
    ]
    for size in [*sizes, *reversed(sizes), *sizes[::4]]:
        _hide(window, size)
        window.update_idletasks()
        window._on_notice()
        for pane in (window._panes.now, window._panes.after_pane):
            for label in list(pane._more.values())[:1]:
                _click(label)
        window._panes.show(window._describe_view(), keep_scroll=True)
        window.update()
        _hide(window, sizes[7])
        window._panes.fit()
        _hide(window, size)
        _settle(window)
        _assert_card_uncut(window)
        _assert_told_of_every_red_rung(window)

    assert len(_numbers(window._panes.now)) > 30
    assert nested == []


def test_the_notice_scrolls_when_it_is_too_long(review) -> None:
    click = _coils(1, 10)
    window = review("760x480", click, [click[0], click[-1]])
    window._notice = "\n".join([_NOTICE] * 12)
    window._notice_open = True
    window._show_notice()
    window._fit_later()
    _settle(window)

    assert window._notice_bar._scroll.winfo_ismapped()
    assert window._notice_bar.text.bind("<Next>")
    _assert_card_uncut(window)


def test_a_click_on_the_notice_of_a_high_window_changes_nothing(review) -> None:
    window = review("900x720", _coils(1, 3), _coils(1, 2))
    window._notice = _NOTICE
    window._show_notice()

    window._on_notice()

    assert not window._notice_open
    assert window._notice_bar.shown == _NOTICE


def test_a_long_title_does_not_cut_refresh(review) -> None:
    window = review("760x480", _coils(1, 3), _coils(1, 2))
    window._source = ProposalSource("Tank and Pump and Motor " * 8)
    window._refresh_source = lambda: None
    window._show_source()
    _settle(window)

    button = window._refresh_btn
    assert button.winfo_width() >= button.winfo_reqwidth()
    assert (
        button.winfo_rootx() + button.winfo_width() <= window.winfo_rootx() + window.winfo_width()
    )
    for label in (window._progress_lbl, window._compare_lbl):
        assert label.cget("text")
        assert label.winfo_width() >= label.winfo_reqwidth()
        assert (
            label.winfo_rootx() + label.winfo_width() <= window.winfo_rootx() + window.winfo_width()
        )


def test_a_long_compare_note_pushes_nothing_out_of_the_window(review) -> None:
    window = review("760x480", _coils(1, 3), _coils(1, 2))
    window._source = ProposalSource("Plant North Filling Line 2 Backup")
    window._refresh_source = lambda: None
    window._show_source()
    window._nick_lbl.configure(text="nicknames.csv found")
    window._show_compare_note(
        "Could not build the workspace. Help > About CLICK Project shows why."
    )
    _settle(window)

    for part in (window._refresh_btn, window._progress_lbl, window._compare_lbl):
        assert part.winfo_width() >= part.winfo_reqwidth()
        assert (
            part.winfo_rootx() + part.winfo_width() <= window.winfo_rootx() + window.winfo_width()
        )


@pytest.mark.parametrize("height", [120, 180])
def test_a_resize_keeps_the_scroll_position(hidden, height: int) -> None:
    view = _panes(hidden, f"600x{height}", _content(30, 3))
    view.move_to(view.now._entries[10].top + 10)
    _settle(view)
    top = view.now.top()

    _hide(view.master, f"600x{height + 5}")
    _settle(view)

    assert top is not None
    assert view.now.top() == top


def test_the_list_takes_less_room_so_that_the_panes_have_theirs(review) -> None:
    """The user can drag the list wider. The card and the panes keep their least width."""
    click = _coils(1, 12)
    window = review("760x480", click, [click[0], *_coils(40, 41), click[-1]])
    window._list_width = 600
    _fit_now(window)

    assert window._lower.winfo_width() >= window._px(_RIGHT_LEAST)
    assert window._panes.winfo_height() >= 100
    _assert_card_uncut(window)
    _assert_told_of_every_red_rung(window)


def test_a_step_after_next_is_drawn_again(review, monkeypatch) -> None:
    """The button that the user clicks is drawn again while its click runs."""
    monkeypatch.setattr(ReviewChangesWindow, "_copy_rungs", lambda self, *_a, **_k: True)
    click = _coils(1, 6)
    window = review("900x720", click, [_coil("C40"), *click[:3], _coil("C41"), *click[3:]])
    first = window._card_view._title.cget("text")

    window._card_view._buttons["load"].invoke()
    _settle(window)
    window._copied = True
    window._update_card()
    _settle(window)
    window._card_view._buttons["action"].invoke()  # Next
    _settle(window)

    assert first == "Add 1 rung above rung 1 in CLICK"
    assert window._card_view._title.cget("text") != first
    _assert_card_uncut(window)


# ---------------------------------------------------------------------------
# The panes and the card alone
# ---------------------------------------------------------------------------


@pytest.fixture
def hidden(tk_root) -> Iterator[Callable[[str], tk.Toplevel]]:
    made: list[tk.Toplevel] = []

    def _make(size: str) -> tk.Toplevel:
        window = tk.Toplevel(tk_root)
        _hide(window, size)
        made.append(window)
        return window

    yield _make
    for window in made:
        window.destroy()


def _shown(number: int, text: str, state="goes") -> ShownRung:
    block = None if state == "same" else 0
    return ShownRung(number, _coil("Y001"), state, text, block=block)


def _panes(hidden, size: str, content: PanesContent) -> RungPanesView:
    window = hidden(size)
    view = RungPanesView(window, lambda _block: None, lambda _more: None)
    view.pack(fill=tk.BOTH, expand=True)
    view.pack_propagate(False)
    _settle(window)
    view.show(content)
    _settle(window)
    return view


def _content(now: int, after: int, *, lines: int = 1, trim: bool = True) -> PanesContent:
    text = "\n".join(f"out(Motor{n})" for n in range(lines))
    return PanesContent(
        "In CLICK now",
        "After the paste",
        RungPanes(
            (
                PaneRow((_shown(1, "out(Start)", "same"),), (_shown(1, "out(Start)", "same"),)),
                PaneRow(
                    tuple(_shown(n + 2, text) for n in range(now)),
                    tuple(_shown(n + 2, "out(Pump)", "new") for n in range(after)),
                ),
                PaneRow(
                    (_shown(now + 2, "out(Tank)", "same"),),
                    (_shown(after + 2, "out(Tank)", "same"),),
                ),
            )
        ),
        check="paste",
        trim=trim,
    )


def test_with_room_both_panes_are_open(hidden) -> None:
    view = _panes(hidden, "600x400", _content(3, 2))

    assert view.after_pane.canvas.winfo_ismapped()
    assert view.after_pane.heading.cget("text") == "After the paste"
    assert not view.strip.winfo_ismapped()


def test_with_less_room_both_panes_stay_open_side_by_side(hidden) -> None:
    view = _panes(hidden, "600x180", _content(5, 6))

    for pane in (view.now, view.after_pane):
        assert pane.canvas.winfo_ismapped()
    assert view.now.body.winfo_rooty() == view.after_pane.body.winfo_rooty()
    assert view.now.body.winfo_rootx() < view.after_pane.body.winfo_rootx()
    assert view.now._row_tops == view.after_pane._row_tops


def test_then_the_unchanged_rungs_go_and_then_the_bars(hidden) -> None:
    # Wide enough that no rung needs the sideways scroll bar
    view = _panes(hidden, "1400x400", _content(1, 1, trim=True))
    assert _numbers(view.now) == [1, 2, 3]
    # Room for the headings, the column letters and one rung, but not for the bars too
    height = view._heading_height() + view._letters_height()
    height += view.row_height() + 7

    _hide(view.master, f"1400x{height}")
    _settle(view)

    assert _numbers(view.now) == [2]
    assert _bars(view.now) == []
    assert not view.strip.winfo_ismapped()


def test_a_rung_that_is_cut_in_half_is_not_in_view(hidden) -> None:
    view = _panes(hidden, "600x400", _content(6, 0, trim=False))
    row = view.row_height()
    for pixels in range(row, row * 7, 7):
        view.set_body_height(pixels + 2)
        view.move_to(0)
        hidden_rungs, count = view.now.out_of_view()
        # One unchanged rung is above the rungs that go away
        inside = pixels // row
        assert (count, 6 - len(hidden_rungs)) == (6, min(max(inside - 1, 0), 6))


@pytest.mark.parametrize("width", [300, 450, 600, 900])
@pytest.mark.parametrize("height", [60, 75, 90, 120, 160, 240])
@pytest.mark.parametrize("trim", [True, False])
def test_the_strip_is_never_cut(hidden, width: int, height: int, trim: bool) -> None:
    view = _panes(hidden, f"{width}x{height}", _content(30, 3, trim=trim))

    assert view.strip.winfo_ismapped()
    assert _bottom(view.strip) <= _bottom(view)
    assert view.strip.winfo_height() >= view.strip.winfo_reqheight()


def test_the_keyboard_reaches_and_scrolls_both_panes(hidden) -> None:
    view = _panes(hidden, "600x180", _content(5, 6))

    for pane in (view.now, view.after_pane):
        assert str(pane.canvas.cget("takefocus")) == "1"
        canvas = pane.canvas
        # Page Down scrolls both panes down, and the right arrow scrolls both sideways
        view.move_to(0)
        view._move_sideways(0)
        assert _run_key(canvas, "<Next>") == "break"
        assert _run_key(canvas, "<Right>") == "break"
        _settle(view)
        assert view.y() > 0
        assert view._x > 0
        for other in (view.now.canvas, view.after_pane.canvas):
            assert (other.canvasx(0), other.canvasy(0)) == (view._x, view.y())
        # A key with Alt is the window's, so the pane leaves it alone
        y = view.y()
        assert _run_key(canvas, "<Down>", state=0x20000) == "None"
        assert view.y() == y


def test_a_right_click_copies_a_rungs_pyrung_code(hidden, monkeypatch) -> None:
    view = _panes(hidden, "600x500", _content(1, 1, trim=False))
    pane = view.now
    copied: list[str] = []
    menus: list[tk.Menu] = []
    # Neither the real clipboard nor a menu on the screen
    monkeypatch.setattr(pane, "_copy", copied.append)
    monkeypatch.setattr(tk.Menu, "tk_popup", lambda menu, _x, _y, *_rest: menus.append(menu))
    entry = next(entry for entry in pane._entries if entry.shown.state == "goes")

    def right_click(y: int) -> None:
        pane._open_menu(
            SimpleNamespace(widget=pane.canvas, y=y - pane.scrolled(), x_root=0, y_root=0)
        )

    right_click(entry.top + 2)

    (menu,) = menus
    assert menu.entrycget(0, "label") == "Copy pyrung code"
    menu.invoke(0)
    assert copied == [entry.shown.text]

    # Below the last rung there is no rung to copy
    right_click(pane.needed() + 50)
    assert len(menus) == 1


def test_another_program_forgets_the_drawings_of_the_last(hidden) -> None:
    view = _panes(hidden, "600x500", replace(_content(2, 1, trim=False), about=("a.csv", 0)))
    first = set(view._drawings[0])
    assert first

    # Another difference of the same program keeps the drawings
    view.show(replace(view._content, about=("a.csv", 1)))
    assert first <= set(view._drawings[0])

    view.show(replace(_content(1, 1, trim=False), about="b.csv"))
    assert not first & set(view._drawings[0])
    assert len(view._drawings[0]) == 3


def test_each_pane_draws_the_nicknames_of_its_own_side(hidden) -> None:
    content = replace(
        _content(1, 1, trim=False),
        now_nicknames={"Y001": "Fan"},
        after_nicknames={"Y001": "Pump"},
    )
    view = _panes(hidden, "600x500", content)

    def drawn(pane) -> set[str]:
        # The coil's nickname is in the output column
        return {
            canvas.itemcget(item, "text")
            for canvas in (pane.canvas, pane.output)
            for item in canvas.find_withtag("rung")
            if canvas.type(item) == "text"
        }

    assert "Fan" in drawn(view.now) and "Pump" not in drawn(view.now)
    assert "Pump" in drawn(view.after_pane) and "Fan" not in drawn(view.after_pane)


def test_the_gutter_shows_each_rungs_number_and_mark_beside_it(hidden) -> None:
    view = _panes(hidden, "600x500", _content(2, 1, trim=False))
    now, after = view.now, view.after_pane

    assert _gutter_numbers(now) == ["1  ", "2 -", "3 -", "4  "]
    # The second pane has one new rung opposite two that go, so grey fills the rest of the row
    assert _gutter_numbers(after) == ["1  ", "2 +", "3  "]
    assert after.canvas.find_withtag("filler")

    def heights(pane) -> dict[str, float]:
        """Return how far down the gutter each number is."""
        gutter = pane.gutter
        texts = [item for item in gutter.find_withtag("number") if gutter.type(item) == "text"]
        return {gutter.itemcget(item, "text"): gutter.coords(item)[1] for item in texts}

    # Rung 4 in CLICK is rung 3 after the paste, and their numbers are at the same height
    assert heights(now)["4  "] == heights(after)["3  "]
    assert heights(now)["2 -"] == heights(after)["2 +"]


def _gutter_texts(pane) -> list[tuple[str, tuple[int, int, int, int], int]]:
    """Return each number and mark in the gutter, with its box and its width in its font."""
    gutter = pane.gutter
    found = []
    for item in gutter.find_withtag("number"):
        if gutter.type(item) == "text":
            text = gutter.itemcget(item, "text")
            font = tkfont.Font(root=gutter, name=gutter.itemcget(item, "font"), exists=True)
            found.append((text, gutter.bbox(item), font.measure(text)))
    return found


def _rail_x(pane) -> float:
    """Return where the left rail of the first rung is, in screen pixels."""
    canvas = pane.canvas
    rails = [
        canvas.coords(item)[0]
        for item in canvas.find_withtag("rung")
        if canvas.type(item) == "line" and canvas.coords(item)[0] == canvas.coords(item)[2]
    ]
    return canvas.winfo_rootx() - canvas.canvasx(0) + min(rails)


def test_the_letter_row_has_a_blank_corner_over_the_gutter(hidden) -> None:
    """CLICK shows a blank cell over its rung numbers, with a line on the left rail."""
    view = _panes(hidden, "600x500", _content(2, 1, trim=False))
    for pane in (view.now, view.after_pane):
        corner = pane.corner
        (line,) = corner.winfo_children()
        line_x = line.winfo_rootx()
        # The blank cell starts where the gutter starts, and its line sits on the rail
        assert corner.winfo_rootx() == pane.gutter.winfo_rootx()
        assert line.winfo_width() == 1
        assert line_x == round(_rail_x(pane))
        # The line looks like the line between two letters
        letters = pane.column_letters
        edges = [item for item in letters.find_all() if letters.type(item) == "line"]
        assert line.cget("background") == letters.itemcget(edges[0], "fill")
        # Every letter is right of the line, over its own column
        left = letters.winfo_rootx() - letters.canvasx(0)
        middles = [left + x for x in _letters(letters).values()]
        assert middles
        assert all(middle > line_x for middle in middles)


def _bar_content(count: int, last_number: int) -> PanesContent:
    """Return panes with a bar of *count* rungs above rung *count* + 1 and a change below it.

    *last_number* is the largest rung number that the step can show.
    """
    bar = more_bar(MoreRungs((0, "above"), count))
    same = _shown(count + 1, "out(Start)", "same")
    return PanesContent(
        "In CLICK now",
        "After the paste",
        RungPanes(
            (
                PaneRow((bar,), (bar,)),
                PaneRow((same,), (same,)),
                PaneRow(
                    (_shown(count + 2, "out(Tank)"),), (_shown(count + 2, "out(Pump)", "new"),)
                ),
            )
        ),
        check="paste",
        about="main.csv",
        last_number=last_number,
    )


def _assert_nothing_cut(pane) -> None:
    """Check that every number, mark and bar label of *pane* is in full view."""
    width = pane.gutter.winfo_width()
    assert width == pane.gutter_width
    for _text, label in _bars(pane):
        assert label.winfo_reqwidth() <= width
    # Each number and mark is clear of the current difference's edge
    for text, (left, _top, right, _bottom), size in _gutter_texts(pane):
        assert size + 2 * _MARGIN <= width, text
        assert _MARGIN - 2 <= left and right <= width, text


def test_the_gutter_is_as_wide_as_the_largest_number_of_the_step(hidden) -> None:
    """The gutter fits the largest number that the step can show, with any mark."""
    view = _panes(hidden, "600x500", replace(_content(2, 1, trim=False), last_number=5))
    now, after = view.now, view.after_pane

    def room(number: int) -> int:
        return max(now.number_width(f"{number} {mark}") for mark in "-+◀")

    # No bars: the gutter fits "5 -" and a few pixels on each side, not today's rungs only
    assert now.gutter_width == after.gutter_width == room(5)
    for pane in (now, after):
        _assert_nothing_cut(pane)

    view.show(replace(_content(2, 1, trim=False), last_number=12_345))
    _settle(view)
    assert now.gutter_width == after.gutter_width == room(12_345) > room(5)

    # A step with bars has room for the widest label of 5 rungs
    view.show(_bar_content(5, last_number=7))
    _settle(view)
    widest_bar = now.gutter_needs(
        [more_bar(MoreRungs((0, "below"), 5, between=True)), more_bar(MoreRungs((0, "above"), 5))]
    )
    assert now.gutter_width == after.gutter_width == max(room(7), widest_bar)
    for pane in (now, after):
        assert [text for text, _label in _bars(pane)] == ["▲ 5 more"]
        _assert_nothing_cut(pane)


def test_the_gutter_keeps_its_width_while_the_user_stays_on_a_step(hidden) -> None:
    """A press on a bar never moves the columns. Another step fits its own gutter."""
    view = _panes(hidden, "600x500", _bar_content(5, last_number=99_999))
    wide = view.now.gutter_width
    # The press leaves 1 rung behind the bar
    view.show_more(_bar_content(1, last_number=99_999), MoreRungs((0, "above"), 4))
    _settle(view)
    assert [text for text, _label in _bars(view.now)] == ["▲ 1 more"]
    assert view.now.gutter_width == view.after_pane.gutter_width == wide

    # Another difference, even one shown without a scroll back to the left, fits its own gutter
    other = replace(_content(2, 1, trim=False), about=("main.csv", 1), last_number=5)
    view.show(other, keep_scroll=True)
    _settle(view)
    assert view.now.gutter_width == view.after_pane.gutter_width < wide


@pytest.fixture
def big_fonts(tk_root) -> Iterator[None]:
    """Draw at 16/9 points a pixel, where a 4-digit number is wider than "▼ 5 more"."""
    old = tk_root.tk.call("tk", "scaling")
    tk_root.tk.call("tk", "scaling", 16 / 9)
    yield
    tk_root.tk.call("tk", "scaling", old)


def _columns_at(window: ReviewChangesWindow) -> tuple[list[int], list[int], int]:
    """Return where the rungs start in each pane, each gutter's width, and the largest number."""
    panes = (window._panes.now, window._panes.after_pane)
    numbers = [entry.shown.number for entry in panes[0]._entries if entry.shown.number]
    return (
        [pane.canvas.winfo_rootx() for pane in panes],
        [pane.gutter_width for pane in panes],
        max(numbers),
    )


def test_presses_past_rung_999_do_not_move_the_columns(review, big_fonts, no_fill) -> None:
    """Each press brings in 5 more rungs. The fourth one reaches rung 1000 and more."""
    click = _coils(1, 1100)
    window = review("900x700", click, [*click[:984], _coil("C1999"), *click[985:]])
    lefts, widths, largest = _columns_at(window)
    assert largest < 1000

    for _ in range(5):
        below = next(more for more in window._panes.bars() if more.place[1] == "below")
        window._on_more(below)
        _settle(window)
        now_lefts, now_widths, largest = _columns_at(window)
        assert (now_lefts, now_widths) == (lefts, widths)
    assert largest >= 1000
    for pane in (window._panes.now, window._panes.after_pane):
        _assert_nothing_cut(pane)


def test_rungs_that_fill_a_taller_window_do_not_move_the_columns(review, big_fonts) -> None:
    """The window adds rungs past rung 999 as it grows taller. The columns stay where they are."""
    click = _coils(1, 1100)
    window = review("900x420", click, [*click[:995], _coil("C1999"), *click[996:]])
    lefts, widths, largest = _columns_at(window)
    assert largest < 1000

    for size in ("900x700", "900x1000", "900x1400"):
        _hide(window, size)
        _fit_now(window)
        _settle(window)
        now_lefts, now_widths, largest = _columns_at(window)
        assert (now_lefts, now_widths) == (lefts, widths)
    assert largest >= 1000
    for pane in (window._panes.now, window._panes.after_pane):
        _assert_nothing_cut(pane)


def test_a_rung_shows_its_pyrung_text_when_the_pointer_rests_on_it(hidden, monkeypatch) -> None:
    view = _panes(hidden, "600x500", _content(2, 1, trim=False))
    shown: list[str] = []
    # The tip would open a window on the screen, so the test only notes its text
    monkeypatch.setattr(type(view.now.tip), "_show", lambda tip, text, _x, _y: shown.append(text))
    entry = view.now._entries[1]
    canvas = view.now.canvas

    canvas.event_generate("<Motion>", x=40, y=entry.top + 5 - view.y())
    time.sleep(0.7)
    _settle(view)

    assert shown == ["out(Motor0)"]
    canvas.event_generate("<Leave>")
    assert view.now.tip._entry is None


def test_the_tip_of_a_rung_has_each_cut_name_in_full(hidden, monkeypatch) -> None:
    view = _panes(hidden, "600x500", _content(2, 1, trim=False))
    shown: list[str] = []
    monkeypatch.setattr(type(view.now.tip), "_show", lambda tip, text, _x, _y: shown.append(text))
    entry = view.now._entries[1]
    # A nickname on two lines, and a field name cut short. Both lines of the nickname keep it.
    entry.drawing.shapes.extend(
        [
            Text(0, 0, "Main_Tank_Inl", "nick", full="Main_Tank_Inlet_Valve_Op"),
            Text(0, 9, "et_Valve_Op", "nick", full="Main_Tank_Inlet_Valve_Op"),
            Text(0, 20, "Preset_Val…", "bold", full="Preset_Value_Of_Step"),
        ]
    )

    view.now.canvas.event_generate("<Motion>", x=40, y=entry.top + 5 - view.y())
    time.sleep(0.7)
    _settle(view)

    assert shown == ["out(Motor0)\n\nIn full:\nMain_Tank_Inlet_Valve_Op\nPreset_Value_Of_Step"]


def _copies(window: ReviewChangesWindow, monkeypatch) -> list[str]:
    """Return the list that gets what the window copies, which never reaches the clipboard."""
    copied: list[str] = []
    monkeypatch.setattr(window, "_put_on_clipboard", copied.append)

    def _refuse(*_args, **_kwargs) -> None:
        raise AssertionError("The test touched the real clipboard")

    monkeypatch.setattr(window, "clipboard_clear", _refuse)
    monkeypatch.setattr(window, "clipboard_append", _refuse)
    return copied


def test_the_copy_button_copies_the_difference_as_markdown(review, monkeypatch) -> None:
    click = _coils(1, 5)
    window = review("1280x800", click, [*click[:2], _coil("C40"), *click[3:]])
    copied = _copies(window, monkeypatch)

    # Its name says "Diff", so that nobody takes it for the step's "Copy 1 rung" button
    assert window._copy_btn.cget("text") == "Copy Diff"
    assert str(window._copy_btn.cget("state")) == "normal"
    window._copy_btn.invoke()

    (text,) = copied
    lines = text.splitlines()
    assert lines[:3] == ["## main", "", "Replace rung 3 in CLICK with 1 new rung."]
    assert lines[4] == "```diff" and lines[-1] == "```"
    # CLICK's rung goes, the new rung comes in, and the rungs next to them are context
    assert any(line.startswith("-") and "C3" in line for line in lines)
    assert any(line.startswith("+") and "C40" in line for line in lines)
    assert any(line.startswith(" ") and "C2" in line for line in lines)
    assert any(line.startswith(" ") and "C4" in line for line in lines)


def test_the_copy_button_copies_every_difference_of_a_whole_program(review, monkeypatch) -> None:
    click = _coils(1, 40)
    folder = [*click[:10], *_coils(90, 91), *click[12:30], *_coils(92, 93), *click[32:]]
    window = review("900x720", click, folder)
    window._copy_whole_var.set(True)
    window._show_diff()
    _settle(window)
    copied = _copies(window, monkeypatch)

    window._copy_btn.invoke()

    (text,) = copied
    lines = text.splitlines()
    # One heading, then each difference with its own line and diff block
    assert lines.count("## main") == 1
    assert len([line for line in lines if line.startswith("Replace")]) == 2
    assert lines.count("```diff") == 2
    assert any(line.startswith("+") and "C90" in line for line in lines)
    assert any(line.startswith("+") and "C93" in line for line in lines)


def test_a_right_click_on_a_changed_rung_copies_its_difference(review, monkeypatch) -> None:
    click = _coils(1, 5)
    window = review("1280x800", click, [*click[:2], _coil("C40"), *click[3:]])
    copied = _copies(window, monkeypatch)
    menus: list[tk.Menu] = []
    monkeypatch.setattr(tk.Menu, "tk_popup", lambda menu, _x, _y, *_rest: menus.append(menu))
    window._copy_btn.invoke()
    pane = window._panes.after_pane

    def right_click(entry) -> tk.Menu:
        event = SimpleNamespace(
            widget=pane.canvas, y=entry.top + 2 - pane.scrolled(), x_root=0, y_root=0
        )
        pane._open_menu(event)
        return menus[-1]

    new = next(entry for entry in pane._entries if entry.shown.state == "new")
    menu = right_click(new)
    assert menu.entrycget(1, "label") == "Copy this difference"
    menu.invoke(1)
    # The menu copies the same text as the button
    assert copied[1] == copied[0]

    # An unchanged rung belongs to no difference, so its menu only copies its code
    same = next(entry for entry in pane._entries if entry.shown.state == "same" and entry.drawing)
    assert right_click(same).index("end") == 0


def _menu_labels(window: ReviewChangesWindow, monkeypatch, *, left: bool = False) -> list[str]:
    """Return the labels of the right-click menu of the first rung of a difference.

    The rung is in the second pane, or in the first one if *left* is set.
    """
    menus: list[tk.Menu] = []
    monkeypatch.setattr(tk.Menu, "tk_popup", lambda menu, _x, _y, *_rest: menus.append(menu))
    pane = window._panes.now if left else window._panes.after_pane
    entry = next(e for e in pane._entries if e.shown.block is not None and e.drawing)
    pane._open_menu(
        SimpleNamespace(widget=pane.canvas, y=entry.top + 2 - pane.scrolled(), x_root=0, y_root=0)
    )
    menu = menus[-1]
    return [menu.entrycget(i, "label") for i in range(menu.index("end") + 1)]


def test_a_skipped_difference_copies_with_a_line_that_says_so(review, monkeypatch) -> None:
    click = _coils(1, 5)
    window = review("1280x800", click, [*click[:2], _coil("C40"), *click[3:]])
    copied = _copies(window, monkeypatch)
    window._panes.now.keep.invoke()  # Keep CLICK's rungs: skip the difference
    _settle(window)

    assert str(window._copy_btn.cget("state")) == "normal"
    window._copy_btn.invoke()
    (text,) = copied
    lines = text.splitlines()
    assert lines[2] == "You left this difference out: replace rung 3 in CLICK with 1 new rung."
    # The text still shows what the difference changes
    assert any(line.startswith("-") and "C3" in line for line in lines)
    assert any(line.startswith("+") and "C40" in line for line in lines)


@pytest.mark.parametrize("state", ["pasted", "done"])
def test_a_difference_that_click_has_gets_no_copy(review, monkeypatch, state: str) -> None:
    click = _coils(1, 5)
    window = review("1280x800", click, [*click[:2], _coil("C40"), *click[3:]])
    copied = _copies(window, monkeypatch)
    change = window._changes["main.csv"]
    if state == "pasted":
        window._pasted["main.csv"] = frozenset({change.differences[0]})
    else:
        window._done.add("main.csv")
    window._show_diff()
    _settle(window)

    assert str(window._copy_btn.cget("state")) == "disabled"
    assert _menu_labels(window, monkeypatch) == ["Copy pyrung code"]
    window._copy_difference()
    window._copy_difference(0)
    assert copied == []


def test_a_program_only_in_click_can_be_copied_while_it_is_to_be_deleted(
    review, monkeypatch
) -> None:
    click = _coils(1, 5)
    window = review("1280x800", click, click, click_only={"old": _coils(20, 22)})
    copied = _copies(window, monkeypatch)
    row = [name for name, *_rest in window._items].index("subroutines/old.csv")
    window._select_row(row)
    _settle(window)

    # The button and the right-click menu agree
    assert str(window._copy_btn.cget("state")) == "normal"
    assert "Copy this difference" in _menu_labels(window, monkeypatch, left=True)
    window._copy_btn.invoke()
    assert len(copied) == 1

    window._take_var.set(False)
    window._on_take()  # Keep the program in CLICK
    _settle(window)
    assert str(window._copy_btn.cget("state")) == "disabled"


@pytest.mark.parametrize("first", ["main.csv", "subroutines/old.csv"])
def test_the_copy_button_follows_the_program_it_moves_to(review, monkeypatch, first) -> None:
    """Copy Diff is on for main.csv's difference and off for old.csv, which CLICK keeps."""
    click = _coils(1, 5)
    window = review(
        "1280x800",
        click,
        [*click[:2], _coil("C40"), *click[3:]],
        click_only={"old": _coils(20, 22)},
    )
    names = [name for name, *_rest in window._items]
    window._select_row(names.index("subroutines/old.csv"))
    _settle(window)
    window._take_var.set(False)
    window._on_take()  # Keep the program in CLICK
    _settle(window)
    on = {"main.csv": "normal", "subroutines/old.csv": "disabled"}

    second = "subroutines/old.csv" if first == "main.csv" else "main.csv"
    for name in (first, second):
        window._select_row(names.index(name))
        _settle(window)
        assert str(window._copy_btn.cget("state")) == on[name], name


def test_the_changed_cells_are_marked_red_before_and_green_after(review) -> None:
    click = _coils(1, 5)
    window = review("1280x800", click, [*click[:2], _coil("C40"), *click[3:]])
    panes = window._panes

    def fills(pane) -> set[str]:
        # The changed coil's mark is in the output column
        return {
            canvas.itemcget(item, "fill")
            for canvas in (pane.canvas, pane.output)
            for item in canvas.find_withtag("rung")
            if canvas.type(item) == "rectangle"
        }

    assert "#fdb8c0" in fills(panes.now)
    assert "#acf2bd" not in fills(panes.now)
    assert "#acf2bd" in fills(panes.after_pane)


def test_only_the_rungs_near_the_view_are_painted(review) -> None:
    click = _coils(1, 300)
    window = review("900x720", click, [*click[:150], *_coils(900, 901), *click[152:]])
    panes = window._panes
    for pane in (panes.now, panes.after_pane):
        while pane._more:
            panes.press(next(iter(pane._more)))
    _settle(window)
    pane = panes.now
    assert len(_numbers(pane)) == 300

    assert len(pane._painted) < 30
    numbers = {int(text.split()[0]) for text in _gutter_numbers(pane) if text.split()}
    assert 300 not in numbers
    panes._yview("moveto", "1.0")
    _settle(window)
    numbers = {int(text.split()[0]) for text in _gutter_numbers(pane) if text.split()}
    assert 300 in numbers
    assert len(pane._painted) < 60


def _draw_card(hidden, card: StepCard, *, width: int = 600) -> StepCardView:
    window = hidden(f"{width}x500")
    view = StepCardView(window, {"action": lambda: None})
    view.pack(fill=tk.X)
    view.foot.pack(side=tk.BOTTOM, fill=tk.X)
    view.show(card)
    view.set_open(True)
    _settle(window)
    return view


_LINES = (
    CardLine(button="Copy 2 rungs", command="action", current=True),
    CardLine("In CLICK, click rung 2's number to select the rung, and paste over it. " * 3),
    CardLine("after the rungs appear in CLICK", "Next →", "action", enabled=False),
)


def test_a_card_with_too_little_room_shrinks_only_its_notes(hidden) -> None:
    notes = tuple(f"Note {n} about the Motor and the Pump. " * 3 for n in range(8))
    view = _draw_card(hidden, StepCard("Replace rung 2 in CLICK", "main.csv", "", notes, _LINES))
    lines = view._lines.winfo_reqheight

    full = view.fit(600, 1000)
    whole = lines()
    assert not view._notes_more.winfo_ismapped()
    small = view.fit(600, full - 60)
    _settle(view)

    assert small <= full - 60
    assert lines() == whole
    assert view._lines.winfo_height() >= whole
    assert view._notes_more.winfo_ismapped()


def test_the_focus_stays_on_the_button_when_the_card_is_drawn_again(hidden) -> None:
    view = _draw_card(hidden, StepCard("Step 1", lines=_LINES))
    view._buttons["action"].focus_set()
    _settle(view)
    if view.focus_get() is None:
        pytest.skip("another program has the keyboard focus")

    view.show(StepCard("Step 2", lines=_LINES))
    _settle(view)

    assert view.focus_get() is view._buttons["action"]


def test_the_card_is_drawn_while_a_combobox_list_has_the_focus(hidden, monkeypatch) -> None:
    view = _draw_card(hidden, StepCard("Step 1", lines=_LINES))

    def _focus_get():
        # Python 3.13.5 does this. Python 3.13.18 returns None.
        raise KeyError("popdown")

    monkeypatch.setattr(view, "focus_get", _focus_get)

    view.show(StepCard("Step 2", lines=_LINES))

    assert view._title.cget("text") == "Step 2"


def test_the_window_follows_click_after_an_error(review, monkeypatch) -> None:
    window = review("900x720", _coils(1, 3), _coils(1, 2))
    window.after_cancel(window._watch)
    again = []
    monkeypatch.setattr(window, "after", lambda _ms, call: again.append(call))

    def _fail():
        raise RuntimeError("Tank")

    monkeypatch.setattr(window, "_get_saved_program", _fail)
    with pytest.raises(RuntimeError, match="Tank"):
        window._watch_saved_program()

    assert again == [window._watch_saved_program]


def test_the_smallest_size_fits_the_screen(review, monkeypatch) -> None:
    monkeypatch.setattr(f"{MODULE}.work_area", lambda _parent: (0, 0, 700, 400))
    window = review("700x360", _coils(1, 3), _coils(1, 2))

    wide, high = window.minsize()
    assert wide < 700
    assert high < 400


def test_a_word_wider_than_the_card_counts_its_rows(hidden) -> None:
    note = "Motor" * 100
    view = _draw_card(hidden, StepCard("Replace rung 2", notes=(note,), lines=_LINES))

    view.fit(600, 1000)
    _settle(view)

    assert view._notes.dlineinfo("end-1c") is not None
    assert view._notes.yview() == (0.0, 1.0)


def _press(widget: tk.Misc, key: str, **options) -> None:
    widget.event_generate(key, **options)
    widget.update()


def _run_key(widget: tk.Misc, key: str, *, state: int = 0) -> str:
    """Run *widget*'s own binding of *key*, and return what it returns.

    This runs the binding directly, because a key that Tk sends goes to the window with the
    keyboard focus, and another program can have it. Tkinter's binding takes the event's
    fields in its ``_subst_format`` order.
    """
    command = re.search(r"\[(\S+) ", widget.bind(key))
    assert command is not None
    fields = dict.fromkeys(widget._subst_format, "??")
    fields.update(
        {"%#": "0", "%s": str(state), "%W": str(widget), "%T": "2", "%K": key.strip("<>")}
    )
    return str(widget.tk.call(command.group(1), *fields.values()))


def test_alt_and_an_arrow_moves_to_another_difference(review, monkeypatch) -> None:
    click = _coils(1, 30)
    window = review("760x480", click, [click[0], click[-1]])
    moved: list[int] = []
    monkeypatch.setattr(window, "_on_difference_key", lambda way: moved.append(way) or "break")
    canvas = window._panes.now.canvas
    # The window's bindings come before Tk's own for a canvas
    assert canvas.bindtags()[1:3] == (str(window), "Canvas")
    canvas.focus_set()
    canvas.update()
    if canvas.focus_get() is not canvas:
        pytest.skip("another program has the keyboard focus")
    y = window._panes.y()

    _press(canvas, "<Down>", state=0x20000)

    assert moved == [1]
    assert window._panes.y() == y


def test_files_that_changed_after_the_window_read_them_are_not_shown(review) -> None:
    window = review("900x720", _coils(1, 3), _coils(1, 2))
    assert not window._proposed_sources().error
    window._after_sources = None
    write_csv(window._folder / "main.csv", _coils(1, 7))

    window._view_name = "main.csv"
    note = window._describe_view().note
    assert "click Restart" in note
    assert "pyrung" not in note
    assert not window._proposed_sources().texts


def test_restart_is_not_named_when_the_files_are_gone(review) -> None:
    window = review("900x720", _coils(1, 3), _coils(1, 2))
    window._after_sources = None
    (window._folder / "main.csv").unlink()

    note = window._describe_view().note
    assert "are gone" in note
    assert "Restart" not in note


def test_a_csv_that_the_window_does_not_read_changes_nothing(review) -> None:
    window = review("900x720", _coils(1, 3), _coils(1, 2))
    window._after_sources = None
    (window._folder / "notes").mkdir()
    (window._folder / "notes" / "tank.csv").write_text("x", encoding="utf-8")

    assert not window._proposed_sources().error


def test_the_options_menu_offers_restore_only_for_the_workspace(review) -> None:
    window = review("900x720", _coils(1, 3), _coils(1, 2))
    menu = window._options_menu
    labels = {
        menu.entrycget(index, "label"): str(menu.entrycget(index, "state"))
        for index in range(menu.index("end") + 1)
        if menu.type(index) != "separator"
    }

    assert set(labels) == {
        "Copy: Changed rungs",
        "Copy: Whole program",
        "Show nicknames in math",
        "Ignore comment spacing",
        "Restore Edits from Backup...",
    }
    # A plain folder has no backup of the workspace's edits
    assert labels["Restore Edits from Backup..."] == "disabled"


def test_the_arrow_keys_and_a_click_choose_a_file(review) -> None:
    click = _coils(1, 5)
    window = review(
        "900x600",
        click,
        [click[0], *_coils(40, 41), click[-1]],
        fit_list=True,
        Pump=_coils(1, 2),
        Tank=_coils(1, 2),
    )
    files = window._files
    names = [card.name for card in files.cards]
    assert names == [name for name, *_ in window._items]
    main = names.index("main.csv")
    # The first step is current at the start, and its card is the selected one
    assert files.selected == window._current_idx == 0

    assert _run_key(files.canvas, "<Home>") == "break"
    _settle(window)
    assert files.selected == 0 and window._view_name == names[0]
    assert _run_key(files.canvas, "<Down>") == "break"
    _settle(window)
    assert files.selected == 1 and window._view_name == names[1]
    assert _run_key(files.canvas, "<End>") == "break"
    _settle(window)
    # Alt+Down goes on to the window, which moves to the next difference
    assert _run_key(files.canvas, "<Down>", state=0x20000) == "None"
    assert files.selected == len(names) - 1 and window._view_name == names[-1]

    files._views[main].name.event_generate("<Button-1>")
    _settle(window)
    assert files.selected == main and window._view_name == "main.csv"
    # The selected card has the blue edge, and the others the grey one
    edges = [int(view.frame.cget("highlightthickness")) for view in files._views]
    assert edges == [2 if index == main else 1 for index in range(len(names))]


def test_the_files_that_are_up_to_date_wait_under_the_others_in_a_closed_group(review) -> None:
    click = _coils(1, 5)
    same = {"Pump": _coils(1, 2), "Tank": _coils(1, 2)}
    window = review(
        "900x600",
        click,
        [click[0], *_coils(40, 41), click[-1]],
        click_only=same,
        fit_list=True,
        Fill=_coils(1, 2),
        **same,
    )
    files = window._files
    names = [name for name, *_ in window._items]
    up_to_date = ["subroutines/Pump.csv", "subroutines/Tank.csv"]
    needing = [name for name in names if name not in up_to_date]
    assert needing and all(name in names for name in up_to_date)

    def shown() -> list[str]:
        """Return the names of the cards in view, from the top."""
        views = [files._views[index] for index in files.order()]
        mapped = [view for view in views if view.frame.winfo_ismapped()]
        return [view.card.name for view in sorted(mapped, key=lambda v: v.frame.winfo_y())]

    # The files that need work come first, in the order of the rows
    assert [names[index] for index in files.order()] == needing + up_to_date
    # The group is closed. Its heading counts the files, and the line under it names them.
    assert not files.opened
    assert files._group.title.cget("text") == "▸ Up to date (2)"
    # A line break may stand only where a space stands between two names
    listed = files._group.names.cget("text").replace("\n", " ")
    assert listed == "subroutines/Pump.csv, subroutines/Tank.csv"
    assert shown() == needing
    last = files._views[names.index(needing[-1])].frame
    assert files._group.frame.winfo_y() > last.winfo_y()

    # End reaches the last file that is up to date, and opens the group
    assert _run_key(files.canvas, "<End>") == "break"
    _settle(window)
    assert files.opened
    assert files.selected == names.index(up_to_date[-1]) == window._current_idx
    assert shown() == needing + up_to_date
    assert not files._group.names.winfo_ismapped()
    assert files._group.title.cget("text") == "▾ Up to date (2)"
    # Up goes back through the files in the order that they show. The user opened the group
    # with End, so it stays open when the selection leaves it.
    _run_key(files.canvas, "<Up>")
    _settle(window)
    assert files.selected == names.index(up_to_date[0])
    _run_key(files.canvas, "<Up>")
    _settle(window)
    assert files.selected == names.index(needing[-1])
    assert files.opened

    # A click on the heading closes the group, and another opens it
    files._group.title.event_generate("<Button-1>")
    _settle(window)
    assert not files.opened and shown() == needing
    files._group.title.event_generate("<Button-1>")
    _settle(window)
    assert files.opened and shown() == needing + up_to_date

    # A click on the heading leaves the group open while the selected card is in it
    _run_key(files.canvas, "<Down>")
    _settle(window)
    assert files.selected == names.index(up_to_date[0])
    files._group.title.event_generate("<Button-1>")
    _settle(window)
    assert files.opened and files._views[files.selected].frame.winfo_ismapped()
    # A second click takes the first back, and a third closes it again
    files._group.title.event_generate("<Button-1>")
    _settle(window)
    assert files._user_opened
    files._group.title.event_generate("<Button-1>")
    _settle(window)
    assert not files._user_opened and files.opened
    # The user closed it, so it closes once the selection leaves it
    _run_key(files.canvas, "<Up>")
    _settle(window)
    assert not files.opened and shown() == needing
    files._group.title.event_generate("<Button-1>")
    _settle(window)
    assert files.opened

    # A file that is no longer up to date goes back to its place among the others
    files.show([replace(card, up_to_date=card.name == up_to_date[1]) for card in files.cards])
    _settle(window)
    assert files._group.title.cget("text") == "▾ Up to date (1)"
    in_order = [name for name in names if name != up_to_date[1]]
    assert shown() == [*in_order, up_to_date[1]]

    # A selected file that comes to match CLICK opens the closed group, so its card stays in view
    files._group.title.event_generate("<Button-1>")
    _settle(window)
    assert not files.opened
    selected = files.selected
    assert selected is not None and not files.cards[selected].up_to_date
    files.show(
        [
            replace(card, up_to_date=card.up_to_date or index == selected)
            for index, card in enumerate(files.cards)
        ]
    )
    _settle(window)
    assert files.opened and files.selected == selected
    assert files._views[selected].frame.winfo_ismapped()
    # The group opened only for the selection, so it closes when the selection leaves it
    files.select(names.index(needing[0]))
    _settle(window)
    assert not files.opened


def test_a_save_that_makes_the_current_file_match_leaves_the_group_closed(
    review, tmp_path: Path
) -> None:
    click = _coils(1, 5)
    window = review(
        "900x600",
        click,
        [click[0], *_coils(40, 41), click[-1]],
        fit_list=True,
        Fill=_coils(1, 2),
    )
    files = window._files
    names = [name for name, *_ in window._items]
    current = names[window._current_idx]
    assert current == "subroutines/Fill.csv" and not files.opened
    # CLICK saves Fill as the folder has it. Main still differs, so the window stays open.
    saved = tmp_path / "saved"
    (saved / "subroutines").mkdir(parents=True)
    write_csv(saved / "main.csv", list(click))
    write_csv(saved / "subroutines" / "Fill.csv", _coils(1, 2))
    old = window._get_saved_program()
    program = SavedProgram(old.session, generation=2, save_count=1, csv_dir=saved, note="")
    window._get_saved_program = lambda: program

    window._on_saved_program_changed(program)
    _settle(window)

    assert [card.name for card in files.cards if card.up_to_date] == [current]
    assert names[window._current_idx] == "main.csv" == names[files.selected]
    assert not files.opened
    assert not files._views[names.index(current)].frame.winfo_ismapped()


@pytest.mark.parametrize("width", [60, 120, 200, 400])
def test_the_group_breaks_its_names_only_between_names(review, width: int) -> None:
    click = _coils(1, 3)
    same = {name: _coils(1, 2) for name in _PROGRAMS}
    window = review("900x600", click, [click[0], *_coils(40, 41)], click_only=same, **same)
    group = window._files._group
    names = [name for name, *_ in window._items if name.startswith("subroutines/")]
    assert len(names) == len(_PROGRAMS)

    group.wrap(width)
    font = tkfont.nametofont("TkDefaultFont")
    lines = group.names.cget("text").split("\n")
    room = group._room

    for line in lines:
        assert font.measure(line) <= room, line
        # Each line holds whole names only, unless one name is too wide for a line
        for part in line.split(", "):
            assert part.rstrip(",") in names or part.endswith("…"), part
    if all(font.measure(f"{name},") <= room for name in names):
        assert " ".join(lines) == ", ".join(names)


def test_a_card_shows_the_mark_the_rung_count_and_what_changed(review) -> None:
    click = _coils(1, 5)
    window = review(
        "900x600", click, [click[0], *_coils(40, 41), click[-1]], click_only={"old": _coils(1, 2)}
    )
    cards = {card.name: card for card in window._files.cards}

    assert cards["main.csv"].mark == "▶"
    assert cards["main.csv"].detail == f"4 rungs · {window._click_label('main.csv')}"
    assert "changed" in cards["main.csv"].detail
    assert cards["subroutines/old.csv"].detail == "2 rungs · Only in CLICK"
    assert cards["subroutines/old.csv"].comment == (
        "Not in this folder: delete it in CLICK, or keep it"
    )


def _assert_breaks_between_words(shown: str, whole: str) -> None:
    """Check that *shown* is *whole* broken into lines between words, or cut with "…"."""
    rest = whole
    for line in shown.split("\n"):
        if line.endswith("…"):
            # The rest is cut. What shows of it is still the start of the rest.
            assert rest.startswith(line[:-1]), (line, whole)
            rest = rest[len(line[:-1]) :]
            # The cut word ends at the next space, or just after the next "/"
            ends = [rest.find(" ") + 1, rest.find("/") + 1]
            ends = [end for end in ends if end > 0]
            rest = rest[min(ends) :].lstrip(" ") if ends else ""
            continue
        assert rest.startswith(line), (line, whole)
        rest = rest[len(line) :]
        # A line ends at a space, after a "/", or at the end of the text
        assert rest == "" or rest.startswith(" ") or line.endswith("/"), (line, whole)
        rest = rest.lstrip(" ")


@pytest.mark.parametrize("width", [60, 90, 120, 200])
def test_a_card_breaks_its_text_only_between_words(tk_root, width: int) -> None:
    font = tkfont.nametofont("TkDefaultFont", root=tk_root)
    bold = font.copy()
    bold.configure(weight="bold")
    for text, used in (
        ("subroutines/Sorter.csv", bold),
        ("subroutines/A_very_long_program_name_with_no_spaces.csv", bold),
        ("6 rungs · 2 changed", font),
        ("Not in this folder: delete it in CLICK, or keep it", font),
    ):
        shown = wrap(text, used, width)
        for line in shown.split("\n"):
            assert used.measure(line) <= width, line
        _assert_breaks_between_words(shown, text)
    # Each part between "·" stays whole when the parts fit one to a line
    if font.measure("2 changed") <= width:
        assert "2 changed" in wrap("6 rungs · 2 changed", font, width).split("\n")[-1]


def test_a_label_too_narrow_for_its_text_ends_it_in_an_ellipsis_or_hides(tk_root) -> None:
    text = "1 program not in CLICK, 2 skipped"
    font = tkfont.nametofont("TkDefaultFont")
    told = []
    label = ShortLabel(tk_root, text="")
    label.on_hidden = lambda: told.append(label.hidden)
    label.place(x=0, y=0, width=font.measure("1 program not in…") + 8)
    label.update_idletasks()
    label.configure(text=text)
    label.update_idletasks()

    # The cut ends after a whole word
    shown = str(label.cget("text"))
    assert shown == "1 program not in…"
    assert label.cut
    assert not label.hidden
    assert label.whole == text

    # With room for only a few letters, the label hides
    label.place_configure(width=font.measure("1 progr…") + 8)
    label.update_idletasks()
    assert label.cget("text") == ""
    assert label.hidden
    assert told == [True]

    label.place_configure(width=600)
    label.update_idletasks()
    assert label.cget("text") == text
    assert not label.cut
    assert not label.hidden
    assert told == [True, False]
    label.destroy()


def test_the_card_notes_show_the_text_of_a_hidden_label(review) -> None:
    click = _coils(1, 5)
    window = review("1400x600", click, [click[0], *_coils(40, 41), click[-1]])
    window._panes.now.keep.invoke()
    _settle(window)
    card = window._card_view
    whole = window._detail_lbl.whole
    assert whole.startswith("Skipped")
    assert whole not in card._notes.get("1.0", "end-1c")

    window._detail_lbl.place(x=0, y=0, width=30)
    window._detail_lbl.update_idletasks()
    assert window._detail_lbl.hidden
    assert whole in card._notes.get("1.0", "end-1c")


def test_the_left_pane_of_a_new_program_says_it_is_not_in_click(review) -> None:
    click = _coils(1, 3)
    window = review("1100x700", click, click, Sorter=_coils(1, 2))
    names = [name for name, *_rest in window._items]
    window._select_row(names.index("subroutines/Sorter.csv"))
    _settle(window)
    heading = window._panes.now.heading
    assert heading.cget("text") == "Not in CLICK"


_PROGRAMS = ("Pump", "Tank", "Motor", "Fill", "Drain", "Reset", "Mixer", "Heater", "Valve")


@pytest.mark.parametrize("size", ["760x480", "1280x800"])
def test_the_list_shows_every_file_left_of_the_card_and_the_panes(review, size: str) -> None:
    """The list sits left of the card and the panes, and runs down as far as the toolbar."""
    click = _coils(1, 12)
    subs = {name: _coils(1, 2) for name in _PROGRAMS}
    window = review(size, click, [click[0], *_coils(40, 41), click[-1]], fit_list=True, **subs)
    files = window._files

    assert files.winfo_rootx() + files.winfo_width() <= window._lower.winfo_rootx()
    assert files.winfo_rooty() == window._card_view.winfo_rooty()
    assert _bottom(files) == _bottom(window._card_view.foot)
    assert _bottom(window._panes) < window._card_view.foot.winfo_rooty()
    # The scroll bar shows only when the cards do not all fit
    fits = files._inner.winfo_reqheight() <= files.canvas.winfo_height()
    assert files.scroll.winfo_ismapped() is not fits
    # Every name fits on one line, at the width that the window gives the list
    if size == "1280x800":
        line = tkfont.nametofont("TkDefaultFont").metrics("linespace")
        for view in files._views:
            assert view.name.winfo_reqheight() < 2 * line, view.name.cget("text")
    # The list gives up its width first, so the card and the panes keep at least their least width
    assert window._lower.winfo_width() >= window._px(_RIGHT_LEAST)
    if size == "760x480":
        assert window._files.winfo_width() <= window._px(_LIST_LEAST) + 2
    _assert_card_uncut(window)
    _assert_told_of_every_red_rung(window)


def test_a_list_that_the_user_drags_keeps_its_width(review) -> None:
    click = _coils(1, 12)
    window = review("900x600", click, [click[0], *_coils(40, 41), click[-1]], fit_list=True)
    assert window._split.sashpos(0) != 300

    window._split.sashpos(0, 300)
    window._on_sash(None)
    _fit_now(window)
    _hide(window, "900x640")
    _settle(window)

    assert window._split.sashpos(0) == 300
    _assert_card_uncut(window)
    _assert_told_of_every_red_rung(window)


def test_the_window_has_a_size_grip_in_its_bottom_right_corner(review) -> None:
    window = review("900x600", _coils(1, 3), _coils(1, 2))
    grip = window._grip

    assert grip.winfo_ismapped()
    assert grip.winfo_rootx() + grip.winfo_width() == window.winfo_rootx() + window.winfo_width()
    assert _bottom(grip) == _bottom(window)
    # The grip covers no part of the list, the panes or their scroll bars
    panes = window._panes
    for part in (window._files, panes, panes._sideways, panes._up_down, panes.strip):
        if part.winfo_ismapped():
            assert _bottom(part) <= grip.winfo_rooty() or (
                part.winfo_rootx() + part.winfo_width() <= grip.winfo_rootx()
            ), part


def test_the_smallest_window_is_narrow_enough_for_a_laptop(review) -> None:
    """At the smallest width, the list keeps its least width and the card is drawn in full.

    The smallest width fits a screen 1280 pixels wide at 150% (853 pixels at 96 DPI).
    """
    click = _coils(1, 5)
    window = review(
        "900x480",
        click,
        [click[0], *_coils(40, 41), click[-1]],
        fit_list=True,
        Pump_control=_coils(1, 2),
    )
    least = window._least_wide()
    assert window.minsize() == (least, window._px(480))
    # The window's border on each side counts too
    assert least + 2 * _frame()[0] <= window._px(853)

    _hide(window, f"{least - _LIST_ROOM}x480")
    _fit_now(window)

    assert window.winfo_width() == least
    assert window._files.winfo_width() >= window._px(_LIST_LEAST) - 2
    _assert_card_uncut(window)
    _assert_told_of_every_red_rung(window)


def test_the_list_gives_up_its_width_first(review) -> None:
    """A narrower window takes width from the list before the card and the panes."""
    click = _coils(1, 5)
    folder = [click[0], *_coils(40, 41), click[-1]]
    long_name = "A_long_program_name_for_the_list"
    wide = review("1400x600", click, folder, fit_list=True, **{long_name: _coils(1, 2)})
    roomy = wide._files.winfo_width()
    _hide(wide, "900x600")
    _fit_now(wide)

    assert wide._files.winfo_width() < roomy
    assert wide._lower.winfo_width() >= wide._px(_RIGHT_LEAST)


def test_the_toolbar_keeps_next_and_steps_in_view_at_the_smallest_width(review) -> None:
    # A whole-program step with a skipped difference has the longest main button. With notes
    # and a closed card, the toolbar holds the most buttons.
    click = _coils(1, 20)
    folder = [*click[:3], *_coils(40, 41), *click[5:12], *_coils(50, 51), *click[14:]]
    window = review("900x480", click, folder, fit_list=True)
    window._panes.now.keep.invoke()
    _settle(window)
    assert window._skipped_in("main.csv") == 1
    window._copy_whole_var.set(True)
    window._show_diff()
    _settle(window)
    card = window._card_view
    if card.is_open:
        card.toggle()
    notes = ("The first note.", "The second note.")
    card.show(replace(card._card, notes=(*card._card.notes, *notes)))
    full = str(card._main_button.cget("text"))
    assert "skipped" in full

    _hide(window, f"{window._least_wide() - _LIST_ROOM}x480")
    _fit_now(window)

    assert window.winfo_width() == window._least_wide()
    # The whole toolbar does not fit, so it gave up at least Copy Diff
    assert not window._copy_btn.winfo_ismapped()
    _assert_card_uncut(window)
    assert card._steps_btn.winfo_ismapped()
    assert any(str(button.cget("text")).startswith("Next") for button in card.buttons)
    # The main button gives up only its part in brackets, or ends in "…"
    shown = str(card._main_button.cget("text"))
    assert shown == full or full.startswith(shown.rstrip("…").split(" (", 1)[0])

    # With room again, the toolbar shows every button in full
    _hide(window, "1400x480")
    _fit_now(window)
    assert card._main_button.cget("text") == full
    assert card._notes_btn.winfo_ismapped()
    assert window._copy_btn.winfo_ismapped()


def test_keep_on_a_pane_heading_takes_or_skips_the_difference(review) -> None:
    click = _coils(1, 5)
    window = review("900x600", click, [click[0], *_coils(40, 41), click[-1]])
    panes = window._panes
    left, right = panes.now.keep, panes.after_pane.keep
    assert left.winfo_ismapped() and right.winfo_ismapped()
    # Keep right, the folder's side, is chosen at the start: the paste takes the difference
    assert panes.keep.get() is True
    assert window._skipped_in("main.csv") == 0

    left.invoke()
    _settle(window)
    assert panes.keep.get() is False
    assert window._skipped_in("main.csv") == 1
    assert window._detail_lbl.cget("text").startswith("Skipped")

    right.invoke()
    _settle(window)
    assert window._skipped_in("main.csv") == 0


def test_a_program_with_nothing_to_choose_shows_no_keep(review) -> None:
    window = review("900x600", _coils(1, 3), _coils(1, 3))

    assert not window._panes.now.keep.winfo_ismapped()
    assert not window._panes.after_pane.keep.winfo_ismapped()


def test_the_heading_line_and_one_toolbar_sit_over_the_panes(review) -> None:
    click = _coils(1, 5)
    window = review("1280x800", click, [click[0], *_coils(40, 41), click[-1]])
    view = window._card_view
    main = [button for button in view.buttons if isinstance(button, tk.Button)]

    # The heading line says the step, and the toolbar holds every button in one row
    assert view._title.cget("text").startswith("Replace rungs")
    tops = {widget.winfo_rooty() for widget in (window._copy_btn, view._steps_btn, *main)}
    assert len(tops) == 1 or max(tops) - min(tops) < window._copy_btn.winfo_height()
    assert _bottom(view._head) <= view._bar.winfo_rooty()
    # The main button is the blue one
    assert len(main) == 1
    assert main[0].cget("background") == "#0067b8"
    # The panes start under the toolbar, with a dark line between them
    assert _bottom(view) <= window._panes.winfo_rooty()
    now, after = window._panes.now.body, window._panes.after_pane.body
    assert after.winfo_rootx() - (now.winfo_rootx() + now.winfo_width()) >= 2


def test_the_panes_fill_their_empty_room_with_unchanged_rungs(review) -> None:
    """A tall window shows more of CLICK's unchanged rungs, so the panes have no empty room."""
    click = _coils(1, 40)
    folder = [*click[:20], _coil("C99"), *click[21:]]
    low = review("1280x480", click, folder)
    _fit_now(low)
    few = len(_numbers(low._panes.now))
    _hide(low, "1280x900")
    _fit_now(low)
    _settle(low)
    _fit_now(low)
    panes = low._panes

    assert len(_numbers(panes.now)) > few
    # The rows still fit, so the panes do not scroll, and less than one rung's room is left
    assert panes._total <= panes.seen()
    assert panes.blank() < panes._small_rung or not panes.bars()


@pytest.mark.parametrize(
    ("work", "least", "geometry"),
    [
        # A laptop's work area: the window takes 85% of it, in the middle
        ((0, 0, 1600, 900), (928, 480), "1346x726+119+64"),
        # A work area that does not start at 0, such as with the taskbar at the left
        ((100, 0, 1700, 900), (928, 480), "1346x726+219+64"),
        # 85% would be under the smallest size, so the window gets the smallest size
        ((0, 0, 1000, 600), (928, 480), "928x480+28+37"),
    ],
)
def test_the_window_opens_large_and_in_the_middle_of_the_screen(
    tk_root, monkeypatch, work, least, geometry: str
) -> None:
    monkeypatch.setattr(f"{MODULE}.work_area", lambda _parent: work)
    monkeypatch.setattr(f"{MODULE}._frame", lambda: (8, 30))

    assert _open_geometry(tk_root, least) == geometry


@pytest.mark.parametrize(
    ("size", "count", "in_full"),
    [
        # A tall window has room for every note
        ("900x900", 2, True),
        # A low window has room for only some of the notes. A line says to scroll for the rest.
        ("900x480", 12, False),
    ],
)
def test_the_notes_show_in_full_only_when_they_fit(
    review, monkeypatch, size: str, count: int, in_full: bool
) -> None:
    notes = tuple(f"Note {n}: the paste removes the End on rung {n}." for n in range(count))
    monkeypatch.setattr(ReviewChangesWindow, "_end_notes", lambda _self, _name, _step: notes)
    click = _coils(1, 5)
    window = review(size, click, [click[0], *_coils(40, 41), click[-1]])
    view = window._card_view
    if not view.is_open:
        view._open_notes()
        _fit_now(window)

    assert view.is_open
    assert view._notes.winfo_ismapped()
    shown = view._notes.yview()
    if in_full:
        assert shown == (0.0, 1.0)
        assert not view._notes_more.winfo_ismapped()
    else:
        assert shown[1] < 1.0
        assert view._notes_more.winfo_ismapped()
        assert view._notes_more.cget("text") == "Scroll to read every note"
    _assert_card_uncut(window)
    _assert_told_of_every_red_rung(window)


@pytest.mark.parametrize("size", ["760x480", "900x480"])
def test_a_low_window_counts_the_taller_side_of_the_red_rungs(
    review, tmp_path: Path, size: str
) -> None:
    """The new rungs are taller than the red ones. A row is as tall as its taller side."""

    def coil(out: str, names: list[str], comment: str | None = None) -> Rung:
        rung = _series(tmp_path, names)
        return Rung(conditions=rung.conditions, instructions=[Coil(out)], comment=comment)

    click = [coil(f"C{n}", ["X001", "X002"]) for n in range(1, 30)]
    click[19] = coil("C20", ["X001", "X002"], comment="Step 20: open the valve")
    long = [f"X{n:03d}" for n in range(1, 13)]
    folder = [
        *click[:18],
        coil("Y009", long, comment="Step 19: run the pump"),
        coil("Y010", long, comment="Step 20: run the pump"),
        *click[21:],
    ]
    window = review(size, click, folder)
    panes = window._panes

    # The full card closes, so the panes can show every rung to check in full
    assert window._card_wanted
    assert not window._card_view.is_open
    _assert_told_of_every_red_rung(window)
    _assert_lined_up(panes)


@pytest.mark.parametrize("size", ["900x600", "1280x800", "900x720"])
@pytest.mark.parametrize("count", [1, 3, 30])
def test_the_panes_leave_no_empty_space_under_them(review, size: str, count: int) -> None:
    click = _coils(1, 40)
    window = review(size, click, [*click[:10], *click[10 + count :]])
    panes = window._panes

    bottom = panes.winfo_rooty() + panes.winfo_height()
    lowest = panes._sides
    if panes.strip.winfo_ismapped():
        lowest = panes.strip
    assert bottom - (lowest.winfo_rooty() + lowest.winfo_height()) <= 2
    _assert_told_of_every_red_rung(window)


def _assert_lined_up(panes: RungPanesView) -> None:
    """Check that the rows start at the same height in both panes, and both gutters show it."""
    now, after = panes.now, panes.after_pane
    assert now._row_tops == after._row_tops
    assert now._row_tops
    canvases = (now.canvas, after.canvas, now.gutter, after.gutter)
    assert {canvas.canvasy(0) for canvas in canvases} == {panes.y()}
    assert now.body.winfo_rooty() == after.body.winfo_rooty()
    assert now.body.winfo_height() == after.body.winfo_height()


def test_the_panes_line_up_after_a_resize(review) -> None:
    click = _coils(1, 60)
    # Rungs 9 to 28 go, and 2 new rungs take their place
    window = review("760x480", click, [*click[:8], *_coils(90, 91), *click[28:]])
    panes = window._panes
    _assert_lined_up(panes)

    for size in ("1280x800", "900x600", "760x480"):
        _hide(window, size)
        _settle(window)
        _assert_lined_up(panes)
        panes._yview("moveto", "0.5")
        _settle(window)
        _assert_lined_up(panes)


@pytest.mark.parametrize("how", ["steps", "notes"])
@pytest.mark.parametrize(("size", "gone"), [("760x480", 3), ("760x520", 8)])
def test_a_card_opened_by_hand_in_a_low_window_is_drawn_in_full(
    review, size: str, gone: int, how: str
) -> None:
    click = _coils(1, 40)
    window = review(size, click, [*click[:20], *_coils(90, 91), *click[20 + gone :]])
    card = window._card_view
    # The window is too low for the card, so it stays closed, and Steps looks pressed
    assert window._card_wanted
    assert not card.is_open
    assert card._steps_btn.instate(["pressed"])

    if how == "steps":
        window._on_toggle_card()
    else:
        window._on_open_notes()
    _settle(window)

    assert card.is_open
    assert not card._steps_btn.instate(["pressed"])
    _assert_card_uncut(window)
    _assert_told_of_every_red_rung(window)


def test_steps_does_not_look_pressed_when_the_card_fits(review) -> None:
    click = _coils(1, 40)
    window = review("1280x800", click, [*click[:20], *_coils(90, 91), *click[23:]])
    card = window._card_view

    assert card.is_open
    assert not card._steps_btn.instate(["pressed"])
    window._on_toggle_card()
    _settle(window)
    assert not card.is_open
    assert not card._steps_btn.instate(["pressed"])


@pytest.mark.parametrize("size", ["760x480", "1280x800"])
def test_the_toolbar_row_keeps_its_height_and_its_mark_in_every_state(review, size: str) -> None:
    click = _coils(1, 40)
    window = review(size, click, [*click[:20], *_coils(90, 91), *click[23:]])
    card = window._card_view
    first = card._card
    long = "You may have copied rungs [20] to [24]: 2 rungs too many. Select rungs [21] to [23]."
    states = [
        ("", ""),
        ("wait", ""),
        ("match", ""),
        ("differs", long),
        (
            "elsewhere",
            "Same rungs also at rungs [4] and [30]. Check that you selected rungs [21] to [23].",
        ),
        ("pasted", "You copied the new rungs. CLICK may already hold the paste."),
        ("unknown", "ClickNick cannot read this copy. Check the selection by eye."),
    ]
    places = set()
    for check, status in states:
        card.show(replace(first, check=check, status=status, message=status))
        _settle(window)
        places.add((card._bar.winfo_height(), card._mark.winfo_rootx(), card._mark.winfo_rooty()))
        _assert_card_uncut(window)
    assert len(places) == 1


@pytest.mark.parametrize("last", ["C1900", "C1901"])
def test_seeing_one_change_does_not_count_an_equal_change_in_another_rung(
    review, tmp_path: Path, last: str
) -> None:
    # Rungs 17 and 21 are the same rung. Both change their contact in column AE from C1500.
    # With C1900 the two changes are equal. With C1901 they differ, as a control.
    click = _wide(tmp_path, "X001", range(1, 41))
    (click[16],) = (click[20],) = _wide(tmp_path, "X001", range(500, 501))
    folder = list(click)
    (folder[16],) = _wide(tmp_path, "X001", range(500, 501), last="C1900")
    folder[17:20] = _wide(tmp_path, "X009", range(18, 21))
    (folder[20],) = _wide(tmp_path, "X001", range(500, 501), last=last)
    window = review("760x480", click, folder)
    panes = window._panes
    rung_21 = next(e for e in panes.after_pane._entries if e.shown.number == 21)

    # The step opens on rung 17's last contact. The user scrolls back to column A, then down
    # to rung 21.
    panes._move_sideways(0)
    _settle(window)
    while rung_21.top + rung_21.height > panes.y() + panes.seen():
        panes.move_to(panes.y() + _STEP_DOWN)
        _settle(window)
    # Rung 21's last contact, at the right, has not been on the screen
    assert "out of view to the side" in _strip(window)

    _sweep(window)
    assert "out of view to the side" not in _strip(window)
