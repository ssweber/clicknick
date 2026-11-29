"""Data session: the loaded address data and everything bound to it.

A DataSession is the one place that knows which store is current. The AddressStore, the
Dataview model built on it, and the editor windows that show it all belong to one
DataSession. CSV data and database data are both a DataSession. When you load different
data, ClickNick closes the current session, prompting about unsaved edits, and opens a
new one. No window or model can keep pointing at a replaced store.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    import tkinter as tk
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from .data.address_store import AddressStore
    from .data.shared_dataview import SharedDataviewData


class EditorWindow(Protocol):
    """What DataSession and the app need from an editor window."""

    def close_without_prompt(self) -> None: ...

    def refresh_title(self) -> None: ...

    def winfo_exists(self) -> bool | int: ...


class AddressEditor(EditorWindow, Protocol):
    def commit_open_cell_editor(self) -> bool:
        """Turn text typed in an open cell editor into an edit. Return False if it cannot commit."""
        ...


class DataviewWindow(EditorWindow, Protocol):
    def commit_open_cell_editor(self) -> bool:
        """Turn text typed in an open cell editor into an edit. Return False if it cannot commit."""
        ...

    def refresh_file_list(self) -> None: ...

    def drop_open_cell_editors(self) -> list[str]:
        """Commit the text typed in open cell editors, and cancel each one that will not commit.

        Return a line for each cancelled cell. Show no warning.
        """
        ...

    def has_unsaved_changes(self) -> bool: ...

    def save_all(self, *, skip_failed: bool = False) -> bool: ...


def _close_quietly(window: EditorWindow) -> None:
    try:
        window.close_without_prompt()
    except Exception:
        import traceback

        traceback.print_exc()


class DataSession:
    """Owns the current AddressStore and the windows and models bound to it."""

    def __init__(
        self,
        store: AddressStore,
        on_dataview_saved: Callable[[list[Path]], None] | None = None,
    ) -> None:
        """Own *store*. ``dataview_saved`` passes the Data View Editor's saves to *on_dataview_saved*."""
        self.store = store
        self._on_dataview_saved = on_dataview_saved
        self.dataview: SharedDataviewData | None = None
        self._editors: list[AddressEditor] = []
        self._dataview_window: DataviewWindow | None = None
        # How many close() calls are asking whether to save. A close() can start inside
        # another one, because Tk runs other events while a message box is open.
        self._confirming_close = 0
        self._closed_click_folder: Path | None = None

    @property
    def confirming_close(self) -> bool:
        """True while close() asks whether to save. The connection watch waits meanwhile."""
        return self._confirming_close > 0

    @property
    def closed_click_folder(self) -> Path | None:
        """The temp folder of the CLICK window that closed while this data was loaded, or None.

        CLICK deletes the folder when its window closes, and a file saved there never reaches
        the project. So the Data View Editor saves a Data View from this folder only into a
        folder that the user picks outside it.
        """
        return self._closed_click_folder

    def click_window_closed(self, folder: Path) -> None:
        """Record *folder*, the temp folder of the connected CLICK window, which has closed."""
        self._closed_click_folder = folder

    def dataview_saved(self, paths: Sequence[Path]) -> None:
        """Report the .cdv files that one save in the Data View Editor wrote.

        Pass every file that one command wrote, such as a Save All. The callback that the app
        gave this session receives them in one call. It does not receive a file in
        ``closed_click_folder``, and it is not called when no file is left.
        """
        from .utils.click_temp import path_in_folder

        gone = self._closed_click_folder
        kept = [path for path in paths if gone is None or not path_in_folder(path, gone)]
        if kept and self._on_dataview_saved is not None:
            self._on_dataview_saved(kept)

    # -- Windows -------------------------------------------------------------

    @property
    def editors(self) -> tuple[AddressEditor, ...]:
        """Return the open Address Editor windows."""
        return tuple(self._editors)

    @property
    def dataview_window(self) -> DataviewWindow | None:
        """Return the open Data View Editor window, or None. Only one can be open at a time."""
        return self._dataview_window

    @property
    def has_open_windows(self) -> bool:
        return bool(self._editors) or self._dataview_window is not None

    def register_editor(self, window: AddressEditor) -> None:
        if window not in self._editors:
            self._editors.append(window)

    def unregister_editor(self, window: AddressEditor) -> None:
        if window in self._editors:
            self._editors.remove(window)

    def register_dataview_window(self, window: DataviewWindow) -> None:
        self._dataview_window = window

    def unregister_dataview_window(self, window: DataviewWindow) -> None:
        if self._dataview_window is window:
            self._dataview_window = None

    def commit_open_cell_editors(self) -> bool:
        """Turn text still typed in Address Editor cells into edits. Return False if a cell fails.

        This method tries every editor, even after one fails.
        """
        committed = [editor.commit_open_cell_editor() for editor in self._editors]
        return all(committed)

    def _confirm_close(self, parent: tk.Misc | None) -> bool:
        from tkinter import messagebox

        # Text still in a cell editor is an edit. A cell that cannot commit stops the close.
        if not self.commit_open_cell_editors():
            return False

        # Editor windows are Tk Toplevels. The protocols only name the methods we call.
        window = self._dataview_window
        if window is not None and not window.commit_open_cell_editor():
            return False
        if window is not None and window.has_unsaved_changes():
            dataview_owner: Any = window
            answer = messagebox.askyesnocancel(
                "Unsaved Changes",
                "You have unsaved changes in the Data View Editor. Save before closing?",
                parent=dataview_owner,
            )
            if answer is None:
                return False
            # A cancelled or failed save (the window says why) closes nothing
            if answer and not window.save_all():
                return False

        if self.store.has_unsaved_changes():
            owner: Any = self._editors[0] if self._editors else parent
            answer = messagebox.askyesnocancel(
                "Unsaved Changes",
                "You have unsaved address changes. Save before closing?",
                parent=owner,
            )
            if answer is None:
                return False
            if answer and self._closed_click_folder is not None and self.store.is_database:
                # The connection watch saw the window close during the question. Sync would
                # write into the database of a project that CLICK has closed.
                messagebox.showwarning(
                    "Unsaved Changes",
                    "ClickNick could not save your address changes, because the CLICK window "
                    "closed. The changes are discarded.",
                    parent=owner,
                )
            elif answer:
                try:
                    self.store.save_all_changes()
                except Exception as exc:
                    messagebox.showerror(
                        "Save Error",
                        f"Failed to save changes: {exc}\n\nNothing was closed.",
                        parent=owner,
                    )
                    return False
        return True

    def offer_to_save_dataview(self) -> None:
        """Ask whether to save the Data View Editor's unsaved edits, before it closes anyway.

        The caller closes the editor whatever the answer, so the question offers only Yes and
        No. First, the text in each cell editor that will not commit is dropped. Such text
        counts as an unsaved edit. Yes saves each changed Data View that can be saved. A Data
        View from ``closed_click_folder`` is saved only into a folder that the user picks. If
        a Data View is not saved, because the user cancels its save or the save fails, the
        question comes back. Only No discards the edits. After the save, a message names
        each cell whose text was dropped.
        """
        from tkinter import messagebox

        window = self._dataview_window
        if window is None:
            return
        # The user cannot finish a cell edit in a window that is about to close. A cell that
        # stayed open would stop every save.
        dropped = window.drop_open_cell_editors()
        if not dropped and not window.has_unsaved_changes():
            return
        # Editor windows are Tk Toplevels. The protocol only names the methods we call.
        owner: Any = window
        while messagebox.askyesno(
            "Unsaved Changes",
            "The CLICK window closed, and the Data View Editor will close. You have unsaved "
            "changes in the Data View Editor. Save them before it closes?\n\n"
            "CLICK deletes the window's DataView folder, so ClickNick asks where to save each "
            "Data View from that folder. No discards the changes.",
            icon=messagebox.WARNING,
            parent=owner,
        ):
            if window.save_all(skip_failed=True):
                if dropped:
                    messagebox.showwarning(
                        "Unsaved Changes",
                        "ClickNick could not accept the text that was still being typed in "
                        "these cells, and left it out:\n\n" + "\n".join(dropped),
                        parent=owner,
                    )
                return

    # -- Teardown ------------------------------------------------------------

    def close(self, parent: tk.Misc | None = None, *, prompt_save: bool = True) -> bool:
        """Close every window and stop monitoring the store.

        With prompt_save, ClickNick first offers to save unsaved Data View and address edits.
        If the user cancels or a save fails, this method closes nothing and returns False.
        While the prompts are open, ``confirming_close`` is True. If the CLICK window closed
        before the user answers the question about address edits on database data, Yes
        saves nothing, and the user is told.
        """
        if prompt_save:
            self._confirming_close += 1
            try:
                confirmed = self._confirm_close(parent)
            finally:
                self._confirming_close -= 1
            if not confirmed:
                return False
        self.force_close()
        return True

    def force_close(self) -> None:
        """Close every window without prompting and stop monitoring the store."""
        window = self._dataview_window
        self._dataview_window = None
        if window is not None:
            _close_quietly(window)
        for editor in list(self._editors):
            _close_quietly(editor)
        self._editors.clear()
        self.store.stop_file_monitoring()
