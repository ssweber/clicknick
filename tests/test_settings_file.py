"""ClickNick's settings file: Redraw Ladder on Sync, its one-time notice and where new workspaces go."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from clicknick.config import AppSettings
from clicknick.services import settings_file
from clicknick.services.settings_file import (
    SavedSettings,
    WorkspaceHome,
    read_settings,
    read_workspace_home,
    write_settings,
)
from clicknick.services.unreadable_file import UnreadableFileError


@pytest.mark.parametrize(
    "saved",
    [
        SavedSettings(),
        SavedSettings(redraw_on_sync=False),
        SavedSettings(redraw_on_sync=True, redraw_notice_shown=True),
        SavedSettings(redraw_notice_shown=True),
    ],
)
def test_written_settings_read_back(tmp_path, saved) -> None:
    path = tmp_path / "ClickNick" / "settings.json"

    assert write_settings(saved, path)

    assert read_settings(path) == saved
    assert not path.with_suffix(".json.staging").exists()


def test_the_file_holds_only_what_was_set(tmp_path) -> None:
    path = tmp_path / "settings.json"

    write_settings(SavedSettings(redraw_notice_shown=True), path)

    assert json.loads(path.read_text(encoding="utf-8")) == {"redraw_notice_shown": True}


def test_the_default_path_is_under_localappdata(monkeypatch, tmp_path) -> None:
    monkeypatch.undo()  # Drop the conftest fixture's path for this test
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    assert settings_file.default_settings_path() == tmp_path / "ClickNick" / "settings.json"


@pytest.mark.parametrize(
    "text",
    [
        "{not json",
        "[true]",
        '{"redraw_on_sync": "no", "redraw_notice_shown": 1}',
        "",
        "[" * 200_000 + "]" * 200_000,
    ],
    ids=["not json", "a list", "not booleans", "empty", "deeply nested"],
)
def test_an_unreadable_file_counts_as_never_set(tmp_path, text) -> None:
    path = tmp_path / "settings.json"
    path.write_text(text, encoding="utf-8")

    assert read_settings(path) == SavedSettings()


def test_a_folder_in_place_of_the_file_counts_as_never_set(tmp_path) -> None:
    path = tmp_path / "settings.json"
    path.mkdir()

    assert read_settings(path) == SavedSettings()
    assert not write_settings(SavedSettings(redraw_on_sync=False), path)
    assert not path.with_suffix(".json.staging").exists()


def test_a_missing_file_counts_as_never_set(tmp_path) -> None:
    assert read_settings(tmp_path / "settings.json") == SavedSettings()


# -- AppSettings -------------------------------------------------------------------------


def test_the_setting_is_on_and_the_notice_due_with_no_settings_file(tk_root, tmp_path) -> None:
    settings = AppSettings(tmp_path / "settings.json")

    assert settings.redraw_on_sync
    assert settings.redraw_notice_due


@pytest.mark.parametrize("value", [True, False])
def test_the_setting_is_read_back_at_start(tk_root, tmp_path, value) -> None:
    path = tmp_path / "settings.json"
    write_settings(SavedSettings(redraw_on_sync=value), path)

    settings = AppSettings(path)

    assert settings.redraw_on_sync is value
    assert not settings.redraw_notice_due


def test_an_unreadable_file_starts_as_never_set(tk_root, tmp_path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{not json", encoding="utf-8")

    settings = AppSettings(path)

    assert settings.redraw_on_sync
    assert settings.redraw_notice_due


def test_the_notice_and_the_setting_are_saved_together(tk_root, tmp_path) -> None:
    path = tmp_path / "settings.json"
    settings = AppSettings(path)

    settings.mark_redraw_notice_shown()
    settings.redraw_on_sync_var.set(False)

    assert read_settings(path) == SavedSettings(redraw_on_sync=False, redraw_notice_shown=True)


def test_two_clicknicks_keep_each_others_values(tk_root, tmp_path) -> None:
    path = tmp_path / "settings.json"
    first = AppSettings(path)
    second = AppSettings(path)

    second.redraw_on_sync_var.set(False)
    first.mark_redraw_notice_shown()

    assert read_settings(path) == SavedSettings(redraw_on_sync=False, redraw_notice_shown=True)


def test_a_file_unreadable_at_a_save_keeps_the_setting_that_was_saved(tk_root, tmp_path) -> None:
    """Another ClickNick may be replacing the file at that moment."""
    path = tmp_path / "settings.json"
    settings = AppSettings(path)
    settings.redraw_on_sync_var.set(False)
    path.write_text("{garbled", encoding="utf-8")

    settings.mark_redraw_notice_shown()

    assert read_settings(path) == SavedSettings(redraw_on_sync=False, redraw_notice_shown=True)


def test_a_failed_write_keeps_the_values_until_closing(tk_root, tmp_path, caplog) -> None:
    path = tmp_path / "settings.json"
    path.mkdir()
    settings = AppSettings(path)

    with caplog.at_level(logging.WARNING):
        settings.mark_redraw_notice_shown()

    assert not settings.redraw_notice_due
    assert "Could not save ClickNick's settings file" in caplog.text


# -- Where new workspaces go ---------------------------------------------------------------


@pytest.mark.parametrize(
    "home",
    [WorkspaceHome(), WorkspaceHome(Path("C:/Users/Engineer/Documents/ClickNick"))],
    ids=["a folder for each PLC", "one folder for all PLCs"],
)
def test_the_workspace_home_reads_back(tmp_path, home) -> None:
    path = tmp_path / "settings.json"

    assert write_settings(SavedSettings(workspace_home=home), path)

    assert read_settings(path) == SavedSettings(workspace_home=home)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["workspace_home"] == {"folder": str(home.folder) if home.folder else None}


@pytest.mark.parametrize(
    "value",
    [[], {"folder": 3}, {"folder": ""}, {}, "C:/ClickNick", None],
    ids=["a list", "a number", "blank", "no folder key", "a string", "null"],
)
def test_a_workspace_home_of_the_wrong_kind_counts_as_never_chosen(tmp_path, value) -> None:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"workspace_home": value}), encoding="utf-8")

    assert read_settings(path).workspace_home is None


def test_choosing_the_workspace_home_keeps_the_other_settings(tk_root, tmp_path) -> None:
    path = tmp_path / "settings.json"
    settings = AppSettings(path)
    settings.redraw_on_sync_var.set(False)
    home = WorkspaceHome(tmp_path / "ClickNick")

    settings.set_workspace_home(home)
    settings.mark_redraw_notice_shown()

    assert settings.workspace_home == home
    assert read_settings(path) == SavedSettings(
        redraw_on_sync=False, redraw_notice_shown=True, workspace_home=home
    )


def test_a_workspace_home_that_another_clicknick_chose_counts(tk_root, tmp_path) -> None:
    path = tmp_path / "settings.json"
    first = AppSettings(path)
    second = AppSettings(path)
    home = WorkspaceHome(tmp_path / "ClickNick")

    second.set_workspace_home(home)
    first.mark_redraw_notice_shown()

    assert first.workspace_home == home
    assert read_settings(path).workspace_home == home


def test_a_missing_settings_file_holds_no_workspace_home(tmp_path) -> None:
    assert read_workspace_home(tmp_path / "settings.json") is None


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("", "the file is empty"),
        ("{", "the file is not valid JSON"),
        ("[]", "the file holds no settings"),
        ('{"workspace_home": {"folder": 3}}', "workspace_home names no folder"),
    ],
    ids=["empty", "not JSON", "not an object", "the wrong kind"],
)
def test_a_settings_file_that_cannot_be_read_never_counts_as_no_choice(
    tk_root, tmp_path, content, reason
) -> None:
    """ClickNick offers to make a workspace only once it knows what the user chose."""
    path = tmp_path / "settings.json"
    path.write_text(content, encoding="utf-8")
    settings = AppSettings(path)

    with pytest.raises(UnreadableFileError, match=reason):
        read_workspace_home(path)
    with pytest.raises(UnreadableFileError):
        _ = settings.workspace_home


def test_a_settings_file_that_another_program_holds_open_cannot_be_read(
    monkeypatch, tmp_path
) -> None:
    path = tmp_path / "settings.json"
    assert write_settings(SavedSettings(workspace_home=WorkspaceHome(tmp_path)), path)
    read_text = Path.read_text

    def held_open(self: Path, *args, **kwargs):
        if self == path:
            raise PermissionError(13, "Being used by another process", str(self), 32)
        return read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", held_open)

    with pytest.raises(UnreadableFileError) as raised:
        read_workspace_home(path)
    assert raised.value.path == path
    assert not raised.value.damaged
