import logging
import tkinter as tk
from dataclasses import dataclass, replace
from pathlib import Path

from .services import settings_file

logger = logging.getLogger(__name__)


@dataclass
class AppSettings:
    """Application settings and configuration."""

    EXCLUDE_PLACEHOLDER_TEXT = "txt1, txt2, txt3"

    def __init__(self, settings_path: Path | None = None):
        """Create the settings, with the values saved in *settings_path*.

        *settings_path* defaults to ``settings_file.default_settings_path()``.
        """
        self.search_var = tk.StringVar(value="contains")
        self.sort_by_nickname_var = tk.BooleanVar(value=False)
        self.exclude_sc_sd_var = tk.BooleanVar(value=False)
        self.exclude_nicknames_var = tk.StringVar(value="")
        self.show_info_tooltip_var = tk.BooleanVar(value=True)
        # Tools > Redraw Ladder in CLICK > Auto on Sync. It is on until the user turns it off.
        self._settings_path = settings_path
        self._saved = settings_file.read_settings(settings_path)
        saved_redraw = self._saved.redraw_on_sync
        self.redraw_on_sync_var = tk.BooleanVar(
            value=True if saved_redraw is None else saved_redraw
        )
        self.redraw_on_sync_var.trace_add("write", self._on_redraw_on_sync_set)

    @property
    def exclude_sc_sd(self) -> bool:
        """Get SC/SD exclusion setting."""
        return self.exclude_sc_sd_var.get() if self.exclude_sc_sd_var else False

    @property
    def exclude_terms(self) -> str:
        """Get exclude terms setting."""
        return self.exclude_nicknames_var.get() if self.exclude_nicknames_var else ""

    def get_exclude_terms_list(self) -> list[str]:
        """Parse exclude terms, handling placeholder text."""
        exclude_terms = self.exclude_terms
        if exclude_terms == AppSettings.EXCLUDE_PLACEHOLDER_TEXT:
            return []
        return [term.strip().lower() for term in exclude_terms.split(",") if term.strip()]

    @property
    def search_mode(self) -> str:
        """Get current search mode."""
        return self.search_var.get() if self.search_var else "contains"

    @property
    def sort_by_nickname(self) -> bool:
        """Get nickname sorting setting."""
        return self.sort_by_nickname_var.get() if self.sort_by_nickname_var else False

    @property
    def folder(self) -> Path:
        """The folder that holds the settings file."""
        return (self._settings_path or settings_file.default_settings_path()).parent

    @property
    def redraw_on_sync(self) -> bool:
        """Return True if CLICK should redraw its nicknames after each Sync."""
        return self.redraw_on_sync_var.get()

    @property
    def redraw_notice_due(self) -> bool:
        """Return True if the next redraw after a Sync should show the notice about it.

        The notice shows once for each Windows user. It never shows once the user has set
        Redraw Ladder in CLICK > Auto on Sync in the Tools menu.
        """
        return not self._saved.redraw_notice_shown and self._saved.redraw_on_sync is None

    def mark_redraw_notice_shown(self) -> None:
        """Save that the notice about the redraw after a Sync has shown."""
        self._save(redraw_notice_shown=True)

    def _on_redraw_on_sync_set(self, *_args: object) -> None:
        """Save Tools > Redraw Ladder in CLICK > Auto on Sync each time the user sets it in the Tools menu."""
        self._save(redraw_on_sync=self.redraw_on_sync)

    @property
    def workspace_home(self) -> settings_file.WorkspaceHome | None:
        """Return where ClickNick makes a new workspace, or None if the user has not chosen.

        Read the settings file each time, so a choice that another ClickNick saved counts.
        If the file holds no choice, return this ClickNick's own. Raise UnreadableFileError
        if the file exists and cannot be read. ClickNick then cannot tell what the user
        chose, so it offers no workspace.
        """
        on_file = settings_file.read_workspace_home(self._settings_path)
        return on_file if on_file is not None else self._saved.workspace_home

    def set_workspace_home(self, home: settings_file.WorkspaceHome) -> None:
        """Save *home* as where ClickNick makes a new workspace."""
        self._save(workspace_home=home)

    def _save(self, **changes: object) -> None:
        """Use *changes* from now on and write them to the settings file.

        Read the file again first and change only the values in *changes*. So another
        ClickNick that saved a value since this one started keeps it. Where the file leaves a
        value unset, or cannot be read, keep this ClickNick's value. So a value that has
        been set never goes back to unset. If the write fails, log a warning. ClickNick then
        uses *changes* until it closes.
        """
        own = self._saved
        on_file = settings_file.read_settings(self._settings_path)
        merged = settings_file.SavedSettings(
            redraw_on_sync=own.redraw_on_sync
            if on_file.redraw_on_sync is None
            else on_file.redraw_on_sync,
            redraw_notice_shown=on_file.redraw_notice_shown or own.redraw_notice_shown,
            workspace_home=own.workspace_home
            if on_file.workspace_home is None
            else on_file.workspace_home,
        )
        self._saved = replace(own, **changes)
        saved = replace(merged, **changes)
        if not settings_file.write_settings(saved, self._settings_path):
            logger.warning("Could not save ClickNick's settings file")

    @property
    def show_info_tooltip(self) -> bool:
        """Get info tooltip display setting."""
        return self.show_info_tooltip_var.get() if self.show_info_tooltip_var else True
