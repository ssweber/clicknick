"""Read and write ClickNick's saved settings in ``%LOCALAPPDATA%\\ClickNick\\settings.json``.

The file holds three values:

- ``redraw_on_sync``: Tools > Redraw Ladder in CLICK > Auto on Sync. ClickNick writes it only once the user
  sets it in the Tools menu.
- ``redraw_notice_shown``: whether ClickNick has shown the notice that explains the redraw
  after a Sync.
- ``workspace_home``: where ClickNick makes a new workspace, as ``{"folder": <path>}`` for
  one folder that holds a folder for each PLC, or ``{"folder": null}`` when the user picks a
  folder for each PLC. ClickNick writes it only once the user has chosen.

A value that is missing, or that is not of its type, counts as never set. So does every
value in a file that is missing or unreadable. The one exception is ``read_workspace_home``,
which ClickNick reads before it offers to make a workspace. It raises UnreadableFileError
for a file that exists and cannot be read.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from .unreadable_file import UnreadableFileError, read_text_if_present

REDRAW_ON_SYNC = "redraw_on_sync"
REDRAW_NOTICE_SHOWN = "redraw_notice_shown"
WORKSPACE_HOME = "workspace_home"


@dataclass(frozen=True)
class WorkspaceHome:
    """Where ClickNick makes a new workspace, as the user chose once for every PLC."""

    # The folder that holds a folder for each PLC's workspace. None when the user picks a
    # folder for each PLC in Workspace setup.
    folder: Path | None = None


@dataclass(frozen=True)
class SavedSettings:
    """The values in the settings file."""

    # None until the user sets Tools > Redraw Ladder in CLICK > Auto on Sync
    redraw_on_sync: bool | None = None
    redraw_notice_shown: bool = False
    # None until the user chooses where ClickNick makes new workspaces
    workspace_home: WorkspaceHome | None = None


def default_settings_path() -> Path:
    """Return ``%LOCALAPPDATA%\\ClickNick\\settings.json``."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    root = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    return root / "ClickNick" / "settings.json"


def read_settings(path: Path | None = None) -> SavedSettings:
    """Return the settings saved in *path*, or in ``default_settings_path()`` if it is None."""
    try:
        payload = json.loads((path or default_settings_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):  # A deeply nested file raises RecursionError
        return SavedSettings()
    if not isinstance(payload, dict):
        return SavedSettings()
    redraw = payload.get(REDRAW_ON_SYNC)
    shown = payload.get(REDRAW_NOTICE_SHOWN)
    return SavedSettings(
        redraw_on_sync=redraw if isinstance(redraw, bool) else None,
        redraw_notice_shown=shown is True,
        workspace_home=_read_workspace_home(payload.get(WORKSPACE_HOME)),
    )


def read_workspace_home(path: Path | None = None) -> WorkspaceHome | None:
    """Return where the settings file says ClickNick makes new workspaces.

    Read *path*, or ``default_settings_path()`` if *path* is None. Return None if the file
    does not exist or holds no ``workspace_home``. Raise UnreadableFileError if the file
    exists and cannot be read, if it holds no JSON object, or if its ``workspace_home`` is
    not of its type.
    """
    path = path or default_settings_path()
    text = read_text_if_present(path)
    if text is None:
        return None
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError) as exc:
        reason = "the file is empty" if not text.strip() else "the file is not valid JSON"
        raise UnreadableFileError(path, reason, damaged=True) from exc
    if not isinstance(payload, dict):
        raise UnreadableFileError(path, "the file holds no settings", damaged=True)
    if WORKSPACE_HOME not in payload:
        return None
    home = _read_workspace_home(payload[WORKSPACE_HOME])
    if home is None:
        raise UnreadableFileError(
            path, f"{WORKSPACE_HOME} names no folder that ClickNick can use", damaged=True
        )
    return home


def _read_workspace_home(value: object) -> WorkspaceHome | None:
    """Return the WorkspaceHome that *value* holds, or None if it holds none."""
    if not isinstance(value, dict) or "folder" not in value:
        return None
    folder = value["folder"]
    if folder is None:
        return WorkspaceHome()
    if isinstance(folder, str) and folder.strip():
        return WorkspaceHome(Path(folder))
    return None


def write_settings(settings: SavedSettings, path: Path | None = None) -> bool:
    """Save *settings*. Return False if the file could not be written.

    Write *path*, or ``default_settings_path()`` if *path* is None. Leave out
    ``redraw_on_sync`` and ``workspace_home`` while the user has not set them. Write a staging
    file first and then replace the settings file with it. A failed write leaves the old file
    as it was and removes the staging file.
    """
    payload: dict[str, object] = {REDRAW_NOTICE_SHOWN: settings.redraw_notice_shown}
    if settings.redraw_on_sync is not None:
        payload[REDRAW_ON_SYNC] = settings.redraw_on_sync
    home = settings.workspace_home
    if home is not None:
        payload[WORKSPACE_HOME] = {"folder": str(home.folder) if home.folder else None}
    target = path or default_settings_path()
    staging = target.with_suffix(".json.staging")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        staging.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        staging.replace(target)
    except OSError:
        staging.unlink(missing_ok=True)
        return False
    return True
