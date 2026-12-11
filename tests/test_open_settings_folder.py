"""Help > Open Settings Folder opens the folder that holds ClickNick's settings file."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from clicknick import app as app_module
from clicknick.app import ClickNickApp
from clicknick.config import AppSettings
from clicknick.services.settings_file import default_settings_path
from clicknick.workspace_controller import WorkspaceController


def _app(settings_path, tk_root) -> ClickNickApp:
    app = ClickNickApp.__new__(ClickNickApp)
    app.root = MagicMock()
    app.settings = AppSettings(settings_path)
    return app


def test_the_settings_folder_is_the_one_the_settings_file_lives_in(tmp_path, tk_root) -> None:
    assert AppSettings(tmp_path / "ClickNick" / "settings.json").folder == tmp_path / "ClickNick"
    assert AppSettings().folder == default_settings_path().parent


def test_it_opens_the_folder_in_explorer(tmp_path, monkeypatch, tk_root) -> None:
    opened = []
    monkeypatch.setattr(app_module.os, "startfile", opened.append, raising=False)
    boxes = MagicMock()
    monkeypatch.setattr(app_module.messagebox, "showinfo", boxes)

    _app(tmp_path / "settings.json", tk_root)._open_settings_folder()

    assert opened == [tmp_path]
    boxes.assert_not_called()


def test_it_says_so_when_the_folder_does_not_exist(tmp_path, monkeypatch, tk_root) -> None:
    opened = []
    monkeypatch.setattr(app_module.os, "startfile", opened.append, raising=False)
    boxes = MagicMock()
    monkeypatch.setattr(app_module.messagebox, "showinfo", boxes)

    _app(tmp_path / "missing" / "settings.json", tk_root)._open_settings_folder()

    assert opened == []
    title, message = boxes.call_args.args
    assert title == "Open Settings Folder"
    assert str(tmp_path / "missing") in message


def test_it_reports_an_explorer_failure(tmp_path, monkeypatch, tk_root) -> None:
    def fail(_path):
        raise OSError("no shell")

    monkeypatch.setattr(app_module.os, "startfile", fail, raising=False)
    error = MagicMock()
    monkeypatch.setattr(app_module.messagebox, "showerror", error)

    _app(tmp_path / "settings.json", tk_root)._open_settings_folder()

    assert "no shell" in error.call_args.args[1]


def test_the_help_menu_has_the_entry(tk_root) -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app.root = tk_root
    app.settings = AppSettings()
    app._workspace = WorkspaceController(SimpleNamespace(_session=None))
    app._refresh_upgrade_entry = MagicMock()
    app._create_menu_bar()
    menubar = tk_root.nametowidget(tk_root.cget("menu"))
    try:
        help_menu = tk_root.nametowidget(menubar.entrycget(menubar.index("Help"), "menu"))
        entry = help_menu.index("Open Settings Folder")
        assert help_menu.type(entry) == "command"
    finally:
        tk_root.config(menu="")
        menubar.destroy()


@pytest.mark.parametrize("label", ["Now", "Auto on Sync"])
def test_the_redraw_submenu_holds_the_entry(tk_root, label) -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app.root = tk_root
    app.settings = AppSettings()
    app._workspace = WorkspaceController(SimpleNamespace(_session=None))
    app._refresh_upgrade_entry = MagicMock()
    app._create_menu_bar()
    menubar = tk_root.nametowidget(tk_root.cget("menu"))
    try:
        assert app.redraw_menu.index(label) == (0 if label == "Now" else 1)
        assert app._redraw_now_index == 0
        assert app.redraw_menu.entrycget(0, "state") == "disabled"
        assert str(app.redraw_menu.entrycget(1, "variable")) == str(app.settings.redraw_on_sync_var)
        tools = app.tools_menu
        labels = [
            tools.entrycget(i, "label")
            for i in range(tools.index("end") + 1)
            if tools.type(i) != "separator"
        ]
        assert "Redraw Ladder in CLICK" in labels
        assert "Redraw Nicknames in CLICK" not in labels
        assert "Redraw Ladder on Sync" not in labels
    finally:
        tk_root.config(menu="")
        menubar.destroy()
