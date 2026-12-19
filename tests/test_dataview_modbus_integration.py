"""Dataview Modbus integration tests (panel + window behavior)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from pyclickplc.addresses import normalize_address
from pyclickplc.dataview import DataViewFile, DataViewRecord

from clicknick.utils.scheduling import UiInbox
from clicknick.views.dataview_editor.panel import (
    COL_ADDRESS,
    COL_COMMENT,
    COL_NEW_VALUE,
    COL_NICKNAME,
    DataviewPanel,
)
from clicknick.views.dataview_editor.window import (
    MODBUS_POST_PUMP_MS,
    ConnectionState,
    DataviewEditorWindow,
)


class FakeVar:
    def __init__(self, value=None):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class FakeWidget:
    def __init__(self):
        self.last_config: dict[str, object] = {}

    def config(self, **kwargs):
        self.last_config.update(kwargs)


class FakeMenu:
    def __init__(self, *args, **kwargs):
        self.commands: dict[str, object] = {}
        self.entry_states: dict[str, str] = {}

    def add_cascade(self, label, menu):
        self.commands[label] = menu

    def add_command(self, label, command=None, **kwargs):
        self.commands[label] = command

    def add_separator(self):
        return None

    def add_checkbutton(self, **kwargs):
        return None

    def entryconfig(self, label, state):
        self.entry_states[label] = state


class FakeSheet:
    def __init__(self):
        self.cells: dict[tuple[int, int], object] = {}
        self.data: list[list[object]] = []
        self.index_data: list[str] = []
        # Every column is displayed, so each displayed column maps to the same data column.
        self.MT = SimpleNamespace(datacn=lambda column: column)

    def get_cell_data(self, row, col):
        return self.cells.get((row, col), "")

    def set_cell_data(self, row, col, value, **kwargs):
        self.cells[(row, col)] = value

    def set_sheet_data(self, data, **kwargs):
        self.data = data
        self.cells = {
            (row_idx, col_idx): value
            for row_idx, row in enumerate(data)
            for col_idx, value in enumerate(row)
        }

    def set_index_data(self, data):
        self.index_data = data

    def create_checkbox(self, r, c, checked=False, text=""):
        self.cells[(r, c)] = bool(checked)

    def delete_checkbox(self, row, col):
        return None

    def readonly_cells(self, row, column, readonly=True):
        return None

    def note(self, row, column, note=None):
        return None

    def delete_rows(self, rows, **kwargs):
        for row_idx in sorted(rows, reverse=True):
            if row_idx < len(self.data):
                self.data.pop(row_idx)
        self.cells = {
            (row_idx, col_idx): value
            for row_idx, row in enumerate(self.data)
            for col_idx, value in enumerate(row)
        }

    def highlight_cells(self, **kwargs):
        return None

    def dehighlight_cells(self, **kwargs):
        return None


class FakePanel:
    def __init__(
        self,
        name: str,
        poll_addresses: list[str] | None = None,
        write_rows: list[tuple[str, object]] | None = None,
        write_all_rows: list[tuple[str, object]] | None = None,
    ):
        self.name = name
        self.file_path = Path(f"{name}.cdv")
        self.is_dirty = False
        self.reopen_rejected_edit = lambda: False
        # No cell is being edited
        self.sheet = SimpleNamespace(MT=SimpleNamespace(text_editor=SimpleNamespace(open=False)))
        self._poll_addresses = poll_addresses or []
        self._write_rows = write_rows or []
        self._write_all_rows = write_all_rows or []
        self.live_cleared = 0
        self.write_checks_cleared = 0
        self.last_live_values = None
        self.destroyed = False
        self.save_calls = 0
        self.export_calls: list[Path] = []

    def get_poll_addresses(self):
        return list(self._poll_addresses)

    def clear_live_values(self):
        self.live_cleared += 1

    def update_live_values(self, values):
        self.last_live_values = dict(values)

    def get_write_rows(self):
        return list(self._write_rows)

    def get_write_all_rows(self):
        return list(self._write_all_rows)

    def clear_write_checks(self):
        self.write_checks_cleared += 1

    def destroy(self):
        self.destroyed = True

    def save(self):
        self.save_calls += 1
        self.is_dirty = False
        return True

    def export(self, path: Path):
        self.export_calls.append(path)
        return True


class FakeNotebook:
    def __init__(self, panels: list[FakePanel]):
        self._ids = [f"tab{i}" for i in range(len(panels))]
        self._panel_map = dict(zip(self._ids, panels, strict=False))
        self._selected = self._ids[0] if self._ids else ""

    def tabs(self):
        return list(self._ids)

    def nametowidget(self, tab_id):
        return self._panel_map[tab_id]

    def select(self, value=None):
        if value is None:
            return self._selected
        self._selected = value
        return self._selected

    def index(self, arg):
        if arg == "end":
            return len(self._ids)
        if arg in self._ids:
            return self._ids.index(arg)
        for i, tab_id in enumerate(self._ids):
            if self._panel_map[tab_id] is arg:
                return i
        raise IndexError(arg)

    def set_current_index(self, idx: int):
        self._selected = self._ids[idx]


class FakeModbusService:
    def __init__(self):
        self.connect_calls: list[tuple[str, int]] = []
        self.set_poll_calls: list[list[str]] = []
        self.clear_poll_calls = 0
        self.disconnect_calls = 0
        self.write_calls: list[list[tuple[str, object]]] = []
        self.write_result = [{"address": "X001", "ok": True, "error": None}]

    def connect(self, host, port, **kwargs):
        self.connect_calls.append((host, port))

    def set_poll_addresses(self, addresses):
        self.set_poll_calls.append(list(addresses))

    def clear_poll_addresses(self):
        self.clear_poll_calls += 1

    def disconnect(self):
        self.disconnect_calls += 1

    def write(self, values):
        self.write_calls.append(list(values))
        return list(self.write_result)


def _make_panel_stub(rows: list[DataViewRecord]) -> DataviewPanel:
    panel = DataviewPanel.__new__(DataviewPanel)
    panel._file = DataViewFile(rows=rows)
    panel.address_normalizer = normalize_address
    panel.nickname_lookup = None
    panel.on_modified = None
    panel.on_addresses_changed = None
    panel._write_checks = [False] * len(rows)
    panel._live_values = {}
    panel._forces = {}
    panel.on_force = None
    panel._suppress_notifications = False
    panel._is_dirty = False
    panel._undo_stack = []
    panel._redo_stack = []
    panel._based_on = None
    panel._saved_values = panel._row_values()
    panel.load_error = None
    panel.sheet = FakeSheet()
    panel._update_status = lambda: None
    return panel


def _make_window_stub(
    panels: list[FakePanel],
    *,
    connected: bool,
) -> DataviewEditorWindow:
    window = DataviewEditorWindow.__new__(DataviewEditorWindow)
    window.notebook = FakeNotebook(panels)
    window._active_panel = panels[0] if panels else None
    window._pending_closed_panel = None
    window._modbus = FakeModbusService()
    window._modbus_busy = False
    window._modbus_write_busy = False
    window._connection_state = (
        ConnectionState.CONNECTED if connected else ConnectionState.DISCONNECTED
    )
    window._modbus_host_var = FakeVar("127.0.0.1")
    window._modbus_port_var = FakeVar("502")
    window._modbus_toggle_var = FakeVar("Connect")
    window._target_var = FakeVar("")
    window._sim = None
    window._plc_address_before_sim = None
    window._set_modbus_error_text = lambda text="": None
    window.write_checked_button = FakeWidget()
    window.write_all_button = FakeWidget()
    window.modbus_connect_button = FakeWidget()
    window.host_entry = FakeWidget()
    window.port_entry = FakeWidget()
    window.connection_menu = FakeMenu()
    window._iter_open_panels = lambda: list(panels)
    window.after = MagicMock(return_value="after")
    window.after_cancel = MagicMock()
    # The window has its Modbus service, so it has opened the inbox that the Modbus threads
    # post to. A test runs what they posted with _pump().
    window._inbox = UiInbox(window, MODBUS_POST_PUMP_MS)
    window._run_background = lambda target, *args: target(*args)
    return window


def _pump(window: DataviewEditorWindow) -> None:
    """Run what the Modbus threads posted, as the window's pump on the Tk thread does."""
    window._inbox.pump()


def _row(address: str, value=None) -> DataViewRecord:
    row = DataViewRecord(address=address, new_value=value)
    row.update_data_type()
    return row


def test_panel_get_poll_addresses_canonical_dedup_valid_only():
    panel = _make_panel_stub([_row("x1"), _row("X001"), _row(""), _row("bad"), _row("ds1")])
    assert panel.get_poll_addresses() == ["X001", "DS1"]


def test_panel_write_row_filters_writability_checks_and_nonempty_new_value():
    panel = _make_panel_stub([_row("X001", True), _row("ds1", 12), _row("XD0", 5)])
    panel._write_checks = [True, False, True]

    assert panel.get_write_rows() == [("X001", True)]
    assert panel.get_write_all_rows() == [("X001", True), ("DS1", 12)]


def test_panel_new_value_validation_uses_dataview_helpers(monkeypatch):
    panel = _make_panel_stub([_row("DS1", 1)])

    calls = {"validate": 0, "parse": 0}

    def _validate(row, display):
        calls["validate"] += 1
        return True, ""

    def _parse(display, data_type):
        calls["parse"] += 1
        return SimpleNamespace(ok=True, value=42, error="")

    monkeypatch.setattr(DataViewFile, "validate_row_display", staticmethod(_validate))
    monkeypatch.setattr(DataViewFile, "try_parse_display", staticmethod(_parse))
    monkeypatch.setattr(
        DataViewFile, "value_to_display", staticmethod(lambda value, data_type: "42")
    )

    event = SimpleNamespace(row=0, column=COL_NEW_VALUE, value=" 42 ")
    assert panel._validate_edit(event) == "42"
    assert calls == {"validate": 1, "parse": 1}


def test_panel_sheet_modified_updates_new_value_from_display_helper(monkeypatch):
    panel = _make_panel_stub([_row("DS1", None)])
    panel.sheet.set_cell_data(0, COL_NEW_VALUE, "7")
    called = {"set": 0}

    def _setter(row, display):
        called["set"] += 1
        row.new_value = int(display)

    monkeypatch.setattr(DataViewFile, "set_row_new_value_from_display", staticmethod(_setter))
    event = SimpleNamespace(cells={"table": {(0, COL_NEW_VALUE): ""}})

    panel._on_sheet_modified(event)

    assert called["set"] == 1
    assert panel.rows[0].new_value == 7


def test_panel_row_delete_removes_model_row_and_pads_blank_bottom():
    panel = _make_panel_stub([_row("X001"), _row("Y001"), _row("DS1")])

    panel._on_rows_deleted({"deleted": {"rows": {"1": ["Y001"]}}})

    assert [row.address for row in panel.rows[:4]] == ["X001", "DS1", "", ""]
    assert len(panel.rows) == 100
    assert panel.sheet.get_cell_data(1, COL_ADDRESS) == "DS1"
    assert panel.sheet.get_cell_data(2, COL_ADDRESS) == ""
    assert panel._is_dirty is True


def test_panel_row_insert_uses_tksheet_table_index_and_trims_blank_bottom():
    panel = _make_panel_stub(
        [_row("X001"), _row("Y001"), _row("DS1")] + [DataViewRecord() for _ in range(97)]
    )

    panel._on_rows_added(
        {"added": {"rows": {"table": {"1": ["ds2"]}, "index": {}, "row_heights": {"1": 20}}}}
    )

    assert [row.address for row in panel.rows[:5]] == ["X001", "DS2", "Y001", "DS1", ""]
    assert len(panel.rows) == 100
    assert panel.sheet.get_cell_data(1, COL_ADDRESS) == "DS2"
    assert panel.sheet.get_cell_data(2, COL_ADDRESS) == "Y001"
    assert panel._is_dirty is True


def test_toolbar_toggle_routes_to_connect_disconnect_handlers():
    window = _make_window_stub([], connected=False)
    window._connect_modbus = MagicMock()
    window._disconnect_modbus = MagicMock()

    window._toggle_modbus_connection()
    window._connect_modbus.assert_called_once()

    window._connection_state = ConnectionState.CONNECTED
    window._toggle_modbus_connection()
    window._disconnect_modbus.assert_called_once()


def test_connection_menu_uses_same_handlers(monkeypatch):
    monkeypatch.setattr("clicknick.views.dataview_editor.window.tk.Menu", FakeMenu)
    monkeypatch.setattr("clicknick.views.dataview_editor.window.tk.BooleanVar", FakeVar)

    window = DataviewEditorWindow.__new__(DataviewEditorWindow)
    window.config = lambda **kwargs: None
    window.bind = lambda *args, **kwargs: None
    window._new_dataview = MagicMock()
    window._open_file = MagicMock()
    window._save_current = MagicMock()
    window._export = MagicMock()
    window._close_current_tab = MagicMock()
    window._on_close = MagicMock()
    window._clear_selected_rows = MagicMock()
    window._refresh_nicknames = MagicMock()
    window.refresh_file_list = MagicMock()
    window._toggle_nav = MagicMock()
    window._toggle_modbus_toolbar = MagicMock()
    window._modbus_toolbar_var = FakeVar(True)
    window._connect_modbus = MagicMock()
    window._disconnect_modbus = MagicMock()

    window._create_menu()

    assert window.connection_menu.commands["Connect"] == window._connect_modbus
    assert window.connection_menu.commands["Disconnect"] == window._disconnect_modbus


def test_connect_pushes_active_tab_poll_addresses_immediately():
    panel = FakePanel("one", poll_addresses=["X001", "DS1"])
    window = _make_window_stub([panel], connected=False)
    service = FakeModbusService()
    window._modbus = service
    window._ensure_modbus_service = lambda: service

    window._connect_modbus()
    _pump(window)

    assert service.connect_calls == [("127.0.0.1", 502)]
    assert service.set_poll_calls == [["X001", "DS1"]]


def test_connect_with_no_active_tab_clears_poll_addresses():
    window = _make_window_stub([], connected=False)
    service = FakeModbusService()
    window._modbus = service
    window._ensure_modbus_service = lambda: service

    window._connect_modbus()
    _pump(window)

    assert service.connect_calls == [("127.0.0.1", 502)]
    assert service.clear_poll_calls == 1


def test_tab_change_clears_hidden_live_and_replaces_poll_list():
    panel1 = FakePanel("one", poll_addresses=["X001"])
    panel2 = FakePanel("two", poll_addresses=["DS1"])
    window = _make_window_stub([panel1, panel2], connected=True)
    window.notebook.set_current_index(1)

    window._on_tab_changed(None)

    assert panel1.live_cleared == 1
    assert window._modbus.set_poll_calls[-1] == ["DS1"]


def test_address_edits_refresh_only_for_active_tab():
    panel1 = FakePanel("one", poll_addresses=["X001"])
    panel2 = FakePanel("two", poll_addresses=["DS1"])
    window = _make_window_stub([panel1, panel2], connected=True)

    window._on_panel_addresses_changed(panel1)
    assert window._modbus.set_poll_calls == [["X001"]]

    window._on_panel_addresses_changed(panel2)
    assert window._modbus.set_poll_calls == [["X001"]]


def test_closing_last_tab_clears_poll_addresses():
    panel = FakePanel("one", poll_addresses=["X001"])
    window = _make_window_stub([panel], connected=True)
    window._pending_closed_panel = panel
    window.notebook._ids = []
    window.notebook._panel_map = {}
    window.notebook._selected = ""

    window._on_tab_closed(None)

    assert panel.live_cleared == 1
    assert panel.destroyed is True
    assert window._modbus.clear_poll_calls == 1


def test_modbus_callbacks_post_to_the_tk_thread_without_calling_tk():
    panel = FakePanel("one")
    window = _make_window_stub([panel], connected=False)
    window.after.reset_mock()

    window._on_modbus_state_callback(ConnectionState.CONNECTED, None)
    window._on_modbus_values_callback({"X001": True})

    # ModbusService calls these on its own thread. They only post.
    window.after.assert_not_called()
    assert window._connection_state is ConnectionState.DISCONNECTED
    assert panel.last_live_values is None

    _pump(window)
    assert window._connection_state is ConnectionState.CONNECTED
    assert panel.last_live_values == {"X001": True}


def test_modbus_callbacks_after_the_window_closed_run_nothing():
    panel = FakePanel("one")
    window = _make_window_stub([panel], connected=False)
    inbox = window._inbox
    inbox.close()
    window._inbox = None

    window._on_modbus_values_callback({"X001": True})

    assert inbox.pump() == 0
    assert panel.last_live_values is None


def test_write_actions_send_payload_and_clear_checks_on_success():
    panel = FakePanel(
        "one",
        write_rows=[("X001", True)],
        write_all_rows=[("DS1", 12)],
    )
    window = _make_window_stub([panel], connected=True)

    window._write_checked()
    _pump(window)
    window._write_all()
    _pump(window)

    assert window._modbus.write_calls == [[("X001", True)], [("DS1", 12)]]
    assert panel.write_checks_cleared == 2


def test_disconnect_dispatches_work_to_background_worker():
    panel = FakePanel("one")
    window = _make_window_stub([panel], connected=True)

    scheduled = {}

    def _capture(target, *args):
        scheduled["target"] = target
        scheduled["args"] = args

    window._run_background = _capture

    window._disconnect_modbus()

    assert window._modbus.disconnect_calls == 0
    assert window._modbus_busy is True
    assert panel.live_cleared == 1
    assert callable(scheduled["target"])
    assert scheduled["args"] == ()

    scheduled["target"](*scheduled["args"])
    _pump(window)
    assert window._modbus.disconnect_calls == 1
    assert window._modbus_busy is False


def test_write_dispatches_work_to_background_worker():
    panel = FakePanel("one", write_rows=[("X001", True)])
    window = _make_window_stub([panel], connected=True)

    scheduled = {}

    def _capture(target, *args):
        scheduled["target"] = target
        scheduled["args"] = args

    window._run_background = _capture

    window._write_checked()

    assert window._modbus.write_calls == []
    assert window._modbus_write_busy is True
    assert callable(scheduled["target"])
    assert scheduled["args"] == ()

    scheduled["target"](*scheduled["args"])
    _pump(window)
    assert window._modbus.write_calls == [[("X001", True)]]
    assert window._modbus_write_busy is False


def test_disconnect_clears_poll_and_live_values():
    panel1 = FakePanel("one")
    panel2 = FakePanel("two")
    window = _make_window_stub([panel1, panel2], connected=True)

    window._disconnect_modbus()
    _pump(window)

    assert window._modbus.clear_poll_calls >= 1
    assert window._modbus.disconnect_calls == 1
    assert panel1.live_cleared == 1
    assert panel2.live_cleared == 1


def test_export_writes_copy_without_rebinding_tab_path(monkeypatch, tmp_path):
    source_path = tmp_path / "source.cdv"
    source_path.write_text("", encoding="utf-8")
    export_dir = tmp_path / "export"
    export_dir.mkdir()

    panel = FakePanel("source")
    panel.file_path = source_path

    window = DataviewEditorWindow.__new__(DataviewEditorWindow)
    window.shared_data = SimpleNamespace(dataview_folder=tmp_path / "DataView")
    # No CLICK window has closed
    window._session = SimpleNamespace(closed_click_folder=None, dataview_saved=MagicMock())
    window._saved_by_save_all = []
    window._last_folder = None
    window._get_current_panel = lambda: panel
    window._iter_open_panels = lambda: [panel]
    window.refresh_file_list = MagicMock()
    window._update_tab_title = MagicMock()

    monkeypatch.setattr(
        "clicknick.views.dataview_editor.window.filedialog.askdirectory",
        lambda **kwargs: str(export_dir),
    )

    window._export()

    expected_export_path = export_dir / "source.cdv"
    assert panel.export_calls == [expected_export_path]
    assert panel.file_path == source_path
    assert panel.save_calls == 0
    assert window._update_tab_title.call_count == 0
    window._session.dataview_saved.assert_called_once_with([expected_export_path])


def test_panel_export_keeps_binding_and_dirty(monkeypatch, tmp_path):
    panel = _make_panel_stub([_row("X001", True)])
    panel.file_path = tmp_path / "bound.cdv"
    panel._is_dirty = True
    panel.status_label = FakeWidget()

    export_path = tmp_path / "copy.cdv"
    assert panel.export(export_path) is True

    exported = DataViewFile.load(export_path)
    assert exported.has_new_values is True
    assert exported.rows[0].address == "X001"
    assert panel.file_path == tmp_path / "bound.cdv"
    assert panel.is_dirty is True


def test_panel_draws_names_from_live_lookup_not_the_record():
    names = {"X001": ("Start", "Start button")}
    panel = _make_panel_stub([_row("X001"), _row("X002")])
    panel.nickname_lookup = names.get
    panel.sheet.set_refresh_timer = lambda: None

    panel._update_row_display(0)
    assert panel.sheet.get_cell_data(0, COL_NICKNAME) == "Start"
    assert panel.sheet.get_cell_data(0, COL_COMMENT) == "Start button"
    assert panel.rows[0].nickname == ""  # nothing copied onto the record

    names["X001"] = ("StartRenamed", "Renamed")
    names["X002"] = ("Stop", "")
    panel.refresh_nicknames()
    assert panel.sheet.get_cell_data(0, COL_NICKNAME) == "StartRenamed"
    assert panel.sheet.get_cell_data(0, COL_COMMENT) == "Renamed"
    assert panel.sheet.get_cell_data(1, COL_NICKNAME) == "Stop"

    del names["X001"]
    panel.refresh_nicknames()
    assert panel.sheet.get_cell_data(0, COL_NICKNAME) == ""
    assert panel.sheet.get_cell_data(0, COL_COMMENT) == ""


class FakeSimulation:
    modbus_available = True
    modbus_info = {"port": 5020}
    modbus_port = 5020

    def add_listener(self, callback):
        pass

    def remove_listener(self, callback):
        pass


def _make_sim_window(current: list):
    window = _make_window_stub([FakePanel("one")], connected=False)
    window._get_simulation = lambda: current[0]
    window._pending_sim_connect = False
    window._on_sim_event = lambda *args: None
    window._modbus_toolbar_var = FakeVar(True)
    window._sync_panel_simulation = lambda panel: None
    window.refresh_title = lambda: None
    window._update_modbus_controls = lambda: None
    window._connect_modbus = MagicMock()
    window._modbus_host_var.set("192.168.0.10")
    window._modbus_port_var.set("1502")
    return window


def test_simulation_stop_puts_back_the_plc_address():
    sim = FakeSimulation()
    current = [sim]
    window = _make_sim_window(current)

    window._check_simulation()
    assert window._modbus_host_var.get() == "127.0.0.1"
    assert window._modbus_port_var.get() == "5020"

    window._connect_modbus.reset_mock()
    current[0] = None
    window._check_simulation()

    assert window._modbus_host_var.get() == "192.168.0.10"
    assert window._modbus_port_var.get() == "1502"
    window._connect_modbus.assert_not_called()


def test_restart_keeps_the_first_plc_address():
    first, second = FakeSimulation(), FakeSimulation()
    current = [first]
    window = _make_sim_window(current)

    window._check_simulation()
    current[0] = second
    window._check_simulation()

    assert window._sim is second
    assert window._modbus_host_var.get() == "127.0.0.1"

    current[0] = None
    window._check_simulation()

    assert window._modbus_host_var.get() == "192.168.0.10"
    assert window._modbus_port_var.get() == "1502"
