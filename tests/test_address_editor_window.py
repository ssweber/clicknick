"""Address Editor window: cell editor against shortcuts, Fill Down targets, Tag Browser rename."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pyclickplc.addresses import get_addr_key

from clicknick.data.address_store import AddressStore
from clicknick.utils import mdb_operations
from clicknick.views.address_editor.panel import AddressPanel
from clicknick.views.address_editor.panel_constants import (
    COL_COMMENT,
    COL_INIT_VALUE,
    COL_NICKNAME,
    COLOR_ERROR_BG,
    COLOR_WARNING_BG,
)
from clicknick.views.address_editor.window import AddressEditorWindow

MODULE = "clicknick.views.address_editor.window"


class _DataSource:
    supports_used_field = True
    stored_row = staticmethod(mdb_operations.stored_row)
    file_path = "test.mdb"
    is_read_only = False

    def load_all_addresses(self):
        return {}

    def save_changes(self, rows, changed_fields):
        return 0


@pytest.fixture
def store() -> AddressStore:
    s = AddressStore(_DataSource())
    s.load_initial_data()
    return s


@pytest.fixture(autouse=True)
def _no_dialogs(monkeypatch) -> None:
    monkeypatch.setattr(f"{MODULE}.messagebox", Mock())


def _panel(rows, *, editor_open: bool = False):
    """Return a panel that shows `rows`. Its open cell editor commits when it closes."""
    text_editor = SimpleNamespace(open=editor_open)
    mt = SimpleNamespace(text_editor=text_editor)

    def commit() -> None:
        text_editor.open = False

    mt.mouseclick_outside_editor_or_dropdown_all_canvases = Mock(side_effect=commit)
    return SimpleNamespace(
        sheet=SimpleNamespace(MT=mt), rows=rows, _displayed_rows=list(range(len(rows)))
    )


def _window(store, panel) -> AddressEditorWindow:
    window = AddressEditorWindow.__new__(AddressEditorWindow)
    window._store = store
    window._tabs = {".tab": (panel, None)}
    window._get_current_panel = lambda: panel
    window.status_var = Mock()
    window._update_status = Mock()
    window.close_without_prompt = Mock()
    return window


def test_undo_and_redo_do_nothing_while_a_cell_editor_is_open() -> None:
    window = _window(Mock(), _panel([], editor_open=True))

    window._on_undo()
    window._on_redo()

    window._store.undo.assert_not_called()
    window._store.redo.assert_not_called()


def test_undo_works_once_the_cell_editor_is_closed() -> None:
    window = _window(Mock(), _panel([]))

    window._on_undo()

    window._store.undo.assert_called_once()


def test_save_commits_the_open_cell_editor_first() -> None:
    panel = _panel([], editor_open=True)
    window = _window(Mock(), panel)
    window._store.has_errors = Mock(return_value=False)
    window._store.has_unsaved_changes = Mock(
        side_effect=lambda: not panel.sheet.MT.text_editor.open
    )

    window._save_all()

    panel.sheet.MT.mouseclick_outside_editor_or_dropdown_all_canvases.assert_called_once()
    # The commit runs before the unsaved-changes check, so the check sees the typed text.
    window._store.save_all_changes.assert_called_once()


def test_closing_commits_the_open_cell_editor_before_asking_about_unsaved_changes() -> None:
    panel = _panel([], editor_open=True)
    window = _window(Mock(), panel)
    # Typed text counts as an unsaved change only after the cell editor commits it.
    window._store.has_unsaved_changes = Mock(
        side_effect=lambda: not panel.sheet.MT.text_editor.open
    )
    window._get_save_label = lambda: "Sync"
    window._save_all = Mock()

    import clicknick.views.address_editor.window as module

    module.messagebox.askyesnocancel.return_value = None  # the user cancels

    window._on_closing()

    module.messagebox.askyesnocancel.assert_called_once()
    window.close_without_prompt.assert_not_called()


def _fill_down_window(store, keys):
    rows = [store.visible_state[k] for k in keys]
    window = _window(store, _panel(rows))
    window._get_selected_row_indices = lambda: list(range(len(rows)))
    return window


def test_fill_down_over_t_td_numbers_only_the_t_rows(store) -> None:
    with store.edit_session("Setup") as session:
        session.set_field(get_addr_key("T", 1), "nickname", "Delay1")
    keys = [get_addr_key(m, n) for n in range(1, 5) for m in ("T", "TD")][:7]  # T1 .. T4
    window = _fill_down_window(store, keys)
    window.fill_down_btn = Mock()
    window._update_fill_down_button_state = Mock()

    window._on_fill_down_clicked()

    nicknames = {k: store.visible_state[k].nickname for k in keys}
    assert [nicknames[get_addr_key("T", n)] for n in (1, 2, 3, 4)] == [
        "Delay1",
        "Delay2",
        "Delay3",
        "Delay4",
    ]
    assert all(nicknames[get_addr_key("TD", n)] == "" for n in (1, 2, 3))


def test_commit_retries_once_the_window_has_focus() -> None:
    panel = _panel([], editor_open=True)
    mt = panel.sheet.MT
    calls = []

    def commit() -> None:
        calls.append(1)
        if len(calls) > 1:  # the first try finds no focus and commits nothing
            mt.text_editor.open = False

    mt.mouseclick_outside_editor_or_dropdown_all_canvases = Mock(side_effect=commit)
    window = _window(Mock(), panel)
    window.focus_force = Mock()

    window.commit_open_cell_editor()

    window.focus_force.assert_called_once()
    assert not mt.text_editor.open


def test_discard_commits_the_open_cell_editor_first() -> None:
    panel = _panel([], editor_open=True)
    window = _window(Mock(), panel)
    window._store.has_unsaved_changes.return_value = False

    window._discard_changes()

    panel.sheet.MT.mouseclick_outside_editor_or_dropdown_all_canvases.assert_called_once()


def test_a_new_tab_applies_its_state_after_the_view_is_built(store, monkeypatch) -> None:
    from clicknick.views.address_editor.tab_state import TabState

    panel_cls = Mock()
    monkeypatch.setattr(f"{MODULE}.AddressPanel", panel_cls)
    window = AddressEditorWindow.__new__(AddressEditorWindow)
    window._store = store
    window._tabs = {}
    window._tab_counter = 0
    window._get_analysis_service = lambda: None
    window.notebook = Mock()
    window._bind_panel_selection = Mock()
    window._apply_state_to_panel = Mock()
    order = Mock()
    order.attach_mock(panel_cls.return_value.initialize_from_view, "initialize")
    order.attach_mock(window._apply_state_to_panel, "apply_state")

    assert window._create_new_tab(TabState.fresh())

    assert [c[0] for c in order.mock_calls] == ["initialize", "apply_state"]


def test_replace_all_in_nickname_column_leaves_comments_alone(tk_root) -> None:
    from clicknick.views.address_editor.sheet import AddressEditorSheet

    sheet = AddressEditorSheet(tk_root)
    data = [["", "Motor_Start", "Motor"], ["", "Motor_1", "Motor_1 overload"]]
    sheet.set_sheet_data(data)

    count = sheet.regex_replace_all_direct(
        "Motor", "Drive", selection_only=False, visible_rows_only=False, columns={COL_NICKNAME}
    )

    assert count == 2
    assert sheet.get_cell_data(0, COL_NICKNAME) == "Drive_Start"
    assert sheet.get_cell_data(0, COL_COMMENT) == "Motor"
    assert sheet.get_cell_data(1, COL_COMMENT) == "Motor_1 overload"


def test_styling_covers_rows_a_filter_hides(tk_root, store) -> None:
    from clicknick.views.address_editor.row_styler import AddressRowStyler
    from clicknick.views.address_editor.sheet import AddressEditorSheet

    with store.edit_session("Edit") as session:
        session.set_field(get_addr_key("DS", 1), "nickname", "bad name!")
    row = store.visible_state[get_addr_key("DS", 1)]
    sheet = AddressEditorSheet(tk_root)
    sheet.set_sheet_data([["", "", "", "", ""]])
    styler = AddressRowStyler(
        sheet=sheet,
        store=store,
        get_rows=lambda: [row],
    )

    styler.apply_all_styling()

    assert (0, COL_NICKNAME) in sheet.cell_notes


def _styled_txt1(tk_root, store, value):
    """Set TXT1's initial value with Retentive off, and return the sheet and its styler."""
    from clicknick.views.address_editor.row_styler import AddressRowStyler
    from clicknick.views.address_editor.sheet import AddressEditorSheet

    txt1 = get_addr_key("TXT", 1)
    with store.edit_session("Edit") as session:
        session.set_field(txt1, "retentive", False)
        session.set_field(txt1, "initial_value", value)
    sheet = AddressEditorSheet(tk_root)
    sheet.set_sheet_data([["", "", "", "", ""]])
    styler = AddressRowStyler(
        sheet=sheet, store=store, get_rows=lambda: [store.visible_state[txt1]]
    )
    return sheet, styler


@pytest.mark.parametrize("full", [True, False], ids=["all rows", "one row"])
def test_a_text_initial_value_warning_is_orange_with_its_text_in_the_note(
    tk_root, store, full
) -> None:
    """A CLICK PLC starts a TXT whose initial value is ``€`` with the byte ACh."""
    sheet, styler = _styled_txt1(tk_root, store, "€")
    warning = store.visible_state[get_addr_key("TXT", 1)].initial_value_warning
    assert "ACh" in warning

    if full:
        styler.apply_all_styling()
    else:
        styler.update_rows_styling({0})

    assert sheet.props(0, COL_INIT_VALUE, "highlight").bg == COLOR_WARNING_BG
    note = sheet.cell_notes[(0, COL_INIT_VALUE)]
    assert note.symbol == "!"
    assert str(note) == f"Warning: {warning}"


def test_a_text_initial_value_error_stays_red_with_no_warning(tk_root, store) -> None:
    sheet, styler = _styled_txt1(tk_root, store, "\r")

    styler.apply_all_styling()

    assert sheet.props(0, COL_INIT_VALUE, "highlight").bg == COLOR_ERROR_BG
    note = sheet.cell_notes[(0, COL_INIT_VALUE)]
    assert note.symbol == "⚠"
    assert "Warning" not in str(note)


def test_rename_changes_nicknames_and_leaves_comments(tk_root) -> None:
    from clicknick.views.address_editor.sheet import AddressEditorSheet

    sheet = AddressEditorSheet(tk_root)
    sheet.set_sheet_data([["", "Motor_Start", "Motor"], ["", "Motor_1", "Motor_1 overload"]])
    panel = SimpleNamespace(
        sheet=sheet,
        filter_enabled_var=Mock(),
        filter_var=Mock(),
        row_filter_var=Mock(),
        _apply_filters=Mock(),
    )
    window = _window(Mock(), panel)

    window._on_rename("", "Motor", "Drive", False, False)

    assert [sheet.get_cell_data(r, COL_NICKNAME) for r in (0, 1)] == ["Drive_Start", "Drive_1"]
    assert [sheet.get_cell_data(r, COL_COMMENT) for r in (0, 1)] == ["Motor", "Motor_1 overload"]
    import clicknick.views.address_editor.window as module

    assert "Renamed 2 nicknames" in module.messagebox.showinfo.call_args.args[1]


@pytest.mark.parametrize("action", ["_save_all", "_discard_changes", "_on_closing"])
def test_a_cell_editor_that_will_not_commit_stops_save_discard_and_close(action) -> None:
    panel = _panel([], editor_open=True)
    panel.sheet.MT.mouseclick_outside_editor_or_dropdown_all_canvases = Mock()  # commits nothing
    window = _window(Mock(), panel)
    window.focus_force = Mock()
    import clicknick.views.address_editor.window as module

    getattr(window, action)()

    module.messagebox.showwarning.assert_called_once()
    window._store.save_all_changes.assert_not_called()
    window._store.discard_all_changes.assert_not_called()
    window.close_without_prompt.assert_not_called()


def test_the_title_names_the_project_the_app_has_now() -> None:
    from types import SimpleNamespace

    project = ["Main.ckp"]
    window = AddressEditorWindow.__new__(AddressEditorWindow)
    window._store = SimpleNamespace(_data_source=SimpleNamespace(file_path="C:/t/SC_.mdb"))
    window._get_click_filename = lambda: project[0]
    window.title = Mock()

    project[0] = "Renamed.ckp"
    window.refresh_title()

    window.title.assert_called_once_with("ClickNick Address Editor - Renamed.ckp - SC_.mdb - DB")


def test_double_clicking_a_nickname_with_children_shows_it_and_them_only(store) -> None:
    from clicknick.models.address_row import AddressRow

    names = ["Tank_Pump1", "Tank_Pump1_Run", "Tank_Pump10", "Tank_Pump10_Run"]
    with store.edit_session("seed") as session:
        for address, name in enumerate(names, 1):
            session.set_field(get_addr_key("DS", address), "nickname", name)
    rows = [store.visible_state[get_addr_key("DS", a)] for a in range(1, 5)]
    assert all(isinstance(r, AddressRow) for r in rows)

    shown: list[list[int]] = []
    vars_ = {
        "filter_var": SimpleNamespace(
            set=lambda v: vars_.update(text=v), get=lambda: vars_["text"]
        ),
        "filter_enabled_var": SimpleNamespace(set=lambda v: None, get=lambda: True),
        "row_filter_var": SimpleNamespace(set=lambda v: None, get=lambda: "all"),
    }
    panel = SimpleNamespace(
        rows=rows,
        _displayed_rows=[],
        sheet=SimpleNamespace(
            display_rows=lambda rows, **_kw: shown.append(list(rows)), focus_set=Mock()
        ),
        scroll_to_address=Mock(),
        _save_selection=Mock(),
        _restore_selection=Mock(),
        _get_analysis=lambda: None,
        _show_program_notice=Mock(),
        **vars_,
    )
    panel._apply_filters = lambda: AddressPanel._apply_filters(panel)
    panel._resolve_analysis_prefix = lambda p, a: AddressPanel._resolve_analysis_prefix(panel, p, a)
    panel._program_notice = lambda p: AddressPanel._program_notice(panel, p)
    window = _window(store, panel)

    window._on_outline_select(
        "Tank_Pump1_", [("DS", 1), ("DS", 2)]
    )  # leaves of the Tank_Pump1 item

    assert vars_["text"] == "tree:Tank_Pump1"
    assert [rows[i].nickname for i in shown[-1]] == ["Tank_Pump1", "Tank_Pump1_Run"]
    # tree: reads only the nicknames, so it shows no notice about the program
    panel._show_program_notice.assert_called_with("")


class _Menu:
    """Record the entries that the window adds to a menu. A separator is None."""

    def __init__(self, *_args, **_kwargs) -> None:
        self.labels: list[str | None] = []

    def add_command(self, *, label: str, **_kwargs) -> None:
        self.labels.append(label)

    def add_cascade(self, *, label: str, menu: _Menu) -> None:
        self.labels.append(label)
        self.cascades = {**getattr(self, "cascades", {}), label: menu}

    def add_checkbutton(self, *, label: str, **_kwargs) -> None:
        self.labels.append(label)

    def add_separator(self) -> None:
        self.labels.append(None)

    def index(self, what: str) -> int:
        assert what == "end"
        return len(self.labels) - 1


def test_the_file_menu_has_no_refresh_and_relabels_save_all(monkeypatch) -> None:
    # Refresh discarded the edits and reloaded nothing. Discard Changes does the same.
    monkeypatch.setattr(f"{MODULE}.tk", SimpleNamespace(Menu=_Menu, BooleanVar=Mock()))
    window = AddressEditorWindow.__new__(AddressEditorWindow)
    window.config = Mock()

    window._create_menu()

    labels = window._file_menu.labels
    assert "Refresh" not in labels
    assert labels[window._save_menu_index] == "Save All"
    assert "Discard Changes" in labels


def test_replace_all_with_a_bad_pattern_shows_only_the_error(tk_root, monkeypatch) -> None:
    from clicknick.views.address_editor import sheet as sheet_module

    dialogs = Mock()
    monkeypatch.setattr(sheet_module, "messagebox", dialogs)
    sheet = sheet_module.AddressEditorSheet(tk_root)
    sheet.set_sheet_data([["", "Tank_1", ""]])
    sheet.MT.find_window = SimpleNamespace(
        get=lambda: "Tank(1",
        window=SimpleNamespace(get_replace=lambda: "Vat", find_in_selection=False),
    )

    sheet._regex_replace_all()

    dialogs.showerror.assert_called_once()
    assert "not a valid regular expression" in dialogs.showerror.call_args.args[1]
    dialogs.showinfo.assert_not_called()  # It used to add "No matches found."


@pytest.mark.parametrize(("is_database", "shown"), [(True, True), (False, False)])
def test_the_first_run_tips_wait_for_clicks_database(
    monkeypatch, tmp_path, is_database: bool, shown: bool
) -> None:
    """The tips are about CLICK's database, so nicknames from a CSV file do not use them up."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    window = AddressEditorWindow.__new__(AddressEditorWindow)
    window._store = SimpleNamespace(is_database=is_database)

    window._show_address_editor_popup()

    from clicknick.views.address_editor import window as window_module

    assert window_module.messagebox.showinfo.called is shown
    assert (tmp_path / "ClickNick" / "address_editor_popup_seen").exists() is shown
