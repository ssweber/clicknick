"""The Workspace setup window and the question that names a PLC and adds it to the folder."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from clicknick.views.add_plc_dialog import AddPlcDialog
from clicknick.views.workspace_setup_window import SetupActions, SetupView, WorkspaceSetupWindow

_HOME = Path("C:/Users/Engineer/Documents/ClickNick")
_NO_WORKSPACE = SetupView(
    plc_name="CasePacker",
    workspace=None,
    note="",
    add_button="Add to ClickNick folder",
    add_detail=f"Makes {_HOME / 'CasePacker'}",
    known=(),
    home_choice="one",
    home_folder=_HOME,
    home_error=None,
)


@pytest.fixture
def setup(tk_root):
    actions = SetupActions(
        open_folder=MagicMock(),
        move=MagicMock(),
        add=MagicMock(),
        known_selected=MagicMock(),
        find_existing=MagicMock(),
        choose_folder=MagicMock(),
        choose_home=MagicMock(),
        change_home_folder=MagicMock(),
        close=MagicMock(),
    )
    window = WorkspaceSetupWindow(tk_root, actions)
    yield window, actions
    window.window.destroy()


def _packed(widget) -> bool:
    return widget.winfo_manager() != ""


def test_a_plc_without_a_workspace_is_offered_the_folder_for_all_plcs(setup) -> None:
    window, actions = setup

    window.show(_NO_WORKSPACE)

    assert window.window.title() == "Workspace setup - CasePacker"
    assert window.workspace_var.get() == "None yet. This project uses a temporary workspace."
    assert not _packed(window.workspace_buttons)
    assert _packed(window.setup_group)
    assert _packed(window.add_row)
    assert window.add_button.cget("text") == "Add to ClickNick folder"
    window.add_button.invoke()
    actions.add.assert_called_once_with()
    assert window.home_var.get() == "one"


def test_a_plc_with_a_workspace_shows_its_folder_and_hides_set_up(setup) -> None:
    window, _actions = setup
    workspace = _HOME / "CasePacker Workspace"

    window.show(replace(_NO_WORKSPACE, workspace=workspace, add_button=None, add_detail=""))

    assert window.workspace_var.get() == str(workspace)
    assert _packed(window.workspace_buttons)
    assert not _packed(window.setup_group)


def test_a_folder_for_each_plc_offers_no_add_button(setup) -> None:
    window, _actions = setup

    window.show(replace(_NO_WORKSPACE, add_button=None, add_detail="", home_choice="each"))

    assert _packed(window.setup_group)
    assert not _packed(window.add_row)
    assert window.home_var.get() == "each"


def test_picking_where_new_workspaces_go_calls_the_controller(setup) -> None:
    window, actions = setup
    window.show(replace(_NO_WORKSPACE, home_choice="each"))

    window.one_radio.invoke()
    window.change_button.invoke()

    actions.choose_home.assert_called_once_with("one")
    actions.change_home_folder.assert_called_once_with()


def test_an_unreadable_settings_file_locks_where_new_workspaces_go(setup) -> None:
    window, _actions = setup

    window.show(replace(_NO_WORKSPACE, home_error="Could not read settings.json"))

    for widget in (window.one_radio, window.each_radio, window.change_button):
        assert str(widget.cget("state")) == "disabled"
    assert window.home_error_var.get() == "Could not read settings.json"


def test_a_project_with_no_plc_name_says_so(setup) -> None:
    window, _actions = setup

    window.show(replace(_NO_WORKSPACE, plc_name=None))

    assert window.window.title() == "Workspace setup"
    assert window.plc_name_var.get().startswith("None.")


# -- The question that names the PLC and adds it -------------------------------


def test_the_name_question_names_the_folder_that_yes_makes(tk_root) -> None:
    dialog = AddPlcDialog(tk_root, _HOME, MagicMock(return_value=None))

    dialog.name_var.set("Case Packer")

    assert dialog.folder_var.get() == (
        f"ClickNick will make its workspace at {_HOME / 'Case-Packer'}."
    )
    dialog._no()


def test_yes_hands_over_the_name_without_spaces_at_either_end(tk_root) -> None:
    accept = MagicMock(return_value=None)
    dialog = AddPlcDialog(tk_root, _HOME, accept)
    dialog.name_var.set("  CasePacker  ")

    dialog._yes()

    accept.assert_called_once_with("CasePacker")
    assert dialog.result == "CasePacker"


def test_a_refused_name_keeps_the_question_open_and_says_why(tk_root) -> None:
    dialog = AddPlcDialog(tk_root, _HOME, MagicMock(return_value="Too long."))
    dialog.name_var.set("CasePacker")

    dialog._yes()

    assert dialog.result is None
    assert dialog.error_var.get() == "Too long."
    assert dialog.window.winfo_exists()
    dialog._no()
    assert dialog.result is None


def test_a_pick_in_the_list_is_not_kept_after_the_question(setup) -> None:
    window, _actions = setup
    known = r"D:\Projects\CasePacker Workspace"
    window.show(replace(_NO_WORKSPACE, known=(known,)))
    window.known_var.set(known)

    window.show(replace(_NO_WORKSPACE, known=(known,)))

    assert window.known_var.get() == ""
