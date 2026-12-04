"""Check the layout of Review Changes with real Tk widgets that the user does not see.

A user checks CLICK's rungs against the first pane before a paste or a delete, so these tests
measure what is in view.
"""

from __future__ import annotations

import re
import time
import tkinter as tk
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from laddercodec import Coil, Rung, read_csv, write_csv

from clicknick.connection_session import SavedProgram
from clicknick.services.rung_diff import PaneRow, RungPanes, ShownRung
from clicknick.views.review_changes_window import ProposalSource, ReviewChangesWindow
from clicknick.views.review_step_card import CardLine, StepCard, StepCardView
from clicknick.views.rung_panes import PanesContent, RungPanesView

MODULE = "clicknick.views.review_changes_window"
_SIZES = ("760x480", "900x480", "900x720")


def _hide(window: tk.Toplevel, size: str) -> None:
    """Map *window* outside the screen, see-through and without a taskbar button."""
    window.overrideredirect(True)
    window.attributes("-alpha", 0)
    tk.Wm.geometry(window, f"{size}+-9000+-9000")


def _settle(window: tk.Misc) -> None:
    for _ in range(6):
        window.update()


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
        size: str, click: Sequence[Rung], folder: Sequence[Rung], **programs: Sequence[Rung]
    ) -> ReviewChangesWindow:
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
    """Return the numbers of the red rungs whose every row is inside the window."""
    pane = window._panes.now
    shown = set()
    low = min(_bottom(pane.text), _bottom(window._panes), _bottom(window._lower))
    for rung, (first, last) in zip(pane._rungs, pane._lines, strict=True):
        if rung.state != "goes":
            continue
        row = pane.text.dlineinfo(f"{last}.end")
        top = pane.text.dlineinfo(f"{first}.0")
        # Tk gives a row that is cut the height of the part that it draws
        if not row or not top or top[1] < 0 or top[3] < pane.row_height():
            continue
        if pane.text.winfo_rooty() + row[1] + pane.row_height() <= low:
            shown.add(rung.number)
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


def test_a_taller_window_brings_the_bars_back(review) -> None:
    """A window too low for the rungs to check and the bars leaves the bars out."""
    click = _coils(1, 60)
    # 18 red rungs just fit at the window's least height, 480, but not with the bars
    window = review("760x480", click, [*click[:20], *_coils(90, 91), *click[38:]])
    red = set(range(21, 39))
    assert _bars(window._panes.now) == []
    assert _in_full_rows(window) == red
    assert _strip(window) == ""

    _hide(window, "760x540")
    _settle(window)

    assert [text for text, _label in _bars(window._panes.now)] == ["▲ 5 more", "▼ 5 more"]
    assert _in_full_rows(window) == red
    assert _strip(window) == ""


def test_scrolling_to_the_end_keeps_the_count_right(review) -> None:
    click = _coils(1, 30)
    window = review("760x480", click, [click[0], click[-1]])
    assert _in_full_rows(window) < set(range(2, 30))

    for place in (0.2, 0.5, 1.0):
        window._panes.now.text.yview_moveto(place)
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

    text = panes.now.text.get("1.0", "end")
    for name in names:
        assert name in text
    assert panes.now.text.cget("wrap") == tk.NONE
    _assert_told_of_every_red_rung(window)

    # The texts are as wide as the longest line, and move sideways together
    panes._xview("moveto", "1.0")
    _settle(window)
    x = panes.scrolled_sideways()
    assert x > 0
    for pane in (panes.now, panes.after_pane):
        assert pane.text.winfo_x() == -x
        assert pane.text.winfo_width() >= pane.content_width()
    # The end of the longest line is in view
    last = panes.now.text.bbox(f"{panes.now.text.search('C112', '1.0')} + 3c")
    assert last is not None
    assert last[0] + last[2] <= x + panes.now.clip.winfo_width()
    # The gutter stays put, so the rung numbers, the marks and the bars stay in view
    for pane in (panes.now, panes.after_pane):
        assert pane.gutter.winfo_x() == int(pane.body.cget("highlightthickness"))
        assert pane.gutter.winfo_ismapped()
        line = next(
            first for rung, (first, _l) in zip(pane._rungs, pane._lines, strict=True) if rung.number
        )
        assert pane.gutter.bbox(f"{line}.0") is not None
        assert pane.numbers(line).strip()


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
        assert now.clip.winfo_width() == after.clip.winfo_width()
        # Each heading starts over its own pane
        assert now.heading.winfo_rootx() == now.body.winfo_rootx()
        assert after.heading.winfo_rootx() == after.body.winfo_rootx() + 4
        # One bar runs under both panes, and the panes fill the view's width
        bar = panes._sideways
        right = after.body.winfo_rootx() + after.body.winfo_width()
        assert bar.winfo_ismapped()
        assert bar.winfo_rootx() == now.body.winfo_rootx()
        assert bar.winfo_rootx() + bar.winfo_width() == right
        assert right <= panes.winfo_rootx() + panes.winfo_width()
        # At the far right, the end of the longest line is at the right edge of the text
        panes._xview("moveto", "1.0")
        _settle(window)
        for pane in (now, after):
            assert pane.text.winfo_x() + pane.text.winfo_width() == pane.clip.winfo_width()

    check()
    # The panes stay the same width when the window gets narrower or wider
    for other in ("761x481", "1001x600"):
        _hide(window, other)
        _settle(window)
        check()


def test_the_next_difference_starts_at_the_left(review, tmp_path: Path) -> None:
    names = [f"X{n:03d}" for n in range(1, 17)]
    long = _series(tmp_path, names)
    click = [_coil("Y001"), long, *_coils(3, 12), long]
    window = review("900x600", click, [click[0], _coil("C40"), *click[2:-1], _coil("C41")])
    panes = window._panes
    panes._xview("moveto", "1.0")
    _settle(window)
    assert panes.scrolled_sideways() > 0

    window._go_to_difference(1)
    _settle(window)

    assert panes.scrolled_sideways() == 0
    edge = int(panes.now.body.cget("highlightthickness"))
    assert panes.now.text.winfo_x() == panes.after_pane.text.winfo_x() == 0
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


def _click(widget: tk.Misc) -> None:
    if isinstance(widget.master, tk.Text):
        # Tk sends no events to a bar that was never in view
        widget.master.see(str(widget))
        widget.update_idletasks()
    widget.event_generate("<Button-1>")


def _show_bar(window: tk.Misc, label: tk.Misc) -> None:
    """Scroll *label* into full view, as a user does before a click on it.

    The strip shows or hides from a timer after a scroll, and can cut the bar off again.
    """
    for _ in range(3):
        label.master.see(str(label))
        _settle(window)
        time.sleep(0.01)
        _settle(window)


def _numbers(pane) -> list[int | None]:
    return [rung.number for rung in pane._rungs if rung.more is None]


def _red_places(window: ReviewChangesWindow) -> dict[int | None, int]:
    """Return how far below the top of the first pane each red rung in view starts."""
    pane = window._panes.now
    places = {}
    for rung, (first, _last) in zip(pane._rungs, pane._lines, strict=True):
        row = pane.text.dlineinfo(f"{first}.0")
        if rung.state == "goes" and row is not None:
            places[rung.number] = pane.text.winfo_rooty() + row[1]
    return places


def _starts_at_a_rung(pane) -> bool:
    """Return whether the top of *pane* is the start of a rung or a bar, and not part of one."""
    top = pane.text.dlineinfo("@0,0")
    at = pane.text.index("@0,0")
    return top is not None and top[1] >= 0 and any(at == f"{first}.0" for first, _ in pane._lines)


def _near_the_end(pane) -> bool:
    """Return whether less than one row of text is below the view, so it cannot scroll down."""
    return (1 - pane.text.yview()[1]) * (pane.needed() - 2) < pane.row_height()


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
        panes.now.text.yview_moveto(place)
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

    assert now.text.index("end") == after.text.index("end")
    # Rung 12 in CLICK is rung 11 after the paste, on the same line of each pane
    lines = {
        number: first
        for rung, (first, _last) in zip(now._rungs, now._lines, strict=True)
        if (number := rung.number)
    }
    after_lines = {
        number: first
        for rung, (first, _last) in zip(after._rungs, after._lines, strict=True)
        if (number := rung.number)
    }
    assert lines[12] == after_lines[11]
    assert lines[8] == after_lines[8]
    # The paste has one rung fewer, so a grey line fills its place
    assert after.text.tag_ranges("filler")


def test_a_scroll_of_either_pane_moves_the_other(review) -> None:
    click = _coils(1, 40)
    window = review("760x480", click, [click[0], click[-1]])
    panes = window._panes
    for moved, other in ((panes.now, panes.after_pane), (panes.after_pane, panes.now)):
        for place in (0.4, 0.0):
            moved.text.yview_moveto(place)
            _settle(window)
            assert other.text.index("@0,0") == moved.text.index("@0,0")
            assert other.where() == moved.where()


def test_a_bar_is_a_thin_grey_line_across_the_pane(review) -> None:
    click = _coils(1, 20)
    window = review("900x720", click, [*click[:8], *_coils(90, 91), *click[8:]])
    pane = window._panes.now
    text, label = _bars(pane)[0]
    line = pane._lines[0][0]

    assert pane._rungs[0].more is not None
    assert text == "▲ 5 more"
    assert pane.text.dlineinfo(f"{line}.0")[3] < pane.row_height()
    # The grey goes from the left edge, through the gutter, to the right edge
    assert pane.text.tag_nextrange("bar", f"{line}.0") == (f"{line}.0", f"{line + 1}.0")
    assert pane.text.tag_cget("bar", "background") == label.cget("background")
    assert pane.text.tag_cget("bar", "lmargincolor") == label.cget("background")


@pytest.mark.parametrize("mark", ["▲", "▼"])
def test_more_rungs_leave_the_others_where_they_are(review, mark: str) -> None:
    click = _coils(1, 60)
    window = review("760x480", click, [*click[:30], *_coils(90, 91), *click[32:]])
    pane = window._panes.now
    place = next(i for i, rung in enumerate(pane._rungs) if rung.state == "goes")
    wanted = pane._rungs[place]

    def _where() -> int:
        line = pane._lines[pane._rungs.index(wanted)][0]
        return pane.text.dlineinfo(f"{line}.0")[1]

    def _used() -> int:
        """Return how much of the pane the text fills. The pane fills the view, even below it."""
        return min(pane.height(), pane.needed() - pane.scrolled())

    for _ in range(3):
        pane.text.yview(f"{pane._lines[pane._rungs.index(wanted)][0]}.0 - 1 lines")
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
            # The rung moves down as far as the text grows in the pane, less the part of a
            # rung at the top
            assert before + grown - pane.row_height() * 4 < _where() <= before + grown
            assert _starts_at_a_rung(pane) or _near_the_end(pane)


def test_a_bar_in_view_keeps_the_rung_below_it_in_view(review) -> None:
    click = _coils(1, 60)
    window = review("760x480", click, [*click[:30], *_coils(90, 91), *click[36:]])
    pane = window._panes.now
    for _ in range(3):
        pane.text.yview("1.0")
        _settle(window)
        below = pane._rungs[1]
        _click(next(label for text, label in _bars(pane) if text.startswith("▲")))
        _settle(window)
        first, last = pane._lines[pane._rungs.index(below)]
        assert pane.text.dlineinfo(f"{first}.0")[1] >= 0
        assert pane.text.dlineinfo(f"{last}.0") is not None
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
    after_open = panes.after_pane.text.winfo_ismapped()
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
    assert panes.after_pane.text.winfo_ismapped() == after_open


def test_an_upward_press_moves_the_rungs_down_into_the_empty_part_of_the_pane(review) -> None:
    click = [_coil(f"C{n}", comment=f"Step {n} of the Pump") for n in range(1, 41)]
    new = [_coil("C90", comment="Start the Motor"), _coil("C91", comment="Fill the Tank")]
    window = review("900x900", click, [*click[:18], *new, *click[21:]])
    panes = window._panes
    before = panes.now.height()
    # The pane fills the view, and its text ends above the bottom of the pane
    assert panes._free() == 0
    assert panes.now.needed() < before
    places = _red_places(window)

    _click(_bar(panes.now, "▲ 5 more"))
    _settle(window)

    # The text still fits, so the pane keeps its height, and the rungs move down
    assert panes.now.needed() <= before
    assert panes.now.height() == before
    moved = {_red_places(window)[n] - places[n] for n in places}
    assert len(moved) == 1 and moved.pop() > 0
    assert _starts_at_a_rung(panes.now)
    assert _in_full_rows(window) >= {19, 20, 21}
    assert _strip(window) == ""


@pytest.mark.parametrize("change", ["difference", "toggle", "save", "comparison"])
def test_a_choice_or_a_new_comparison_starts_from_one_rung_again(
    review, monkeypatch, change: str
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
        window._on_take()
        window._on_take()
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


def test_the_next_step_starts_from_one_rung_also_if_its_rungs_look_the_same(review) -> None:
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
    pane.text.yview("4.0")
    _settle(window)
    top = pane.text.index("@0,0")

    window._show_diff(keep_scroll=True)
    _settle(window)

    assert _numbers(pane) == shown
    assert pane.text.index("@0,0") == top


@pytest.mark.parametrize("key", ["<Return>", "<KP_Enter>", "<space>"])
def test_the_keyboard_reaches_a_bar_and_keeps_the_focus(review, monkeypatch, key: str) -> None:
    """Run the key's binding directly, because another program can have the keyboard focus."""
    click = _coils(1, 40)
    window = review("900x800", click, [*click[:20], *_coils(90, 91), *click[20:]])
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


def test_tab_reaches_each_bar_in_turn(review) -> None:
    click = _coils(1, 40)
    window = review("900x720", click, [*click[:20], *_coils(90, 91), *click[20:]])
    panes = window._panes
    order = []
    widget = panes.now.text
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
        pane.gutter.see(str(pane._more[more]))
        _settle(window)
        monkeypatch.setattr(pane, "focused", lambda more=more: more)
        window._panes.press(more)
        monkeypatch.undo()
        _settle(window)
        again = [label for _text, label in _bars(pane) if label["text"][0] == mark]
        in_view = [label for label in again if pane.gutter.dlineinfo(str(label))]
        # A bar that is out of view gives the focus to its pane, which the arrow keys scroll
        assert window.focus_lastfor() is (in_view[0] if in_view else pane.text)


def test_a_low_window_folds_the_unchanged_rungs_into_the_bars(review) -> None:
    click = _coils(1, 40)
    window = review("760x500", click, [*click[:20], *_coils(90, 91), *click[23:]])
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


def test_a_press_in_the_second_pane_shows_the_rungs_in_both(review) -> None:
    click = _coils(1, 40)
    window = review("900x720", click, [*click[:20], *_coils(90, 91), *click[23:]])
    panes = window._panes
    before = len(_numbers(panes.now))

    _click(_bar(panes.after_pane, "▲ 5 more"))
    _settle(window)

    assert len(_numbers(panes.now)) == before + 5
    assert panes.now.text.index("end") == panes.after_pane.text.index("end")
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
    assert "out(Start)" not in view.now.text.get("1.0", "end")
    assert [text for text, _label in _bars(view.now)] == ["▲ 1 more", "▼ 1 more"]

    _click(_bar(view.now, "▲ 1 more"))
    _settle(window)

    # The window has no more rungs to add, so the view shows the rung by itself. The rung
    # below stays in its bar.
    assert pressed == []
    assert "out(Start)" in view.now.text.get("1.0", "end")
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
    assert button.winfo_rootx() + button.winfo_width() <= window.winfo_rootx() + 760
    for label in (window._progress_lbl, window._compare_lbl):
        assert label.cget("text")
        assert label.winfo_width() >= label.winfo_reqwidth()
        assert label.winfo_rootx() + label.winfo_width() <= window.winfo_rootx() + 760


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
        assert part.winfo_rootx() + part.winfo_width() <= window.winfo_rootx() + 760


@pytest.mark.parametrize("height", [120, 180])
def test_a_resize_keeps_the_scroll_position(hidden, height: int) -> None:
    view = _panes(hidden, f"600x{height}", _content(30, 3))
    view.now.text.yview("20.0")
    _settle(view)
    top = view.now.text.index("@0,0")

    _hide(view.master, f"600x{height + 5}")
    _settle(view)

    assert top != "1.0"
    assert view.now.text.index("@0,0") == top


def test_the_list_takes_less_room_so_that_the_panes_have_theirs(review) -> None:
    """The user can drag the list larger. The card still comes first."""
    click = _coils(1, 12)
    window = review("760x480", click, [click[0], *_coils(40, 41), click[-1]])
    window._list_height = 400
    window._fit_later()
    _settle(window)

    assert window._panes.winfo_height() >= 100
    _assert_card_uncut(window)
    _assert_told_of_every_red_rung(window)


def test_a_step_after_next_is_drawn_again(review, monkeypatch) -> None:
    """The button that the user clicks is drawn again while its click runs."""
    monkeypatch.setattr(ReviewChangesWindow, "_copy_rungs", lambda self, *_a: True)
    click = _coils(1, 6)
    window = review("900x720", click, [_coil("C40"), *click[:3], _coil("C41"), *click[3:]])
    first = window._card_view._title.cget("text")

    window._card_view._buttons["action"].invoke()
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
    return ShownRung(number, _coil("Y001"), state, text, text.replace("\n", " "), {}, block)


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

    assert view.after_pane.text.winfo_ismapped()
    assert view.after_pane.heading.cget("text") == "After the paste"
    assert not view.strip.winfo_ismapped()


def test_with_less_room_both_panes_stay_open_side_by_side(hidden) -> None:
    view = _panes(hidden, "600x180", _content(5, 6))

    for pane in (view.now, view.after_pane):
        assert pane.text.winfo_ismapped()
    assert view.now.body.winfo_rooty() == view.after_pane.body.winfo_rooty()
    assert view.now.body.winfo_rootx() < view.after_pane.body.winfo_rootx()
    assert view.now.text.index("end") == view.after_pane.text.index("end")


def test_then_the_unchanged_rungs_go_and_then_each_rung_takes_one_line(hidden) -> None:
    view = _panes(hidden, "600x140", _content(2, 1, lines=3))
    assert "out(Start)" not in view.now.text.get("1.0", "end")
    assert "out(Motor2)" in view.now.text.get("1.0", "end")

    view = _panes(hidden, "600x120", _content(3, 1, lines=3))
    text = view.now.text.get("1.0", "end")
    assert "out(Motor0) out(Motor1) out(Motor2)" in text


def test_a_row_that_is_cut_in_half_is_not_in_view(hidden) -> None:
    view = _panes(hidden, "600x400", _content(6, 0))
    row = view.now.row_height()
    view.now.draw([((rung,), 1) for rung in view._content.panes.now])
    for pixels in range(row, row * 6):
        view.now.set_height(pixels)
        _settle(view)
        inside = view.now.text.winfo_height() // row
        hidden_rungs, count = view.now.out_of_view()
        # One unchanged rung is above the rungs that go away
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
        assert pane.text.bind("<Next>")
        assert str(pane.text.cget("takefocus")) == "1"
    # The arrow keys scroll both texts sideways
    assert view.now.text.bind("<Right>")


def test_the_numbers_stay_apart_from_the_rungs_text(hidden) -> None:
    view = _panes(hidden, "600x300", _content(2, 1))

    # The numbers and marks are in the gutter, line for line with the rungs' text
    now, after = view.now, view.after_pane
    assert (now.numbers(2), now.text.get("2.0", "2.end")) == ("    2 - ", "out(Motor0)")
    assert (after.numbers(2), after.text.get("2.0", "2.end")) == ("    2 + ", "out(Pump)")
    # The second pane has one new rung opposite two that go, so a grey line fills the row
    assert (after.numbers(3).strip(), after.text.get("3.0", "3.end").strip()) == ("", "")
    assert (after.numbers(4), after.text.get("4.0", "4.end")) == ("    3   ", "out(Tank)")
    for pane in (now, after):
        assert pane.gutter.index("end") == pane.text.index("end")


def _draw_card(hidden, card: StepCard, *, width: int = 600) -> StepCardView:
    window = hidden(f"{width}x500")
    view = StepCardView(window, {"action": lambda: None})
    view.pack(fill=tk.X)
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


def _press(text: tk.Text, key: str, **options) -> None:
    text.event_generate(key, **options)
    text.update()


def test_shift_selects_and_alt_moves_to_another_difference(review, monkeypatch) -> None:
    click = _coils(1, 30)
    window = review("760x480", click, [click[0], click[-1]])
    moved: list[int] = []
    monkeypatch.setattr(window, "_on_difference_key", lambda way: moved.append(way) or "break")
    text = window._panes.now.text
    # The window's bindings come before Tk's own for a text
    assert text.bindtags()[1:3] == (str(window), "Text")
    text.focus_set()
    text.update()
    if text.focus_get() is not text:
        pytest.skip("another program has the keyboard focus")
    text.mark_set("insert", "3.0")
    _press(text, "<Shift-Next>")
    assert text.tag_ranges("sel")

    text.tag_remove("sel", "1.0", "end")
    text.mark_set("insert", "3.0")
    _press(text, "<Down>", state=0x20000)
    assert moved == [1]
    assert text.index("insert") == "3.0"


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


def test_the_options_menu_says_what_ignore_comment_spacing_does(review) -> None:
    window = review("900x720", _coils(1, 3), _coils(1, 2))
    menu = window._options
    labels = [
        menu.entrycget(index, "label")
        for index in range(menu.index("end") + 1)
        if menu.type(index) != "separator"
    ]

    where = labels.index("Ignore comment spacing")
    hint = labels[where + 1 : where + 3]
    assert "start or end of a comment line" in hint[0]
    assert "do not count" in hint[1]
    # The grey lines are not options, so a click on them does nothing
    for index in range(menu.index("end") + 1):
        if menu.type(index) == "command" and menu.entrycget(index, "label") in hint:
            assert str(menu.entrycget(index, "state")) == "disabled"


@pytest.mark.parametrize("size", ["900x600", "1280x800"])
def test_the_list_selects_the_whole_file_cell(review, size: str) -> None:
    window = review(size, _coils(1, 3), _coils(1, 2))
    table = window._sheet.MT
    _settle(window)

    xs = table.coords(table.selected.iid)[0::2]
    column = window._sheet.get_currently_selected().column
    assert (min(xs), max(xs)) == (table.col_positions[column] + 1, table.col_positions[column + 1])


def test_the_lists_first_column_has_no_heading(review) -> None:
    window = review("900x600", _coils(1, 3), _coils(1, 2))

    assert window._sheet.CH.cell_str(0) == ""


@pytest.mark.parametrize("size", ["760x480", "900x480"])
def test_a_low_window_counts_the_taller_side_of_the_red_rungs(
    review, tmp_path: Path, size: str
) -> None:
    """The new rungs take more lines than the red ones. A row is as tall as its taller side."""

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
    assert not panes.now.short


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
    """Check that each line in view is at the same height in both panes and both gutters."""
    now, after = panes.now, panes.after_pane
    texts = (now.text, after.text, now.gutter, after.gutter)
    assert len({text.index("end") for text in texts}) == 1
    shown = 0
    for line in range(1, int(now.text.index("end").split(".")[0])):
        places = [text.dlineinfo(f"{line}.0") for text in texts]
        if places[0] is None:
            continue
        shown += 1
        assert all(place is not None for place in places), line
        assert len({place[1] for place in places}) == 1, (line, places)
        assert len({place[3] for place in places}) == 1, (line, places)
    assert shown


def test_the_panes_line_up_in_one_line_mode_and_after_a_resize(review) -> None:
    click = _coils(1, 60)
    # Rungs 9 to 28 go, and 2 new rungs take their place
    window = review("760x480", click, [*click[:8], *_coils(90, 91), *click[28:]])
    panes = window._panes
    assert panes.now.short
    _assert_lined_up(panes)

    for size in ("1280x800", "900x600", "760x480"):
        _hide(window, size)
        _settle(window)
        _assert_lined_up(panes)
        panes.now.text.yview_moveto(0.5)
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
