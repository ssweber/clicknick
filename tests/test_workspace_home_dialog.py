"""The question where ClickNick makes new workspaces."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from clicknick.services.settings_file import WorkspaceHome
from clicknick.views.workspace_home_dialog import WorkspaceHomeDialog


@pytest.fixture
def showerror(monkeypatch) -> MagicMock:
    mock = MagicMock()
    monkeypatch.setattr("clicknick.views.workspace_home_dialog.messagebox.showerror", mock)
    return mock


def test_the_first_question_offers_clicknick_in_documents(tk_root, monkeypatch) -> None:
    documents = Path("C:/Users/Engineer/OneDrive/Documents/ClickNick")
    monkeypatch.setattr(
        "clicknick.views.workspace_home_dialog.default_workspace_home", lambda: documents
    )

    dialog = WorkspaceHomeDialog(tk_root, None)

    assert dialog.choice_var.get() == "one"
    assert Path(dialog.folder_var.get()) == documents
    dialog._cancel()
    assert dialog.result is None


def test_a_folder_for_each_plc_saves_no_folder(tk_root, tmp_path) -> None:
    dialog = WorkspaceHomeDialog(tk_root, WorkspaceHome(tmp_path))
    dialog.choice_var.set("each")
    dialog._show_choice()

    dialog._ok()

    assert dialog.result == WorkspaceHome()


def test_the_answer_shows_again_when_the_user_asks_to_change_it(tk_root) -> None:
    dialog = WorkspaceHomeDialog(tk_root, WorkspaceHome())

    assert dialog.choice_var.get() == "each"
    assert str(dialog.folder_entry.cget("state")) == "disabled"
    dialog._cancel()


def test_one_folder_saves_the_folder_even_before_it_exists(tk_root, tmp_path, showerror) -> None:
    dialog = WorkspaceHomeDialog(tk_root, None)
    dialog.folder_var.set(f"  {tmp_path / 'PLC Workspaces'}  ")

    dialog._ok()

    showerror.assert_not_called()
    assert dialog.result == WorkspaceHome(tmp_path / "PLC Workspaces")


@pytest.mark.parametrize("text", ["", "ClickNick", "Documents\\ClickNick"])
def test_a_folder_without_its_drive_is_refused(tk_root, showerror, text) -> None:
    dialog = WorkspaceHomeDialog(tk_root, None)
    dialog.folder_var.set(text)

    dialog._ok()

    assert dialog.result is None
    assert "starting with its drive" in showerror.call_args.args[1]
    dialog._cancel()


def test_a_file_is_refused(tk_root, tmp_path, showerror) -> None:
    file = tmp_path / "ClickNick"
    file.write_text("", encoding="utf-8")
    dialog = WorkspaceHomeDialog(tk_root, None)
    dialog.folder_var.set(str(file))

    dialog._ok()

    assert dialog.result is None
    assert showerror.call_args.args[1] == f"{file} is a file. Choose a folder."
    dialog._cancel()
