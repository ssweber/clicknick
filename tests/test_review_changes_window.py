"""Review Changes follows the program in CLICK while it is open. It steps through what differs."""

from __future__ import annotations

import dataclasses
import json
import tkinter as tk
from collections.abc import Sequence
from pathlib import Path
from tkinter import messagebox, ttk
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from laddercodec import Coil, End, Math, Return, Rung, Undecoded, marker_rung, write_csv
from pyclickplc.addresses import get_addr_key

from clicknick.connection_session import SavedProgram
from clicknick.data.address_store import AddressStore
from clicknick.data.data_source import CsvDataSource
from clicknick.ladder.drawing import CellMarks
from clicknick.ladder.program import STAND_IN_COMMENT, CopiedRungs, LegacyEncoding, empty_rung
from clicknick.models.address_row import AddressRow
from clicknick.services.review_strip import ClickStep
from clicknick.services.rung_diff import (
    WORKSPACE_SOURCE,
    BundleComparison,
    BundleSources,
    DifferenceKey,
    PasteStep,
    ProgramChange,
    ProposedProgram,
    RungPanes,
    compare_rungs,
    format_group,
    rung_text,
)
from clicknick.utils import mdb_operations
from clicknick.views import review_changes_window
from clicknick.views.review_changes_window import ProposalSource, ReviewChangesWindow
from clicknick.views.review_file_list import FileCard
from clicknick.views.review_step_card import CardLine, StepCard, plain
from clicknick.views.rung_panes import PanesContent

MODULE = "clicknick.views.review_changes_window"
NAMES = ["subroutines/a.csv", "subroutines/b.csv", "main.csv"]
MAIN = NAMES.index("main.csv")


def _coils(*coils: str) -> list[Rung]:
    return [
        Rung(conditions=[["-"] * 31], instructions=[Coil(coil)], comment=coil) for coil in coils
    ]


# What each program in the folder holds
RUNGS = tuple(_coils("Y001", "Y002", "Y003", "Y004"))


def _without(*numbers: int) -> list[Rung]:
    return [rung for number, rung in enumerate(RUNGS, start=1) if number not in numbers]


def _rungs_differ(*numbers: int) -> ProgramChange:
    """Compare a CLICK program that lacks the proposed rungs *numbers*, so those rungs are new."""
    return compare_rungs(_without(*numbers), RUNGS)


def _rungs_removed(*numbers: int) -> ProgramChange:
    """Compare a CLICK program that has all four rungs with a proposal that lacks *numbers*."""
    return compare_rungs(RUNGS, _without(*numbers))


def _changes(differs: dict[str, bool]) -> dict[str, ProgramChange]:
    return {
        name: _rungs_differ(1) if differ else ProgramChange() for name, differ in differs.items()
    }


@pytest.fixture(autouse=True)
def _own_preferences(monkeypatch, tmp_path: Path) -> Path:
    """Keep each test's Review Changes preferences out of the real per-user folder."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    return tmp_path / "appdata" / "ClickNick" / "guided-paste.json"


class _Var:
    """A Tk variable without Tk."""

    def __init__(self, value: bool | str) -> None:
        self.value = value

    def get(self) -> bool | str:
        return self.value

    def set(self, value: bool | str) -> None:
        self.value = value


def _bare_window(folder_names: list[str] = NAMES):
    """Return a window with mocks for its widgets and nothing compared yet."""
    window = ReviewChangesWindow.__new__(ReviewChangesWindow)
    window._folder = Path("bundle")
    window._source_dir = None
    window._source = ProposalSource("bundle")
    window._title_lbl = Mock()
    window.title = Mock()
    window._refresh_source = None
    window._refresh_btn = Mock()
    window._restore_edits = None
    window._options_menu = Mock()
    window._sync_edits = None
    window._tags_unsynced = None
    window._tags_synced = False
    window._tags_panel = None
    window._tags_store = None
    window._tags_frame = Mock()
    window._tags_frame.winfo_manager.return_value = ""
    window._programs = {
        name: ProposedProgram(name, Path(name), RUNGS, len(RUNGS)) for name in folder_names
    }
    window._folder_items = [(name, Path(name), len(RUNGS), "") for name in folder_names]
    window._items = list(window._folder_items)
    window._done = set()
    window._current_idx = None
    window._copied = False
    window._opened_at = None
    window._held_shown = None
    window._step_timer = ""
    # The test window has no Tk. The load as a step opens waits for idle, which never comes
    # unless a test runs it.
    window.after_idle = Mock()
    window.after = Mock(return_value="")
    window.after_cancel = Mock()
    window._copy_whole_shown = False
    window._click_nicknames = None
    window._tags_nicknames = None
    window._names_store = None
    window._names_timer = Mock()
    window.winfo_exists = lambda: True
    window._skipped = {}
    window._pasted = {}
    window._unplaced = set()
    window._ignore_spacing_var = _Var(True)
    window._save_count = None
    window._done_unchecked = False
    window._step_through = set()
    window._flipped_in_click = set()
    window._basis = {}
    window._viewed = set()
    window._view_block = 0
    window._selection = {}
    window._nickname_path = None
    window._nickname_rows = None
    window._nickname_error = ""
    window._nickname_fields = frozenset()
    window._nicknames_skipped = False
    window._nickname_plans = None
    window._get_project_store = lambda: None
    window._open_staged_nicknames = Mock()
    window._changes = {}
    window._only_in_click = {}
    window._extra = {}
    window._extra_change = None
    window._extra_shown = ()
    window._missing_in_click = frozenset()
    window._click_unread = {}
    window._click_compared = False
    window._adding_subroutine = False
    window._compare_note = ""
    window._view_name = None
    window._saved_program = SavedProgram()
    window._before_sources = None
    window._after_sources = BundleSources()
    window._files = Mock()
    window._card_view = Mock()
    window._panes = Mock()
    window._message = ""
    window._notice = ""
    window._notice_open = False
    window._fit_timer = Mock()
    window.winfo_height = lambda: 720
    window._px = lambda pixels: pixels
    window._progress_lbl = Mock()
    window._nick_lbl = Mock()
    window._notice_bar = Mock()
    window._header = Mock()
    window._read_at = "10:42"
    window._on_pasted = Mock()
    window.destroy = Mock()
    window._compare_lbl = Mock()
    window._copy_whole_var = _Var(False)
    window._take_var = _Var(True)
    window._bar_lbl = Mock()
    window._detail_lbl = Mock()
    window._review_lbl = Mock()
    window._prev_btn = Mock()
    window._next_btn = Mock()
    window._copy_btn = Mock()
    window._show_nicks_var = Mock()
    window._get_mdb_path = lambda: None
    window._get_click_hwnd = lambda: 0
    window._copy_watch = Mock()
    window._click_strip = Mock()
    window._matched_at = None
    window._replaced_at = None
    window._questions = 0
    window._copy_dropped = False
    window._checked = None
    window._card_choice = None
    window._card_wanted = False
    window._card_closed_at = None
    window._card_opened_at = None
    window._card_squeeze_off_at = None
    window._card_kept = None
    return window


def _window(
    monkeypatch,
    program: SavedProgram,
    changes_by_dir: dict[Path, dict[str, ProgramChange]],
    missing: frozenset[str] = frozenset(),
    only_in_click: dict[str, ProgramChange] | None = None,
    only_in_click_by_dir: dict[Path, dict[str, ProgramChange]] | None = None,
    folder_names: list[str] = NAMES,
):
    """A window without Tk widgets, comparing against canned results per CSV folder.

    *only_in_click_by_dir* gives a folder its own programs only in CLICK; the
    rest have *only_in_click*. *folder_names* lists the folder's programs.
    """
    monkeypatch.setattr(
        f"{MODULE}.compare_bundle",
        lambda _programs, csv_dir, **_options: BundleComparison(
            compared=True,
            changes=changes_by_dir[csv_dir],
            only_in_click=(only_in_click_by_dir or {}).get(csv_dir, only_in_click or {}),
            missing_in_click=missing,
        ),
    )
    window = _bare_window(folder_names)
    window.current = program
    window._get_saved_program = lambda: window.current
    window._compare_with_click()
    window._project_session = window._saved_program.session
    window._populate_list()
    window._advance_to_first_pending()
    return window


def _keep_other_side(window) -> None:
    """Click Keep on the pane that the user does not keep now, as the user would."""
    window._take_var.set(not window._taken())
    window._on_take()


def _cards(window) -> dict[str, FileCard]:
    """Return the cards that the list shows last, by file name."""
    return {card.name: card for card in window._files.show.call_args.args[0]}


def _told(window) -> str:
    """Return the card's lines that tell what to do in CLICK, without its buttons.

    Each key and rung number is in square brackets, such as ``[Ctrl+V]``.
    """
    return plain("\n".join(line.text for line in window._step_card().lines if not line.button))


def _change(window, program: SavedProgram) -> None:
    window.current = program
    window._on_saved_program_changed(program)


def _note(window) -> str:
    return window._compare_lbl.configure.call_args.kwargs["text"]


def _differs(window) -> dict[str, bool]:
    return {name: change.differs for name, change in window._changes.items()}


def _action(window) -> str:
    """Return what the card's main button does.

    A load of changed rungs is named by the folder's rungs, such as ``Load r2..3``. The card
    only counts them, because its rung numbers are CLICK's.
    """
    card = window._step_card()
    buttons = [line for line in card.lines if line.command in ("action", "load") and line.button]
    if not buttons:
        return "Done"
    enabled = [line for line in buttons if line.enabled]
    current = [line for line in enabled if line.current]
    line = (current or enabled or buttons)[0]
    step = window._current_step()
    if step is not None and line.button.startswith("Load ") and line.command == "load":
        count = len(step.rungs)
        assert line.button == ("Load rung" if count == 1 else "Load rungs")
        return f"Load {format_group(step.rungs)}"
    if line.button.startswith("Load whole program ("):
        skipped = line.button.rstrip(")").partition(", ")[2]
        return f"Load, {skipped}" if skipped else "Load"
    return line.button


def _notes(window) -> tuple[str, ...]:
    """Return the notes of the current step's card."""
    return window._step_card().notes


def _current_line(window) -> str:
    """Return the text of the card's tinted line, with each box in square brackets."""
    (line,) = [line for line in window._step_card().lines if line.current]
    return plain(line.text)


def _next_enabled(window) -> bool:
    (line,) = [line for line in window._step_card().lines if line.button == "Next →"]
    return line.enabled


def _content(window) -> PanesContent:
    """Return what the two panes show."""
    return window._panes.show.call_args.args[0]


def _pane(rungs, nicknames=None) -> list[tuple[int | None, str, str]]:
    """Return the (number, state, one-line text) of each rung of a pane.

    The text shows *nicknames*, as the drawn rung does. Bars that show more rungs are left out.
    """
    return [
        (rung.number, rung.state, _one_line(rung, nicknames)) for rung in rungs if rung.more is None
    ]


def _one_line(rung, nicknames=None) -> str:
    """Return a pane's rung on one line, or the text of a row that holds no rung."""
    return rung.text if rung.rung is None else rung_text(rung.rung, nicknames)


def _button(window, command: str):
    """Return the card's line whose button does *command*, or None."""
    return next((line for line in window._step_card().lines if line.command == command), None)


def _message(window) -> str:
    """Return what the card says has just happened."""
    return window._step_card().message


def _status(window) -> str:
    """Return every text of the current step's card."""
    return window._step_card().text


# ---------------------------------------------------------------------------
# Following the program in CLICK
# ---------------------------------------------------------------------------


def test_comparison_appears_once_the_new_project_is_read(monkeypatch) -> None:
    session = object()
    csv_dir = Path("workspace/csv")
    window = _window(
        monkeypatch,
        SavedProgram(session, building=True, note="reading"),
        {
            csv_dir: _changes(
                {"main.csv": False, "subroutines/a.csv": False, "subroutines/b.csv": True}
            )
        },
    )
    assert _differs(window) == {}
    assert window._current_idx == 0
    assert _note(window) == "reading"

    _change(window, SavedProgram(session, generation=1, csv_dir=csv_dir, note=""))

    assert window._matches_click("main.csv")
    assert window._current_idx == NAMES.index("subroutines/b.csv")
    assert _note(window) == "Compared with CLICK's last save"


def test_opening_another_project_recompares_and_forgets_what_was_pasted(monkeypatch) -> None:
    old_dir, new_dir = Path("old/csv"), Path("new/csv")
    old, new = object(), object()
    window = _window(
        monkeypatch,
        SavedProgram(old, generation=1, csv_dir=old_dir, note=""),
        {
            old_dir: _changes(dict.fromkeys(NAMES, True)),
            new_dir: _changes(
                {"main.csv": False, "subroutines/a.csv": False, "subroutines/b.csv": True}
            ),
        },
    )
    window._done.add("main.csv")
    window._copied = True

    # The title changed: the old session is gone before the new one is ready.
    _change(window, SavedProgram())
    assert window._done == {"main.csv"}

    window._copied = False
    _change(window, SavedProgram(new, building=True, note="reading"))
    assert window._done == set()
    assert _differs(window) == {}
    assert _note(window) == "reading"

    _change(window, SavedProgram(new, generation=1, csv_dir=new_dir, note=""))
    assert _differs(window)["main.csv"] is False
    assert window._current_idx == NAMES.index("subroutines/b.csv")


def test_click_save_keeps_rows_while_building_and_the_row_being_pasted(monkeypatch) -> None:
    session = object()
    before, after = Path("before/csv"), Path("after/csv")
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {
            before: _changes(dict.fromkeys(NAMES, True)),
            # The save took the row being pasted; main.csv is still to do
            after: _changes({**dict.fromkeys(NAMES, False), "main.csv": True}),
        },
    )
    window._copied = True

    _change(
        window, SavedProgram(session, generation=2, save_count=1, building=True, note="reading")
    )
    assert _differs(window) == dict.fromkeys(NAMES, True)
    assert _note(window) == "reading"

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=after, note=""))
    assert _differs(window)["subroutines/a.csv"] is False
    assert window._current_idx == 0
    assert window._copied is True
    window.destroy.assert_not_called()


def test_window_closes_once_click_has_saved_everything(monkeypatch) -> None:
    session = object()
    before, after = Path("before/csv"), Path("after/csv")
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {
            before: _changes(dict.fromkeys(NAMES, True)),
            after: _changes(dict.fromkeys(NAMES, False)),
        },
    )
    window._copied = True  # The last paste was saved without clicking "Next"

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=after, note=""))

    window._on_pasted.assert_called_once_with("CLICK saved everything from Review Changes")
    window.destroy.assert_called_once_with()


def test_window_opened_on_an_up_to_date_folder_stays_open(monkeypatch) -> None:
    session = object()
    csv_dir = Path("workspace/csv")
    window = _window(
        monkeypatch,
        SavedProgram(session, building=True, note="reading"),
        {csv_dir: _changes(dict.fromkeys(NAMES, False))},
    )

    # The first comparison arrives; a later save changes nothing
    _change(window, SavedProgram(session, generation=1, csv_dir=csv_dir, note=""))
    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=csv_dir, note=""))

    window.destroy.assert_not_called()
    assert "Every changed program has been pasted" in _status(window)


def test_window_stays_open_while_click_has_a_program_the_folder_dropped(monkeypatch) -> None:
    session = object()
    before, after = Path("before/csv"), Path("after/csv")
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {
            before: _changes(dict.fromkeys(NAMES, True)),
            after: _changes(dict.fromkeys(NAMES, False)),
        },
        only_in_click={"subroutines/old.csv": _rungs_removed(1)},
    )

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=after, note=""))

    window.destroy.assert_not_called()


# ---------------------------------------------------------------------------
# New subroutine in CLICK
# ---------------------------------------------------------------------------


def _add_sub_state(window) -> str:
    line = _button(window, "new_subroutine")
    return "normal" if line is not None and line.enabled else "disabled"


def test_new_subroutine_only_for_subroutines_click_lacks(monkeypatch) -> None:
    csv_dir = Path("workspace/csv")
    window = _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=csv_dir, note=""),
        {csv_dir: _changes(dict.fromkeys(NAMES, True))},
        # main.csv is never offered, even if the comparison says CLICK lacks it
        missing=frozenset({"main.csv", "subroutines/b.csv"}),
    )

    window._select_row(NAMES.index("main.csv"))
    assert _add_sub_state(window) == "disabled"
    window._select_row(NAMES.index("subroutines/a.csv"))  # changed, but CLICK has it
    assert _add_sub_state(window) == "disabled"
    window._select_row(NAMES.index("subroutines/b.csv"))
    assert _add_sub_state(window) == "normal"


def test_new_subroutine_for_every_subroutine_when_click_cannot_be_compared(monkeypatch) -> None:
    # An unsaved project: CLICK's program cannot be read, so it may lack any subroutine
    window = _window(monkeypatch, SavedProgram(object(), generation=1, note="Could not read"), {})

    for name in NAMES:
        window._select_row(NAMES.index(name))
        assert _add_sub_state(window) == ("disabled" if name == "main.csv" else "normal")


@pytest.fixture
def adding(monkeypatch):
    """Return a window on new subroutine b.csv, with CLICK and timers faked."""
    csv_dir = Path("workspace/csv")
    window = _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=csv_dir, note=""),
        {csv_dir: _changes(dict.fromkeys(NAMES, True))},
        missing=frozenset({"subroutines/b.csv"}),
    )
    window._select_row(NAMES.index("subroutines/b.csv"))
    window._get_click_hwnd = lambda: 100
    window.winfo_exists = lambda: True
    window.after = lambda _ms, callback: callback()
    win32 = Mock()
    win32.get_pid.return_value = "42"
    win32.get_foreground_pid.return_value = "42"
    win32.set_control_text.return_value = True
    monkeypatch.setattr(f"{MODULE}.WIN32", win32)
    return window, win32


def test_new_subroutine_sends_ctrl_u_and_names_the_dialog(adding) -> None:
    window, win32 = adding
    win32.find_process_window.side_effect = [None, None, 200]  # opens on the 2nd poll

    window._on_add_subroutine()

    win32.activate.assert_called_once_with(100)
    win32.send_ctrl_key.assert_called_once_with("U")
    win32.find_process_window.assert_called_with("42", "New Subroutine Program")
    win32.set_control_text.assert_called_once_with(200, "Edit1", "b")
    assert window._adding_subroutine is False
    assert _add_sub_state(window) == "normal"


def test_new_subroutine_fills_a_dialog_that_is_already_open(adding) -> None:
    window, win32 = adding
    win32.find_process_window.return_value = 200

    window._on_add_subroutine()

    win32.send_ctrl_key.assert_not_called()
    win32.set_control_text.assert_called_once_with(200, "Edit1", "b")


def test_new_subroutine_needs_click_in_front(adding) -> None:
    window, win32 = adding
    win32.find_process_window.return_value = None
    win32.get_foreground_pid.return_value = "7"

    window._on_add_subroutine()

    win32.send_ctrl_key.assert_not_called()
    assert window._adding_subroutine is False


def test_new_subroutine_gives_up_when_the_dialog_never_opens(adding) -> None:
    window, win32 = adding
    win32.find_process_window.return_value = None

    window._on_add_subroutine()

    win32.send_ctrl_key.assert_called_once_with("U")
    win32.set_control_text.assert_not_called()
    assert "did not open" in _status(window)
    assert window._adding_subroutine is False


@pytest.mark.parametrize(
    "lookups",
    [[OSError("EnumWindows failed")], [None, OSError("EnumWindows failed")]],
    ids=["first-lookup", "poll"],
)
def test_new_subroutine_ends_when_the_window_lookup_fails(adding, lookups) -> None:
    window, win32 = adding
    win32.find_process_window.side_effect = lookups

    window._on_add_subroutine()

    win32.set_control_text.assert_not_called()
    assert "Could not look for CLICK's New Subroutine Program window" in _status(window)
    assert "EnumWindows failed" in _status(window)
    assert window._adding_subroutine is False
    assert _add_sub_state(window) == "normal"


def test_first_time_tips_show_once(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    showinfo = Mock()
    monkeypatch.setattr(f"{MODULE}.messagebox.showinfo", showinfo)
    window = ReviewChangesWindow.__new__(ReviewChangesWindow)
    window.winfo_exists = lambda: True
    window._questions = 0
    window._copy_dropped = False
    window._click_strip = Mock()

    window._show_first_time_tips()
    window._show_first_time_tips()

    showinfo.assert_called_once()
    assert (tmp_path / "ClickNick" / "guided_paste_popup_seen").exists()


# ---------------------------------------------------------------------------
# Copying: the whole program, or the rungs that differ
# ---------------------------------------------------------------------------


@pytest.fixture
def copies(monkeypatch) -> list[tuple[tuple, int]]:
    """Collect what each copy put on the clipboard, as (rungs, number of the first)."""
    made: list[tuple[tuple, int]] = []

    def _prepare(rungs, *, first_rung=1, **_kwargs):
        made.append((tuple(rungs), first_rung))
        return SimpleNamespace(
            payload=b"", rung_count=len(rungs), addresses_inserted=0, mdb_error=None
        )

    monkeypatch.setattr(f"{MODULE}.prepare_rungs_load", _prepare)
    monkeypatch.setattr(f"{MODULE}.copy_to_clipboard", lambda *_a, **_k: None)
    monkeypatch.setattr(f"{MODULE}.is_click_v4", lambda _hwnd: True)
    return made


def _on_main(monkeypatch, change: ProgramChange, missing: frozenset[str] = frozenset()):
    """Return a window whose only step is main.csv, which differs from CLICK by *change*."""
    csv_dir = Path("workspace/csv")
    changes = {**_changes(dict.fromkeys(NAMES, False)), "main.csv": change}
    return _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=csv_dir, note=""),
        {csv_dir: changes},
        missing=missing,
    )


@pytest.mark.parametrize(("rungs", "warned"), [(99, False), (100, True)])
def test_copy_pops_up_from_100_rungs(monkeypatch, rungs: int, warned: bool) -> None:
    result = SimpleNamespace(payload=b"", rung_count=rungs, addresses_inserted=0, mdb_error=None)
    showinfo = Mock()
    monkeypatch.setattr(f"{MODULE}.prepare_rungs_load", lambda *_a, **_k: result)
    monkeypatch.setattr(f"{MODULE}.copy_to_clipboard", lambda *_a, **_k: None)
    monkeypatch.setattr(f"{MODULE}.is_click_v4", lambda _hwnd: True)
    monkeypatch.setattr(f"{MODULE}.messagebox.showinfo", showinfo)
    window = _bare_window(["main.csv"])

    assert window._copy_rungs(0, None) is True

    assert showinfo.called is warned
    assert window._copied is True


def test_a_failed_clipboard_copy_shows_the_clipboard_error_alone(monkeypatch) -> None:
    result = SimpleNamespace(payload=b"", rung_count=1, addresses_inserted=0, mdb_error=None)

    def _fail(*_a, **_k):
        raise RuntimeError(failed)

    failed = "Could not copy the rungs to the clipboard. The Windows call GlobalAlloc failed."
    monkeypatch.setattr(f"{MODULE}.prepare_rungs_load", lambda *_a, **_k: result)
    monkeypatch.setattr(f"{MODULE}.copy_to_clipboard", _fail)
    monkeypatch.setattr(f"{MODULE}.is_click_v4", lambda _hwnd: True)
    window = _bare_window(["main.csv"])

    assert window._copy_rungs(0, None) is False

    assert _message(window) == failed


def test_changed_program_is_stepped_through_by_runs_of_differing_rungs(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    assert window._current_idx == MAIN
    assert _action(window) == "Load r1"
    assert "step 1 of 2" in _status(window)

    window._on_action()
    assert copies == [(RUNGS[:1], 1)]
    assert _action(window) == "Next →"
    assert "The 1 new rung is on the clipboard." in _status(window)

    window._on_action()  # Next: the row's second run
    assert window._done == set()
    assert _action(window) == "Load r3..4"

    window._on_action()
    assert copies[-1] == (RUNGS[2:], 3)

    window._on_action()  # Next: nothing left of the row
    assert window._done == {"main.csv"}
    assert window._current_idx is None


def _answer(monkeypatch, answer: bool | None) -> Mock:
    """Answer Yes, No or Cancel (None) to the question whether copied rungs are in CLICK."""
    question = Mock(return_value=answer)
    monkeypatch.setattr(f"{MODULE}.messagebox.askyesnocancel", question)
    return question


def _switch_copy(window, *, whole: bool) -> None:
    """Pick "Whole program" or "Changed rungs" on the Copy switch."""
    window._copy_whole_var.set(whole)
    window._on_copy_mode()


def test_whole_program_switch_copies_the_program_in_one_step(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    assert _action(window) == "Load r1"

    _switch_copy(window, whole=True)
    assert _action(window) == "Load"
    assert _status(window).startswith("Replace all of main.csv in CLICK with 4 rungs")
    clear_first = _WHOLE
    assert clear_first in _status(window)

    window._on_action()
    assert copies == [(RUNGS, 1)]
    assert _action(window) == "Next →"
    assert clear_first in _status(window)  # Still on screen while pasting

    window._on_action()  # Next
    assert window._done == {"main.csv"}


def test_a_whole_copy_does_not_name_clicks_last_rung_after_a_copy(monkeypatch, copies) -> None:
    """After a paste that CLICK has not saved, CLICK holds more rungs than its last save.

    A Copy without Next leaves no record of the paste, so the text cannot name CLICK's count.
    """
    window = _on_main(monkeypatch, _rungs_differ(3, 4))  # CLICK's last save holds 2 rungs
    _switch_copy(window, whole=True)
    window._on_action()  # Copy, then paste in CLICK: CLICK holds 4 rungs
    window._select_row(MAIN)  # Click the row to copy it again

    assert _WHOLE in _status(window)

    window = _on_main(monkeypatch, _rungs_differ(1, 3))
    window._on_action()  # Copy r1, then paste over an empty rung: CLICK holds 3 rungs
    _answer(monkeypatch, False)
    _switch_copy(window, whole=True)  # Before Next

    assert _WHOLE in _status(window)


def test_copy_switch_is_remembered_for_the_next_window(monkeypatch, _own_preferences) -> None:
    from clicknick.views.review_changes_window import _read_copy_whole

    assert _read_copy_whole() is False  # Changed rungs until the user chooses otherwise
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))

    _switch_copy(window, whole=True)
    assert _read_copy_whole() is True

    _switch_copy(window, whole=False)
    assert _read_copy_whole() is False

    _own_preferences.write_text("not json", encoding="utf-8")
    assert _read_copy_whole() is False


# ---------------------------------------------------------------------------
# Reading the folder
# ---------------------------------------------------------------------------


def _folder_window(tmp_path: Path, source_dir: Path | None = None):
    """Return a window on a real folder with main.csv and nicknames.csv and nothing in CLICK."""
    folder = tmp_path / "bundle"
    folder.mkdir(exist_ok=True)
    write_csv(folder / "main.csv", _coils("Y001", "Y002"))
    (folder / "nicknames.csv").write_text("", encoding="utf-8")
    window = _bare_window([])
    window._folder = folder
    window._source_dir = source_dir
    window._source = ProposalSource.of(folder, source_dir)
    window._get_saved_program = SavedProgram
    return window


def test_rungs_asked_for_by_number_do_not_change_the_remembered_switch(tmp_path: Path) -> None:
    from clicknick.views.review_changes_window import _read_copy_whole, _save_copy_whole

    _save_copy_whole(True)
    window = _folder_window(tmp_path)
    window._copy_whole_var.set(True)

    window.reload(window._source, select=("main.csv", [2]))

    assert window._copy_whole_var.get() is False
    assert _read_copy_whole() is True


def test_switching_copy_mode_keeps_what_was_pasted(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    window._on_action()  # Copy r1
    window._on_action()  # Next: r1 is in CLICK
    window._on_action()  # Copy r3..4, not yet pasted
    assert _action(window) == "Next →"

    _answer(monkeypatch, False)
    _switch_copy(window, whole=True)
    assert window._copied is False
    assert _action(window) == "Load"

    # The steps go on from what CLICK holds: r1 is not pasted again
    _switch_copy(window, whole=False)
    assert _action(window) == "Load r3..4"
    assert "step 2 of 2" in _status(window)
    assert window._done == set()


def test_switching_copy_mode_keeps_a_paste_over_several_rungs(monkeypatch, copies) -> None:
    """CLICK's rungs 2 to 4 become rung 2, so the rung below it moves up by two."""
    click = _coils("Y001", "Y007", "Y008", "Y009", "Y003", "Y010")
    window = _on_main(monkeypatch, compare_rungs(click, RUNGS))
    window._on_action()  # Copy r2
    window._on_action()  # Next: pasted over rungs 2 to 4

    _switch_copy(window, whole=True)
    _switch_copy(window, whole=False)

    assert window._current_step() == PasteStep((4,), over=(4,), block=1)
    assert _status(window).startswith("Replace rung 4 in CLICK\nmain.csv, step 2 of 2")


def test_whole_program_switch_stays_on_for_the_next_row(monkeypatch, copies) -> None:
    csv_dir = Path("workspace/csv")
    window = _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=csv_dir, note=""),
        {csv_dir: dict.fromkeys(NAMES, _rungs_differ(1, 3))},
    )
    _switch_copy(window, whole=True)

    window._on_action()  # Copy
    window._on_action()  # Next: on to the second program

    assert window._current_idx == 1
    assert _action(window) == "Load"


def test_list_selection_follows_the_current_step(monkeypatch, copies) -> None:
    csv_dir = Path("workspace/csv")
    window = _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=csv_dir, note=""),
        {csv_dir: dict.fromkeys(NAMES, _rungs_differ(1))},
    )
    window._files.select.assert_called_with(0)

    window._on_action()  # Copy
    window._on_action()  # Next: on to the second program

    assert window._current_idx == 1
    window._files.select.assert_called_with(1)
    window._files.see.assert_called_with(1)

    # The card the user clicked is already selected, so the window does not select it again
    window._files.select.reset_mock()
    window._files.selected = 2
    window._on_file_select(2)
    assert window._current_idx == 2
    window._files.select.assert_not_called()


def test_program_click_lacks_is_copied_whole(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 2, 3, 4), missing=frozenset({"main.csv"}))
    assert _action(window) == "Load"
    where = "In CLICK, click the rung number [1] in the program's ladder. Then press [Ctrl+V]"
    assert where in _status(window)

    window._on_action()

    assert copies == [(RUNGS, 1)]
    assert where in _status(window)


def test_selected_rungs_take_the_differences_holding_them(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    # Rung 2 matches CLICK; rung 3 is in the second difference, so only that one is taken
    window._selection = {"main.csv": [2, 3]}
    window._compare_with_click()
    window._select_row(MAIN)
    assert _action(window) == "Load r3..4"
    assert window._selection == {}

    window._on_action()

    assert copies == [(RUNGS[2:4], 3)]


def test_reselecting_the_row_allows_copying_the_same_run_again(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    window._on_action()
    window._on_action()  # Next
    window._on_action()  # Copy r3..4

    window._select_row(MAIN)

    assert window._copied is False
    assert _action(window) == "Load r3..4"


def test_click_save_part_way_steps_through_what_is_left(monkeypatch, copies) -> None:
    session = object()
    before, after = Path("before/csv"), Path("after/csv")
    same = _changes(dict.fromkeys(NAMES, False))
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {
            before: {**same, "main.csv": _rungs_differ(1, 3, 4)},
            after: {**same, "main.csv": _rungs_differ(3, 4)},
        },
    )
    window._on_action()  # Copy r1, then paste and save in CLICK without "Next"

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=after, note=""))

    assert window._current_idx == MAIN
    assert window._copied is False
    assert _action(window) == "Load r3..4"
    assert "step 1 of 1" in _status(window)


def test_removed_rungs_are_a_step_with_nothing_to_copy(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_removed(2, 3))

    assert window._current_idx == MAIN
    assert _action(window) == "Next →"
    assert _status(window).startswith("Delete rungs 2 to 3 in CLICK\nmain.csv, step 1 of 1\n")
    assert _told(window) == (
        "In CLICK, click the rung number [2]. Then press [Shift]+[↓] until rung [3] is "
        "selected too.\n"
        "To check the selection first, press [Ctrl+C]. ClickNick checks the copy against the "
        "red rungs in the left pane.\n"
        "If the selection does not match, do not delete. The delete may already be done. "
        "If it matches, press [Delete]."
    )
    content = _content(window)
    assert content.now_heading == "In CLICK now: delete the 2 red rungs"
    assert content.after_heading == "After the delete: nothing in place of them"
    assert content.check == "delete"
    assert [
        (rung.number, _one_line(rung)) for rung in content.panes.now if rung.state == "goes"
    ] == [
        (2, "out(Y002)  # Y002"),
        (3, "out(Y003)  # Y003"),
    ]

    window._on_action()

    assert copies == []
    assert window._done == {"main.csv"}


def test_a_delete_below_new_rungs_numbers_its_rungs_as_click_shows_them(
    monkeypatch, copies
) -> None:
    change = compare_rungs(RUNGS, [*_coils("Y005", "Y006"), *RUNGS[:2], RUNGS[3]])
    window = _on_main(monkeypatch, change)
    window._on_action()  # Copy r1..2
    window._on_action()  # Next

    assert _status(window).startswith("Delete rung 5 in CLICK\nmain.csv, step 2 of 2\n")
    assert _told(window) == (
        "In CLICK, click the rung number [5] to select the rung.\n"
        "To check the selection first, press [Ctrl+C]. ClickNick checks the copy against the "
        "red rungs in the left pane.\n"
        "If the selection does not match, do not delete. The delete may already be done. "
        "If it matches, press [Delete]."
    )
    assert (5, "goes", "out(Y003)  # Y003") in _pane(_content(window).panes.now)


def test_a_delete_of_many_rungs_shows_every_rung(monkeypatch, copies) -> None:
    click = _coils(*(f"Y{n:03d}" for n in range(1, 10)))
    window = _on_main(monkeypatch, compare_rungs(click, click[:1]))

    assert [row for row in _pane(_content(window).panes.now) if row[1] == "goes"] == [
        (n, "goes", f"out(Y{n:03d})  # Y{n:03d}") for n in range(2, 10)
    ]


def test_each_step_says_where_its_rungs_go_in_click(monkeypatch, copies) -> None:
    # After Y001, CLICK has three rungs where the proposal has three others
    click = _coils("Y001", "Y007", "Y008", "Y009")
    window = _on_main(monkeypatch, compare_rungs(click, RUNGS))

    assert _action(window) == "Load r2..4"
    assert _status(window).startswith(
        "Replace rungs 2 to 4 in CLICK with 3 new rungs\nmain.csv, step 1 of 1"
    )
    select = (
        "In CLICK, click the rung number [2]. Then press [Shift]+[↓] until rung [4] is "
        "selected too."
    )
    paste = (
        "If the selection does not match, do not paste. The paste may already be in CLICK. "
        "If it matches, press [Ctrl+V] to paste over all 3 rungs."
    )
    assert _told(window) == (
        f"{select}\nTo check the selection first, press [Ctrl+C]. ClickNick checks the copy "
        f"against the red rungs in the left pane.\n{paste}"
    )
    assert _current_line(window) == "Load rungs onto the clipboard first."

    window._on_action()  # Load 3 rungs
    assert copies == [(RUNGS[1:], 2)]
    assert _current_line(window) == paste
    assert _next_enabled(window)

    window._on_action()  # Next: no delete follows
    assert window._done == {"main.csv"}


def test_a_paste_over_one_rung_says_to_click_its_number(monkeypatch, copies) -> None:
    click = [RUNGS[0], *_coils("Y009"), *RUNGS[2:]]
    window = _on_main(monkeypatch, compare_rungs(click, RUNGS))

    assert _status(window).startswith("Replace rung 2 in CLICK\nmain.csv, step 1 of 1")
    paste = "When the selection matches, press [Ctrl+V] to paste over the rung."
    assert _told(window) == (
        "In CLICK, click the rung number [2] to select the rung.\n"
        "To check the selection first, press [Ctrl+C]. ClickNick checks the copy against the "
        "red rungs in the left pane.\n"
        f"{paste}"
    )
    assert not _next_enabled(window)

    window._on_action()  # Copy
    assert _current_line(window) == paste
    assert _next_enabled(window)


def test_new_rungs_go_over_an_empty_rung(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))

    assert _status(window).startswith("Add 1 rung above rung 1 in CLICK\nmain.csv, step 1 of 2")
    check = "To check the selection first, press [Ctrl+C]. ClickNick checks that the copy is one empty rung."
    paste = "When the selection matches, press [Ctrl+V] to paste over the empty rung."
    assert _told(window) == (
        "In CLICK, click the rung number [1] and press [Insert]. Choose Rung and Before Cursor, "
        "set How Many to 1, and click OK. Then click the new empty rung's number, [1].\n"
        f"{check}\n{paste}"
    )

    window._on_action()  # Copy
    assert _current_line(window) == paste
    window._on_action()  # Next

    assert _status(window).startswith("Add 2 rungs after the last rung in CLICK\n")
    assert _told(window) == (
        "In CLICK, click the rung number [2] and press [Insert]. Choose Rung and After Cursor, "
        "set How Many to 1, and click OK. Then click the new empty rung's number, [3].\n"
        f"{check}\n{paste}"
    )


def test_new_rungs_for_a_program_with_no_rungs_need_no_insert() -> None:
    from clicknick.views.review_changes_window import _act_line, _offers_check

    (step,) = compare_rungs([], _coils("Y001")).steps()

    assert not _offers_check(step)
    assert plain(_act_line(step)) == (
        "In CLICK, click the rung number [1] in the program's ladder. Then press [Ctrl+V]."
    )


def _seven_steps() -> ProgramChange:
    proposed = _coils(*(f"Y{n:03d}" for n in range(1, 14)))
    return compare_rungs(proposed[1::2], proposed)  # Every other rung is new: seven steps


def test_program_with_many_steps_is_copied_whole(monkeypatch, copies) -> None:
    change = _seven_steps()
    window = _on_main(monkeypatch, change)
    program = window._programs["main.csv"]
    window._programs["main.csv"] = dataclasses.replace(
        program, rungs=change.after, rung_count=len(change.after)
    )

    assert window._current_step() is None
    assert "would take 7 steps, so it is copied whole" in _status(window)
    assert _button(window, "step_through") is not None
    window._on_action()  # Copy: the folder's whole program
    assert copies[-1] == (change.after, 1)

    few = _on_main(monkeypatch, _rungs_differ(1, 3))
    assert few._current_step() is not None
    assert "copied whole" not in _status(few)
    assert _button(few, "step_through") is None


def test_step_through_keeps_a_program_with_many_steps_rung_by_rung(monkeypatch) -> None:
    window = _on_main(monkeypatch, _seven_steps())

    window._on_step_through()

    assert "main.csv, step 1 of 7" in _status(window)
    assert window._copied_whole_for_steps("main.csv") == 0


def test_skipping_below_six_steps_goes_back_to_stepping(monkeypatch) -> None:
    window = _on_main(monkeypatch, _seven_steps())

    window._toggle("main.csv", 0)

    assert "main.csv, step 1 of 6" not in _status(window)  # Still six: whole
    window._toggle("main.csv", 1)
    assert "main.csv, step 1 of 5" in _status(window)


# ---------------------------------------------------------------------------
# Rungs CLICK holds in a legacy encoding
# ---------------------------------------------------------------------------


def _legacy(rung: int | None, file: str = "main.csv") -> LegacyEncoding:
    detail = "it is stored as 16-bit and CLICK runs it as 4464."
    return LegacyEncoding(file, "Main Program", rung, "Math", "H70000", detail)


def test_a_click_save_that_makes_a_program_whole_starts_its_copy_over(monkeypatch, copies) -> None:
    session, first, second = object(), Path("workspace/csv1"), Path("workspace/csv2")
    base = _changes(dict.fromkeys(NAMES, False))
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=first, note=""),
        {
            first: {**base, "main.csv": _rungs_differ(1, 3)},
            second: {**base, "main.csv": _seven_steps()},
        },
    )
    window._on_action()  # Copy step 1 of 2
    assert window._copied

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=second, note=""))

    assert not window._copied  # What was copied was step 1, not the whole program
    assert _action(window) == "Load"
    # The save does not hold step 1, and the user may paste it after the save
    assert "so it copies main.csv whole" in _status(window)


def test_rungs_asked_for_by_number_are_stepped_through(monkeypatch) -> None:
    window = _on_main(monkeypatch, _seven_steps())
    window._selection = {"main.csv": list(range(1, 14))}

    window._carry_choices()

    assert window._copied_whole_for_steps("main.csv") == 0
    assert len(window._steps("main.csv")) == 7


def test_a_whole_paste_counts_the_rungs_skipping_keeps(monkeypatch) -> None:
    proposed = _coils(*(f"Y{n:03d}" for n in range(1, 14)))
    extra = _coils(*(f"C{n}" for n in range(1, 96)))
    change = compare_rungs([*proposed[1::2], *extra], proposed)
    window = _on_main(monkeypatch, change)
    assert window._copied_whole_for_steps("main.csv") == 7

    window._toggle("main.csv", len(change.differences) - 1)  # CLICK keeps its 95 extra rungs

    assert window._copied_whole_for_steps("main.csv") == 0


@pytest.mark.parametrize("why", ["slow paste", "old encoding"])
def test_many_steps_stay_rung_by_rung(monkeypatch, why: str) -> None:
    change = _seven_steps()
    if why == "old encoding":
        change = dataclasses.replace(change, legacy=(_legacy(2),))
    if why == "slow paste":
        # Seven new rungs among 100, which CLICK pastes slowly
        proposed = _coils(*(f"Y{n:03d}" for n in range(1, 14)))
        rest = _coils(*(f"C{n}" for n in range(1, 88)))
        change = compare_rungs([*proposed[1::2], *rest], [*proposed, *rest])
    window = _on_main(monkeypatch, change)
    if why == "slow paste":
        program = window._programs["main.csv"]
        window._programs["main.csv"] = dataclasses.replace(
            program, rungs=change.after, rung_count=len(change.after)
        )
        assert len(change.after) == 100
        assert len(change.steps()) == 7

    assert window._copied_whole_for_steps("main.csv") == 0


def test_unreadable_program_is_not_copied(monkeypatch, copies) -> None:
    window = _bare_window(["main.csv"])
    window._programs["main.csv"] = ProposedProgram(
        "main.csv", Path("main.csv"), None, 0, error="bad row 3"
    )

    assert window._copy_rungs(0, None) is False

    assert copies == []
    assert window._copied is False
    assert "bad row 3" in _status(window)


# ---------------------------------------------------------------------------
# The Note column and the diff pane
# ---------------------------------------------------------------------------


def test_note_column_says_how_each_program_differs(monkeypatch) -> None:
    csv_dir = Path("workspace/csv")
    window = _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=csv_dir, note=""),
        {
            csv_dir: {
                "subroutines/a.csv": ProgramChange(),
                "subroutines/b.csv": _rungs_differ(1, 2, 3, 4),
                "main.csv": compare_rungs(_coils("Y003", "Y009"), _coils("Y001", "Y002", "Y003")),
            }
        },
        missing=frozenset({"subroutines/b.csv"}),
        only_in_click={"subroutines/old.csv": _rungs_removed(1, 2, 3)},
    )

    cards = _cards(window)

    assert cards["subroutines/a.csv"].detail.endswith(" · Up to date")
    assert cards["subroutines/b.csv"].detail.endswith(" · New")
    assert cards["main.csv"].detail.endswith(" · 2 changed, 1 removed")
    assert cards["subroutines/old.csv"].detail == "4 rungs · Only in CLICK"
    assert cards["subroutines/old.csv"].comment == (
        "Not in this folder: delete it in CLICK, or keep it"
    )
    assert window._click_label("not compared.csv") == ""
    # Only the file that is up to date goes in the list's Up to date group
    assert {name for name, card in cards.items() if card.up_to_date} == {"subroutines/a.csv"}


def test_a_file_moves_into_the_up_to_date_group_when_click_saves_it(monkeypatch) -> None:
    session = object()
    before, after = Path("before/csv"), Path("after/csv")
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {
            before: _changes(
                {"subroutines/a.csv": True, "subroutines/b.csv": True, "main.csv": True}
            ),
            after: _changes(
                {"subroutines/a.csv": False, "subroutines/b.csv": True, "main.csv": True}
            ),
        },
    )
    assert not any(card.up_to_date for card in _cards(window).values())

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=after, note=""))

    cards = _cards(window)
    assert [name for name, card in cards.items() if card.up_to_date] == ["subroutines/a.csv"]
    # The list still gets every file, in the order of the rows
    assert list(cards) == NAMES
    assert window._items[window._current_idx][0] == "subroutines/b.csv"


@pytest.mark.parametrize(("unsynced", "up_to_date"), [(None, False), (0, True), (2, False)])
def test_the_tags_card_is_up_to_date_only_when_synced(unsynced, up_to_date) -> None:
    window = _bare_window(NAMES)
    window._tags_unsynced = unsynced

    assert window._up_to_date(review_changes_window._TAGS_NAME) is up_to_date


def test_a_card_shows_the_programs_own_description(monkeypatch) -> None:
    """The comment at the top of a program's CSV shows under the grey line."""
    csv_dir = Path("workspace/csv")
    window = _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=csv_dir, note=""),
        {csv_dir: {"main.csv": _rungs_differ(2), "subroutines/a.csv": ProgramChange()}},
        missing=frozenset({"subroutines/b.csv"}),
    )
    window._items = [
        (name, path, rungs, "Fills the tank" if name == "main.csv" else description)
        for name, path, rungs, description in window._items
    ]

    window._populate_list()

    cards = _cards(window)
    assert cards["main.csv"].detail.endswith(" · 1 changed")
    assert cards["main.csv"].comment == "Fills the tank"
    assert cards["subroutines/a.csv"].detail.endswith(" · Up to date")
    assert cards["subroutines/a.csv"].comment == ""


@pytest.mark.parametrize(
    ("change", "label"),
    [
        (_rungs_differ(2), "1 changed"),
        (_rungs_differ(2, 3), "2 changed"),
        (_rungs_removed(1), "1 removed"),
    ],
)
def test_note_column_counts_rungs(monkeypatch, change: ProgramChange, label: str) -> None:
    window = _on_main(monkeypatch, change)

    assert window._click_label("main.csv") == label


def test_panes_mark_the_changed_coil(monkeypatch) -> None:
    window = _on_main(monkeypatch, compare_rungs(_coils("Y001"), _coils("Y009")))

    (now,), (after,) = _content(window).panes.now, _content(window).panes.after
    assert (now.number, now.state, now.text) == (1, "goes", "# Y001\nout(Y001)")
    assert (after.number, after.state, after.text) == (1, "new", "# Y009\nout(Y009)")
    # The coil changed, and so did the comment that names it
    assert now.marks == CellMarks("goes", frozenset(), frozenset({0}), comment=True)
    assert after.marks == CellMarks("new", frozenset(), frozenset({0}), comment=True)


def test_panes_show_the_rungs_around_the_new_one(monkeypatch) -> None:
    change = compare_rungs(_coils("Y001", "Y002"), _coils("Y001", "Y005", "Y002"))
    window = _on_main(monkeypatch, change)

    content = _content(window)
    assert content.note == (
        "pyrung could not show this program as text. Each rung is listed by its instructions."
    )
    assert content.now_heading == "In CLICK now: the new rungs go in here"
    assert content.after_heading == "After the paste: 1 new rung"
    assert [row for row in _pane(content.panes.now) if row[0] is not None] == [
        (1, "same", "out(Y001)  # Y001"),
        (2, "same", "out(Y002)  # Y002"),
    ]
    # The second pane shows the same unchanged rungs, numbered as after the paste
    assert _pane(content.panes.after) == [
        (1, "same", "out(Y001)  # Y001"),
        (2, "new", "out(Y005)  # Y005"),
        (3, "same", "out(Y002)  # Y002"),
    ]
    assert content.check == "paste"


def test_the_heading_says_to_select_the_red_rungs_and_numbers_them_as_click_does(
    monkeypatch, copies
) -> None:
    """CLICK's rungs move down when the first step adds a rung above them."""
    click = _coils("Y001", "Y007", "Y008")
    window = _on_main(monkeypatch, compare_rungs(click, _coils("Y005", "Y001", "Y009")))
    window._on_difference_key(1)  # Look at the second step before the first is done

    content = _content(window)
    assert content.now_heading == "In CLICK when you reach this step: select the 2 red rungs"
    assert content.after_heading == "After the paste: 1 new rung in place of them"
    assert content.check == ""
    assert [row[0] for row in _pane(content.panes.now) if row[1] == "goes"] == [3, 4]

    window._on_difference_key(-1)
    window._on_action()  # Copy
    window._on_action()  # Next
    content = _content(window)
    assert content.now_heading == "In CLICK now: select the 2 red rungs"
    assert content.check == "paste"
    assert [row[0] for row in _pane(content.panes.now) if row[1] == "goes"] == [3, 4]
    assert _pane(content.panes.after) == [
        (2, "same", "out(Y001)  # Y001"),
        (3, "new", "out(Y009)  # Y009"),
    ]


def _card(window) -> StepCard:
    """Return the card that the window shows."""
    return window._card_view.show.call_args.args[0]


def test_a_look_at_another_step_shows_no_copy_and_no_next(monkeypatch, copies) -> None:
    """Copy and Next are about the current step. They never stand beside another step's rungs."""
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    window._on_action()  # Copy r1: the row stays current while the user looks around

    window._go_to_difference(1)

    assert _card(window).title == "Later: Add 2 rungs after the last rung in CLICK"
    assert _card(window).where == "main.csv, step 2 of 2"
    assert [line.command for line in _card(window).lines] == ["go"]
    assert _content(window).check == ""

    window._on_go_to_step()

    assert _card(window).title == "Add 1 rung above rung 1 in CLICK"
    assert _content(window).check == "paste"
    assert window._copied


def test_a_look_at_a_skipped_difference_says_so(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    _keep_other_side(window)  # Skip r1: the step for r3..4 is current
    window._go_to_difference(1)
    window._go_to_difference(-1)

    assert _card(window).title == "Skipped: difference 1 of main.csv"
    assert "The new rungs are not added. To paste it, choose Use change above the right pane." in (
        _card(window).text
    )
    assert _content(window).after_heading == "Skipped: these rungs are not pasted"


def _ending(*outs: str, last: End | Return | None = None) -> list[Rung]:
    """Return coils, with *last* alone on the last rung."""
    rungs = _coils(*outs)
    return rungs if last is None else [*rungs, dataclasses.replace(rungs[0], instructions=[last])]


@pytest.mark.parametrize(("last", "a_word"), [(End(), "an End"), (Return(), "a Return")])
def test_a_paste_over_an_end_or_return_that_it_lacks_warns(
    monkeypatch, copies, last, a_word: str
) -> None:
    click = _ending("Y001", "Y002", last=last)
    window = _on_main(monkeypatch, compare_rungs(click, _coils("Y001", "Y009")))

    assert _action(window) == "Load r2"
    assert (
        f"CLICK's rung 3 has {a_word} instruction without a condition. The paste has "
        "none, so it removes it. Check that you want to remove it before you paste."
    ) in _notes(window)


def test_a_paste_that_brings_the_end_back_warns_about_nothing(monkeypatch, copies) -> None:
    click = _ending("Y001", "Y002", last=End())
    window = _on_main(monkeypatch, compare_rungs(click, [*_coils("Y001"), click[2]]))

    assert "End" not in _status(window)


def test_a_delete_of_a_return_warns(monkeypatch, copies) -> None:
    click = _ending("Y001", "Y002", last=Return())
    window = _on_main(monkeypatch, compare_rungs(click, _coils("Y001", "Y002")))

    assert _action(window) == "Next →"
    assert _notes(window)[0] == (
        "CLICK's rung 3 has a Return instruction without a condition. The delete removes it. "
        "Check that you want to remove it before you delete."
    )


def test_a_whole_copy_that_lacks_clicks_end_warns(monkeypatch, copies) -> None:
    click = _ending("Y001", "Y002", "Y007", last=End())
    window = _on_main(monkeypatch, compare_rungs(click, RUNGS))
    _switch_copy(window, whole=True)

    assert _notes(window)[0] == (
        "CLICK's rung 4 has an End instruction without a condition. The paste has none, so it "
        "removes it. Check that you want to remove it before you paste."
    )


def test_a_paste_that_changes_comment_spacing_says_on_which_rung(monkeypatch, copies) -> None:
    old = dataclasses.replace(RUNGS[0], comment="Start the Motor\n\n")
    new = dataclasses.replace(RUNGS[0], comment="Start the Motor")
    window = _on_main(monkeypatch, compare_rungs([RUNGS[1], old], [RUNGS[1], new]))
    note = "The paste changes the spacing of the comment on rung 2."
    assert note in _notes(window)

    _switch_copy(window, whole=True)
    assert note in _notes(window)


@pytest.mark.parametrize("where", ["later", "skipped", "done", "stepped", "pasted over"])
def test_the_old_encoding_note_shows_for_a_row_that_the_user_looks_at(
    monkeypatch, copies, where: str
) -> None:
    click = _coils("Y001", "Y002", "Y003")
    folder = _coils("Y008", "Y002", "Y009")
    window = _on_main(monkeypatch, compare_rungs(click, folder, [_legacy(3)]))
    note = "CLICK's copy of rung 3 has an old encoding. Paste it again."
    if where in ("later", "skipped"):
        window._view_block = 1
    if where == "skipped":
        window._toggle("main.csv", 1)
        window._view_name, window._view_block = "main.csv", 1
    if where == "done":
        window._done.add("main.csv")
        window._view_block = 1
    if where == "pasted over":
        window._pasted["main.csv"] = frozenset({window._changes["main.csv"].differences[1]})
        window._view_block = 0

    shown = note in window._card().text
    assert shown == (where != "pasted over")


def test_the_comment_spacing_note_shows_for_a_row_that_the_user_looks_at(
    monkeypatch, copies
) -> None:
    old = dataclasses.replace(RUNGS[0], comment="Start the Motor\n\n")
    new = dataclasses.replace(RUNGS[0], comment="Start the Motor")
    click = [*_coils("Y007"), RUNGS[1], old]
    folder = [*_coils("Y008"), RUNGS[1], new]
    window = _on_main(monkeypatch, compare_rungs(click, folder))
    note = "spacing of the comment on rung 3."
    assert note not in "\n".join(_notes(window))
    window._view_block = 1

    assert window._card() != window._step_card()
    assert note in window._card().text

    window._unplaced.add("main.csv")
    assert note in _status(window)


def test_pane_explains_rows_with_nothing_to_show(monkeypatch) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1))
    window._programs["subroutines/b.csv"] = ProposedProgram(
        "subroutines/b.csv", Path("b.csv"), None, 0, error="bad row 3"
    )
    del window._changes["subroutines/b.csv"]

    def _shown(name: str) -> str:
        window._view_name = name
        content = window._describe_view()
        assert content.panes == RungPanes()
        return content.note

    assert _shown("subroutines/a.csv") == "subroutines/a.csv matches CLICK's last save."
    assert _shown("subroutines/b.csv") == (
        "subroutines/b.csv could not be read: bad row 3\n"
        "It is left out. CLICK keeps what it has of it."
    )
    window._nickname_rows = {}
    assert "Connect to the CLICK project" in _shown("nicknames.csv")

    window._changes = {}
    window._saved_program = SavedProgram(note="Connect to CLICK to see which programs changed")
    assert _shown("main.csv") == "Connect to CLICK to see which programs changed"


_PYRUNG_REFUSES = "nicknames.csv line 2: Data Type 'INT' is not the type of Y001 (BIT)"


def test_pane_says_why_pyrung_could_not_convert_the_folder(monkeypatch) -> None:
    window = _on_main(monkeypatch, compare_rungs(_coils("Y001"), _coils("Y009")))
    window._after_sources = BundleSources(error=_PYRUNG_REFUSES)
    window._view_name = "main.csv"

    content = window._describe_view()

    assert content.note == (
        "pyrung could not convert the rungs from bundle, so they are listed by their "
        f"instructions. The error was: {_PYRUNG_REFUSES}"
    )
    assert content.panes.now and content.panes.after


def _only_in_click_window(monkeypatch, *, saved_after: bool = False):
    """Return a window where main.csv and the subroutines differ and CLICK has subroutines/old.csv.

    With *saved_after*, a CLICK save (generation 2) makes the folder's programs match.
    """
    session, before, after = object(), Path("before/csv"), Path("after/csv")
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {
            before: _changes(dict.fromkeys(NAMES, True)),
            after: _changes(dict.fromkeys(NAMES, False)),
        },
        only_in_click={"subroutines/old.csv": compare_rungs(_coils("Y009"), [])},
    )
    window.saved_after = SavedProgram(session, generation=2, save_count=1, csv_dir=after, note="")
    return window


OLD = len(NAMES)  # The row of subroutines/old.csv, after the folder's own


def test_a_program_only_in_click_is_not_blamed_on_the_folder_pyrung_refused(monkeypatch) -> None:
    """The program has no rungs in the folder, so pyrung's failure there says nothing about it."""
    window = _only_in_click_window(monkeypatch)
    window._before_sources = BundleSources({"subroutines/old.csv": "old source\n"})
    window._after_sources = BundleSources(error=_PYRUNG_REFUSES)
    window._view_name = "subroutines/old.csv"

    content = window._describe_view()

    assert content.note == ""
    assert content.panes.now


def test_clicking_a_program_only_in_click_makes_its_deletion_the_step(monkeypatch) -> None:
    window = _only_in_click_window(monkeypatch)
    window._files.selected = OLD

    window._on_file_select(OLD)

    assert window._current_idx == OLD
    content = _content(window)
    assert content.now_heading == "In CLICK now: these rungs go away with the program"
    assert _pane(content.panes.now) == [(1, "goes", "out(Y009)  # Y009")]
    assert content.check == "delete"
    assert _action(window) == "Next →"
    window._panes.show_keep.assert_called_with(True, enabled=True)

    window._on_action()  # Next: deleted

    assert "subroutines/old.csv" in window._done


# How Review Changes says to delete subroutines/old.csv in CLICK
_DELETE_OLD = (
    "make sure that the main program no longer calls subroutine old. After that, right-click "
    "subroutine old in the list of programs and click Delete."
)
_OLD_TITLE = (
    "Delete subroutine old in CLICK\nsubroutines/old.csv is in CLICK but not in this folder\n"
)
_KEEP_OLD = "To keep the program, choose Keep as is above the left pane."


def _assert_deletes_old(window, lead: str = "In CLICK, ") -> None:
    assert _status(window).startswith(_OLD_TITLE)
    assert _told(window) == f"{lead}{_DELETE_OLD}"
    assert _notes(window) == (_KEEP_OLD,)
    assert _next_enabled(window)


def _assert_waits_for_main(window) -> None:
    assert _status(window).startswith(_OLD_TITLE)
    assert _current_line(window) == (
        "Do the steps of main.csv first. Then come back to delete subroutine old."
    )
    assert _notes(window) == (_KEEP_OLD,)
    assert not _next_enabled(window)


def _assert_asks_first(window) -> None:
    assert _status(window).startswith(_OLD_TITLE)
    assert _current_line(window) == (
        "ClickNick could not read CLICK's comment on rung 2. "
        'Click "Delete program…" before you delete anything in CLICK.'
    )
    assert _notes(window) == (_KEEP_OLD,)
    assert _told(window) == ""  # How to delete it comes after the OK
    assert not _next_enabled(window)


def test_the_step_that_deletes_a_subroutine_says_how(monkeypatch) -> None:
    """main.csv matches CLICK, so the step goes straight to the delete."""
    window = _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=Path("before/csv"), note=""),
        {Path("before/csv"): _changes(dict.fromkeys(NAMES, False))},
        only_in_click={"subroutines/old.csv": compare_rungs(_coils("Y009"), [])},
    )

    window._select_row(OLD)

    _assert_deletes_old(window)


def test_a_subroutine_picked_before_main_says_to_do_main_first(monkeypatch, copies) -> None:
    """The user clicks the row while main.csv still has steps to do."""
    window = _only_in_click_window(monkeypatch)

    window._select_row(OLD)

    _assert_deletes_old(window, "Do the steps of main.csv first. Then, in CLICK, ")

    window._select_row(MAIN)
    window._on_action()  # Copy
    window._on_action()  # Next: main.csv is done, and the delete comes next

    assert len(copies) == 1
    assert window._current_idx == OLD
    _assert_deletes_old(window)


def _skip_main(window) -> None:
    window._skipped["main.csv"] = frozenset(window._changes["main.csv"].differences)


def _leave_out_main(window) -> None:
    window._programs["main.csv"] = ProposedProgram("main.csv", Path("main.csv"), None, 0)


@pytest.mark.parametrize("main_state", [_skip_main, _leave_out_main])
def test_a_main_with_nothing_to_paste_does_not_hold_up_the_delete(monkeypatch, main_state) -> None:
    """main.csv differs, but every difference is skipped or its CSV could not be read."""
    window = _only_in_click_window(monkeypatch)
    main_state(window)
    assert not window._needs_paste("main.csv")

    window._select_row(OLD)

    _assert_deletes_old(window)


def test_a_main_file_named_in_capitals_is_main(monkeypatch) -> None:
    """load_bundle keeps the name Main.csv, and compare_bundle compares it as main."""
    names = ["subroutines/a.csv", "Main.csv"]
    csv_dir = Path("before/csv")
    window = _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=csv_dir, note=""),
        {csv_dir: _changes(dict.fromkeys(names, True))},
        only_in_click={"subroutines/old.csv": compare_rungs(_coils("Y009"), [])},
        folder_names=names,
    )

    window._select_row(len(names))

    _assert_deletes_old(window, "Do the steps of Main.csv first. Then, in CLICK, ")


def test_a_subroutine_with_an_unread_comment_picked_before_main_waits_for_main(
    monkeypatch, ask, copies
) -> None:
    """The question before the delete waits until main.csv is done.

    A click on main's row forgets an OK, so an OK given sooner would be asked for again.
    """
    window = _only_in_click_window(monkeypatch)
    window._only_in_click["subroutines/old.csv"] = _unread(
        compare_rungs(_coils("Y009", "Y010"), []), before=(2,)
    )

    window._select_row(OLD)

    _assert_waits_for_main(window)
    assert (_button(window, "action").enabled, _action(window)) == (False, "Delete program…")
    window._on_action()
    ask.assert_not_called()

    window._select_row(MAIN)
    window._on_action()  # Copy
    window._on_action()  # Next: main.csv is done, and the delete comes next

    assert len(copies) == 1
    assert window._current_idx == OLD
    _assert_asks_first(window)
    assert (_button(window, "action").enabled, _action(window)) == (True, "Delete program…")

    ask.return_value = True
    window._on_action()  # Delete program…, then OK

    assert ask.call_args.args[1].endswith(
        "Click OK. In CLICK, make sure that the main program no longer calls subroutine old. "
        "After that, right-click subroutine old in the list of programs and click Delete. Then "
        "click Next."
    )
    _assert_deletes_old(window)
    assert _action(window) == "Next →"


_BEFORE, _AFTER = Path("before/csv"), Path("after/csv")
_MAIN_DIFFERS = {"subroutines/a.csv": False, "subroutines/b.csv": False, "main.csv": True}


def _main_then_old_window(monkeypatch, old: ProgramChange, main_after: bool):
    """Return a window where only main.csv differs and CLICK also has subroutines/old.csv.

    In the save that ``_click_saves`` makes, main.csv still differs if *main_after* is True.
    """
    window = _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=_BEFORE, note=""),
        {
            _BEFORE: _changes(_MAIN_DIFFERS),
            _AFTER: _changes({**_MAIN_DIFFERS, "main.csv": main_after}),
        },
        only_in_click={"subroutines/old.csv": old},
    )
    return window


def _click_saves(window) -> None:
    session = window.current.session
    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=_AFTER, note=""))


def _old_with_unread_comment() -> ProgramChange:
    return _unread(compare_rungs(_coils("Y009", "Y010"), []), before=(2,))


def test_a_save_that_shows_main_still_differs_makes_the_delete_wait_again(
    monkeypatch, copies
) -> None:
    window = _main_then_old_window(monkeypatch, _old_with_unread_comment(), main_after=True)
    window._on_action()  # Copy main.csv
    window._on_action()  # Next: main.csv is done, and the delete comes next
    assert window._current_idx == OLD
    _assert_asks_first(window)

    _click_saves(window)  # CLICK saved without main's paste

    assert window._current_idx == OLD
    _assert_waits_for_main(window)
    assert (_button(window, "action").enabled, _action(window)) == (False, "Delete program…")


def test_a_save_that_shows_main_matches_lets_the_delete_go_on(monkeypatch) -> None:
    window = _main_then_old_window(monkeypatch, _old_with_unread_comment(), main_after=False)
    window._select_row(OLD)
    _assert_waits_for_main(window)

    _click_saves(window)  # CLICK saved with main's paste

    assert window._current_idx == OLD
    _assert_asks_first(window)
    assert (_button(window, "action").enabled, _action(window)) == (True, "Delete program…")


def test_a_save_that_shows_main_matches_drops_do_main_first(monkeypatch) -> None:
    window = _main_then_old_window(monkeypatch, compare_rungs(_coils("Y009"), []), main_after=False)
    window._select_row(OLD)
    _assert_deletes_old(window, "Do the steps of main.csv first. Then, in CLICK, ")

    _click_saves(window)

    _assert_deletes_old(window)
    assert (_button(window, "action").enabled, _action(window)) == (True, "Next →")


def test_a_save_keeps_a_message_that_is_not_the_step(monkeypatch) -> None:
    window = _main_then_old_window(monkeypatch, compare_rungs(_coils("Y009"), []), main_after=False)
    window._select_row(OLD)
    window._say("Could not bring CLICK to the front. Try again")

    _click_saves(window)

    assert _message(window) == "Could not bring CLICK to the front. Try again"
    assert (_button(window, "action").enabled, _action(window)) == (True, "Next →")


def test_a_program_only_in_click_can_be_copied_only_while_it_is_deleted(monkeypatch) -> None:
    window = _only_in_click_window(monkeypatch)
    window._view_name = "subroutines/old.csv"
    assert window._copy_state("subroutines/old.csv", 0) == "differs"

    _keep_other_side(window)  # Keep the program in CLICK

    assert window._copy_state("subroutines/old.csv", 0) is None


def test_a_program_kept_in_click_does_not_hold_the_window_open(monkeypatch) -> None:
    window = _only_in_click_window(monkeypatch)
    window._view_name = "subroutines/old.csv"
    assert window._needs_paste("subroutines/old.csv")

    _keep_other_side(window)  # Keep the program in CLICK

    assert not window._needs_paste("subroutines/old.csv")
    assert window._click_label("subroutines/old.csv") == "Only in CLICK, kept"
    _change(window, window.saved_after)
    window.destroy.assert_called_once_with()


def test_a_deletion_click_saved_without_is_to_do_again(monkeypatch) -> None:
    window = _only_in_click_window(monkeypatch)
    window._select_row(OLD)
    window._on_action()  # Next, though it was not deleted
    assert "subroutines/old.csv" in window._done

    _change(window, window.saved_after)

    window.destroy.assert_not_called()  # CLICK still has it
    assert "subroutines/old.csv" not in window._done
    assert window._items[window._current_idx][0] == "subroutines/old.csv"


@pytest.mark.parametrize("deleted", ["subroutines/old.csv", "subroutines/older.csv"])
def test_a_click_save_that_deletes_the_current_row_moves_on(monkeypatch, deleted) -> None:
    session, before, after = object(), Path("before/csv"), Path("after/csv")
    olds = {
        "subroutines/old.csv": compare_rungs(_coils("Y009"), []),
        "subroutines/older.csv": compare_rungs(_coils("Y008"), []),
    }
    left = {name: change for name, change in olds.items() if name != deleted}
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {before: _changes(dict.fromkeys(NAMES, True)), after: _changes(dict.fromkeys(NAMES, True))},
        only_in_click_by_dir={before: olds, after: left},
    )
    window._select_row(next(i for i, (name, *_) in enumerate(window._items) if name == deleted))

    # Deleted in CLICK and saved, before "Next"; the folder's programs are still to do
    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=after, note=""))

    window.destroy.assert_not_called()
    assert deleted not in [name for name, *_ in window._items]
    assert window._items[window._current_idx][0] in NAMES  # On to the folder's programs
    assert Path(deleted).stem not in _status(window)


def test_a_reload_keeps_a_deletion_marked_done(monkeypatch) -> None:
    window = _only_in_click_window(monkeypatch)
    window._select_row(OLD)
    window._on_action()  # Next: deleted
    window._scan_folder = lambda: None  # The folder is read again, as it was

    window._start(keep_done=True)

    assert "subroutines/old.csv" in window._done
    assert not window._needs_paste("subroutines/old.csv")


# ---------------------------------------------------------------------------
# Where the proposal comes from
# ---------------------------------------------------------------------------

SISTER = ProposalSource.other_click("sister")


def test_the_title_says_where_the_changes_come_from() -> None:
    assert ProposalSource.of(Path("plcs/sister"), None).title == "Review Changes — from sister"
    assert (
        ProposalSource.of(Path("ws/csv_output"), Path("ws/src/plc")).title
        == "Review Changes — from workspace"
    )


def test_another_plcs_programs_only_in_click_start_out_kept(monkeypatch) -> None:
    window = _only_in_click_window(monkeypatch)
    window._source = SISTER

    assert window._kept("subroutines/old.csv")
    assert window._click_label("subroutines/old.csv") == "Only in CLICK, kept"
    window._view_name = "subroutines/old.csv"
    _keep_other_side(window)  # Delete the program in CLICK
    assert window._needs_paste("subroutines/old.csv")

    _keep_other_side(window)  # Keep it again
    _change(window, window.saved_after)
    window.destroy.assert_called_once_with()  # Kept: nothing holds the window open


def test_another_plcs_nicknames_start_out_skipped() -> None:
    window = _bare_window()
    window._source = SISTER

    window._forget_choices()

    assert window._nicknames_skipped


def test_a_folder_shown_as_the_workspace_keeps_what_is_in_click(tmp_path: Path) -> None:
    window = _folder_window(tmp_path)
    window._start()
    window._flipped_in_click.add("subroutines/old.csv")
    window._nicknames_skipped = True
    key = DifferenceKey((), ())
    window._skipped = {"main.csv": frozenset({key})}
    window._pasted = {"main.csv": frozenset({key})}
    window._step_through = {"main.csv"}

    source_dir = tmp_path / "src" / "plc"
    window.reload(ProposalSource.of(window._folder, source_dir), source_dir=source_dir)

    assert window._source == ProposalSource(WORKSPACE_SOURCE)
    window.title.assert_called_with("Review Changes — from workspace")
    # The source's defaults start over...
    assert window._flipped_in_click == set()
    assert not window._nicknames_skipped
    # ...and what was chosen and pasted of the programs stays
    assert window._skipped == {"main.csv": frozenset({key})}
    assert window._pasted == {"main.csv": frozenset({key})}
    assert window._step_through == {"main.csv"}


def test_a_deletion_marked_done_stays_one_under_another_plcs_defaults(monkeypatch) -> None:
    window = _only_in_click_window(monkeypatch)
    window._select_row(OLD)
    window._on_action()  # Next: deleted
    window._scan_folder = lambda: None

    window.reload(SISTER)

    assert not window._kept("subroutines/old.csv")
    assert "subroutines/old.csv" in window._done


def test_another_plcs_window_says_what_click_keeps_when_done(monkeypatch) -> None:
    window = _only_in_click_window(monkeypatch)
    window._source = SISTER

    window._all_done()

    assert "CLICK keeps 1 program that this folder does not have" in _status(window)
    assert "Every change has been made in CLICK" not in _status(window)  # Nothing deleted


def test_a_copy_of_another_click_window_can_be_taken_again(monkeypatch) -> None:
    window = _only_in_click_window(monkeypatch)
    window._scan_folder = lambda: None
    refresh = Mock()

    window.reload(SISTER, refresh_source=refresh)

    window.title.assert_called_with("Review Changes — from sister")
    window._refresh_btn.configure.assert_called_with(text="↻ Refresh from sister")
    window._refresh_btn.grid.assert_called()
    window._on_refresh_source()
    refresh.assert_called_once_with()

    window.reload(SISTER)  # Shown again, as a folder that is not a copy

    window._refresh_btn.grid_forget.assert_called()


class _Database:
    """CLICK's database as an AddressStore data source."""

    supports_used_field = True
    stored_row = staticmethod(mdb_operations.stored_row)
    is_database = True
    is_read_only = False
    file_path = "SC_.mdb"

    def load_all_addresses(self) -> dict[int, AddressRow]:
        return {get_addr_key("X", 1): AddressRow("X", 1, nickname="Start")}

    def save_changes(self, rows: list[AddressRow], changed_fields) -> int:
        return len(rows)


def _project_store() -> AddressStore:
    """Return a store on CLICK's database, which names X001 Start and nothing else."""
    store = AddressStore(_Database())
    store.load_initial_data()
    return store


def _nicknames_window(tmp_path: Path, store: AddressStore | None):
    """Return a window on a folder whose nicknames.csv renames X001 to Start_PB.

    The same file names X003 Jog.
    """
    window = _folder_window(tmp_path)
    CsvDataSource(str(window._folder / "nicknames.csv")).write_rows(
        [AddressRow("X", 1, nickname="Start_PB"), AddressRow("X", 3, nickname="Jog")]
    )
    window._get_project_store = lambda: store
    window.winfo_exists = lambda: True
    window.after = Mock()
    return window


def _label(window, name: str = "nicknames.csv") -> str:
    return _cards(window)[name].detail


def test_plain_folder_starts_with_its_nicknames(tmp_path: Path) -> None:
    window = _nicknames_window(tmp_path, _project_store())

    window._start()

    assert [name for name, *_ in window._items] == ["nicknames.csv", "main.csv"]
    assert window._items[1][2] == 2
    assert _action(window) == "Stage nicknames"
    assert _label(window) == "1 new, 1 renamed"
    assert "Sync before pasting" in _status(window)


def test_the_after_pane_shows_the_nicknames_that_the_paste_leaves(tmp_path: Path) -> None:
    store = _project_store()
    with store.edit_session("Name X002") as session:
        session.set_field(get_addr_key("X", 2), "nickname", "Stop")
    store.save_all_changes()  # A Sync: CLICK's database names X002, and CLICK has not saved
    window = _nicknames_window(tmp_path, store)
    window._start()

    # The folder renames X001 and names X003. CLICK's database names the rest.
    assert window._nicknames() == {"X001": "Start", "X002": "Stop"}
    assert window._after_nicknames() == {"X001": "Start_PB", "X002": "Stop", "X003": "Jog"}

    # Skipped nicknames leave CLICK's in place
    window._nicknames_skipped = True
    assert window._after_nicknames() == {"X001": "Start", "X002": "Stop"}


def test_the_workspace_panes_name_synced_tags_and_the_tags_left_to_sync(tmp_path: Path) -> None:
    store = _project_store()
    source_dir = tmp_path / "src" / "plc"
    source_dir.mkdir(parents=True)
    window = _folder_window(tmp_path, source_dir)
    window._get_project_store = lambda: store
    window._saved_program = SavedProgram(csv_dir=tmp_path / "csv")  # Its nicknames.csv is gone
    with store.edit_session("Name X002") as session:
        session.set_field(get_addr_key("X", 2), "nickname", "Stop")
    store.save_all_changes()
    with store.edit_session("Rename X001") as session:
        session.set_field(get_addr_key("X", 1), "nickname", "Start_PB")

    # The first pane names what the Sync wrote, and the second adds the Tags left to Sync
    assert window._nicknames() == {"X001": "Start", "X002": "Stop"}
    assert window._after_nicknames() == {"X001": "Start_PB", "X002": "Stop"}


def test_the_panes_name_the_addresses_from_the_file_without_a_store(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(f"{MODULE}.click_nicknames", lambda _dir: {"X001": "Saved"})
    for source_dir in (None, tmp_path / "src" / "plc"):
        window = _folder_window(tmp_path, source_dir)
        window._saved_program = SavedProgram(csv_dir=tmp_path / "csv")

        assert window._nicknames() == {"X001": "Saved"}
        assert window._after_nicknames() == {"X001": "Saved"}


def test_a_change_in_the_store_draws_the_panes_again(tmp_path: Path) -> None:
    store = _project_store()
    window = _nicknames_window(tmp_path, store)
    assert window._nicknames() == {"X001": "Start"}
    window._names_timer.reset_mock()

    with store.edit_session("Rename X001") as session:
        session.set_field(get_addr_key("X", 1), "nickname", "Go")
    store.save_all_changes()

    window._names_timer.start.assert_called()
    assert window._nicknames() == {"X001": "Go"}
    window._view_name = "main.csv"
    window._describe_view = Mock(return_value=PanesContent("now"))
    window._panes.content = PanesContent()
    window._redraw_nicknames()
    window._panes.show.assert_called_once_with(PanesContent("now"), keep_scroll=True)

    # Drawn already, so the next change that leaves the panes as they are draws nothing
    window._panes.content = PanesContent("now")
    window._redraw_nicknames()
    window._panes.show.assert_called_once()


def test_the_window_stops_observing_a_replaced_store(tmp_path: Path) -> None:
    old, new = _project_store(), _project_store()
    window = _nicknames_window(tmp_path, old)
    window._nicknames()
    window._get_project_store = lambda: new

    window._follow_saved_program()

    assert window._on_names_changed not in old._observers
    assert window._on_names_changed in new._observers


def test_nicknames_wait_for_clicks_database(tmp_path: Path) -> None:
    window = _nicknames_window(tmp_path, None)
    window._start()
    assert _label(window) == "needs CLICK's database"

    window._on_action()

    assert "Connect to the CLICK project" in _status(window)
    window._open_staged_nicknames.assert_not_called()
    assert not _next_enabled(window)


def test_staging_opens_the_address_editor_and_leaves_click_alone(tmp_path: Path) -> None:
    store = _project_store()
    window = _nicknames_window(tmp_path, store)
    window._start()

    window._on_action()  # Stage nicknames

    x1, x3 = get_addr_key("X", 1), get_addr_key("X", 3)
    assert (store.visible_state[x1].nickname, store.visible_state[x3].nickname) == (
        "Start_PB",
        "Jog",
    )
    assert store.base_state[x1].nickname == "Start"  # Only Sync writes CLICK's database
    window._open_staged_nicknames.assert_called_once_with()
    assert _label(window) == "1 new, 1 renamed, staged"
    assert _action(window) == "Next →"

    window._on_action()  # Next: on to the programs, the nicknames not done until synced
    assert window._items[window._current_idx][0] == "main.csv"
    assert "nicknames.csv" not in window._done


def test_staged_nicknames_reopen_the_address_editor(tmp_path: Path) -> None:
    store = _project_store()
    window = _nicknames_window(tmp_path, store)
    window._start()
    window._on_action()  # Stage
    window._start(select="nicknames.csv", keep_done=True)
    assert _action(window) == "Open Address Editor"

    window._on_action()

    assert window._open_staged_nicknames.call_count == 2
    assert len(store.undo_stack) == 1  # Staged once


def test_syncing_the_nicknames_moves_on(tmp_path: Path) -> None:
    store = _project_store()
    window = _nicknames_window(tmp_path, store)
    window._start()
    window._on_action()  # Stage

    store.save_all_changes()  # Sync and Close in the Address Editor
    window._watch_saved_program()

    assert _label(window) == "Up to date"
    assert window._items[window._current_idx][0] == "main.csv"


def test_skipped_nicknames_are_not_staged(tmp_path: Path) -> None:
    store = _project_store()
    window = _nicknames_window(tmp_path, store)
    window._start()
    window._view_name = "nicknames.csv"

    _keep_other_side(window)

    assert window._nicknames_skipped
    assert _label(window) == "1 new, 1 renamed, skipped"
    assert _action(window) == "Next →"
    window._on_action()
    assert not store.has_unsaved_changes()
    assert window._items[window._current_idx][0] == "main.csv"


def test_window_closes_once_click_has_the_programs_and_the_nicknames(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        f"{MODULE}.compare_bundle",
        lambda _programs, _csv_dir, **_options: BundleComparison(
            compared=True, changes={"main.csv": ProgramChange()}
        ),
    )
    store = _project_store()
    window = _nicknames_window(tmp_path, store)
    program = SavedProgram(object(), generation=1, csv_dir=Path("csv"), note="")
    window._get_saved_program = lambda: program
    window._start()
    window._project_session = program.session
    window._on_action()  # Stage
    window._watch_saved_program()
    window.destroy.assert_not_called()  # Staged is not in CLICK

    store.save_all_changes()
    window._watch_saved_program()

    window.destroy.assert_called_once_with()
    window._on_pasted.assert_called_once()


def test_workspace_proposal_has_a_tags_row_in_place_of_nicknames(tmp_path: Path) -> None:
    source_dir = tmp_path / "src" / "plc"
    source_dir.mkdir(parents=True)
    (source_dir / "main.py").write_text("workspace source\n", encoding="utf-8")
    window = _folder_window(tmp_path, source_dir)

    window._start()

    assert [name for name, *_ in window._items] == ["Tags", "main.csv"]
    assert window._proposed_sources().text("main.csv") == "workspace source\n"


def test_reload_starts_on_the_named_program_with_its_selected_rungs(tmp_path: Path) -> None:
    window = _folder_window(tmp_path)
    window._copy_whole_var.set(True)

    window.reload(window._source, select=("main.csv", [2]))

    assert window._items[window._current_idx][0] == "main.csv"
    # Nothing to compare with yet: the rungs asked for wait for CLICK's program
    assert _action(window) == "Load"
    assert window._selection == {"main.csv": [2]}


def test_reload_keeps_done_programs_whose_rungs_did_not_change(tmp_path: Path) -> None:
    window = _folder_window(tmp_path, tmp_path / "src" / "plc")
    sub = window._folder / "subroutines" / "fill.csv"
    sub.parent.mkdir()
    write_csv(sub, _coils("Y003"))
    window._start()
    window._done = {"subroutines/fill.csv", "main.csv"}

    write_csv(window._folder / "main.csv", _coils("Y001", "Y009"))  # exported again
    window.reload(window._source, source_dir=window._source_dir)

    assert window._done == {"subroutines/fill.csv"}
    assert window._items[window._current_idx][0] == "main.csv"

    window._start()  # Restart clears the rest
    assert window._done == set()


def test_folder_emptied_by_a_click_save_keeps_what_was_read(tmp_path: Path, copies) -> None:
    window = _folder_window(tmp_path, tmp_path / "src" / "plc")
    window._start()
    (window._folder / "main.csv").unlink()

    window._start()  # Restart
    window._on_action()

    assert [name for name, *_ in window._items] == ["Tags", "main.csv"]
    assert len(copies[0][0]) == 2
    # The window says what it is still pasting, and how to get the source back
    notice = window._notice_bar.show.call_args.args[0]
    assert "still holds the proposal exported at" in notice
    assert "clicknick-cli restore" in notice
    assert "For older backups, run clicknick-cli restore list" in notice
    window._notice_bar.pack.assert_called()


def test_no_notice_while_the_folder_still_holds_what_was_read(tmp_path: Path) -> None:
    window = _folder_window(tmp_path, tmp_path / "src" / "plc")

    window._start()

    window._notice_bar.pack.assert_not_called()
    window._notice_bar.pack_forget.assert_called()


def _legacy_click_copy(*rungs: int | None) -> ProgramChange:
    """Compare a CLICK copy that reads like the proposal but holds *rungs* in a legacy encoding."""
    return compare_rungs(RUNGS, RUNGS, [_legacy(rung) for rung in rungs])


def test_program_whose_click_copy_has_a_legacy_encoding_needs_pasting(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _legacy_click_copy(3))

    assert not window._matches_click("main.csv")
    assert window._needs_paste("main.csv")
    assert window._current_idx == MAIN
    assert _action(window) == "Load r3"
    status = _status(window)
    assert status.startswith("Replace rung 3 in CLICK\n")
    assert (
        "CLICK's copy of rung 3 has an old encoding. Math H70000: it is stored as 16-bit and "
        "CLICK runs it as 4464. The paste replaces that rung." in status
    )
    assert window._click_label("main.csv") == "1 changed, old encoding"

    window._on_action()
    assert copies == [(RUNGS[2:3], 3)]


def test_legacy_encoding_row_is_red_until_it_is_the_current_row(monkeypatch) -> None:
    window = _on_main(monkeypatch, _legacy_click_copy(3))
    assert _red(window) == {MAIN}

    window._current_idx = MAIN
    window._update_highlights()
    cards = window._files.show.call_args.args[0]
    assert cards[MAIN].background == "#cce5ff"
    assert {card.background for index, card in enumerate(cards) if index != MAIN} == {None}


def test_whole_copy_says_which_rungs_click_holds_in_a_legacy_encoding(monkeypatch) -> None:
    window = _on_main(monkeypatch, _legacy_click_copy(2, 4))

    _switch_copy(window, whole=True)

    assert "\n".join(_notes(window)).splitlines()[:3] == [
        "CLICK's copy of rungs 2, 4 has an old encoding. Paste them again.",
        "  rung 2, Math H70000: it is stored as 16-bit and CLICK runs it as 4464.",
        "  rung 4, Math H70000: it is stored as 16-bit and CLICK runs it as 4464.",
    ]


def test_legacy_encoding_without_a_rung_number_pastes_the_whole_program(monkeypatch) -> None:
    window = _on_main(monkeypatch, _legacy_click_copy(None))

    assert window._needs_paste("main.csv")
    _switch_copy(window, whole=True)
    assert "CLICK's copy has an old encoding. Paste the whole program again." in _status(window)


def test_row_clears_once_click_saves_a_clean_copy(monkeypatch) -> None:
    session = object()
    before, after = Path("before/csv"), Path("after/csv")
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {
            before: {**_changes(dict.fromkeys(NAMES, False)), "main.csv": _legacy_click_copy(3)},
            after: _changes(dict.fromkeys(NAMES, False)),
        },
    )
    assert window._needs_paste("main.csv")

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=after, note=""))

    assert window._matches_click("main.csv")
    window.destroy.assert_called_once_with()


def test_legacy_note_names_runs_of_rungs_and_counts_past_five() -> None:
    from clicknick.views.review_changes_window import _legacy_note

    rungs = _coils(*(f"Y{n:03d}" for n in range(1, 10)))
    change = compare_rungs(rungs, rungs, [_legacy(n) for n in (1, 2, 3, 4, 5, 6, 9)])

    lines = _legacy_note(change).splitlines()

    assert lines[0] == "CLICK's copy of rungs 1 to 6, 9 has an old encoding. Paste them again."
    assert len(lines) == 7
    assert lines[-1] == "  ...and 2 more"


def test_deleting_a_legacy_encoded_rung_says_why(monkeypatch, copies) -> None:
    # CLICK's first Y001 is the stale one. The matcher keeps its second Y001,
    # so the stale rung is deleted and a good copy goes in after the last rung.
    rungs = _coils("Y001", "Y001")
    change = compare_rungs(rungs, rungs, [_legacy(1)])
    assert [opcode[0] for opcode in change.opcodes] == ["delete", "equal", "insert"]
    window = _on_main(monkeypatch, change)

    assert _status(window).startswith("Delete rung 1 in CLICK\nmain.csv, step 1 of 2")
    assert _notes(window) == (
        "CLICK's copy of rung 1 has an old encoding. Math H70000: it is stored as 16-bit and "
        "CLICK runs it as 4464.",
    )

    window._on_action()  # Next: the good copy
    assert "main.csv, step 2 of 2" in _status(window)
    assert "old encoding" not in _status(window)


def test_a_paste_over_several_rungs_names_the_ones_with_an_old_encoding(
    monkeypatch, copies
) -> None:
    """Every legacy rung of the difference is named, by the number that CLICK shows."""
    click = _coils("Y001", "Y007", "Y008", "Y009")
    legacy = [_legacy(3), _legacy(4)]
    window = _on_main(monkeypatch, compare_rungs(click, _coils("Y005", "Y001", "Y006"), legacy))
    window._on_action()  # Copy r1
    window._on_action()  # Next: CLICK's rungs 2 to 4 are now rungs 3 to 5

    assert _status(window).startswith(
        "Replace rungs 3 to 5 in CLICK with 1 new rung\nmain.csv, step 2 of 2"
    )
    assert _notes(window) == (
        "CLICK's copy of rungs 4 to 5 has an old encoding. Math H70000: it is stored as 16-bit "
        "and CLICK runs it as 4464. The paste replaces those rungs.",
    )


def test_fresh_copies_go_over_every_rung_with_an_old_encoding(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _legacy_click_copy(2, 3, 4))
    assert _status(window).startswith("Replace rungs 2 to 4 in CLICK with 3 new rungs")

    window._on_action()  # Copy
    window._on_action()  # Next: no old copy is left to delete

    assert window._done == {"main.csv"}


def test_an_old_encoding_without_a_rung_number_names_no_rung(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _legacy_click_copy(None))
    assert _notes(window) == (
        "CLICK's copy has an old encoding. Math H70000: it is stored as 16-bit and CLICK runs "
        "it as 4464. The paste replaces rungs 1 to 4.",
    )


# ---------------------------------------------------------------------------
# Taking and skipping differences
# ---------------------------------------------------------------------------


def _bar(window) -> str:
    return window._bar_lbl.configure.call_args.kwargs["text"]


def _detail(window) -> str:
    return window._detail_lbl.configure.call_args.kwargs["text"]


def _review(window) -> str:
    return window._review_lbl.configure.call_args.kwargs["text"]


def test_keeping_clicks_side_skips_a_difference_and_renumbers_the_steps(
    monkeypatch, copies
) -> None:
    # CLICK has Y002 only: r1 and r3..4 are new, two differences
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    assert _bar(window) == "Difference 1 of 2"
    window._panes.show_keep.assert_called_with(True, enabled=True)

    _keep_other_side(window)  # Keep CLICK's side: skip r1

    window._panes.show_keep.assert_called_with(False, enabled=True)
    assert _detail(window) == "Skipped: the new rungs are not added"
    assert window._click_label("main.csv") == "3 changed, 1 skipped"
    assert _action(window) == "Load r3..4"
    assert _status(window).startswith(
        "Add 2 rungs after the last rung in CLICK\nmain.csv, step 1 of 1"
    )
    assert "Choose Rung and After Cursor, set How Many to 1" in _status(window)

    window._on_action()
    assert copies == [(RUNGS[2:], 3)]


def test_skipping_a_replacement_says_click_keeps_its_rungs(monkeypatch) -> None:
    window = _on_main(monkeypatch, compare_rungs(_coils("Y001", "Y007", "Y008"), RUNGS))

    _keep_other_side(window)

    assert _detail(window) == "Skipped: CLICK keeps its rungs 2 to 3"


def test_clicking_the_gutter_of_a_difference_skips_it(monkeypatch) -> None:
    change = compare_rungs(_coils("Y001", "Y002"), _coils("Y001", "Y005", "Y002"))
    window = _on_main(monkeypatch, change)

    window._on_gutter(0)

    assert window._all_skipped("main.csv")
    assert _content(window).after_heading == "Skipped: these rungs are not pasted"
    assert _action(window) == "Next →"


def test_whole_program_panes_mark_the_current_difference(monkeypatch, copies) -> None:
    # CLICK has Y002 only: r1 is the first difference, r3..4 the second
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    _switch_copy(window, whole=True)
    content = _content(window)
    assert content.block == 0
    assert [rung.number for rung in content.panes.after if rung.block == 0] == [1]

    window._on_difference_key(1)

    content = _content(window)
    assert content.block == 1
    assert [rung.number for rung in content.panes.after if rung.block == 1] == [3, 4]


def test_program_with_every_difference_skipped_is_left_as_click_has_it(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    window._toggle("main.csv", 0)
    window._toggle("main.csv", 1)

    assert window._click_label("main.csv") == "3 changed, all skipped"
    assert _action(window) == "Next →"
    assert _status(window).startswith("Every difference of main.csv is skipped")

    window._on_action()

    assert copies == []
    assert window._done == set()  # Nothing of it went into CLICK
    assert window._current_idx is None
    window._progress_lbl.configure.assert_called_with(
        text="0 of 0 done · 2 up to date in CLICK · 2 differences skipped"
    )


def test_whole_program_copies_the_program_as_chosen(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    _switch_copy(window, whole=True)
    window._toggle("main.csv", 0)  # Skip r1: CLICK has no rung there

    assert _action(window) == "Load, 1 skipped"
    assert _status(window).startswith("Replace all of main.csv in CLICK with 3 rungs")
    assert "The copy leaves the 1 skipped difference as CLICK has it." in _notes(window)

    window._on_action()

    assert copies == [(RUNGS[1:], 1)]


def test_a_whole_copy_keeps_clicks_text_of_a_formula_that_compares_equal(
    monkeypatch, copies
) -> None:
    def _math(expression: str) -> Rung:
        return Rung([["-"] * 31], [Math(expression, "DS100")], comment=None)

    click = [_math("DS1 + DS2 * 3"), *_coils("Y001")]
    proposed = [_math("DS1 + ( DS2 * 3 )"), *_coils("Y002")]
    window = _on_main(monkeypatch, compare_rungs(click, proposed))
    program = window._programs["main.csv"]
    window._programs["main.csv"] = dataclasses.replace(
        program, rungs=tuple(proposed), rung_count=len(proposed)
    )
    _switch_copy(window, whole=True)

    window._on_action()

    assert copies == [((click[0], proposed[1]), 1)]


def test_a_difference_cannot_be_skipped_once_its_step_is_done(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    window._on_action()  # Copy r1
    _answer(monkeypatch, False)
    window._toggle("main.csv", 0)  # Copied but not pasted yet: still a choice
    assert window._skipped_in("main.csv") == 1
    window._toggle("main.csv", 0)  # Taken again
    window._on_action()  # Copy r1
    window._on_action()  # Next: r1 is in CLICK

    window._toggle("main.csv", 0)

    assert window._skipped_in("main.csv") == 0
    assert "already pasted into CLICK" in _status(window)
    window._panes.show_keep.assert_called_with(True, enabled=False)
    assert _detail(window) == "Pasted"


def test_skipping_what_is_left_after_a_paste_finishes_the_program(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    window._on_action()  # Copy r1
    window._on_action()  # Next

    window._toggle("main.csv", 1)  # Skip r3..4

    assert _action(window) == "Next →"
    assert "What is left of main.csv is skipped" in _status(window)
    window._on_action()
    assert window._done == {"main.csv"}


def test_a_skipped_difference_of_a_done_program_says_the_program_is_done(
    monkeypatch, copies
) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    window._on_action()  # Copy r1
    window._on_action()  # Next
    window._toggle("main.csv", 1)  # Skip r3..4
    window._on_action()  # Next: main.csv is done
    assert window._done == {"main.csv"}

    window._toggle("main.csv", 1)  # Try to take r3..4 again

    assert window._skipped_in("main.csv") == 1
    assert _message(window) == (
        "main.csv is marked done, so you can no longer take or skip its differences"
    )


def _three_changed(monkeypatch):
    """Return a window where every program differs from CLICK in two places: r1 and r3 are new."""
    csv_dir = Path("workspace/csv")
    return _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=csv_dir, note=""),
        {csv_dir: dict.fromkeys(NAMES, _rungs_differ(1, 3))},
    )


def test_difference_arrows_go_on_into_the_next_program(monkeypatch, copies) -> None:
    window = _three_changed(monkeypatch)
    assert _bar(window) == "Difference 1 of 6"
    assert _review(window) == "2 programs not reviewed yet"
    assert window._pending_icon("main.csv") == "●"

    assert window._on_difference_key(1) == "break"
    assert (window._current_idx, _bar(window)) == (0, "Difference 2 of 6")

    window._on_difference_key(1)
    assert (window._current_idx, window._view_block) == (1, 0)
    assert _review(window) == "1 program not reviewed yet"

    window._on_difference_key(-1)
    assert (window._current_idx, window._view_block) == (0, 1)

    window._on_difference_key(-1)
    window._on_difference_key(-1)  # Round to the last program's last difference
    assert (window._current_idx, window._view_block) == (MAIN, 1)
    assert _bar(window) == "Difference 6 of 6"
    assert _review(window) == ""


def test_steps_carry_on_where_they_got_to_after_visiting_another_row(monkeypatch, copies) -> None:
    window = _three_changed(monkeypatch)
    window._on_action()  # Copy r1
    window._on_action()  # Next
    assert _action(window) == "Load r3"

    window._select_row(1)
    assert _action(window) == "Load r1"
    window._select_row(0)

    assert _action(window) == "Load r3"
    assert "step 2 of 2" in _status(window)


def test_skips_follow_their_differences_over_a_click_save(monkeypatch, copies) -> None:
    session = object()
    before, after = Path("before/csv"), Path("after/csv")
    same = _changes(dict.fromkeys(NAMES, False))
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {
            before: {**same, "main.csv": _rungs_differ(1, 3, 4)},
            # CLICK has r4 now, pasted by hand: r1 is still new, and so is r3
            after: {**same, "main.csv": _rungs_differ(1, 3)},
        },
    )
    window._toggle("main.csv", 0)  # Skip r1

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=after, note=""))

    # r1 is the same difference as before, still skipped; r3 is a new one, taken
    assert window._skipped_in("main.csv") == 1
    assert _action(window) == "Load r3"


def test_window_closes_once_click_holds_everything_not_skipped(monkeypatch, copies) -> None:
    session = object()
    before, after = Path("before/csv"), Path("after/csv")
    same = _changes(dict.fromkeys(NAMES, False))
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {
            before: {**same, "main.csv": _rungs_differ(1, 3, 4)},
            after: {**same, "main.csv": _rungs_differ(3, 4)},
        },
    )
    window._toggle("main.csv", 1)  # Skip r3..4
    window._on_action()  # Copy r1, then paste and save in CLICK

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=after, note=""))

    window._on_pasted.assert_called_once_with(
        "CLICK saved everything that you took in Review Changes. "
        "1 skipped difference stays as CLICK has it"
    )
    window.destroy.assert_called_once_with()


def test_skipped_workspace_edits_are_warned_of(monkeypatch, tmp_path: Path) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    window._source_dir = tmp_path / "src" / "plc"
    (tmp_path / "main.csv").write_text("", encoding="utf-8")  # The proposal is still there
    window._programs["main.csv"] = ProposedProgram(
        "main.csv", tmp_path / "main.csv", RUNGS, len(RUNGS)
    )

    window._toggle("main.csv", 0)

    notice = window._notice_bar.show.call_args.args[0]
    assert notice.startswith("1 skipped difference is an edit in the workspace source.")
    assert "stay only in backup/src/plc" in notice
    assert "Options > Restore Edits from Backup puts them back." in notice
    assert "For older backups, run clicknick-cli restore list." in notice
    assert window._pasted_message().endswith(
        ". Skipped edits are in backup/src/plc. For older backups, run clicknick-cli restore list"
    )


# ---------------------------------------------------------------------------
# Rungs ClickNick cannot read from CLICK
# ---------------------------------------------------------------------------

_REFUSED = "ClickNick cannot read this Compare."


def _unreadable(rung: int | None, instruction: str = "Compare", detail: str = _REFUSED):
    return LegacyEncoding("main.csv", "Main Program", rung, instruction, "", detail, True)


_WHOLE = (
    "In CLICK, click the rung number [1]. Then press [Shift]+[↓] until the last rung is "
    "selected too. Press [Delete]. Then press [Ctrl+V]"
)


_DELETE_ALL = (
    "In CLICK, click the rung number [1]. Then press [Shift]+[↓] until the last rung is "
    "selected too. Press [Delete]."
)


def _red(window) -> set[int]:
    """Return the rows whose cards are red, with no row current."""
    window._current_idx = None
    window._update_highlights()
    cards = window._files.show.call_args.args[0]
    return {index for index, card in enumerate(cards) if card.background == "#f8d7da"}


def test_rung_clicknick_cannot_read_is_red_and_the_program_pasted_whole(
    monkeypatch, copies
) -> None:
    window = _on_main(monkeypatch, compare_rungs(RUNGS, RUNGS, [_unreadable(3)]))

    assert window._needs_paste("main.csv")
    assert _action(window) == "Load"
    assert _status(window).startswith("Replace all of main.csv in CLICK with 4 rungs\n")
    assert _told(window) == f"{_WHOLE}."
    assert "\n".join(_notes(window)).splitlines() == [
        "CLICK's copy of rung 3 cannot be read. Paste the whole program again.",
        f"  rung 3, Compare: {_REFUSED}",
    ]
    assert window._click_label("main.csv") == "1 changed, unreadable"

    window._on_action()

    assert copies == [(RUNGS, 1)]
    assert _red(window) == {MAIN}


def test_no_difference_of_a_program_clicknick_cannot_read_can_be_skipped(
    monkeypatch, copies
) -> None:
    """A skip would keep CLICK's empty rung in place of the rung it cannot read."""
    click = [RUNGS[0], empty_rung(STAND_IN_COMMENT), *RUNGS[2:]]
    proposed = [RUNGS[0], *_coils("Y009"), *RUNGS[2:]]
    change = compare_rungs(click, proposed, [_unreadable(2)])
    window = _on_main(monkeypatch, change)
    window._programs["main.csv"] = ProposedProgram(
        "main.csv", Path("main.csv"), tuple(proposed), len(proposed)
    )

    assert window._choosable("main.csv") is None
    assert window._all_differences() == []
    window._toggle("main.csv", 0)
    # A skip carried over from before CLICK's copy could not be read changes nothing
    window._skipped["main.csv"] = frozenset(change.differences)

    assert window._skipped_in("main.csv") == 0
    assert window._needs_paste("main.csv")
    assert window._steps("main.csv") == []
    window._show_step()
    assert _action(window) == "Load"

    window._on_action()

    assert copies == [(tuple(proposed), 1)]


def test_click_copy_that_cannot_be_read_pastes_the_whole_program(monkeypatch) -> None:
    detail = "ClickNick cannot read CLICK's copy of this program. Invalid marker 'X'"
    change = compare_rungs(RUNGS, RUNGS, [_unreadable(None, instruction="", detail=detail)])
    window = _on_main(monkeypatch, change)

    assert window._needs_paste("main.csv")
    assert "\n".join(_notes(window)).splitlines()[:2] == [
        "CLICK's copy cannot be read. Paste the whole program again.",
        f"  {detail}",
    ]


def test_label_names_both_faults_when_a_program_has_both(monkeypatch) -> None:
    window = _on_main(monkeypatch, compare_rungs(RUNGS, RUNGS, [_legacy(2), _unreadable(3)]))

    assert window._click_label("main.csv") == "2 changed, old encoding, unreadable"
    assert "\n".join(_notes(window)).splitlines()[0] == (
        "CLICK's copy of rungs 2 to 3 cannot be read or has an old encoding. "
        "Paste the whole program again."
    )


def test_click_copy_no_read_accepts_is_deleted_whole_before_the_paste(monkeypatch, copies) -> None:
    """Without CLICK's rungs, an "after the last rung" paste would leave them all in CLICK."""
    detail = "CompareContact: 'DH70' (hex) and 'DS3920' (numeric) are not in one compare group"
    change = compare_rungs([], RUNGS, [_unreadable(None, instruction="", detail=detail)])
    window = _on_main(monkeypatch, change)

    assert _status(window).startswith("Replace all of main.csv in CLICK with 4 rungs\n")
    assert _WHOLE in _told(window)
    assert _action(window) == "Load"

    window._on_action()

    assert copies == [(RUNGS, 1)]
    assert _WHOLE in _status(window)


def test_a_program_only_in_click_that_cannot_be_read_is_one_to_delete(monkeypatch) -> None:
    csv_dir = Path("workspace/csv")
    finding = LegacyEncoding("subroutines/old.csv", "", None, "", "", "Invalid marker 'X'", True)
    window = _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=csv_dir, note=""),
        {csv_dir: _changes(dict.fromkeys(NAMES, True))},
        only_in_click={"subroutines/old.csv": compare_rungs(_coils("Y009"), [], [finding])},
    )
    _click_row(window, len(NAMES))

    note = "\n".join(_notes(window))
    assert note.splitlines()[0] == (
        "CLICK's copy cannot be read. The step is to delete the program in CLICK."
    )
    assert "Paste" not in note

    _keep_other_side(window)  # Keep the program in CLICK

    assert "\n".join(_notes(window)).splitlines()[0] == (
        "CLICK's copy cannot be read. CLICK keeps it as it is."
    )


def _stand_in_window(monkeypatch, click: list, proposed: list, rung: int):
    """Return a window on main.csv.

    CLICK's rung *rung* is unreadable and the folder has *proposed*.
    """
    window = _on_main(monkeypatch, compare_rungs(click, proposed, [_unreadable(rung)]))
    window._programs["main.csv"] = ProposedProgram(
        "main.csv", Path("main.csv"), tuple(proposed), len(proposed)
    )
    window._update_card()
    window._show_step()
    return window


# How a refusal says to paste CLICK's rungs again. CLICK replaces a rung with a paste only
# when the rung is selected, so the click comes before the paste.
_PASTE_ONE = (
    " First, click that rung's number in CLICK to select the rung. Then paste the rung again "
    "from your own copy of the program."
)
_PASTE_EACH = (
    " First, do this in CLICK for each rung that ClickNick cannot read: click its number to "
    "select the rung, and paste the rung again from your own copy of the program."
)
_PASTE_EACH_STAND_IN = _PASTE_EACH.replace(
    "that ClickNick cannot read", "that an empty rung or marker in this folder stands in for"
)


def test_edits_around_a_stand_in_cannot_delete_clicks_rung(monkeypatch, copies) -> None:
    """The user edited rung 1, deleted rung 2, and deleted the stand-in's comment.

    Placed by the diff, the steps pasted the empty rung over rung 1 and deleted
    CLICK's real rung 3.
    """
    click = [*RUNGS[:2], empty_rung(STAND_IN_COMMENT)]
    window = _stand_in_window(monkeypatch, click, [*_coils("Y009"), empty_rung("")], 3)
    refusal = f"Rung 2 of Main Program is empty in this folder. CLICK's rung 3 cannot be read.{_PASTE_ONE}"

    assert window._current_steps() == []
    assert _notes(window)[-1] == refusal

    window._on_action()

    assert copies == []
    assert _message(window) == f"Could not load main.csv: {refusal}"


def test_a_program_differing_only_by_its_stand_in_is_red_and_refused(monkeypatch) -> None:
    """The workspace flow with nothing edited: CLICK's rung 2 still has to be pasted."""
    click = [RUNGS[0], empty_rung(STAND_IN_COMMENT), *RUNGS[2:]]
    window = _stand_in_window(monkeypatch, click, click, 2)

    assert not window._matches_click("main.csv")
    assert window._needs_paste("main.csv")
    assert not window._settled()
    assert window._click_label("main.csv") == "1 changed, unreadable"
    assert "Rung 2 of Main Program is empty in this folder." in _status(window)
    assert _red(window) == {MAIN}


# laddercodec's marker for the rung at index 1, which CLICK numbers 2
_MARKER = marker_rung(Undecoded("bad bytes after DS1", rung=1, row=0))


# What the refusal adds when the folder holds a marker
_REPLACE_MARKER = (
    " In this folder, replace each marker with the logic of the rung that it stands for."
)


@pytest.mark.parametrize(
    ("folder_rung", "what", "then"),
    [
        (empty_rung(STAND_IN_COMMENT), "is empty", ""),
        # The stand-in that 0.25.0 wrote
        (
            empty_rung(
                "ClickNick cannot read this rung from CLICK. This empty rung stands in for it."
            ),
            "is empty",
            "",
        ),
        (_MARKER, "is an UNDECODED marker", _REPLACE_MARKER),
    ],
    ids=["stand-in", "0.25-stand-in", "marker"],
)
def test_a_folder_rung_for_an_unreadable_rung_is_refused_before_the_copy(
    monkeypatch, copies, folder_rung: Rung, what: str, then: str
) -> None:
    """Refuse the whole paste before ``prepare_rungs_load`` sees the folder's rung."""
    click = [RUNGS[0], empty_rung(STAND_IN_COMMENT), *RUNGS[2:]]
    window = _stand_in_window(monkeypatch, click, [RUNGS[0], folder_rung, *RUNGS[2:]], 2)
    refusal = (
        f"Rung 2 of Main Program {what} in this folder. CLICK's rung 2 cannot be read."
        f"{_PASTE_ONE}{then}"
    )

    assert _notes(window)[-1] == refusal

    window._on_action()

    assert copies == []
    assert _message(window) == f"Could not load main.csv: {refusal}"


@pytest.mark.parametrize(
    ("proposed", "named"),
    [
        (
            [RUNGS[0], empty_rung(""), _MARKER, _MARKER, RUNGS[3]],
            "Rung 2 of Main Program is empty in this folder. "
            "Rungs 3 to 4 of Main Program are UNDECODED markers in this folder.",
        ),
        (
            [RUNGS[0], _MARKER, empty_rung(""), RUNGS[3]],
            "Rung 2 of Main Program is an UNDECODED marker in this folder. "
            "Rung 3 of Main Program is empty in this folder.",
        ),
    ],
    ids=["empty-first", "marker-first"],
)
def test_empty_rungs_and_markers_in_one_folder_are_named_in_rung_order(
    monkeypatch, copies, proposed: list[Rung], named: str
) -> None:
    """CLICK has one rung that ClickNick cannot read, so the paste is of that one rung."""
    click = [RUNGS[0], empty_rung(STAND_IN_COMMENT), *RUNGS[2:]]
    window = _stand_in_window(monkeypatch, click, proposed, 2)

    window._on_action()

    assert copies == []
    assert _message(window) == (
        f"Could not load main.csv: {named} CLICK's rung 2 cannot be read."
        f"{_PASTE_ONE}{_REPLACE_MARKER}"
    )


@pytest.mark.parametrize(
    ("legacy", "what", "paste"),
    [
        ([_unreadable(2), _unreadable(4)], "CLICK's rungs 2, 4 cannot be read.", _PASTE_EACH),
        # With no rung number, the folder's empty rungs say how many rungs to paste
        (
            [_unreadable(None)],
            "ClickNick cannot read CLICK's copy of the program.",
            _PASTE_EACH_STAND_IN,
        ),
    ],
    ids=["two-in-click", "no-rung-number"],
)
def test_several_rungs_to_paste_get_the_step_for_each_rung(
    monkeypatch, copies, legacy: list[LegacyEncoding], what: str, paste: str
) -> None:
    click = [RUNGS[0], _MARKER, RUNGS[2], _MARKER]
    proposed = [RUNGS[0], empty_rung(""), RUNGS[2], empty_rung("")]
    window = _on_main(monkeypatch, compare_rungs(click, proposed, legacy))
    window._programs["main.csv"] = ProposedProgram(
        "main.csv", Path("main.csv"), tuple(proposed), len(proposed)
    )

    window._on_action()

    assert copies == []
    assert _message(window) == (
        f"Could not load main.csv: Rungs 2, 4 of Main Program are empty in this folder. "
        f"{what}{paste}"
    )


@pytest.mark.parametrize(
    "proposed",
    [
        [RUNGS[0], *RUNGS[2:]],
        # The marker's comment moved to the next rung when the user deleted undecoded()
        [RUNGS[0], dataclasses.replace(RUNGS[2], comment=_MARKER.comment), RUNGS[3]],
    ],
    ids=["rung-and-comment", "call-only"],
)
def test_a_folder_without_clicks_unreadable_rung_is_refused_before_the_copy(
    monkeypatch, copies, proposed: list[Rung]
) -> None:
    """A whole paste of the folder's program would delete CLICK's rung 2."""
    window = _stand_in_window(monkeypatch, [RUNGS[0], _MARKER, *RUNGS[2:]], proposed, 2)
    refusal = (
        "ClickNick cannot read CLICK's rung 2 of Main Program, and this folder leaves it out. "
        "Copying the program whole would delete that rung in CLICK. Write the rung's logic "
        "where the rung was. Or click that rung's number in CLICK to select the rung. Then "
        "paste the rung again and save. To delete the rung in CLICK, click rung 2's number and "
        "press Delete. Then save."
    )

    assert _notes(window)[-1] == refusal

    window._on_action()

    assert copies == []
    assert _message(window) == f"Could not load main.csv: {refusal}"


def test_a_folder_without_two_unreadable_rungs_says_to_delete_the_last_first(
    monkeypatch, copies
) -> None:
    """Each delete in CLICK moves up the rungs below it, so the text starts at the last rung."""
    click = [RUNGS[0], _MARKER, RUNGS[2], _MARKER]
    proposed = [RUNGS[0], RUNGS[2]]
    change = compare_rungs(click, proposed, [_unreadable(2), _unreadable(4)])
    assert change.dropped_unreadable == (2, 4)
    window = _on_main(monkeypatch, change)
    window._programs["main.csv"] = ProposedProgram(
        "main.csv", Path("main.csv"), tuple(proposed), len(proposed)
    )
    window._update_card()
    window._show_step()

    assert _notes(window)[-1].endswith(
        "Or do this in CLICK for each rung that ClickNick cannot read: click its number to "
        "select the rung, and paste the rung again. Then save. To delete those rungs in CLICK, "
        "delete one rung at a time, in this order: rungs 4 and 2. Click each rung's number and "
        "press Delete. Then save."
    )

    window._on_action()

    assert copies == []


def test_a_folder_with_the_unreadable_rungs_logic_is_copied(monkeypatch, copies) -> None:
    window = _stand_in_window(monkeypatch, [RUNGS[0], _MARKER, *RUNGS[2:]], list(RUNGS), 2)

    window._on_action()

    assert copies == [(RUNGS, 1)]


def test_a_difference_above_a_paste_over_several_rungs_can_still_be_taken(
    monkeypatch, copies
) -> None:
    """A difference is one step, so no half-done step locks the others."""
    click = _coils("Y005", "Y009", "Y002", "Y006", "Y007", "Y008", "Y004", "Y010")
    proposed = _coils("Y001", "Y002", "Y003", "Y004")
    window = _on_main(monkeypatch, compare_rungs(click, proposed))
    window._toggle("main.csv", 0)  # Skip Y005, Y009 -> Y001
    window._on_action()  # Copy rung 3 (Y003)
    window._on_action()  # Next: pasted over rungs 4 to 6
    assert window._locked("main.csv", 1)
    assert not window._locked("main.csv", 0)

    window._toggle("main.csv", 0)  # Take it again
    assert window._current_step() == PasteStep((1,), over=(1, 2), block=0)
    window._on_action()  # Copy rung 1 (Y001)
    window._on_action()  # Next

    # CLICK holds Y001 Y002 Y003 Y004 Y010
    assert window._current_step() == PasteStep(delete=(5,), block=2)
    window._on_action()  # Next
    assert "main.csv" in window._done


def test_nicknames_can_be_skipped_without_clicks_database(tmp_path: Path) -> None:
    window = _nicknames_window(tmp_path, None)
    window._start()
    window._view_name = "nicknames.csv"
    window._update_difference_bar()
    window._panes.show_keep.assert_called_with(True, enabled=True)

    _keep_other_side(window)
    window._on_action()  # Next

    assert window._items[window._current_idx][0] == "main.csv"
    assert not window._needs_paste("nicknames.csv")


def test_discarding_staged_nicknames_asks_to_stage_them_again(tmp_path: Path) -> None:
    store = _project_store()
    window = _nicknames_window(tmp_path, store)
    window._start()
    window._on_action()  # Stage
    assert _action(window) == "Next →"

    store.discard_all_changes()  # Discard in the Address Editor
    window._watch_saved_program()

    assert _action(window) == "Stage nicknames"
    assert "Sync before pasting" in _status(window)
    assert _label(window) == "1 new, 1 renamed"


def test_a_nicknames_csv_pyrung_refuses_is_not_staged_and_the_diff_says_why(
    tmp_path: Path,
) -> None:
    """pyrung and the nicknames row read the file with the same reader."""
    window = _nicknames_window(tmp_path, _project_store())
    (window._folder / "nicknames.csv").write_bytes(
        b'Address,Data Type,Nickname\r\nY001,INT,"Lamp"\r\n'
    )

    window._start()

    window._view_name = "nicknames.csv"
    assert window._describe_view().note == f"nicknames.csv could not be read: {_PYRUNG_REFUSES}"
    assert _PYRUNG_REFUSES in window._proposed_sources().error


def test_nicknames_csv_without_a_column_leaves_that_field_alone(tmp_path: Path) -> None:
    class _Commented(_Database):
        def load_all_addresses(self) -> dict[int, AddressRow]:
            row = AddressRow("X", 1, nickname="Start", comment="Green button")
            return {get_addr_key("X", 1): row}

    store = AddressStore(_Commented())
    store.load_initial_data()
    window = _nicknames_window(tmp_path, store)
    (window._folder / "nicknames.csv").write_text("Address,Nickname\nX001,Start_PB\n")
    window._start()
    assert _label(window) == "1 renamed"

    window._on_action()  # Stage nicknames

    x1 = get_addr_key("X", 1)
    assert store.visible_state[x1].nickname == "Start_PB"
    assert store.visible_state[x1].comment == "Green button"


# ---------------------------------------------------------------------------
# What CLICK holds pasted, not saved yet
# ---------------------------------------------------------------------------


def _exported(monkeypatch, click: list[Rung], proposed: list[Rung], *, compared: bool = True):
    """A window on main.csv, compared by what it holds with CLICK's last save *click*.

    The subroutines match CLICK. ``_export`` reads main.csv again, ``_save`` saves in CLICK.
    Not *compared*, CLICK's last save cannot be read until ``_change`` gives its folder.
    """
    saves: dict[str, list[Rung]] = {"1": list(click)}

    def _compare(programs, csv_dir, *, ignore_spacing=False):
        changes = {
            program.name: compare_rungs(
                saves[csv_dir.name] if program.name == "main.csv" else RUNGS,
                program.rungs,
                ignore_spacing=ignore_spacing,
            )
            for program in programs
            if program.rungs is not None
        }
        return BundleComparison(compared=True, changes=changes)

    monkeypatch.setattr(f"{MODULE}.compare_bundle", _compare)
    window = _bare_window()
    window._programs["main.csv"] = ProposedProgram(
        "main.csv", Path("main.csv"), tuple(proposed), len(proposed)
    )
    window.saves = saves
    window.session = window._project_session = object()
    window.current = SavedProgram(
        window.session, generation=1, csv_dir=Path("1") if compared else None, note=""
    )
    window._get_saved_program = lambda: window.current
    # What the folder holds, read by each _scan_folder; _export changes it
    window.folder = dict(window._programs)
    window._scan_folder = lambda: setattr(window, "_programs", dict(window.folder))
    window._start()
    return window


def _export(window, proposed: list[Rung]) -> None:
    """Export the folder again with *proposed* as main.csv, and reload the window."""
    window.folder["main.csv"] = ProposedProgram(
        "main.csv", Path("main.csv"), tuple(proposed), len(proposed)
    )
    window.reload(window._source)


def _save(window, click: list[Rung]) -> None:
    """Save in CLICK with *click* as its main program."""
    generation = window.current.generation + 1
    window.saves[str(generation)] = list(click)
    _change(
        window,
        SavedProgram(
            window.session,
            generation=generation,
            save_count=window.current.save_count + 1,
            csv_dir=Path(str(generation)),
        ),
    )


def test_a_new_export_goes_on_from_what_click_holds_pasted(monkeypatch, copies) -> None:
    window = _exported(monkeypatch, _without(1, 3, 4), RUNGS)
    window._on_action()  # Copy r1
    window._on_action()  # Next: CLICK holds Y001 Y002, not saved

    # Rung 4 is edited in the workspace and exported again
    _export(window, [*RUNGS[:3], *_coils("Y005")])

    assert _action(window) == "Load r3..4"
    assert _status(window).startswith(
        "Add 2 rungs after the last rung in CLICK\nmain.csv, step 2 of 2"
    )


def test_a_new_export_that_changes_a_pasted_rung_copies_the_program_whole(
    monkeypatch, copies
) -> None:
    window = _exported(monkeypatch, _without(1, 3, 4), RUNGS)
    window._on_action()  # Copy r1
    window._on_action()  # Next: CLICK holds Y001 Y002, not saved
    edited = [*_coils("Y009"), *RUNGS[1:]]

    _export(window, edited)  # The rung just pasted is edited

    assert window._current_step() is None
    assert _action(window) == "Load"
    status = _status(window)
    assert _WHOLE in status
    assert "cannot number the changed rungs, so it copies main.csv whole" in status
    assert _content(window).now_heading == "In CLICK's last save"
    window._on_action()
    assert copies[-1] == (tuple(edited), 1)
    window._on_action()  # Next
    assert window._done == {"main.csv"}

    _save(window, edited)
    window.destroy.assert_called_once_with()


def test_a_new_export_goes_on_below_a_paste_over_several_rungs(monkeypatch, copies) -> None:
    proposed = _coils("Y001", "Y002", "Y005", "Y003", "Y006")
    window = _exported(
        monkeypatch, _coils("Y001", "Y007", "Y008", "Y009", "Y005", "Y010", "Y006"), proposed
    )
    window._on_action()  # Copy r2
    window._on_action()  # Next: pasted over rungs 2 to 4, and CLICK has not saved

    _export(window, _coils("Y001", "Y002", "Y005", "Y003", "Y004", "Y006"))

    assert window._current_step() == PasteStep((4, 5), over=(4,), block=1)
    assert _status(window).startswith(
        "Replace rung 4 in CLICK with 2 new rungs\nmain.csv, step 2 of 2"
    )


def _compare_without_comments(monkeypatch) -> None:
    """Make the diff and the window compare rungs by a ``compare_key`` that ignores comments."""

    def key(rung: Rung, *, ignore_spacing: bool = False) -> object:
        return (rung.conditions, rung.instructions)

    monkeypatch.setattr("clicknick.services.rung_diff.compare_key", key)
    monkeypatch.setattr(f"{MODULE}.compare_key", key)


def _recommented(rungs: Sequence[Rung]) -> list[Rung]:
    return [Rung(rung.conditions, rung.instructions, comment="edited") for rung in rungs]


def test_a_new_export_places_what_was_pasted_by_compare_key(monkeypatch, copies) -> None:
    _compare_without_comments(monkeypatch)
    window = _exported(monkeypatch, _without(1, 3, 4), RUNGS)
    window._on_action()  # Copy r1
    window._on_action()  # Next: CLICK holds Y001 Y002, not saved

    _export(window, _recommented(RUNGS))  # Only the comments differ

    assert window._unplaced == set()
    assert _action(window) == "Load r3..4"


def test_a_new_export_keeps_a_program_done_by_compare_key(monkeypatch, copies) -> None:
    _compare_without_comments(monkeypatch)
    window = _exported(monkeypatch, _without(1, 3, 4), RUNGS)
    window._done = {"main.csv"}

    _export(window, _recommented(RUNGS))  # Only the comments differ

    assert "main.csv" in window._done


def test_a_paste_the_new_export_takes_back_is_pasted_over_until_click_saves(
    monkeypatch, copies
) -> None:
    window = _exported(monkeypatch, _without(1), RUNGS)
    window._on_action()  # Copy r1
    window._on_action()  # Next: CLICK holds r1, not saved

    _export(window, _without(1))  # r1 is taken out of the workspace again

    assert window._needs_paste("main.csv")
    assert not window._settled()
    assert window._click_label("main.csv") == "Pasted, not saved"
    assert _action(window) == "Load"
    assert _WHOLE in _status(window)
    window._on_action()
    assert copies[-1] == (tuple(_without(1)), 1)


def test_skipping_every_difference_of_a_program_pasted_into_still_copies_it_whole(
    monkeypatch, copies
) -> None:
    window = _exported(monkeypatch, _without(1), RUNGS)
    window._on_action()  # Copy r1
    window._on_action()  # Next: CLICK holds r1, not saved
    _export(window, [*_coils("Y009"), *RUNGS[1:]])  # The rung just pasted is edited
    change = window._changes["main.csv"]

    for block in range(len(change.differences)):
        window._toggle("main.csv", block)

    assert window._needs_paste("main.csv")
    assert not window._settled()
    window._on_action()
    # CLICK's last save, over what was pasted
    assert copies[-1] == (tuple(_without(1)), 1)


def test_a_whole_paste_without_a_comparison_is_not_stepped_through_after_a_new_export(
    monkeypatch, copies
) -> None:
    window = _exported(monkeypatch, _without(1), RUNGS, compared=False)
    window._select_row(MAIN)
    window._on_action()  # Copy
    window._on_action()  # Next: CLICK holds the four rungs, not saved
    edited = [*RUNGS[:3], *_coils("Y009")]

    _export(window, edited)
    _change(window, SavedProgram(window.session, generation=1, csv_dir=Path("1"), note=""))

    # Not "Load r1, r4": CLICK holds r1 pasted
    assert window._current_step() is None
    assert _action(window) == "Load"
    assert _WHOLE in _status(window)
    window._on_action()
    assert copies[-1] == (tuple(edited), 1)


def test_a_click_save_forgets_what_was_pasted_and_shows_what_is_left(monkeypatch, copies) -> None:
    window = _exported(monkeypatch, _without(1, 3, 4), RUNGS)
    window._on_action()  # Copy r1
    window._on_action()  # Next

    _save(window, _without(3, 4))  # CLICK saved holding r1

    assert window._pasted == {}
    assert _action(window) == "Load r3..4"
    assert "step 1 of 1" in _status(window)


def test_restart_asks_before_forgetting_what_click_holds_pasted(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    window._on_action()  # Copy r1
    window._on_action()  # Next: r1 is in CLICK, not saved; nothing done yet
    ask = Mock(return_value=False)
    monkeypatch.setattr(f"{MODULE}.messagebox.askyesno", ask)

    window._on_restart()

    assert (
        "CLICK holds rungs pasted from this window that it has not saved" in ask.call_args.args[1]
    )
    assert _action(window) == "Load r3..4"


def test_a_program_marked_done_that_clicks_save_still_differs_is_to_do_again(
    monkeypatch, copies
) -> None:
    session = object()
    before, after = Path("before/csv"), Path("after/csv")
    same = _changes(dict.fromkeys(NAMES, False))
    # r1 went into subroutine a instead: CLICK saves it there, after a's own rungs
    pasted_into_a = compare_rungs([*RUNGS, RUNGS[0]], RUNGS)
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {
            before: {**same, "main.csv": _rungs_differ(1)},
            after: {**same, "subroutines/a.csv": pasted_into_a, "main.csv": _rungs_differ(1)},
        },
    )
    window._on_action()  # Copy r1
    window._on_action()  # Next
    assert window._done == {"main.csv"}

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=after, note=""))

    assert window._done == set()
    assert window._needs_paste("main.csv")
    window._select_row(MAIN)
    assert _action(window) == "Load r1"
    window.destroy.assert_not_called()


def test_a_program_marked_done_but_not_pasted_is_to_do_after_a_save(monkeypatch, copies) -> None:
    window = _exported(monkeypatch, _without(1), RUNGS)
    window._on_action()  # Copy r1
    window._on_action()  # Next, though it was not pasted

    _save(window, _without(1))  # CLICK saves; none of its programs changed

    assert window._done == set()
    assert _action(window) == "Load r1"
    window.destroy.assert_not_called()


def test_a_deletion_marked_done_is_to_do_after_a_save_that_changes_nothing(monkeypatch) -> None:
    session, before, after = object(), Path("before/csv"), Path("after/csv")
    same = _changes(dict.fromkeys(NAMES, False))
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {before: same, after: same},
        only_in_click={"subroutines/old.csv": compare_rungs(_coils("Y009"), [])},
    )
    window._select_row(OLD)
    window._on_action()  # Next, though it was not deleted

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=after, note=""))

    assert window._done == set()
    assert window._items[window._current_idx][0] == "subroutines/old.csv"
    window.destroy.assert_not_called()


def test_a_save_that_changes_no_program_forgets_what_was_pasted(monkeypatch, copies) -> None:
    window = _exported(monkeypatch, _without(1, 3, 4), RUNGS)
    window._on_action()  # Copy r1
    window._on_action()  # Next: r1 is in CLICK, not saved

    _save(window, _without(1, 3, 4))  # The paste was undone in CLICK, then CLICK saved

    assert window._pasted == {}
    assert _action(window) == "Load r1"
    assert "step 1 of 2" in _status(window)


def test_a_save_forgets_a_whole_paste_made_without_a_comparison(monkeypatch, copies) -> None:
    window = _exported(monkeypatch, RUNGS, RUNGS, compared=False)
    window._select_row(MAIN)
    window._on_action()  # Copy
    window._on_action()  # Next
    _change(window, SavedProgram(window.session, generation=1, csv_dir=Path("1"), note=""))
    assert window._unplaced == {"main.csv"}

    _save(window, RUNGS)  # What CLICK saves is what it had

    assert window._unplaced == set()
    window.destroy.assert_called_once_with()


def test_a_save_before_the_first_comparison_checks_what_was_done(monkeypatch, copies) -> None:
    window = _exported(monkeypatch, _without(1), RUNGS, compared=False)
    window._select_row(MAIN)
    window._on_action()  # Copy
    window._on_action()  # Next, though it was not pasted

    _change(
        window,
        SavedProgram(window.session, generation=1, save_count=1, building=True, note="reading"),
    )
    _change(
        window, SavedProgram(window.session, generation=2, save_count=1, csv_dir=Path("1"), note="")
    )

    assert window._done == set()
    assert window._unplaced == set()
    window._select_row(MAIN)
    assert _action(window) == "Load r1"


def test_a_reading_with_nothing_connected_is_not_a_save(monkeypatch, copies) -> None:
    window = _exported(monkeypatch, _without(1, 3, 4), RUNGS)
    _save(window, _without(1, 3, 4))
    window._on_action()  # Copy r1
    window._on_action()  # Next: r1 is in CLICK, not saved
    saved = window.current

    _change(window, SavedProgram())  # No session for a moment
    assert window._pasted
    assert window._done_unchecked is False
    _change(window, saved)

    assert _action(window) == "Load r3..4"
    assert "step 2 of 2" in _status(window)


def test_a_failed_build_keeps_what_was_pasted(monkeypatch, copies) -> None:
    window = _exported(monkeypatch, _without(1, 3, 4), RUNGS)
    window._on_action()  # Copy r1
    window._on_action()  # Next: r1 is in CLICK, not saved
    failed = "Could not build the workspace. Help > About CLICK Project shows why."

    _change(window, SavedProgram(window.session, generation=2, note=failed))
    assert _note(window) == failed
    _change(window, SavedProgram(window.session, generation=3, csv_dir=Path("1"), note=""))

    assert _action(window) == "Load r3..4"
    assert "step 2 of 2" in _status(window)


def test_a_rebuild_without_a_click_save_keeps_what_was_pasted(monkeypatch, copies) -> None:
    session = object()
    csv_dir = Path("workspace/csv")
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=csv_dir, note=""),
        {csv_dir: {**_changes(dict.fromkeys(NAMES, False)), "main.csv": _rungs_differ(1, 3, 4)}},
    )
    window._on_action()  # Copy r1
    window._on_action()  # Next: r1 is in CLICK, not saved

    # The workspace is built again (after a Sync, say); CLICK's last save is as it was
    _change(window, SavedProgram(session, generation=2, building=True, note="reading"))
    _change(window, SavedProgram(session, generation=2, csv_dir=csv_dir, note=""))

    assert _action(window) == "Load r3..4"
    assert "step 2 of 2" in _status(window)


# ---------------------------------------------------------------------------
# What cannot be copied as it is
# ---------------------------------------------------------------------------


def test_a_csv_that_cannot_be_read_is_left_out(monkeypatch, copies) -> None:
    session, before, after = object(), Path("before/csv"), Path("after/csv")
    bad = "subroutines/b.csv"
    differ = _changes({"subroutines/a.csv": True, "main.csv": True})
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {before: differ, after: _changes({"subroutines/a.csv": False, "main.csv": False})},
    )
    window._programs[bad] = ProposedProgram(bad, Path(bad), None, 0, error="bad row 3")
    window._compare_with_click()
    window._populate_list()

    assert not window._needs_paste(bad)
    assert window._click_label(bad) == "unreadable"
    assert "1 unreadable" in window._progress_lbl.configure.call_args.kwargs["text"]
    window._notice_bar.pack.assert_called()

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=after, note=""))

    window.destroy.assert_called_once_with()
    assert "subroutines/b.csv could not be read" in window._on_pasted.call_args.args[0]


def _two_legacy() -> ProgramChange:
    """Compare a CLICK program that holds rungs 1 and 3 in a legacy encoding: two differences."""
    return _legacy_click_copy(1, 3)


def test_whole_program_steps_through_a_program_whose_skipped_rung_has_an_old_encoding(
    monkeypatch, copies
) -> None:
    window = _on_main(monkeypatch, _two_legacy())
    window._toggle("main.csv", 0)  # Keep CLICK's rung 1

    _switch_copy(window, whole=True)

    assert _action(window) == "Load r3"
    assert "steps through this program and does not copy it whole" in _status(window)
    assert "CLICK's rung 1" in _status(window)
    window._on_action()
    assert copies == [(RUNGS[2:3], 3)]


def test_without_a_comparison_a_whole_copy_says_to_clear_the_program_first(
    monkeypatch, copies
) -> None:
    window = _window(monkeypatch, SavedProgram(object(), generation=1, note="Could not read"), {})
    window._select_row(MAIN)

    clear_first = (
        "In CLICK, click the rung number [1]. If the program has rungs, press [Shift]+[↓] "
        "until the last rung is selected too, and press [Delete]. Then press [Ctrl+V]"
    )
    assert clear_first in _status(window)
    window._on_action()
    assert clear_first in _status(window)


def test_a_whole_copy_of_no_rungs_says_to_delete_them_in_click(monkeypatch, copies) -> None:
    window = _exported(monkeypatch, RUNGS, [])
    _switch_copy(window, whole=True)

    assert _action(window) == "Next →"
    assert _DELETE_ALL in _status(window)
    window._on_action()  # Next

    assert copies == []
    assert window._done == {"main.csv"}


def test_a_program_with_no_rungs_like_clicks_says_it_is_up_to_date(monkeypatch, copies) -> None:
    window = _exported(monkeypatch, [], [])

    window._select_row(MAIN)

    assert _status(window).startswith(
        "main.csv already matches CLICK's last save\nNeither has rungs\n"
    )
    assert _action(window) == "Next →"


def test_a_program_pasted_into_whose_new_export_has_no_rungs_says_to_delete_them(
    monkeypatch, copies
) -> None:
    window = _exported(monkeypatch, _without(1, 3, 4), RUNGS)
    window._on_action()  # Copy r1
    window._on_action()  # Next: CLICK holds r1, not saved; r3..4 to go

    _export(window, [])

    assert _action(window) == "Next →"
    assert _DELETE_ALL in _status(window)
    window._on_action()
    assert window._done == {"main.csv"}


def test_a_program_click_cannot_read_back_stays_done_after_a_save(monkeypatch, copies) -> None:
    session = object()
    before, after = Path("before/csv"), Path("after/csv")
    same = _changes(dict.fromkeys(NAMES, False))
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=before, note=""),
        {
            before: {**same, "main.csv": _rungs_differ(1)},
            after: {
                **same,
                "subroutines/a.csv": _rungs_differ(2),
                "main.csv": compare_rungs(RUNGS, RUNGS, [_unreadable(3)]),
            },
        },
    )
    window._on_action()  # Copy r1
    window._on_action()  # Next

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=after, note=""))

    assert "main.csv" in window._done


def test_copying_needs_the_connected_click_window(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1))
    window._get_click_hwnd = lambda: None

    window._on_action()  # Copy r1

    assert copies == []
    assert window._copied is False
    assert "Not connected to CLICK" in _status(window)


def test_button_row_has_no_skip(tk_root) -> None:
    """Check that the row of buttons has no Skip button.

    The user clicks a row in the list to leave the current row.
    """
    window = ReviewChangesWindow.__new__(ReviewChangesWindow)
    tk.Toplevel.__init__(window, tk_root)
    try:
        window.withdraw()
        window._create_widgets()
        window._card_view.show(StepCard("Step", lines=(CardLine(button="Copy", command="action"),)))
        labels = set()
        left = [window]
        while left:
            widget = left.pop()
            left += widget.winfo_children()
            if isinstance(widget, (ttk.Button, tk.Button)):
                labels.add(str(widget.cget("text")))
    finally:
        tk.Toplevel.destroy(window)

    assert "Copy" in labels
    assert "Skip" not in labels


# ---------------------------------------------------------------------------
# Copied, and possibly pasted
# ---------------------------------------------------------------------------

# In CLICK: Y001, three rungs that become Y002, Y003, and one rung that becomes Y004
_FOUR_TO_ONE = _coils("Y001", "Y007", "Y008", "Y009", "Y003", "Y010")


def _mid_paste(monkeypatch):
    """Return a window whose first step, r2 over rungs 2 to 4, is copied but not finished."""
    window = _exported(monkeypatch, _FOUR_TO_ONE, list(RUNGS))
    window._on_action()  # Copy r2
    assert window._copied
    return window


def _two_programs_mid_paste(monkeypatch):
    """Return a window with r1 of a.csv copied, and main.csv still to do."""
    csv_dir = Path("workspace/csv")
    window = _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=csv_dir, note=""),
        {
            csv_dir: {
                **_changes(dict.fromkeys(NAMES, False)),
                "subroutines/a.csv": _rungs_differ(1),
                "main.csv": compare_rungs(_FOUR_TO_ONE, RUNGS),
            }
        },
    )
    window._on_action()  # Copy r1 of a.csv
    return window


def _click_row(window, row: int) -> None:
    """Click the file's card in the list. The list selects the card before it tells the window."""
    window._files.selected = row
    window._on_file_select(row)


def test_a_paste_over_several_rungs_shows_them_with_their_nicknames(monkeypatch, copies) -> None:
    monkeypatch.setattr(f"{MODULE}.click_nicknames", lambda _dir: {"Y008": "Fan"})
    window = _on_main(monkeypatch, compare_rungs(_FOUR_TO_ONE, RUNGS))
    red = [
        (2, "goes", "out(Y007)  # Y007"),
        (3, "goes", "out(Fan (Y008))  # Y008"),
        (4, "goes", "out(Y009)  # Y009"),
    ]

    def _goes() -> list[tuple[int | None, str, str]]:
        content = _content(window)
        return [row for row in _pane(content.panes.now, content.now_nicknames) if row[1] == "goes"]

    assert _status(window).startswith("Replace rungs 2 to 4 in CLICK with 1 new rung\n")
    assert "ClickNick checks the copy against the red rungs in the left pane" in _told(window)
    assert _goes() == red
    assert _content(window).check == "paste"

    window._on_action()  # Copy
    assert "The paste may already be in CLICK" in _current_line(window)
    assert _goes() == red

    window._on_action()  # Next: one rung replaces one, so the text asks for no check
    assert "match the red" not in _status(window)
    assert [row[0] for row in _goes()] == [4]


def test_the_panes_read_the_nicknames_again_after_a_click_save(monkeypatch, copies) -> None:
    names = {"1": {"Y007": "Old"}, "2": {"Y007": "New"}}
    monkeypatch.setattr(f"{MODULE}.click_nicknames", lambda csv_dir: names[csv_dir.name])
    window = _exported(monkeypatch, _FOUR_TO_ONE, list(RUNGS))
    assert "out(Old (Y007))" in str(_content(window).panes.now)

    _save(window, [*_FOUR_TO_ONE, *_coils("Y011")])

    assert "out(New (Y007))" in str(_content(window).panes.now)


@pytest.mark.parametrize("answer", [True, False, None])
def test_toggling_the_copied_difference_asks_if_it_is_pasted(monkeypatch, copies, answer) -> None:
    window = _mid_paste(monkeypatch)
    ask = _answer(monkeypatch, answer)

    window._toggle("main.csv", 0)

    assert ask.call_args.args[1] == (
        "This step pastes 1 rung of main.csv. Have you pasted it into CLICK?\n\n"
        'Click Yes to finish the step, the same as "Next". Click No if you have not done the '
        "paste, or if you undid it. If you are not sure, click Cancel and look at the program "
        "in CLICK."
    )
    if answer is None:
        assert window._copied and window._skipped_in("main.csv") == 0
        assert "The 1 new rung is on the clipboard." in _status(window)
    elif answer:  # CLICK holds the paste, so the difference stays taken
        assert window._skipped_in("main.csv") == 0
        assert window._current_step() == PasteStep((4,), over=(4,), block=1)
        assert "step 2 of 2" in _status(window)
    else:
        assert window._skipped_in("main.csv") == 1
        assert window._current_step() == PasteStep((4,), over=(6,), block=1)
        assert not window._copied


def test_toggling_a_difference_below_keeps_the_copy(monkeypatch, copies) -> None:
    window = _mid_paste(monkeypatch)
    ask = _answer(monkeypatch, None)

    window._toggle("main.csv", 1)

    ask.assert_not_called()
    assert window._skipped_in("main.csv") == 1
    assert window._copied
    assert _action(window) == "Next →"
    assert "The 1 new rung is on the clipboard." in _status(window)


@pytest.mark.parametrize("answer", [True, False, None])
def test_taking_a_difference_above_the_copied_one_asks(monkeypatch, copies, answer) -> None:
    click = _coils("Y005", "Y003", "Y007", "Y008", "Y009")
    window = _on_main(monkeypatch, compare_rungs(click, _coils("Y001", "Y003", "Y002")))
    window._toggle("main.csv", 0)  # Skip Y005 -> Y001
    window._on_action()  # Copy r3, over rungs 3 to 5
    assert window._current_step() == PasteStep((3,), over=(3, 4, 5), block=1)
    _answer(monkeypatch, answer)

    window._toggle("main.csv", 0)  # Take it again

    if answer is None:
        assert window._copied and window._skipped_in("main.csv") == 1
        return
    assert window._skipped_in("main.csv") == 0
    assert window._current_step() == PasteStep((1,), over=(1,), block=0)
    window._on_action()  # Copy r1
    window._on_action()  # Next
    # A paste that the user said is in CLICK is not repeated
    assert (window._done == {"main.csv"}) is answer


def test_toggling_after_a_whole_copy_asks(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_FOUR_TO_ONE, RUNGS))
    _switch_copy(window, whole=True)
    window._on_action()  # Copy
    _answer(monkeypatch, True)

    window._toggle("main.csv", 0)

    assert window._skipped_in("main.csv") == 0
    assert window._done == {"main.csv"}


@pytest.mark.parametrize("answer", [True, False, None])
def test_clicking_the_copied_row_again_asks_before_a_second_copy(
    monkeypatch, copies, answer
) -> None:
    window = _mid_paste(monkeypatch)
    _answer(monkeypatch, answer)

    _click_row(window, MAIN)

    assert _action(window) == {True: "Load r4", False: "Load r2", None: "Next →"}[answer]
    assert len(copies) == 1


@pytest.mark.parametrize("answer", [True, False, None])
def test_clicking_another_row_mid_paste_asks(monkeypatch, copies, answer) -> None:
    window = _two_programs_mid_paste(monkeypatch)
    _answer(monkeypatch, answer)

    _click_row(window, MAIN)

    assert window._current_idx == (0 if answer is None else MAIN)
    assert window._done == ({"subroutines/a.csv"} if answer else set())
    if answer is None:
        assert window._copied
        window._files.select.assert_called_with(0)


def test_looking_at_another_difference_keeps_the_copied_row(monkeypatch, copies) -> None:
    window = _two_programs_mid_paste(monkeypatch)
    ask = _answer(monkeypatch, None)

    window._go_to_difference(1)

    ask.assert_not_called()
    assert window._view_name == "main.csv"
    assert window._current_idx == 0
    assert window._copied


def test_the_copy_switch_moves_back_if_the_user_cancels(monkeypatch, copies) -> None:
    window = _mid_paste(monkeypatch)
    _answer(monkeypatch, None)

    _switch_copy(window, whole=True)

    assert window._copy_whole_var.get() is False
    assert window._copied
    assert _action(window) == "Next →"

    _answer(monkeypatch, True)
    _switch_copy(window, whole=True)  # r2 is in CLICK

    assert window._copy_whole_var.get() is True
    assert window._pasted["main.csv"]


def test_step_through_asks_if_the_whole_copy_is_pasted(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _seven_steps())
    window._on_action()  # Copy, whole
    _answer(monkeypatch, None)
    window._on_step_through()
    assert window._step_through == set()

    _answer(monkeypatch, True)
    window._on_step_through()
    assert window._step_through == set()
    assert window._done == {"main.csv"}


def test_restart_asks_while_a_step_is_copied(monkeypatch, copies) -> None:
    window = _mid_paste(monkeypatch)
    ask = Mock(return_value=False)
    monkeypatch.setattr(f"{MODULE}.messagebox.askyesno", ask)

    window._on_restart()

    assert "You have not finished the current step" in ask.call_args.args[1]
    assert window._copied

    ask.return_value = True
    window._on_restart()
    assert not window._copied
    ask.reset_mock()
    window._on_restart()  # Nothing is copied
    ask.assert_not_called()


def test_the_same_export_again_keeps_the_copied_step(monkeypatch, copies) -> None:
    window = _mid_paste(monkeypatch)

    _export(window, list(RUNGS))

    assert window._copied
    assert _action(window) == "Next →"
    assert window._unplaced == set()
    window._on_action()  # Next
    assert window._current_step() == PasteStep((4,), over=(4,), block=1)


@pytest.mark.parametrize("what", ["edited", "taken back"])
def test_another_export_mid_paste_does_not_repeat_the_paste(monkeypatch, copies, what) -> None:
    """CLICK may hold r2. A step over rungs 2 to 4 would then erase Y002, Y003 and Y010."""
    window = _mid_paste(monkeypatch)
    proposed = {"edited": _coils("Y001", "Y006", "Y003", "Y004"), "taken back": _FOUR_TO_ONE}

    _export(window, proposed[what])

    assert window._current_step() is None
    assert _action(window) == "Load"
    assert _WHOLE in _status(window)
    assert "CLICK may hold rungs of main.csv that you pasted" in _status(window)


def test_a_comparison_after_a_whole_copy_does_not_step_through_it(monkeypatch, copies) -> None:
    window = _exported(monkeypatch, _FOUR_TO_ONE, list(RUNGS), compared=False)
    window._select_row(MAIN)
    window._on_action()  # Copy, whole

    _change(window, SavedProgram(window.session, generation=1, csv_dir=Path("1"), note=""))

    assert window._current_step() is None
    assert _WHOLE in _status(window)


def test_a_click_save_without_the_copied_rungs_keeps_the_step_copied(monkeypatch, copies) -> None:
    """The user saves after the Copy and can paste before ClickNick has read the save."""
    window = _exported(monkeypatch, _coils("Y005", "Y002", "Y006", "Y007", "Y004"), list(RUNGS))
    window._on_action()  # Copy r1
    window._on_action()  # Next
    window._on_action()  # Copy r3, over rungs 3 to 4
    assert window._current_step() == PasteStep((3,), over=(3, 4), block=1)

    _save(window, _coils("Y001", "Y002", "Y006", "Y007", "Y004"))  # It holds r1 only

    assert window._current_step() == PasteStep((3,), over=(3, 4), block=0)
    assert window._copied
    assert (window._view_name, window._view_block) == ("main.csv", 0)
    assert _action(window) == "Next →"


@pytest.mark.parametrize("rebuilt", [False, True])
@pytest.mark.parametrize("what", ["edit and save", "insert and save", "failed build", "no session"])
def test_a_change_before_the_paste_does_not_forget_the_copy(
    monkeypatch, copies, what, rebuilt
) -> None:
    """CLICK may hold r2. A step over rungs 2 to 4 would then erase good rungs."""
    window = _mid_paste(monkeypatch)
    session = window.session
    if what.endswith("and save"):  # The user saves another change, and only then pastes
        click = {
            "edit and save": ["Y001", "Y011", "Y008", "Y009", "Y003", "Y010"],
            "insert and save": ["Y012", "Y001", "Y007", "Y008", "Y009", "Y003", "Y010"],
        }
        _save(window, _coils(*click[what]))
        assert _WHOLE in _status(window)
        assert "CLICK may hold rungs of main.csv that you pasted" in _status(window)
    elif what == "failed build":
        _change(window, SavedProgram(session, 2, save_count=1, building=True, note="reading"))
        assert window._copied
        _change(window, SavedProgram(session, 2, save_count=1, note="Could not build"))
    else:
        _save(window, _FOUR_TO_ONE)  # It holds no paste, so the step stays copied
        assert window._copied
        _change(window, SavedProgram())

    assert not window._copied
    assert window._current_step() is None
    assert window._unplaced == {"main.csv"}
    if rebuilt and what in ("failed build", "no session"):  # The same save can be read after all
        count = window._save_count
        _change(window, SavedProgram(session, 3, save_count=count, csv_dir=Path("1")))
        assert window._current_step() is None
        assert _WHOLE in _status(window)
    window.current = dataclasses.replace(
        window.current, generation=3, save_count=window._save_count
    )
    _save(window, _coils("Y001", "Y002", "Y003", "Y010"))  # CLICK holds the paste
    assert window._unplaced == set()
    assert window._current_step() == PasteStep((4,), over=(4,), block=0)
    assert _action(window) == "Load r4"


def test_a_rebuild_without_a_save_does_not_count_as_holding_the_copy(monkeypatch, copies) -> None:
    """CLICK has not saved since the Copy, so what the save holds was there before the paste."""
    window = _mid_paste(monkeypatch)
    count = window.current.save_count
    window.saves["2"] = _coils("Y001", "Y002", "Y003", "Y010")

    _change(window, SavedProgram(window.session, 2, save_count=count, csv_dir=Path("2")))

    assert not window._copied
    assert window._unplaced == {"main.csv"}
    assert _WHOLE in _status(window)


def test_a_save_that_holds_the_copied_rungs_and_another_edit_steps_on(monkeypatch, copies) -> None:
    window = _mid_paste(monkeypatch)

    _save(window, _coils("Y001", "Y002", "Y011", "Y010"))  # The paste, and Y003 -> Y011

    assert not window._copied
    assert window._unplaced == set()
    assert window._current_step() == PasteStep((3, 4), over=(3, 4), block=0)


@pytest.mark.parametrize(
    "saved",
    [
        ["Y001", "Y003", "Y011"],  # Deleted
        ["Y001", "Y007", "Y003", "Y011"],  # One of two deleted
        ["Y001", "Y012", "Y013", "Y003"],  # Edited, not deleted
    ],
)
def test_a_save_mid_delete_copies_the_program_whole(monkeypatch, copies, ask, saved) -> None:
    """An edited rung looks like a deleted one, so the save cannot show that the delete is done."""
    ask.return_value = True
    window = _exported(monkeypatch, _coils("Y001", "Y007", "Y008", "Y003"), _coils("Y001", "Y003"))
    window._changes["main.csv"] = _unread(window._changes["main.csv"], before=(2,))
    window._on_action()  # Delete rungs 2 to 3…, then OK
    assert window._copied

    _save(window, _coils(*saved))

    assert not window._copied
    assert window._unplaced == {"main.csv"}


def test_a_program_deleted_in_click_leaves_nothing_copied(monkeypatch, copies, ask) -> None:
    """The row of a program only in CLICK goes away once CLICK saves without it."""
    session, first, second = object(), Path("workspace/csv1"), Path("workspace/csv2")
    only = {"subroutines/old.csv": _rungs_removed(1)}
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=first, note=""),
        {
            first: _changes(dict.fromkeys(NAMES, False)),
            second: {**_changes(dict.fromkeys(NAMES, False)), "main.csv": _rungs_differ(1)},
        },
        only_in_click=only,
    )
    window._select_row(len(NAMES))
    assert window._items[window._current_idx][0] == "subroutines/old.csv"
    window._copied = True  # The user agreed to lose its comments
    only.clear()

    _change(window, SavedProgram(session, generation=2, save_count=1, csv_dir=second, note=""))

    assert not window._copied
    assert window._current_idx == MAIN
    assert _action(window) == "Load r1"


@pytest.mark.parametrize(
    ("select", "last"),
    [
        (("main.csv", [2]), 'Finish the step and click "Next"'),
        (
            ("subroutines/a.csv", None),
            'Finish the step and click "Next". Then click the row of subroutines/a.csv',
        ),
    ],
)
def test_a_rung_apply_that_stays_on_the_copied_step_says_why(
    monkeypatch, copies, select, last
) -> None:
    window = _mid_paste(monkeypatch)
    copied_message = _message(window)
    line = f"ClickNick stays on this step because CLICK may already hold it. {last}"

    window.reload(window._source, select=select)
    assert window._copied
    assert _message(window) == f"{line}\n{copied_message}".rstrip("\n")

    window.reload(window._source, select=select)  # A second apply adds no second line
    assert _message(window) == f"{line}\n{copied_message}".rstrip("\n")

    _export(window, list(RUNGS))  # An export asks for no row, so nothing needs explaining
    assert _message(window) == copied_message


def test_the_question_says_them_for_several_rungs(monkeypatch, copies, ask) -> None:
    click = _coils("Y005", "Y006", "Y003", "Y007", "Y008", "Y004")
    window = _on_main(monkeypatch, compare_rungs(click, _coils("Y001", "Y002", "Y003", "Y004")))
    window._on_action()  # Copy r1..2
    asked = "This step pastes 2 rungs of main.csv. Have you pasted them into CLICK?"
    assert window._pasted_question().startswith(asked)
    window._on_action()  # Next

    window._changes["main.csv"] = _unread(window._changes["main.csv"], before=(4,))
    asked = "This step deletes rungs 4 to 5 of main.csv. Have you deleted them in CLICK?"
    assert window._pasted_question().startswith(asked)


def test_the_answer_is_dropped_if_a_save_changes_the_step(monkeypatch, copies) -> None:
    window = _mid_paste(monkeypatch)

    def _save_meanwhile(*_args, **_kwargs) -> bool:
        _save(window, _coils("Y001", "Y002", "Y003", "Y010"))  # CLICK saved the paste
        return True

    monkeypatch.setattr(f"{MODULE}.messagebox.askyesnocancel", _save_meanwhile)
    window._toggle("main.csv", 0)

    assert window._pasted == {}
    assert window._skipped_in("main.csv") == 0
    assert _action(window) == "Load r4"


def test_a_window_that_closes_during_the_question_does_nothing_more(monkeypatch, copies) -> None:
    window = _mid_paste(monkeypatch)
    _answer(monkeypatch, True)
    window.winfo_exists = lambda: False
    window._files.reset_mock()
    window._card_view.reset_mock()

    _click_row(window, MAIN)

    window._files.select.assert_not_called()
    window._card_view.show.assert_not_called()
    assert window._pasted == {}


def test_an_old_encoding_without_a_rung_number_is_not_replaced_by_new_rungs(
    monkeypatch, copies
) -> None:
    """A step that only adds rungs pastes over a new empty rung."""
    window = _on_main(monkeypatch, _rungs_differ(1))
    change = dataclasses.replace(window._changes["main.csv"], legacy=(_legacy(None),))
    window._changes["main.csv"] = change

    assert window._legacy_line("main.csv", PasteStep((1,), above=1)).endswith("runs it as 4464.")


@pytest.mark.parametrize("what", ["copy", "delete"])
def test_a_save_during_the_comment_question_leaves_the_next_step_to_do(
    monkeypatch, copies, what
) -> None:
    """The answer is about the earlier step, so the step after the save is not copied."""
    session, first, second = object(), Path("workspace/csv1"), Path("workspace/csv2")
    base = _changes(dict.fromkeys(NAMES, False))
    click = {
        "copy": [RUNGS[0], *_coils("Y009"), *RUNGS[2:]],
        "delete": [RUNGS[0], *_coils("Y009"), *RUNGS[1:]],
    }[what]
    saved = [*RUNGS[:3], *_coils("Y011"), RUNGS[3]]
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=first, note=""),
        {
            first: {**base, "main.csv": _unread(compare_rungs(click, RUNGS), before=(2,))},
            second: {**base, "main.csv": _unread(compare_rungs(saved, RUNGS), before=(4,))},
        },
    )

    def _save_meanwhile(*_args, **_kwargs) -> bool:
        program = SavedProgram(session, generation=2, save_count=1, csv_dir=second, note="")
        _change(window, program)
        return True

    monkeypatch.setattr(f"{MODULE}.messagebox.askokcancel", _save_meanwhile)
    window._on_action()  # Copy or Delete, then OK

    assert copies == []
    assert not window._copied
    assert _action(window) == "Delete rung 4…"


# ---------------------------------------------------------------------------
# Comments that ClickNick could not read
# ---------------------------------------------------------------------------


@pytest.fixture
def ask(monkeypatch) -> Mock:
    """Answer Cancel to each question before a copy loses a comment that ClickNick could not read."""
    answer = Mock(return_value=False)
    monkeypatch.setattr(f"{MODULE}.messagebox.askokcancel", answer)
    return answer


# The end of the question before a step loses a comment that ClickNick could not read
KEEP = "To leave CLICK's rungs as they are, click Cancel and choose Keep as is above the left pane."


def _unread(
    change: ProgramChange, before: tuple[int | None, ...] = (), after: tuple[int | None, ...] = ()
) -> ProgramChange:
    """Return *change*, with CLICK's rungs *before* and the folder's rungs *after* recorded.

    ``program_save`` records each rung whose comment it left out, because laddercodec cannot
    read it.
    """
    return dataclasses.replace(change, unread_comments_before=before, unread_comments_after=after)


def test_a_step_paste_over_an_edited_rung_asks_before_it_erases_the_comment(
    monkeypatch, copies, ask
) -> None:
    """The user edits the rung's logic. The rung differs, and its step pastes no comment."""
    click = [RUNGS[0], *_coils("Y009"), *RUNGS[2:]]
    window = _on_main(monkeypatch, _unread(compare_rungs(click, RUNGS), before=(2,)))
    assert _action(window) == "Load r2"

    window._on_action()  # Copy, then Cancel

    assert copies == []
    assert _action(window) == "Load r2"
    assert ask.call_args.kwargs["default"] == messagebox.CANCEL
    assert ask.call_args.args == (
        "Unreadable rung comment",
        "ClickNick could not read the comment on rung 2 of main.csv in CLICK. When you paste, "
        f"CLICK loses that comment.\n\n{KEEP} Click OK to load the rungs anyway.",
    )

    ask.return_value = True
    window._on_action()  # Copy, then OK

    assert copies == [((RUNGS[1],), 2)]
    assert _action(window) == "Next →"


def test_a_step_that_leaves_the_rung_alone_asks_nothing(monkeypatch, copies, ask) -> None:
    click = [*RUNGS[:2], *_coils("Y009"), RUNGS[3]]
    window = _on_main(monkeypatch, _unread(compare_rungs(click, RUNGS), before=(2,)))

    window._on_action()  # Copy r3

    assert copies == [((RUNGS[2],), 3)]
    assert not ask.called


def test_a_step_that_deletes_a_moved_rung_asks_before_the_delete(monkeypatch, copies, ask) -> None:
    """The user moves CLICK's rung 1 below rung 3. The diff deletes it and adds a copy."""
    click = [RUNGS[2], *RUNGS[:2], RUNGS[3]]
    change = _unread(compare_rungs(click, RUNGS), before=(1,))
    assert [opcode[0] for opcode in change.opcodes] == ["delete", "equal", "insert", "equal"]
    window = _on_main(monkeypatch, change)
    assert _action(window) == "Delete rung 1…"
    assert _status(window).startswith("Delete rung 1 in CLICK\nmain.csv, step 1 of 2\n")
    assert _current_line(window) == (
        "ClickNick could not read CLICK's comment on rung 1. "
        'Click "Delete rung 1…" before you delete anything in CLICK.'
    )
    assert _told(window) == ""  # How to delete it comes after the OK
    assert not _next_enabled(window)
    assert _content(window).now_heading == "In CLICK now: the step deletes the red rung"
    assert (1, "goes", "out(Y003)  # Y003") in _pane(_content(window).panes.now)

    window._on_action()  # Delete rung 1…, then Cancel

    assert _action(window) == "Delete rung 1…"
    assert window._pasted == {}
    assert ask.call_args.args[1] == (
        "In this step, you delete CLICK's rung 1 of main.csv. ClickNick could not read the "
        "comment on rung 1 of main.csv in CLICK. That comment is lost with its rung. If you "
        "moved that rung, the copy that you paste has no comment.\n\n"
        f"{KEEP} Click OK. In CLICK, click rung 1's number and press Delete. Then click Next."
    )

    ask.return_value = True
    window._on_action()  # Delete rung 1…, then OK

    assert _action(window) == "Next →"
    assert _told(window) == (
        "In CLICK, click the rung number [1] to select the rung.\n"
        "To check the selection first, press [Ctrl+C]. ClickNick checks the copy against the "
        "red rungs in the left pane.\n"
        "If the selection does not match, do not delete. The delete may already be done. "
        "If it matches, press [Delete]."
    )
    assert _next_enabled(window)
    window._on_action()  # Next: the moved rung goes in
    assert _action(window) == "Load r3"
    window._on_action()
    assert copies == [((RUNGS[2],), 3)]
    assert ask.call_count == 2


def test_a_rung_from_another_click_window_asks_before_it_arrives_without_its_comment(
    monkeypatch, copies, ask
) -> None:
    """The other window's copy records the rungs whose comment its save left out."""
    window = _on_main(monkeypatch, _unread(_rungs_differ(3), after=(3,)))
    window._source = ProposalSource.other_click("Plant2")
    assert _action(window) == "Load r3"

    window._on_action()  # Copy, then Cancel

    assert copies == []
    assert ask.call_args.args[1] == (
        "ClickNick could not read the comment on rung 3 of main.csv from Plant2. When you "
        f"paste, that rung arrives without its comment.\n\n{KEEP} Click OK to load the rungs anyway."
    )


def test_whole_program_steps_through_a_program_with_an_unread_comment(
    monkeypatch, copies, ask
) -> None:
    """A whole paste writes every rung. The steps leave CLICK's rung 1 alone."""
    window = _on_main(monkeypatch, _unread(_rungs_differ(3), before=(1,)))

    _switch_copy(window, whole=True)

    assert _action(window) == "Load r3"
    assert _notes(window)[-1] == (
        "ClickNick steps through this program and does not copy it whole. ClickNick could not "
        "read some of its rung comments, and a whole paste would lose them. The steps leave the "
        "rungs that match alone."
    )
    window._on_action()
    assert copies == [((RUNGS[2],), 3)]
    assert not ask.called


def test_a_program_with_many_steps_and_an_unread_comment_is_stepped_through(
    monkeypatch, copies, ask
) -> None:
    window = _on_main(monkeypatch, _unread(_seven_steps(), after=(13,)))

    assert window._copied_whole_for_steps("main.csv") == 0
    assert "main.csv, step 1 of 7" in _status(window)
    window._on_action()
    assert copies == [((RUNGS[0],), 1)]
    assert not ask.called


def test_a_whole_paste_of_a_program_that_cannot_be_stepped_asks_first(
    monkeypatch, copies, ask
) -> None:
    """ClickNick cannot read all of CLICK's copy, so only a whole paste can write the program.

    A record with no rung number counts as touched by the whole paste.
    """
    detail = "ClickNick cannot read CLICK's copy of this program. laddercodec cannot read it."
    unreadable = _unreadable(None, instruction="", detail=detail)
    change = _unread(compare_rungs(RUNGS, RUNGS, [unreadable]), before=(1, None))
    window = _on_main(monkeypatch, change)
    assert window._current_step() is None

    window._on_action()  # Copy, then Cancel

    assert copies == []
    assert ask.call_args.args[1] == (
        "ClickNick could not read the comment on rung 1 of main.csv in CLICK. ClickNick could "
        "not read a rung comment in CLICK's copy of main.csv, and it cannot tell which rung "
        "holds it. When you paste, CLICK loses those comments.\n\nClick Cancel to leave "
        "CLICK as it is. Click OK to load the rungs anyway."
    )

    ask.return_value = True
    window._on_action()  # Copy, then OK

    assert copies == [(RUNGS, 1)]


def test_a_whole_paste_after_a_new_export_asks_first(monkeypatch, copies, ask) -> None:
    """CLICK holds pastes that ClickNick cannot place, so it copies the program whole."""
    window = _on_main(monkeypatch, _unread(_rungs_differ(3), before=(1,)))
    window._unplaced.add("main.csv")
    window._select_row(MAIN)
    assert _action(window) == "Load"

    window._on_action()  # Copy, then Cancel

    assert copies == []
    assert "rung 1 of main.csv in CLICK" in ask.call_args.args[1]


def test_a_whole_paste_of_a_program_new_to_click_asks_about_the_folders_rungs(
    monkeypatch, copies, ask
) -> None:
    change = _unread(compare_rungs([], RUNGS), after=(2, 4))
    window = _on_main(monkeypatch, change, missing=frozenset({"main.csv"}))

    window._on_action()  # Copy, then Cancel

    assert copies == []
    assert ask.call_args.args[1] == (
        "ClickNick could not read the comments on rungs 2, 4 of main.csv from bundle. When "
        "you paste, those rungs arrive without their comments.\n\nClick Cancel to leave "
        "CLICK as it is. Click OK to load the rungs anyway."
    )


def test_a_paste_over_several_rungs_asks_about_every_comment_that_it_erases(
    monkeypatch, copies, ask
) -> None:
    click = _coils("Y001", "Y007", "Y008", "Y009", "Y003", "Y004")
    window = _on_main(monkeypatch, _unread(compare_rungs(click, RUNGS), before=(3, 4)))
    assert _action(window) == "Load r2"

    window._on_action()  # Copy, then Cancel

    assert copies == []
    assert ask.call_args.args[1] == (
        "ClickNick could not read the comments on rungs 3 to 4 of main.csv in CLICK. When you "
        f"paste, CLICK loses those comments.\n\n{KEEP} Click OK to load the rungs anyway."
    )


def test_a_question_names_the_comments_on_both_sides(monkeypatch, copies, ask) -> None:
    """CLICK's rung 2 and the folder's rung 2 each have a comment that ClickNick could not read."""
    click = [RUNGS[0], *_coils("Y009"), *RUNGS[2:]]
    window = _on_main(monkeypatch, _unread(compare_rungs(click, RUNGS), before=(2,), after=(2,)))

    window._on_action()  # Copy, then Cancel

    assert ask.call_args.args[1] == (
        "ClickNick could not read the comment on rung 2 of main.csv in CLICK. When you paste, "
        "CLICK loses that comment.\n\nClickNick could not read the comment on rung 2 of "
        "main.csv from bundle. When you paste, that rung arrives without its comment.\n\n"
        f"{KEEP} Click OK to load the rungs anyway."
    )


def test_a_step_that_deletes_rungs_names_the_one_with_an_unread_comment(
    monkeypatch, copies, ask
) -> None:
    window = _on_main(monkeypatch, _unread(_rungs_removed(3, 4), before=(4,)))

    assert _action(window) == "Delete rungs 3 to 4…"
    assert _current_line(window) == (
        'ClickNick could not read CLICK\'s comment on rung 4. Click "Delete rungs 3 to 4…" '
        "before you delete anything in CLICK."
    )
    window._on_action()  # Delete rungs 3 to 4…, then Cancel
    assert ask.call_args.args[1].startswith(
        "In this step, you delete CLICK's rungs 3 to 4 of main.csv. ClickNick could not read "
        "the comment on rung 4 of main.csv in CLICK."
    )
    assert ask.call_args.args[1].endswith(
        "Click OK. In CLICK, click rung 3's number and press Shift+Down until rung 4 is "
        "shaded too. Press Delete. Then click Next."
    )


def _empty_main(window) -> None:
    """Empty main.csv in the folder, and show its row again."""
    window._programs["main.csv"] = ProposedProgram("main.csv", Path("main.csv"), (), 0)
    window._select_row(MAIN)


def test_a_whole_copy_of_an_empty_program_asks_before_the_delete(monkeypatch, copies, ask) -> None:
    """ClickNick cannot read all of CLICK's copy, so the program is copied whole.

    The folder's copy has no rungs, so the user deletes CLICK's rungs, and pastes nothing.
    """
    detail = "ClickNick cannot read CLICK's copy of this program. laddercodec cannot read it."
    unreadable = _unreadable(None, instruction="", detail=detail)
    change = _unread(compare_rungs(RUNGS, [], [unreadable]), before=(None,))
    window = _on_main(monkeypatch, change)
    _empty_main(window)
    assert _action(window) == "Delete all rungs…"
    assert _status(window).startswith(
        "Delete every rung of main.csv in CLICK\nIt has no rungs in this folder\n"
    )
    assert _current_line(window) == (
        "ClickNick could not read a rung comment in CLICK's copy of main.csv. "
        'Click "Delete all rungs…" before you delete anything in CLICK.'
    )
    assert _told(window) == ""
    assert not _next_enabled(window)

    window._on_action()  # Delete all rungs…, then Cancel

    assert _action(window) == "Delete all rungs…"
    assert "main.csv" not in window._done
    assert ask.call_args.args[1] == (
        "In this step, you delete every rung of main.csv in CLICK. ClickNick could not read a "
        "rung comment in CLICK's copy of main.csv, and it cannot tell which rung holds it. That "
        "comment is lost with its rung. If you moved that rung, the copy that you paste has no "
        "comment.\n\nClick Cancel to leave CLICK as it is. Click OK. In CLICK, click rung "
        "1's number and press Shift+Down until the last rung is shaded too. Press Delete. "
        "Then click Next."
    )

    ask.return_value = True
    window._on_action()  # Delete all rungs…, then OK
    assert _action(window) == "Next →"
    window._on_action()  # Next
    assert "main.csv" in window._done
    assert copies == []


def test_a_whole_copy_of_an_empty_program_after_a_new_export_asks_first(
    monkeypatch, copies, ask
) -> None:
    window = _on_main(monkeypatch, _unread(_rungs_removed(1, 2, 3, 4), before=(2,)))
    window._unplaced.add("main.csv")
    _empty_main(window)
    assert _action(window) == "Delete all rungs…"

    window._on_action()  # Delete all rungs…, then Cancel

    assert "main.csv" not in window._done
    assert "the comment on rung 2 of main.csv in CLICK" in ask.call_args.args[1]


def test_deleting_a_program_only_in_click_asks_first(monkeypatch, ask) -> None:
    """The user renamed the subroutine. CLICK's copy goes, and the new one has no comment."""
    session, csv_dir = object(), Path("before/csv")
    old = _unread(compare_rungs(_coils("Y009", "Y010"), []), before=(2,))
    window = _window(
        monkeypatch,
        SavedProgram(session, generation=1, csv_dir=csv_dir, note=""),
        {csv_dir: _changes(dict.fromkeys(NAMES, False))},
        only_in_click={"subroutines/old.csv": old},
    )
    window._select_row(OLD)
    assert _action(window) == "Delete program…"
    _assert_asks_first(window)

    window._on_action()  # Delete program…, then Cancel

    assert "subroutines/old.csv" not in window._done
    assert ask.call_args.args[1] == (
        "In this step, you delete subroutine old in CLICK. ClickNick could not read the comment "
        "on rung 2 of subroutines/old.csv in CLICK. That comment is lost with its rung. If you "
        "renamed the program or moved that rung, the copy that you paste has no comment.\n\n"
        "To keep the program, click Cancel and choose Keep as is above the left pane. Click OK. In "
        "CLICK, make sure that the main program no longer calls subroutine old. After that, "
        "right-click subroutine old in the list of programs and click Delete. Then click Next."
    )

    _keep_other_side(window)  # Keep the program in CLICK
    assert _action(window) == "Next →"
    _keep_other_side(window)  # Delete it again

    ask.return_value = True
    window._on_action()  # Delete program…, then OK
    assert _action(window) == "Next →"
    window._on_action()  # Next
    assert "subroutines/old.csv" in window._done
    assert ask.call_count == 2


def test_an_empty_subroutine_from_a_folder_without_main_asks_before_the_delete(
    monkeypatch, copies, ask
) -> None:
    """Nothing is compared, but CLICK's record shows that CLICK has the subroutine."""
    monkeypatch.setattr(
        f"{MODULE}.compare_bundle",
        lambda _programs, _csv_dir, **_options: BundleComparison(
            unread_comments={"subroutines/a.csv": (2,)}
        ),
    )
    window = _bare_window(["subroutines/a.csv"])
    window._programs["subroutines/a.csv"] = ProposedProgram(
        "subroutines/a.csv", Path("subroutines/a.csv"), (), 0
    )
    window._get_saved_program = lambda: SavedProgram(
        object(), generation=1, csv_dir=Path("workspace/csv"), note=""
    )
    window._compare_with_click()

    window._select_row(0)

    assert _action(window) == "Delete all rungs…"
    assert _status(window).startswith(
        "Delete every rung of subroutines/a.csv in CLICK\nIt has no rungs in this folder\n"
    )
    assert _current_line(window) == (
        "ClickNick could not read CLICK's comment on rung 2. "
        'Click "Delete all rungs…" before you delete anything in CLICK.'
    )
    assert not _next_enabled(window)
    assert _add_sub_state(window) == "disabled"
    window._on_action()  # Delete all rungs…, then Cancel
    assert ask.called
    assert "subroutines/a.csv" not in window._done

    ask.return_value = True
    window._on_action()  # Delete all rungs…, then OK

    assert _action(window) == "Next →"
    assert _told(window) == _DELETE_ALL
    assert _add_sub_state(window) == "disabled"


def test_an_empty_program_already_pasted_asks_nothing(monkeypatch, copies, ask) -> None:
    """The folder was read again after the paste. CLICK has deleted the rungs already."""
    change = _unread(_rungs_removed(1, 2, 3, 4), before=(2,))
    window = _on_main(monkeypatch, change)
    window._pasted["main.csv"] = frozenset(change.differences)
    _empty_main(window)

    assert _action(window) == "Next →"
    assert "to go on. To paste a difference, choose Use change above the right pane." in _status(
        window
    )
    window._on_action()  # Next
    assert "main.csv" in window._done
    assert not ask.called


def test_a_whole_copy_from_a_folder_without_main_asks_first(monkeypatch, copies, ask) -> None:
    """Nothing is compared without main.csv, but CLICK's record still names the rung."""
    monkeypatch.setattr(
        f"{MODULE}.compare_bundle",
        lambda _programs, _csv_dir, **_options: BundleComparison(
            unread_comments={"subroutines/a.csv": (2,)}
        ),
    )
    window = _bare_window(["subroutines/a.csv"])
    window._get_saved_program = lambda: SavedProgram(
        object(), generation=1, csv_dir=Path("workspace/csv"), note=""
    )
    window._compare_with_click()

    assert window._copy_rungs(0, None) is False

    assert copies == []
    assert ask.call_args.args[1] == (
        "ClickNick could not read the comment on rung 2 of subroutines/a.csv in CLICK. When you "
        "paste, CLICK loses that comment.\n\nClick Cancel to leave CLICK as it is. Click OK to "
        "load the rungs anyway."
    )


# ---------------------------------------------------------------------------
# Ignore comment spacing
# ---------------------------------------------------------------------------


def _spaced(*numbers: int) -> list[Rung]:
    """Return RUNGS with spaces before the comments of the rungs *numbers*."""
    return [
        dataclasses.replace(rung, comment=f"  {rung.comment}") if number in numbers else rung
        for number, rung in enumerate(RUNGS, start=1)
    ]


def _recoiled(rungs: Sequence[Rung], *numbers: int) -> list[Rung]:
    return [
        dataclasses.replace(rung, instructions=(Coil(f"C{number}"),)) if number in numbers else rung
        for number, rung in enumerate(rungs, start=1)
    ]


def _flip(window, *, ignore: bool) -> None:
    window._ignore_spacing_var.set(ignore)
    window._on_ignore_spacing()


def _review_state(window) -> tuple:
    """Return a copy of what a flip could change, and what the window shows."""
    return (
        dict(window._changes),
        dict(window._skipped),
        dict(window._pasted),
        dict(window._basis),
        set(window._unplaced),
        set(window._done),
        set(window._viewed),
        set(window._flipped_in_click),
        set(window._step_through),
        window._nicknames_skipped,
        window._copied,
        window._current_idx,
        (window._view_name, window._view_block),
        window._message,
    )


def _spacing_window(monkeypatch, *, spaced: tuple[int, ...], changed: tuple[int, ...]):
    """Return a window whose main.csv differs in the spacing and in the logic of some rungs."""
    return _exported(monkeypatch, _recoiled(_spaced(*spaced), *changed), RUNGS)


def test_a_program_that_differs_only_in_spacing_is_up_to_date_until_the_option_is_off(
    monkeypatch, copies
) -> None:
    window = _spacing_window(monkeypatch, spaced=(1, 3), changed=())
    assert not window._needs_paste("main.csv")
    assert window._settled()

    _flip(window, ignore=False)
    assert window._click_label("main.csv") == "2 changed"
    assert _action(window) == "Load r1"
    window._on_action()
    assert copies[-1][0] == (RUNGS[0],)
    window._copied = False

    _flip(window, ignore=True)
    assert window._settled()
    assert window._click_label("main.csv") == "Up to date"


def test_a_flip_starts_the_review_over(monkeypatch, copies) -> None:
    window = _spacing_window(monkeypatch, spaced=(3,), changed=(1, 4))
    window._toggle("main.csv", 1)
    window._flipped_in_click = {"subroutines/z.csv"}
    window._viewed = {"main.csv", "subroutines/a.csv"}
    ask = Mock(return_value=True)
    monkeypatch.setattr(f"{MODULE}.messagebox.askokcancel", ask)
    window.winfo_exists = lambda: True

    _flip(window, ignore=False)

    ask.assert_called_once()
    assert "starts the review over" in ask.call_args.args[1]
    assert window._ignore_spacing_var.get() is False
    assert window._skipped_count() == 0
    assert window._flipped_in_click == set()
    assert window._viewed == {"main.csv"}  # The pane shows its first step
    assert _action(window) == "Load r1"

    _flip(window, ignore=True)  # There is nothing to lose, so there is no question

    ask.assert_called_once()
    assert window._skipped_count() == 0


def test_a_flip_clears_the_done_marks_of_saved_programs(monkeypatch, copies) -> None:
    window = _spacing_window(monkeypatch, spaced=(3,), changed=(1,))
    window._done = {"subroutines/a.csv"}
    monkeypatch.setattr(f"{MODULE}.messagebox.askokcancel", Mock(return_value=True))
    window.winfo_exists = lambda: True

    _flip(window, ignore=False)

    assert window._done == set()


@pytest.mark.parametrize("lose", ["skip", "done", "nicknames", "kept", "step"])
def test_cancel_puts_the_option_back_and_changes_nothing(monkeypatch, copies, lose: str) -> None:
    window = _spacing_window(monkeypatch, spaced=(3,), changed=(1, 4))
    if lose == "skip":
        window._toggle("main.csv", 1)
    elif lose == "done":
        window._done.add("subroutines/a.csv")
    elif lose == "step":
        window._step_through.add("main.csv")
    elif lose == "nicknames":
        window._nicknames_skipped = True
    else:
        window._flipped_in_click.add("subroutines/z.csv")
    before = _review_state(window)
    asked: list[bool] = []

    def cancel(*_args, **_kwargs) -> bool:
        # The option has its old setting while the question is open
        asked.append(window._ignore_spacing_var.get())
        return False

    monkeypatch.setattr(f"{MODULE}.messagebox.askokcancel", cancel)

    _flip(window, ignore=False)

    assert asked == [True]
    assert window._ignore_spacing_var.get() is True
    assert _review_state(window) == before


def test_a_save_that_closes_the_window_under_the_question_ends_the_flip(
    monkeypatch, copies
) -> None:
    window = _spacing_window(monkeypatch, spaced=(3,), changed=(1, 4))
    window._toggle("main.csv", 1)
    before = _review_state(window)
    monkeypatch.setattr(f"{MODULE}.messagebox.askokcancel", Mock(return_value=True))
    window.winfo_exists = lambda: False

    _flip(window, ignore=False)

    assert _review_state(window) == before


@pytest.mark.parametrize("case", ["pasted", "copied", "unplaced", "new subroutine"])
def test_a_flip_is_refused_while_click_may_hold_unsaved_rungs(
    monkeypatch, copies, case: str
) -> None:
    click = _coils("Y001", "Y007", "Y008", "Y005")
    window = _exported(monkeypatch, click, _coils("Y001", "Y002", "Y005"))
    if case == "unplaced":
        window._unplaced.add("main.csv")
    elif case == "new subroutine":
        window._adding_subroutine = True
    else:
        window._on_action()  # Copy r2
    if case == "pasted":
        window._on_action()  # Next: pasted over rungs 2 to 3
        assert window._pasted
    before = _review_state(window)
    show, ask = Mock(), Mock()
    monkeypatch.setattr(f"{MODULE}.messagebox.showinfo", show)
    monkeypatch.setattr(f"{MODULE}.messagebox.askokcancel", ask)

    _flip(window, ignore=False)

    ask.assert_not_called()
    show.assert_called_once()
    step = case in ("copied", "new subroutine")
    assert ("Finish it" if step else "Save in CLICK first") in show.call_args.args[1]
    assert window._ignore_spacing_var.get() is True
    assert _review_state(window) == before

    if case == "pasted":
        _save(window, _coils("Y001", "Y002", "Y005", "Y006"))
        monkeypatch.setattr(f"{MODULE}.messagebox.askokcancel", Mock(return_value=True))
        window.winfo_exists = lambda: True
        _flip(window, ignore=False)
        assert window._ignore_spacing_var.get() is False


def test_a_new_export_that_changes_only_spacing_keeps_the_done_mark(monkeypatch, copies) -> None:
    window = _spacing_window(monkeypatch, spaced=(), changed=(1,))
    window._on_action()  # Copy r1
    window._on_action()  # Next

    _export(window, _spaced(1))

    assert window._done == {"main.csv"}


def test_new_spacing_in_a_program_pasted_whole_unread_takes_its_done_mark(
    monkeypatch, copies
) -> None:
    """ClickNick pasted all of that program's comments, so a spacing change is left to paste."""
    window = _spacing_window(monkeypatch, spaced=(), changed=(1,))
    unread = LegacyEncoding("main.csv", "Main Program", 1, "", "", "x", unreadable=True)
    window._changes["main.csv"] = compare_rungs(RUNGS, RUNGS, (unread,), ignore_spacing=True)
    window._done = {"main.csv"}

    _export(window, _spaced(3))

    assert window._done == set()


def test_a_save_is_checked_under_the_option(monkeypatch, copies) -> None:
    """CLICK's save holds the paste, and the spacing that it still lacks keeps nothing open."""
    window = _spacing_window(monkeypatch, spaced=(3,), changed=(1,))
    window.saves["2"] = _spaced(3)

    _change(
        window,
        SavedProgram(window.session, generation=2, save_count=1, csv_dir=Path("2"), note=""),
    )

    window.destroy.assert_called_once_with()


# ---------------------------------------------------------------------------
# The Ctrl+C check of the selection in CLICK
# ---------------------------------------------------------------------------

# After Y001, CLICK has three rungs where the proposal has three others
_CLICK = _coils("Y001", "Y007", "Y008", "Y009")


def _click_copies(monkeypatch, window, *rungs: Rung | None) -> None:
    """Act as if the user copied *rungs* in CLICK, and the watch saw it.

    The real clipboard is never read: the read returns nothing, and the decode returns
    *rungs*. A single None stands for a copy that ClickNick cannot read.
    """
    copied = None if rungs == (None,) else CopiedRungs(tuple(rungs))
    monkeypatch.setattr(f"{MODULE}.read_from_clipboard", lambda: b"")
    monkeypatch.setattr(f"{MODULE}.decode_copied", lambda _data: copied)
    window._on_click_copy()


def test_the_card_watches_for_a_copy_only_while_it_asks_for_one(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    assert window._copy_watch.method_calls[-1][0] == "start"

    window._on_action()  # Copy
    window._on_action()  # Next: main.csv is done

    assert window._copy_watch.method_calls[-1][0] == "stop"


def test_a_whole_program_has_no_check(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _seven_steps())

    assert window._copy_watch.method_calls[-1][0] == "stop"


def test_a_matching_selection_puts_the_new_rungs_on_the_clipboard(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))

    _click_copies(monkeypatch, window, *_CLICK[1:])

    assert copies == [(RUNGS[1:], 2)]
    assert (
        "Selection matches rungs [2] to [4]. The new rungs are on the clipboard. Press [Ctrl+V]."
    ) in _status(window)
    assert _current_line(window).startswith("If the selection does not match, do not paste.")
    # The paste may now be in CLICK, so leaving the step and Restart both ask first
    assert window._maybe_pasted()
    assert window._restart_question()


def test_a_selection_that_does_not_match_leaves_the_clipboard_alone(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))

    _click_copies(monkeypatch, window, *_CLICK[1:3])

    assert copies == []
    assert _status(window).startswith(
        "Replace rungs 2 to 4 in CLICK with 3 new rungs\nmain.csv, step 1 of 1\n"
        "The selection does not match. You selected rungs [2] to [3]. That is one rung too "
        "few. This step also replaces rung [4]. The clipboard holds what you copied in CLICK. "
        "Select rungs [2] to [4] and press [Ctrl+C] again."
    )
    assert not window._maybe_pasted()
    assert window._restart_question() == ""


def test_a_mismatch_after_copy_says_the_copy_is_gone(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    window._on_action()  # Copy

    _click_copies(monkeypatch, window, *_CLICK[1:3])

    assert (
        "You copied rungs in CLICK, and they replaced the 3 new rungs on the clipboard."
    ) in _status(window)
    # The user may have pasted before the copy in CLICK
    assert window._maybe_pasted()


def test_the_copy_is_gone_only_on_the_step_where_it_went(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    window._on_action()  # Copy
    _click_copies(monkeypatch, window, *RUNGS[1:3])  # Not an empty rung
    assert "replaced the 1 new rung on the clipboard" in _status(window)

    window._on_action()  # Next
    # As when the folder is read again and the copied step stays (_keep_copy)
    window._copied = True
    window._update_card()

    assert "The clipboard no longer holds the 2 new rungs." in _status(window)
    assert "replaced" not in _status(window)


def test_the_same_rungs_in_another_program_are_not_copied(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    window._changes["subroutines/a.csv"] = compare_rungs(_CLICK, _CLICK)

    _click_copies(monkeypatch, window, *_CLICK[1:])

    assert copies == []
    assert "Selection matches" not in _status(window)
    assert (
        "The content matches, but CLICK has the same rungs in another place too. "
        "subroutines/a.csv also has them. Check that you selected rungs [2] to [4] in "
        'main.csv. Then click "Load rungs" here, and press [Ctrl+V].'
    ) in _status(window)
    assert not _next_enabled(window)


def _only_in_click(window) -> str:
    """CLICK has a program that the folder lacks, and it holds the rungs of the step."""
    window._only_in_click["subroutines/old.csv"] = compare_rungs(_CLICK[1:], [])
    return "subroutines/old.csv also has them."


def _left_out(window) -> str:
    """The folder's CSV of b.csv could not be read, so ClickNick did not read CLICK's."""
    name = "subroutines/b.csv"
    window._programs[name] = ProposedProgram(name, Path(name), None, 0)
    del window._changes[name]
    return f"ClickNick does not know the rungs of {name} in CLICK."


def _unplaced(window) -> str:
    """CLICK holds pastes of a.csv that ClickNick cannot place."""
    window._unplaced.add("subroutines/a.csv")
    return "ClickNick does not know the rungs of subroutines/a.csv in CLICK."


def _unreadable_in_click(window) -> str:
    """ClickNick cannot read all of CLICK's copy of c.csv, a program in the comparison."""
    name = "subroutines/c.csv"
    window._changes[name] = compare_rungs(_CLICK, _CLICK, [_unreadable(2)])
    return f"ClickNick does not know the rungs of {name} in CLICK."


@pytest.mark.parametrize("other", [_only_in_click, _left_out, _unplaced, _unreadable_in_click])
def test_a_program_that_may_hold_the_rungs_rules_out_a_match(monkeypatch, copies, other) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    said = other(window)

    _click_copies(monkeypatch, window, *_CLICK[1:])

    assert copies == []
    assert "Selection matches" not in _status(window)
    assert said in _status(window)
    assert 'Then click "Load rungs" here, and press [Ctrl+V].' in _status(window)


def test_an_unknown_program_keeps_one_rung_too_many(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    said = _unreadable_in_click(window)

    # The step replaces rungs 2 to 4, and the copy is rungs 1 to 4
    _click_copies(monkeypatch, window, *_CLICK)

    assert copies == []
    assert "That is one rung too many." in _status(window)
    assert said in _status(window)
    assert not _next_enabled(window)


# ---------------------------------------------------------------------------
# The toolbar row and the full card
# ---------------------------------------------------------------------------


def _preferences() -> dict:
    return json.loads(review_changes_window._preferences_path().read_text(encoding="utf-8"))


def test_the_toolbar_row_shows_the_state_of_the_check(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    assert window._card().check == "wait"

    _click_copies(monkeypatch, window, *_CLICK)
    card = window._card()
    assert card.check == "differs"
    assert plain(card.status) == (
        "You copied rungs [1] to [4]: one rung too many. Select rungs [2] to [4]."
    )
    # The full message stays on the card
    assert "That is one rung too many." in plain(card.message)

    _click_copies(monkeypatch, window, *_CLICK[1:])
    assert (window._card().check, window._card().status) == ("match", "")

    _click_copies(monkeypatch, window, None)
    assert window._card().check == "unknown"


def test_a_step_with_no_check_shows_no_mark(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _seven_steps())

    assert window._card().check == ""


def test_the_full_card_shows_at_every_step_until_the_user_hides_it(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 5))
    assert window._card_open(window._card())

    window._on_action()  # Copy
    window._on_action()  # Next
    window._on_action()  # Copy
    window._on_action()  # Next
    assert window._card_open(window._card())


def test_the_users_choice_holds_and_keeps_the_other_preferences(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    review_changes_window._save_copy_whole(True)
    window._card_view.is_open = True

    window._on_toggle_card()  # F1 or "Hide steps"

    assert _preferences() == {"copy_whole_program": True, "full_card": False}
    assert not window._card_open(window._card())
    window._card_view.set_open.assert_called_with(False)


def test_a_decision_opens_the_card_until_the_user_closes_it(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    window._card_choice = False
    card = dataclasses.replace(window._card(), decision=True)
    assert window._card_open(card)

    window._card_view.is_open = True
    window._on_toggle_card()

    assert not window._card_open(card)


def test_a_mismatch_leaves_the_card_as_it_was(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    window._card_choice = False

    _click_copies(monkeypatch, window, *_CLICK)

    assert not window._card_open(window._card())


def test_the_notes_button_opens_the_card_at_this_step_only(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3))
    review_changes_window._save_preferences(full_card=False)
    window._card_choice = False

    window._on_open_notes()

    assert window._card_open(window._card())
    window._card_view.set_open.assert_called_with(True)
    # The saved choice stays closed
    assert _preferences() == {"full_card": False}
    assert window._card_choice is False
    # At the next step the card is closed again
    window._on_action()  # Copy
    window._on_action()  # Next
    assert not window._card_open(window._card())


def test_an_unknown_program_rules_out_the_paste(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    _unplaced(window)

    _click_copies(monkeypatch, window, *RUNGS[1:])

    assert "Do not paste again" not in _status(window)
    assert not _next_enabled(window)


def test_a_moved_rung_is_not_taken_as_the_paste(monkeypatch, copies) -> None:
    """CLICK holds the new rung Y001 at rung 4. A copy of it says so, and Next stays off."""
    window = _on_main(monkeypatch, compare_rungs([*RUNGS[1:], RUNGS[0]], RUNGS))
    assert _status(window).startswith("Add 1 rung above rung 1 in CLICK\n")

    _click_copies(monkeypatch, window, RUNGS[0])

    assert copies == []
    assert "Do not paste again" not in _status(window)
    assert "You copied rung [4]. It is not empty." in _status(window)
    assert not _next_enabled(window)


def test_no_copy_is_checked_while_a_question_is_open(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    checked: list[str] = []

    def question(*_args, **_kwargs) -> bool:
        _click_copies(monkeypatch, window, *_CLICK[1:])
        checked.append(_status(window))
        return False

    monkeypatch.setattr(f"{MODULE}.messagebox.askyesno", question)
    idle: list = []
    window.after_idle = idle.append  # The test window has no Tk to run it
    window._copied = True  # So Restart asks
    window._on_restart()

    assert checked
    assert copies == []
    assert "Selection matches" not in checked[0]
    # Once the box is closed, the card says that the copy was not checked
    (say,) = idle
    say()
    assert (
        "ClickNick did not check the rungs that you copied while a question was open. "
        "Press [Ctrl+C] in CLICK again."
    ) in _status(window)


def test_a_copy_of_the_new_rungs_turns_next_on(monkeypatch, copies) -> None:
    """The user copied the step's new rungs in CLICK, so the paste may already be there."""
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    assert not _next_enabled(window)

    _click_copies(monkeypatch, window, *RUNGS[1:])

    assert copies == []
    assert "Do not paste again" in _status(window)
    assert _next_enabled(window)
    assert window._maybe_pasted()


def test_a_copy_that_cannot_be_read_falls_back_to_the_eye(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))

    _click_copies(monkeypatch, window, None)

    assert copies == []
    assert (
        "ClickNick cannot read a rung that you copied, so it cannot check the selection. "
        "The clipboard holds what you copied in CLICK. Compare the selection with the red "
        'rungs by eye. Then click "Load rungs" here, and press [Ctrl+V].'
    ) in _status(window)


def test_after_a_load_the_card_still_names_the_button_to_load_again(monkeypatch, copies) -> None:
    """Load rungs stays on the card after a load, so the card names it alone."""
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    window._on_load()

    _click_copies(monkeypatch, window, None)

    assert 'Then click "Load rungs" here, and press [Ctrl+V].' in _status(window)


def test_a_matching_delete_says_to_press_delete(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_removed(2, 3))

    _click_copies(monkeypatch, window, *RUNGS[1:3])

    assert copies == []
    assert "Selection matches rungs [2] to [3]. Press [Delete]." in _status(window)
    assert _current_line(window).startswith("If the selection does not match, do not delete.")
    assert not window._maybe_pasted()


def test_an_add_step_checks_for_one_empty_rung(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))

    _click_copies(monkeypatch, window, empty_rung(""))

    assert copies == [((RUNGS[0],), 1)]
    assert (
        "Selection is an empty rung. Check that it is rung [1]. The new rungs are on the "
        "clipboard. Press [Ctrl+V]."
    ) in _status(window)


def test_a_match_on_a_step_that_asks_about_a_comment_asks_nothing(monkeypatch, copies, ask) -> None:
    click = [*RUNGS[:2], *_coils("Y009"), RUNGS[3]]
    window = _on_main(monkeypatch, _unread(compare_rungs(click, RUNGS), before=(3,)))

    _click_copies(monkeypatch, window, click[2])

    assert copies == []
    assert not ask.called
    assert (
        'Selection matches rung [3]. Click "Load rung" here, and answer the question. '
        "Then press [Ctrl+V]."
    ) in _status(window)


def test_a_copy_off_the_step_is_not_checked(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    window._on_action()  # Copy
    window._on_action()  # Next: main.csv is done
    told = _status(window)

    _click_copies(monkeypatch, window, *_CLICK[1:])

    assert copies == [(RUNGS[1:], 2)]
    assert _status(window) == told


def _option_states(window) -> dict[str, str]:
    return {
        call.args[0]: call.kwargs["state"]
        for call in window._options_menu.entryconfigure.call_args_list
        if "state" in call.kwargs
    }


def test_the_options_are_grey_while_a_copied_step_waits_for_next(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3))
    window._source_dir = Path("src/plc")
    window._restore_edits = Mock()

    window._sync_options()
    assert set(_option_states(window).values()) == {"normal"}

    window._on_action()  # Copy
    window._options_menu.entryconfigure.reset_mock()
    window._sync_options()
    assert _option_states(window) == {
        "Copy: Changed rungs": "disabled",
        "Copy: Whole program": "disabled",
        "Show nicknames in math": "disabled",
        "Ignore comment spacing": "disabled",
        "Restore Edits from Backup...": "disabled",
    }

    window._on_action()  # Next
    window._options_menu.entryconfigure.reset_mock()
    window._sync_options()
    assert set(_option_states(window).values()) == {"normal"}


class _TagStore:
    """A store with *dirty* rows that are not synced yet."""

    def __init__(self, dirty: set[int], *, errors: bool = False) -> None:
        self.dirty = set(dirty)
        self.errors = errors
        self.base_state: dict[int, AddressRow] = {}
        self.visible_state: dict[int, AddressRow] = {}

    def add_observer(self, _callback) -> None:
        pass

    def remove_observer(self, _callback) -> None:
        pass

    def get_dirty_keys(self) -> set[int]:
        return set(self.dirty)

    def has_errors(self) -> bool:
        return self.errors


def _tags_window(tmp_path: Path, store: _TagStore | None):
    source_dir = tmp_path / "src" / "plc"
    source_dir.mkdir(parents=True, exist_ok=True)
    window = _folder_window(tmp_path, source_dir)
    window._get_project_store = lambda: store
    window._make_tags_sheet = Mock()
    synced: list[set[int]] = []

    def sync() -> set[int]:
        assert store is not None
        synced.append(store.get_dirty_keys())
        keys, store.dirty = store.dirty, set()
        return keys

    window._sync_edits = sync
    return window, synced


def test_the_workspace_starts_on_tags_that_are_not_synced(tmp_path: Path) -> None:
    window, _synced = _tags_window(tmp_path, _TagStore({1, 2}))

    window._start()

    assert window._items[window._current_idx][0] == "Tags"
    card = window._step_card()
    assert card.title == "Sync the tags (2 rows)"
    assert window._detail("Tags", 0) == "2 rows to Sync"
    assert window._step_kind("Tags", None) == "tags"


def test_sync_on_the_tags_row_writes_the_edits_and_goes_on_to_the_rungs(tmp_path: Path) -> None:
    window, synced = _tags_window(tmp_path, _TagStore({1, 2}))
    window._start()

    window._on_action()

    assert synced == [{1, 2}]
    assert window._items[window._current_idx][0] == "main.csv"
    assert window._message == "Synced 2 rows to CLICK's database."
    assert window._detail("Tags", 0) == "Synced"


def test_sync_refuses_rows_with_errors(tmp_path: Path) -> None:
    window, synced = _tags_window(tmp_path, _TagStore({1}, errors=True))
    window._start()

    window._on_action()

    assert synced == []
    assert window._items[window._current_idx][0] == "Tags"
    assert window._message.startswith("Some rows have errors")


def test_next_on_the_tags_row_goes_on_without_syncing(tmp_path: Path) -> None:
    window, synced = _tags_window(tmp_path, _TagStore({1}))
    window._start()
    next_line = window._step_card().lines[-1]
    assert (next_line.button, next_line.command) == ("Next →", "skip_tags")

    window._skip_tags()  # What "skip_tags" calls

    assert synced == []
    assert window._items[window._current_idx][0] == "main.csv"
    assert "Tags" not in window._done


def test_the_tags_row_follows_a_sync_in_the_address_editor(tmp_path: Path) -> None:
    store = _TagStore({1})
    window, _synced = _tags_window(tmp_path, store)
    window._start()
    window._close_if_settled = Mock(return_value=False)

    store.dirty.clear()
    window._follow_saved_program()

    assert window._items[window._current_idx][0] == "main.csv"


def test_without_a_store_the_tags_row_has_nothing_to_do(tmp_path: Path) -> None:
    window, _synced = _tags_window(tmp_path, None)

    window._start()

    assert window._items[window._current_idx][0] == "main.csv"
    assert window._detail("Tags", 0) == "needs CLICK's database"


def test_next_on_the_tags_row_ends_the_review_when_no_rung_is_left(tmp_path: Path) -> None:
    window, synced = _tags_window(tmp_path, _TagStore({1}))
    window._start()
    window._done.add("main.csv")
    window._update_card()
    assert window._step_card().lines[-1].text == "to leave the tags unsynced for now"

    window._skip_tags()

    assert synced == []
    assert window._current_idx is None
    card = window._step_card()
    assert "On the Tags row, 1 row is not synced yet." in " ".join(card.notes)
    assert "Every changed program" not in card.title


def test_next_on_synced_tags_does_not_sync_again(tmp_path: Path) -> None:
    store = _TagStore({1})
    window, synced = _tags_window(tmp_path, store)
    window._start()
    store.dirty.clear()
    window._refresh_tags()
    window._select_row(0)
    line = window._step_card().lines[-1]
    assert (line.button, line.command) == ("Next →", "skip_tags")

    window._on_action()  # Enter, on a Tags row that has nothing to Sync

    assert synced == []
    assert window._items[window._current_idx][0] == "main.csv"


def test_a_sync_keeps_the_window_open_until_click_saves(tmp_path: Path) -> None:
    window, _synced = _tags_window(tmp_path, _TagStore({1}))
    window._start()
    window._done.add("main.csv")

    window._on_action()  # Sync

    assert window._current_idx is None
    assert not window._settled()
    assert "Save in CLICK now (Ctrl+S)." in " ".join(window._step_card().notes)
    window._save_count = 1
    window._note_saves(SimpleNamespace(session=object(), save_count=2))
    assert not window._tags_synced


def test_sync_keeps_a_cell_that_is_still_being_edited(tmp_path: Path) -> None:
    window, synced = _tags_window(tmp_path, _TagStore({1}))
    window._start()
    window._tags_panel = Mock()
    window._tags_panel.commit_open_cell_editor.return_value = False

    window._on_action()

    assert synced == []
    assert window._message.startswith("A cell is still being edited.")


def test_sync_stops_when_the_address_editor_has_a_cell_being_edited(tmp_path: Path) -> None:
    window, _synced = _tags_window(tmp_path, _TagStore({1}))
    window._start()
    window._sync_edits = lambda: None

    window._on_action()

    assert window._items[window._current_idx][0] == "Tags"
    assert not window._tags_synced


def test_the_tags_sheet_is_dropped_when_the_data_is_replaced(tmp_path: Path) -> None:
    old, new = _TagStore({1}), _TagStore({2})
    window, _synced = _tags_window(tmp_path, old)
    window._start()
    panel = Mock()
    window._tags_panel, window._tags_store = panel, old
    old.remove_observer = Mock()
    window._get_project_store = lambda: new

    window._refresh_tags()

    old.remove_observer.assert_called_once_with(window._on_tags_store_changed)
    panel.destroy.assert_called_once_with()
    window._make_tags_sheet.assert_called_with(new)


def test_the_tags_sheet_shows_initial_value_and_retentive(tmp_path: Path, tk_root) -> None:
    """A row whose only change is its initial value or Retentive setting must show that change."""
    from clicknick.views.address_editor.panel_constants import COL_INIT_VALUE, COL_RETENTIVE

    window = _folder_window(tmp_path)
    window._tags_frame = ttk.Frame(tk_root)

    panel = ReviewChangesWindow._make_tags_sheet(window, _project_store())

    try:
        assert not panel.hide_init_ret_var.get()
        assert panel.sheet.MT.all_columns_displayed or {
            COL_INIT_VALUE,
            COL_RETENTIVE,
        } <= set(panel.sheet.MT.displayed_columns)
    finally:
        window._tags_frame.destroy()


def test_the_tags_sheet_redraws_the_rows_that_the_store_changed(tmp_path: Path) -> None:
    window, _synced = _tags_window(tmp_path, _TagStore({1}))
    window._tags_panel = Mock()

    window._on_tags_store_changed(None, {7})
    window._on_tags_store_changed(None, None)

    window._tags_panel.refresh_targeted.assert_called_once_with({7})
    window._tags_panel.refresh_from_external.assert_called_once_with()


# ---------------------------------------------------------------------------
# The strip on CLICK's ladder grid
# ---------------------------------------------------------------------------


def test_the_strip_gets_the_card_that_the_heading_line_shows(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))

    unloaded = ClickStep("Main Program", 1, 1, 2, 4, load="main", next=False, new=3)
    card = window._card()
    assert card.click == unloaded
    assert window._click_strip.show.call_args.args == (card,)
    assert window._card_view.show.call_args.args == (card,)

    _click_copies(monkeypatch, window, *_CLICK)

    card = window._card()
    assert (card.check, card.click) == ("differs", unloaded)
    assert window._click_strip.show.call_args.args == (card,)


def test_the_strip_names_a_subroutine_by_its_name_in_click(monkeypatch, copies) -> None:
    csv_dir = Path("workspace/csv")
    changes = {
        **_changes(dict.fromkeys(NAMES, False)),
        "subroutines/a.csv": compare_rungs(_CLICK, RUNGS),
    }
    window = _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=csv_dir, note=""),
        {csv_dir: changes},
    )

    assert window._card().click == ClickStep("a", 1, 1, 2, 4, load="main", next=False, new=3)


def test_the_strip_names_a_subroutine_as_click_does_where_review_changes_knows_it(
    monkeypatch, copies
) -> None:
    """``program_save`` named the CSV of CLICK's subroutine "a?" ``a.csv``."""
    name = "subroutines/a.csv"
    csv_dir = Path("workspace/csv")
    held = LegacyEncoding(name, "a?", 3, "Math", "H70000", "CLICK runs it as 4464.")
    changes = {
        **_changes(dict.fromkeys(NAMES, False)),
        name: dataclasses.replace(compare_rungs(_CLICK, RUNGS), legacy=(held,)),
    }
    window = _window(
        monkeypatch,
        SavedProgram(object(), generation=1, csv_dir=csv_dir, note=""),
        {csv_dir: changes},
    )

    click = window._card().click
    assert click is not None
    assert click.program == "a?"


def test_the_strip_hides_while_a_question_is_open(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    calls: list[str] = []
    window._click_strip.pause.side_effect = lambda: calls.append("pause")
    window._click_strip.resume.side_effect = lambda: calls.append("resume")

    def question(*_args, **_kwargs) -> bool:
        calls.append("question")
        return False

    monkeypatch.setattr(f"{MODULE}.messagebox.askyesno", question)
    window._copied = True  # So Restart asks
    window._on_restart()

    assert calls == ["pause", "question", "resume"]


def test_a_delete_step_on_the_strip_ends_with_the_delete(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_removed(2))

    assert window._card().click == ClickStep("Main Program", 1, 1, 2, 2, kind="delete")


def test_a_step_that_adds_rungs_selects_the_new_empty_rung_on_the_strip(
    monkeypatch, copies
) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))

    assert window._card().click == ClickStep(
        "Main Program",
        1,
        2,
        1,
        1,
        kind="add",
        insert_at=1,
        insert_after=False,
        load="main",
        next=False,
        new=1,
    )


def test_a_copy_that_asks_first_sends_the_user_to_clicknick_on_the_strip(
    monkeypatch, copies
) -> None:
    click = [RUNGS[0], *_coils("Y009"), *RUNGS[2:]]
    window = _on_main(monkeypatch, _unread(compare_rungs(click, RUNGS), before=(2,)))

    assert window._card().click == ClickStep(
        "Main Program", 1, 1, 2, 2, first_in_clicknick="load", load="main", next=False, new=1
    )


def test_a_delete_that_asks_first_sends_the_user_to_clicknick_on_the_strip(
    monkeypatch, copies
) -> None:
    window = _on_main(monkeypatch, _rungs_removed(2))
    monkeypatch.setattr(window, "_asks_before_delete", lambda _name, _step: True)
    window._update_card()

    assert window._card().click == ClickStep(
        "Main Program", 1, 1, 2, 2, kind="delete", first_in_clicknick="delete", next=False
    )


def _open_step(window) -> None:
    """Run the load that waited for the window to be idle as the step opened."""
    window._get_click_hwnd = lambda: 100
    window.after_idle.call_args.args[0]()


def test_a_step_loads_its_rungs_as_it_opens(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    assert copies == []  # The card shows first

    _open_step(window)

    assert copies == [(RUNGS[1:], 2)]
    assert window._copied
    assert window._card().click == ClickStep("Main Program", 1, 1, 2, 4, load="alt", new=3)
    assert _action(window) == "Next →"
    assert "The 3 new rungs are on the clipboard." in _status(window)


def test_a_load_as_the_step_opens_says_nothing_if_no_click_is_connected(
    monkeypatch, copies
) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))

    window.after_idle.call_args.args[0]()  # The test window's CLICK is 0

    assert copies == []
    assert _message(window) == ""
    assert _action(window) == "Load r2..4"


def test_a_step_whose_load_asks_first_loads_nothing_as_it_opens(monkeypatch, copies) -> None:
    click = [RUNGS[0], *_coils("Y009"), *RUNGS[2:]]
    window = _on_main(monkeypatch, _unread(compare_rungs(click, RUNGS), before=(2,)))

    window.after_idle.assert_not_called()


def test_load_rungs_is_the_main_button_once_the_clipboard_holds_something_else(
    monkeypatch, copies
) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    _open_step(window)

    monkeypatch.setattr(f"{MODULE}.clipboard_sequence", lambda: 7)
    window._watch_step()

    assert window._card().click == ClickStep("Main Program", 1, 1, 2, 4, load="main", new=3)
    assert _action(window) == "Load r2..4"
    assert "The clipboard no longer holds the 3 new rungs." in _status(window)


def test_rungs_loaded_as_the_step_opened_count_once_click_was_in_front(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    _open_step(window)
    assert window._copied
    assert not window._maybe_pasted()

    window._click_in_front = lambda: False
    window._watch_step()
    assert not window._maybe_pasted()

    window._click_in_front = lambda: True
    window._watch_step()
    assert window._maybe_pasted()


def test_rungs_loaded_as_the_step_opened_do_not_count_once_the_clipboard_holds_others(
    monkeypatch, copies
) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    _open_step(window)
    monkeypatch.setattr(f"{MODULE}.clipboard_sequence", lambda: 7)
    window._click_in_front = lambda: True

    window._watch_step()

    assert not window._maybe_pasted()


def test_leaving_a_step_whose_load_click_never_saw_asks_nothing(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))
    _open_step(window)
    ask = Mock(return_value=True)
    monkeypatch.setattr(window, "_ask", ask)

    window._on_restart()

    ask.assert_not_called()


def test_a_click_on_load_rungs_counts_at_once(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))

    window._on_load()

    assert copies == [(RUNGS[1:], 2)]
    assert window._maybe_pasted()


def test_the_strip_buttons_do_what_the_card_offers(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))

    window._on_strip_press("next")  # Next does not show until the rungs are loaded
    assert copies == []
    window._on_strip_press("load")
    assert copies == [(RUNGS[1:], 2)]

    window._on_strip_press("next")
    assert window._done == {"main.csv"}


def test_the_strip_buttons_do_nothing_while_a_question_is_open(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, compare_rungs(_CLICK, RUNGS))
    window._questions = 1

    window._on_strip_press("load")

    assert copies == []


def test_the_strip_shows_nothing_while_the_panes_show_another_step(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _rungs_differ(1, 3, 4))

    window._go_to_difference(1)

    assert window._card().click is None
    assert window._click_strip.show.call_args.args[0].click is None


def test_a_whole_program_has_no_strip(monkeypatch, copies) -> None:
    window = _on_main(monkeypatch, _seven_steps())

    assert window._card().click is None
