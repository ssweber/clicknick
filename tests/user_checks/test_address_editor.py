"""User checks of the Address Editor."""

from __future__ import annotations

from pyclickplc import read_csv
from pyclickplc.addresses import get_addr_key

from .drive import choose_menu, settle, type_into_cell, wait_until

EDITOR_STATUS = "Address Editor status line"


def test_csv_save_reports_the_rows_edited(app, mock_project, notices) -> None:
    """CSV Save reports the number of rows edited."""
    csv_path = mock_project.nicknames
    in_file = len(mock_project.rows())

    notices.step("Load the nicknames with File > Load Nicknames from CSV")
    notices.answer("Select Nickname CSV", str(csv_path))
    choose_menu(app.root, "File", "Load Nicknames from CSV...")
    settle(app.root)
    assert app._data is not None and not app.using_database

    notices.step("Open Tools > Address Editor")
    choose_menu(app.root, "Tools", "Address Editor...")
    (editor,) = app._data.editors
    wait_until(app.root, lambda: editor._nav_window is not None, "the Tag Browser to open")
    panel = editor._get_current_panel()

    notices.step("Edit the nickname and comment of C1, and the nickname of DS7")
    type_into_cell(panel, "C1", panel.COL_NICKNAME, "Belt_Running")
    type_into_cell(panel, "C1", panel.COL_COMMENT, "Latched by Start")
    type_into_cell(panel, "DS7", panel.COL_NICKNAME, "Size_Limit")
    settle(app.root)
    assert editor._has_unsaved_changes()

    notices.step("Click Save All")
    editor.save_btn.invoke()
    settle(app.root)

    # Three fields changed in two rows. The file holds many more rows than that.
    assert in_file > 2
    assert editor.status_var.get() == "Saved 2 rows"
    assert notices.texts(EDITOR_STATUS)[-1] == "Saved 2 rows"
    saved = dict(read_csv(csv_path))
    assert saved[get_addr_key("C", 1)].nickname == "Belt_Running"
    assert saved[get_addr_key("C", 1)].comment == "Latched by Start"
    assert saved[get_addr_key("DS", 7)].nickname == "Size_Limit"
    assert len(saved) == in_file
    assert not editor._has_unsaved_changes()
