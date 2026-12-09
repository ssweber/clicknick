"""User checks of the Data View Editor, against a Modbus server that the check runs."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pyclickplc import make_dataview_record, write_cdv

from clicknick.views.dataview_editor.panel import COL_ADDRESS, COL_NEW_VALUE

from .drive import (
    choose_menu,
    click_cell,
    open_cell_with_text,
    paste_text,
    press_in_cell,
    settle,
    wait_until,
)
from .modbus import ModbusPlc

WARNING = 'Warning box "Invalid New Value"'
PASTE_INTRO = "These cells kept their old value, because the pasted value is not valid:"


@pytest.fixture
def plc() -> Iterator[ModbusPlc]:
    """A Modbus server on a free port, serving DS1 to DS5 with value 0."""
    server = ModbusPlc()
    server.start()
    yield server
    server.stop()


@pytest.fixture(autouse=True)
def _first_time_tips_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the Data View Editor's "seen" flag out of the real LOCALAPPDATA."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))


def open_data_view_editor(
    app: Any, mock_project: Any, notices: Any, plc: ModbusPlc, views: dict[str, list[Any]]
) -> tuple[Any, dict[str, Any]]:
    """Open the Data View Editor on the loaded CSV's folder, with one tab per view, and connect.

    *views* maps each file's name to its records. Return the window and its panels by name.
    The last view's tab is the one that shows.
    """
    folder = mock_project.nicknames.parent
    for name, records in views.items():
        write_cdv(folder / f"{name}.cdv", records)

    notices.step("Load the nicknames with File > Load Nicknames from CSV")
    notices.answer("Select Nickname CSV", str(mock_project.nicknames))
    choose_menu(app.root, "File", "Load Nicknames from CSV...")
    settle(app.root)

    notices.step("Open Tools > Data View Editor, show the Modbus toolbar and Connect")
    choose_menu(app.root, "Tools", "Data View Editor...")
    window = app._data.dataview_window
    assert window is not None
    # The window never takes the focus from the desktop, so a check cannot hang on it.
    window.focus_force = lambda: None
    for name in views:
        window._open_dataview(folder / f"{name}.cdv")
    panels = {panel.name: panel for panel in window._iter_open_panels()}
    window._modbus_toolbar_var.set(True)
    window._toggle_modbus_toolbar()
    window._modbus_host_var.set(plc.host)
    window._modbus_port_var.set(str(plc.port))
    window._connect_modbus()
    wait_until(app.root, window._is_modbus_connected, "the Data View to connect to Modbus")
    settle(app.root)
    return window, panels


def warnings(notices: Any) -> list[str]:
    return notices.texts(WARNING)


def test_write_all_sends_the_value_typed_without_enter(app, mock_project, notices, plc) -> None:
    """Simulator or PLC connected: type 100 in DS1's New Value, click Write All without Enter -> 100 is written."""
    window, panels = open_data_view_editor(
        app, mock_project, notices, plc, {"DataView1": [make_dataview_record("DS1")]}
    )
    panel = panels["DataView1"]
    assert panel.rows[0].address == "DS1"
    assert plc.read("DS1") == 0

    notices.step("Type 100 in DS1's New Value and leave the cell open")
    table = open_cell_with_text(panel, 0, COL_NEW_VALUE, "100")
    assert table.text_editor.open
    assert panel.rows[0].new_value is None

    notices.step("Click Write All")
    window.write_all_button.invoke()
    wait_until(app.root, lambda: plc.read("DS1") == 100, "100 to reach the PLC")
    wait_until(app.root, lambda: not window._modbus_write_busy, "the write to finish")
    settle(app.root)

    assert plc.read("DS1") == 100
    assert not table.text_editor.open
    assert panel.rows[0].new_value == 100
    assert warnings(notices) == []
    assert notices.texts('Error box "Modbus Error"') == []


def test_a_rejected_new_value_reopens_its_cell_and_blocks_a_write(
    app, mock_project, notices, plc
) -> None:
    """Dataview: type abc in DS1 New Value + Enter -> warning, cell reopens with abc; Write with the cell open sends nothing; clicking another cell while it is open does not loop the warning; Esc restores the old value."""
    window, panels = open_data_view_editor(
        app,
        mock_project,
        notices,
        plc,
        {"DataView1": [make_dataview_record("DS1", new_value=5), make_dataview_record("DS2")]},
    )
    panel = panels["DataView1"]
    sent: list[Any] = []
    original = window._execute_write_payload

    def record_write(rows: Any) -> Any:
        sent.append(rows)
        return original(rows)

    window._execute_write_payload = record_write
    assert panel.rows[0].new_value == 5

    notices.step("Type abc in DS1's New Value and press Enter")
    table = open_cell_with_text(panel, 0, COL_NEW_VALUE, "abc")
    press_in_cell(table, "Return")
    settle(app.root)
    assert len(warnings(notices)) == 1
    assert warnings(notices)[0].startswith("DS1: ")
    assert table.text_editor.open, "The cell did not reopen."
    assert table.text_editor.get() == "abc"
    assert panel.rows[0].new_value == 5

    notices.step("Click Write All with the cell still open")
    window.write_all_button.invoke()
    settle(app.root, 0.3)
    assert sent == []
    assert plc.read("DS1") == 0
    assert table.text_editor.open
    assert table.text_editor.get() == "abc"
    assert panel.rows[0].new_value == 5
    shown = len(warnings(notices))
    assert shown >= 2, "Write with the cell open showed no warning."

    notices.step("Click another cell while the rejected value is open")
    click_cell(panel, 1, COL_ADDRESS)
    settle(app.root, 0.5)
    after_click = len(warnings(notices))
    # One click, one warning: the warning does not repeat while Tk is idle.
    assert after_click == shown + 1, "The click did not warn exactly once."
    settle(app.root, 0.5)
    assert len(warnings(notices)) == after_click
    assert table.text_editor.open
    assert table.text_editor.get() == "abc"

    notices.step("Press Esc in the cell")
    press_in_cell(table, "Escape")
    settle(app.root, 0.5)
    assert not table.text_editor.open
    assert panel.sheet.get_cell_data(0, COL_NEW_VALUE) == "5"
    assert panel.rows[0].new_value == 5
    assert len(warnings(notices)) == after_click
    assert sent == []
    assert plc.read("DS1") == 0


def test_a_rejected_new_value_does_not_stick_when_another_tab_is_clicked(
    app, mock_project, notices, plc
) -> None:
    """Dataview: rejected New Value (abc) open, click another tab -> warning shows, no stuck editor.

    The tab click is synthesized: the check selects the tab, reports the focus in the
    notebook and sends the cell editor a FocusOut. No real mouse click reaches the tab.
    """
    window, panels = open_data_view_editor(
        app,
        mock_project,
        notices,
        plc,
        {
            "DataView1": [make_dataview_record("DS1")],
            "DataView2": [make_dataview_record("DS2")],
        },
    )
    first, second = panels["DataView1"], panels["DataView2"]
    window.notebook.select(first)
    settle(app.root)
    assert window._get_current_panel() is first

    notices.step("Type abc in DS1's New Value and press Enter")
    table = open_cell_with_text(first, 0, COL_NEW_VALUE, "abc")
    press_in_cell(table, "Return")
    settle(app.root)
    assert len(warnings(notices)) == 1
    assert table.text_editor.open

    notices.step("Click the DataView2 tab")
    window.notebook.select(second)
    # The click moves the focus from the cell editor to the notebook.
    table.focus_get = lambda: window.notebook
    first.sheet.MT.text_editor.tktext.event_generate("<FocusOut>")
    settle(app.root, 0.5)
    shown = len(warnings(notices))
    assert shown >= 1
    assert window._get_current_panel() is second
    # The warning reopened the cell on the tab that is hidden now. It holds the typed text.
    assert (table.text_editor.open, table.text_editor.get()) == (True, "abc")
    settle(app.root, 0.5)
    assert len(warnings(notices)) == shown, "The warning repeated."

    notices.step("Click Write All on DataView2")
    second_table = second.sheet.MT
    assert not second_table.text_editor.open
    window.write_all_button.invoke()
    settle(app.root, 0.3)
    assert len(warnings(notices)) == shown
    notices.step("Go back to DataView1")
    window.notebook.select(first)
    settle(app.root, 0.5)
    # The cell is still open with abc. The builder once saw the warning show once more here, and the reviewer
    # saw none. Either count is accepted, and the page of notices shows which one happened.
    back = len(warnings(notices))
    assert back in (shown, shown + 1)
    assert window._get_current_panel() is first
    assert table.text_editor.open
    assert table.text_editor.get() == "abc"
    settle(app.root, 0.5)
    assert len(warnings(notices)) == back, "The warning repeated."
    notices.step("Press Esc in the cell")
    press_in_cell(table, "Escape")
    settle(app.root, 0.5)
    assert not table.text_editor.open
    assert len(warnings(notices)) == back
    assert first.rows[0].new_value is None


def pasted_view(app: Any, mock_project: Any, notices: Any, plc: ModbusPlc) -> tuple[Any, Any]:
    """Open a Data View of DS1 to DS5 with DS2 holding 7. Return the window and its panel."""
    records = [make_dataview_record(f"DS{n}", new_value=7 if n == 2 else None) for n in range(1, 6)]
    window, panels = open_data_view_editor(app, mock_project, notices, plc, {"DataView1": records})
    return window, panels["DataView1"]


def test_a_pasted_column_applies_the_valid_values_and_names_the_rest(
    app, mock_project, notices, plc
) -> None:
    """Dataview: paste a column with some invalid New Values -> valid cells applied, one "Invalid New Value" warning listing the rejected cells."""
    _window, panel = pasted_view(app, mock_project, notices, plc)

    notices.step("Paste 10, abc, 30, xyz, 50 into DS1's New Value and the cells below it")
    panel.sheet.select_cell(0, COL_NEW_VALUE)
    paste_text(app.root, panel, "10\nabc\n30\nxyz\n50")

    assert [row.new_value for row in panel.rows[:5]] == [10, 7, 30, None, 50]
    (message,) = warnings(notices)
    intro, *lines = message.splitlines()
    assert intro == PASTE_INTRO
    assert [line.split(":")[0] for line in lines] == ["DS2", "DS4"]


def test_filling_an_invalid_value_over_a_selection_names_every_rejected_cell(
    app, mock_project, notices, plc
) -> None:
    """Dataview: Fill one invalid value over a selection -> one "Invalid New Value" warning listing the rejected cells.

    Fill is a paste of one value over a selection, so the check pastes abc over three cells.
    """
    _window, panel = pasted_view(app, mock_project, notices, plc)

    notices.step("Select the New Value of DS1 to DS3 and fill abc into them")
    panel.sheet.select_cell(0, COL_NEW_VALUE)
    panel.sheet.MT.create_selection_box(0, COL_NEW_VALUE, 3, COL_NEW_VALUE + 1, "cells")
    paste_text(app.root, panel, "abc")

    assert [row.new_value for row in panel.rows[:5]] == [None, 7, None, None, None]
    (message,) = warnings(notices)
    intro, *lines = message.splitlines()
    assert intro == PASTE_INTRO
    assert [line.split(":")[0] for line in lines] == ["DS1", "DS2", "DS3"]
