"""User checks of the Tag Browser."""

from __future__ import annotations

from mock_project import CONVEYOR_TAGS, c
from pyrung import Bool
from pyrung.click import TagMap

from .drive import choose_menu, double_click_tree_item, settle, tree_item, wait_until


def test_double_click_on_a_nickname_with_children_filters_to_it_and_them(
    app, mock_project, notices
) -> None:
    """Tag Browser: double-click Tank_Pump1 (with Tank_Pump1_Run, Tank_Pump10) -> filter tree:Tank_Pump1 shows only Tank_Pump1 and Tank_Pump1_Run."""
    notices.step("Add Tank_Pump1, Tank_Pump1_Run and Tank_Pump10 in CLICK, and save")
    tanks = [
        Bool(name).map_to(c[address])
        for address, name in ((10, "Tank_Pump1"), (11, "Tank_Pump1_Run"), (12, "Tank_Pump10"))
    ]
    mock_project.save(mapping=TagMap([*CONVEYOR_TAGS, *tanks], include_system=False))

    notices.step("Load the nicknames with File > Load Nicknames from CSV")
    notices.answer("Select Nickname CSV", str(mock_project.nicknames))
    choose_menu(app.root, "File", "Load Nicknames from CSV...")
    settle(app.root)

    notices.step("Open Tools > Address Editor. The Tag Browser opens beside it")
    choose_menu(app.root, "Tools", "Address Editor...")
    (editor,) = app._data.editors
    wait_until(app.root, lambda: editor._nav_window is not None, "the Tag Browser to open")
    tree = editor._nav_window.outline.tree

    notices.step("Double-click Tank_Pump[1-10] > 1 in the Tag Browser's Outline")
    double_click_tree_item(tree, tree_item(tree, "Tank_Pump[1-10]", "1"))
    settle(app.root)

    panel = editor._get_current_panel()
    assert panel.filter_var.get() == "tree:Tank_Pump1"
    shown = [panel.rows[index].nickname for index in panel._displayed_rows]
    assert shown == ["Tank_Pump1", "Tank_Pump1_Run"]
