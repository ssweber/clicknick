"""Connect to CLICK windows and follow the connected one.

``ConnectionController`` lists the CLICK windows and connects to one. Connecting opens the
window's ``ConnectionSession`` and loads its database, or offers the CSV fallback. The
controller also follows a project change, notices the window closing, shows the
autocomplete popup while monitoring is on, and has the window redraw its nicknames
(``redraw_nicknames``).

The controller changes the session and the data only through the app. The session lives in
``ClickNickApp._session``. The data lives in ``ClickNickApp._data``, and the controller
changes it through ``_open_data`` and ``_close_data``. The controller keeps only this state
of its own:

- the CLICK windows that the combobox lists (``click_instances``);
- whether the user turned autocomplete popups on (``monitoring``);
- the Monitoring status line that is due a second after a load (``_status_after_id``);
- whether the ODBC warning has shown;
- whether a nickname redraw is running, and the request made while it runs
  (``_redraw_pending``);
- the redraw request made while the save prompts before a data close run
  (``redraws_held``).
"""

from __future__ import annotations

import logging
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from tkinter import messagebox
from typing import TYPE_CHECKING, Any, Protocol

from .connection_session import CONNECT_FIRST, ClickConnection
from .data.address_store import AddressStore
from .detection.window_detector import ClickInstance, ClickWindowDetector
from .utils.click_temp import click_temp_dir, path_in_folder
from .utils.mdb_shared import find_fallback_csv
from .views.dialogs import CsvFallbackDialog
from .views.overlay import Overlay

if TYPE_CHECKING:
    import tkinter as tk
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from tkinter import ttk

    from .config import AppSettings
    from .connection_session import ConnectionSession
    from .data.nickname_manager import NicknameManager
    from .data_session import DataSession
    from .services.click_redraw import RedrawResult
    from .utils.dialog_queue import DialogQueue
    from .views.redraw_splash import RedrawSplash
    from .workspace_controller import WorkspaceController

logger = logging.getLogger(__name__)

# The Tools submenu that redraws CLICK's ladder
REDRAW_MENU = "Redraw Ladder in CLICK"
# Its command that redraws at once
REDRAW_NOW = "Now"
# Its setting that redraws after each Sync
REDRAW_ON_SYNC = "Auto on Sync"
# How the status lines and the notice name them
REDRAW_NOW_PATH = f"Tools > {REDRAW_MENU} > {REDRAW_NOW}"
REDRAW_ON_SYNC_PATH = f"Tools > {REDRAW_MENU} > {REDRAW_ON_SYNC}"
# The notice after the first redraw that follows a Sync or a Data View save. It does not
# show once the user has set Tools > Redraw Ladder in CLICK > Auto on Sync.
REDRAW_NOTICE = (
    "CLICK doesn't redraw its ladder when ClickNick syncs nicknames. When ClickNick saves a "
    "Data View, CLICK doesn't count its project as changed. CLICK would then close without "
    "asking you to save the project, and the Data View change would be lost.\n\n"
    "So after a Sync or a Data View save, ClickNick opens CLICK's File > Import > Nickname "
    "and cancels it. CLICK then shows the new names, and it asks to save the project when "
    "you close it.\n\n"
    f"To stop this, turn off {REDRAW_ON_SYNC_PATH}."
)
# What the user does so that CLICK keeps a Data View change when no redraw has run. CLICK was
# observed to pack a changed .cdv into the project on a plain File > Save. It keeps only the
# Data Views that its project already has.
DATAVIEW_SAVE_STEPS = "Save the project in CLICK to keep the changes to its Data Views"
# CLICK was observed to ignore a .cdv that it had never seen, even after the redraw and a save.
NEW_DATAVIEW_STEPS = "To add a new Data View to the project, import it in CLICK"
# The status line when a command needs a CLICK window and none is connected
NOT_CONNECTED = f"⚠ {CONNECT_FIRST}"
# How many ticks of the connection watch (100 ms each) pass between two looks at src/plc
SOURCE_CHECK_TICKS = 20


def _merge_requests(
    request: tuple[int, bool, bool] | None, new: tuple[int, bool, bool]
) -> tuple[int, bool, bool]:
    """Return the redraw request that serves *request* and *new*.

    A request is (CLICK window, after_sync, after_dataview_save). If *request* is for another
    window, return *new*, because that window's request is dropped.
    """
    if request is None or request[0] != new[0]:
        return new
    return (new[0], request[1] or new[1], request[2] or new[2])


class ConnectionHost(Protocol):
    """The part of the app (``ClickNickApp``) that ConnectionController uses."""

    root: tk.Tk
    settings: AppSettings
    # The message boxes that wait for each other
    _dialogs: DialogQueue
    # The connected session and the loaded data live only here. Assigning either one
    # refreshes the main window.
    _session: ConnectionSession | None
    _data: DataSession | None
    nickname_manager: NicknameManager
    detector: ClickWindowDetector
    # The Workspace group and Workspace setup
    _workspace: WorkspaceController
    # Whether the main window is the active window
    _main_window_active: bool
    # The CLICK Windows section
    instances_combobox: ttk.Combobox
    selected_instance_var: tk.StringVar
    start_button: ttk.Button

    @property
    def _click(self) -> ClickConnection | None: ...

    @property
    def using_database(self) -> bool: ...

    def _open_data(
        self, store: AddressStore, *, still_wanted: Callable[[], bool] | None = None
    ) -> bool: ...

    def _close_data(self, *, prompt_save: bool) -> bool: ...

    def _open_dataview_editor(self) -> None: ...

    def _start_analysis_build(self) -> None: ...

    def _update_status(self, message: str, style: str = "normal") -> None: ...

    def _show_main_window(self) -> None: ...

    def _show_odbc_warning(self) -> None: ...

    def _on_sync_status_changed(self, pending: int) -> None: ...

    def _on_build_finished(self) -> None: ...

    def _remove_stale_compare_copies(self, open_hwnds: set[int]) -> None: ...


class ConnectionController:
    """The connection lifecycle: list, connect, follow, watch, close."""

    def __init__(self, app: ConnectionHost) -> None:
        self._app = app
        # The CLICK windows the combobox lists (ClickInstance values)
        self.click_instances: list[ClickInstance] = []
        # Whether autocomplete popups are on. Only the user's Start/Stop, or a window the
        # user picks, changes it. The connection watch (_monitor_task) runs whenever a
        # CLICK window is connected, whatever this says.
        self.monitoring = True
        self._status_after_id = None
        self._odbc_warning_shown = False
        # Whether a nickname redraw is running (redraw_nicknames). A redraw requested
        # meanwhile is kept as (CLICK window, after_sync, after_dataview_save) and runs when
        # the running one ends.
        self._redraw_running = False
        self._redraw_pending: tuple[int, bool, bool] | None = None
        # How many redraws_held blocks are open, and the request made in them, in the same form
        self._redraw_holds = 0
        self._redraw_held: tuple[int, bool, bool] | None = None
        # Ticks of the connection watch since it last looked at src/plc on disk
        self._source_ticks = 0

    # -- The window list -----------------------------------------------------

    def _instance_labels(self) -> list[str]:
        """Return the combobox label for each CLICK window.

        The label is the filename, plus the PID if two windows show the same filename.
        """
        counts = Counter(instance.filename for instance in self.click_instances)
        return [
            f"{instance.filename} (PID {instance.pid})"
            if counts[instance.filename] > 1
            else instance.filename
            for instance in self.click_instances
        ]

    def on_instance_selected(self, event=None):
        """Connect to the CLICK window picked in the combobox."""
        labels = self._instance_labels()
        selected_text = self._app.selected_instance_var.get()
        if selected_text not in labels:
            return
        instance = self.click_instances[labels.index(selected_text)]
        self.connect_to_instance(
            instance.pid, instance.title, instance.filename, instance.hwnd, user_picked=True
        )

    def _select_connected_instance(self) -> None:
        """Select the connected CLICK window in the combobox, or clear it if none is connected."""
        click = self._app._click
        label = ""
        if click is not None:
            for instance, text in zip(self.click_instances, self._instance_labels(), strict=True):
                if instance.hwnd == click.hwnd:
                    label = text
                    break
        self._app.selected_instance_var.set(label)

    def _show_instances(self, connected_title: str | None = None) -> None:
        """List the CLICK windows in the combobox and select the connected one.

        The connected window is always listed, under the project it shows. The list is read
        only now and then, and it leaves out a window whose title shows no project.
        *connected_title* is the window's title if the caller knows it.
        """
        click = self._app._click
        if click is not None:
            listed = next((i for i in self.click_instances if i.hwnd == click.hwnd), None)
            if listed is None or listed.filename != click.filename:
                title = connected_title or self._app.detector.get_window_title(click.hwnd) or ""
                entry = ClickInstance(click.pid, title, click.filename, click.hwnd)
                if listed is None:
                    self.click_instances = [*self.click_instances, entry]
                else:
                    self.click_instances = [
                        entry if instance is listed else instance
                        for instance in self.click_instances
                    ]
        self._app.instances_combobox["values"] = self._instance_labels()
        self._select_connected_instance()

    def refresh_click_instances(self):
        """List the running CLICK windows.

        Connect to the first one only if no window is connected and no data is loaded.
        Connecting replaces the loaded data, so in other cases the user picks. The list
        leaves out windows whose title shows no project. So a connected window that is
        missing from the list is closed only if its process is gone.
        """
        app = self._app
        try:
            click_instances = app.detector.get_click_instances()
        except Exception as e:
            print(f"Could not list the CLICK windows: {e}")
            self.click_instances = []
            self._show_instances()
            app._update_status(f"⚠ Could not list the CLICK windows: {e!s}", "error")
            app.start_button.state(["disabled"])
            return

        self.click_instances = click_instances
        click = app._click
        if (
            click is not None
            and all(instance.hwnd != click.hwnd for instance in click_instances)
            and not app.detector.check_window_exists(click.pid)
        ):
            self._on_window_gone(click)
        self._show_instances()
        app._remove_stale_compare_copies({instance.hwnd for instance in self.click_instances})

        if not click_instances:
            app._update_status(
                "⚠ No CLICK window with a project open. Open a project in CLICK, then click ⟳",
                "error",
            )
            app.start_button.state(["disabled"])
            return
        app.start_button.state(["!disabled"])

        if app._click is None and app._data is None:
            first = click_instances[0]
            self.connect_to_instance(first.pid, first.title, first.filename, first.hwnd)

    # -- Connecting ----------------------------------------------------------

    def connect_to_instance(self, pid, title, filename, hwnd, *, user_picked: bool = False):
        """Connect to a specific Click.exe instance.

        A window that the user picked turns monitoring on. An automatic connect leaves
        monitoring as it is.
        """
        from .utils.mdb_shared import get_database_backend

        app = self._app
        if app._session is not None:
            app._session.cancel_load()

        # Close the current data first: its save prompts are the only step the
        # user can cancel, so nothing irreversible happens before them.
        if not app._close_data(prompt_save=True):
            self._select_connected_instance()
            return
        self.close_session()

        if user_picked:
            self.monitoring = True
            self._show_monitoring_button()

        # The session holds the window from now on, before its database loads
        self._open_connection_session(ClickConnection(pid, hwnd, filename))
        self._show_instances(title)

        if get_database_backend() == "none":
            self._connect_csv_fallback(filename, hwnd)
        else:
            self._load_instance_database(app._session)
        self._watch_connection()

    def _open_connection_session(
        self, click: ClickConnection, *, has_database: bool = False
    ) -> None:
        """Open the session for the connected window and pair its workspace.

        *has_database* is True when the loaded data is already this project's database
        (kept edits after a project change). Otherwise the database load sets it. Once Tk is
        idle, ask one question through the dialog queue, if the pairing needs one. If the
        PLC's workspace was made for another project file, ask whether this project uses it
        too (``WorkspaceController.ask_to_share_workspace``). If the pairing offers a
        workspace in the folder for all PLCs, ask whether to make it
        (``WorkspaceController.ask_to_add_workspace``). If the project has no PLC name, that
        question asks for the name too. Each connection queues one question, so a connect
        again to the same window and project asks again.
        """
        from .connection_session import ConnectionSession
        from .services.unreadable_file import UnreadableFileError

        app = self._app
        session = ConnectionSession(
            click,
            has_database=has_database,
            on_sync_status_changed=app._on_sync_status_changed,
            on_build_finished=app._on_build_finished,
        )
        try:
            home = app.settings.workspace_home
        except UnreadableFileError as exc:
            session.load_workspace_pairing(None, exc)
        else:
            session.load_workspace_pairing(home.folder if home is not None else None)
        app._session = session
        if session.pairing.unconfirmed is not None:
            app.root.after_idle(
                lambda: app._dialogs.show(lambda: app._workspace.ask_to_share_workspace(session))
            )
        elif session.pairing.offer is not None or session.pairing.offer_home is not None:
            app.root.after_idle(
                lambda: app._dialogs.show(lambda: app._workspace.ask_to_add_workspace(session))
            )

    def close_session(self) -> bool:
        """End the connection session and tear down everything it owns.

        Return True when the session's Workspace setup window held a choice that the user had
        not applied. The choice is dropped with the session. `_handle_window_closed` and
        `_handle_project_change` tell the user. The other callers do not.
        """
        session = self._app._session
        if session is None:
            return False
        dropped_choice = session.has_unapplied_choice
        session.close()
        self._app._session = None
        return dropped_choice

    def _load_instance_database(self, session: ConnectionSession) -> None:
        """Load the window's database into a private store on a thread, then attach it to Tk.

        The result is used only if *session* is still open and nothing called
        ``ConnectionSession.cancel_load``.
        """
        import queue
        import threading

        from .data.data_source import MdbDataSource

        app = self._app
        click = session.click
        token = session.begin_load()
        results = queue.Queue()
        app._update_status("Loading database...", "status")

        def load():
            try:
                data_source = MdbDataSource(click_pid=click.pid, click_hwnd=click.hwnd)
                store = AddressStore(data_source)
                store.load_initial_data()
                results.put((store, None))
            except Exception as exc:
                results.put((None, str(exc)))

        threading.Thread(target=load, daemon=True).start()

        def finish():
            if not session.loads(token):
                return
            try:
                store, error = results.get_nowait()
            except queue.Empty:
                app.root.after(100, finish)
                return
            session.end_load()
            if error is not None:
                app._show_main_window()
                app._update_status("⚠ Could not read CLICK's database", "error")
                self._odbc_warning_shown = True
                text = f"Could not read the database of {click.filename}: {error}"

                def report() -> None:
                    # Fall back to CSV only once the user has read why.
                    messagebox.showerror("Database Connection", text, parent=app.root)
                    if session.loads(token):
                        self._connect_csv_fallback(click.filename, click.hwnd)

                app._dialogs.show(report)
                return

            # The save prompt runs Tk's loop: the session may close meanwhile
            if not app._open_data(store, still_wanted=lambda: session.loads(token)):
                if session.loads(token):
                    app._update_status("Database load cancelled", "status")
                return
            session.has_database = True
            self.load_from_database()
            app._start_analysis_build()

        app.root.after(100, finish)

    def load_from_database(self):
        """Report the loaded database and watch its window."""
        app = self._app
        if app._click is None:
            app._update_status(NOT_CONNECTED, "error")
            return False

        # Check whether a database backend can be attempted
        if not app.nickname_manager.has_database_backend():
            app._update_status("No nicknames loaded. Use File > Load Nicknames from CSV", "status")
            if not self._odbc_warning_shown:
                app._show_odbc_warning()
                self._odbc_warning_shown = True
            return False

        if app._data is None:
            app._update_status("⚠ DB load failed", "error")
            return False

        app._update_status("✓ DB loaded", "connected")

        self._on_data_ready()
        return True

    def _connect_csv_fallback(self, filename, hwnd):
        """Offer CSV loading after a failed connection or an explicit CSV selection."""
        app = self._app
        app._show_main_window()
        fallback_csv = find_fallback_csv(hwnd)
        if fallback_csv:
            default_name = f"{filename.replace('.ckp', '')}_Address.csv"
            dialog = CsvFallbackDialog(app.root, fallback_csv, default_name)
            saved_path = dialog.show()
            if saved_path:
                self.load_csv(saved_path)
                return
        app._update_status("No nicknames loaded. Use File > Load Nicknames from CSV", "error")
        if not self._odbc_warning_shown:
            app._show_odbc_warning()
            self._odbc_warning_shown = True

    def load_csv(self, csv_path: str) -> bool:
        """Load nicknames from the CSV file at *csv_path*.

        If the connected window is still open, watch it. Otherwise end its session, because
        the data no longer follows it.
        """
        app = self._app
        if app._session is not None:
            app._session.cancel_load()
        try:
            from .data.data_source import CsvDataSource

            data_source = CsvDataSource(csv_path)
            store = AddressStore(data_source)
            store.load_initial_data()
            if not app._open_data(store):
                app._update_status("CSV load cancelled", "status")
                return False

            app._update_status("✓ CSV loaded", "connected")
            has_live_connection = app._click is not None and app.detector.check_window_exists(
                app._click.pid
            )
            if has_live_connection:
                self._on_data_ready()
            else:
                if app._session is not None:
                    self.close_session()
                    app.selected_instance_var.set("")
            return True
        except Exception as e:
            print(f"Error loading CSV: {e}")
            app._update_status("⚠ CSV load failed", "error")
            messagebox.showerror("CSV Load Failed", str(e), parent=app.root)
            return False

    def _on_data_ready(self) -> None:
        """Handle data that has loaded for the connected window.

        Watch the window. If monitoring is on, show the Monitoring status a second later,
        after the load's own status.
        """
        self._watch_connection()
        if self.monitoring:
            self.cancel_monitoring_status()
            self._status_after_id = self._app.root.after(1000, self._update_status_monitoring)

    # -- Following the connected window ----------------------------------------

    def _on_window_gone(self, click: ClickConnection) -> None:
        """Handle the close of the connected window *click*.

        While the data asks whether to save before it closes (``DataSession.confirming_close``),
        only record the window's temp folder on the data. A Data View save then avoids that
        folder, and Yes does not Sync into the closed project's database. The watch handles
        the close after the question, because the window stays closed.
        """
        data = self._app._data
        if data is not None and data.confirming_close:
            data.click_window_closed(click_temp_dir(click.hwnd))
            return
        self._handle_window_closed()

    def _handle_window_closed(self):
        """Clean up after the connected window closed, and refresh the window list in 2 seconds.

        Database data closes, and its unsaved address edits go without a prompt. Before the
        Data View Editor closes with it, the user is asked whether to save its unsaved edits.
        """
        app = self._app
        app._update_status("⚠ The CLICK window closed", "error")
        self.cancel_monitoring_status()

        click = app._click
        data = app._data
        if data is not None and click is not None:
            data.click_window_closed(click_temp_dir(click.hwnd))
        dropped_choice = self.close_session()
        # Database data belongs to the closed project; CSV data stays usable.
        if data is not None and app.using_database:
            # The address edits go with the project. A Data View can still be saved elsewhere,
            # but not in the window's temp folder, because CLICK deletes it.
            data.offer_to_save_dataview()
            # During the question, the user may have loaded other data. That data stays.
            if app._data is data:
                app._close_data(prompt_save=False)

        app.selected_instance_var.set("")

        app.root.after(2000, self.refresh_click_instances)
        if dropped_choice:
            app._dialogs.show(
                lambda: messagebox.showwarning(
                    "Workspace",
                    "Workspace setup closed because the CLICK window closed. The location you "
                    "chose was not applied. Open the project in CLICK, then open Workspace "
                    "setup and choose the location again.",
                    parent=app.root,
                )
            )

    def _keeps_edits_for(self, old_filename: str, new_filename: str, *, unloaded: bool) -> bool:
        """Ask whether unsaved edits stay with the project CLICK shows now.

        CLICK's Save As keeps the window's temp folder, its database and its DataView
        folder. Opening another project in the same window does the same. ClickNick cannot
        tell the two apart, so the user answers. The question covers address edits on
        database data, text in a cell that will not commit, and Data View edits. Data View
        edits count on CSV data too, because the Data View Editor shows the window's
        DataView folder. CSV address edits belong to the CSV file, so the question does
        not cover them. Nothing is saved here. Return False if nothing is unsaved.

        *unloaded* is True when the title named no project before it named *new_filename*
        (``ConnectionSession.project_unloaded``). Save As never shows such a title, so the
        question then does not tell the user to choose Yes after a Save As.
        """
        data = self._app._data
        if data is None:
            return False
        unsaved = []
        saves = []
        if data.store.is_database:
            # A cell that will not commit (CLICK has the focus) still holds an edit
            committed = data.commit_open_cell_editors()
            if not committed or data.store.has_unsaved_changes():
                unsaved.append("address changes")
                saves.append(f"Sync writes the address changes to {new_filename}.")
        dataview = data.dataview_window
        if dataview is not None:
            committed = dataview.commit_open_cell_editor()
            if not committed or dataview.has_unsaved_changes():
                unsaved.append("Data View changes")
                saves.append(
                    f"Save in the Data View Editor writes the Data View changes to {new_filename}."
                )
        if not unsaved:
            return False
        save_as = "" if unloaded else "Choose Yes if you used Save As in CLICK. "
        return messagebox.askyesno(
            "Project Changed",
            f"The CLICK window now shows {new_filename}. You have unsaved "
            f"{' and '.join(unsaved)} made in {old_filename}.\n\n"
            f"Keep them as unsaved changes for {new_filename}? {save_as}{' '.join(saves)}\n\n"
            "Choose No if you opened another project. No discards the changes and saves "
            "nothing.",
            icon=messagebox.WARNING,
            parent=self._app.root,
        )

    def _reopen_dataview_editor(self, *, kept: bool) -> None:
        """Show the window's DataView folder as it is now, after a project change.

        The window keeps its ``CLICK (hwnd)`` folder. If the user kept the edits (*kept*),
        the editor stays as it is, with its tabs and its Modbus connection, and lists the
        folder again. Otherwise the editor is closed without saving and opened again on the
        window's DataView folder, so it shows the files of the project CLICK had open.
        """
        data = self._app._data
        dataview = data.dataview_window if data is not None else None
        if dataview is None:
            return
        if kept:
            dataview.refresh_file_list()
            return
        dataview.close_without_prompt()
        self._app._open_dataview_editor()

    def _handle_project_change(self, current_title: str, new_filename: str) -> None:
        """Follow the connected CLICK window to another project.

        The user decides whether unsaved address edits on database data, and Data View edits,
        are kept for the new project or discarded (``_keeps_edits_for``). If they are kept,
        the data and its windows stay open, and the store's file monitor reads the base from
        the database that the window now holds. Otherwise database data closes with nothing
        saved, and the new project's database is loaded. CSV data stays loaded. A Data View
        Editor that stays open lists its folder again if the edits were kept. Otherwise it
        is opened again on the window's DataView folder (``_reopen_dataview_editor``).
        Monitoring stays as it was.
        """
        app = self._app
        session = app._session
        if session is None:
            return
        click = session.click
        keep = self._keeps_edits_for(
            click.filename, new_filename, unloaded=session.project_unloaded
        )
        closes_data = app.using_database and not keep
        closing = []
        if closes_data and app._data.has_open_windows:
            closing.append("Editor windows")
        if session.simulator is not None:
            closing.append("the Simulator" if closing else "The Simulator")
        if closing:
            messagebox.showinfo(
                "Project Changed",
                f"The CLICK window now shows {new_filename}. {' and '.join(closing)} will "
                "now close.",
                parent=app.root,
            )

        dropped_choice = self.close_session()
        if closes_data:
            app._close_data(prompt_save=False)

        kept_database = keep and app.using_database
        self._open_connection_session(
            replace(click, filename=new_filename), has_database=kept_database
        )
        self._show_instances(current_title)
        self._reopen_dataview_editor(kept=keep)

        if kept_database:
            app._update_status(f"Kept unsaved changes for {new_filename}", "connected")
            self._on_data_ready()
            app._start_analysis_build()
        elif app._data is None and app.nickname_manager.has_database_backend():
            # This is the same off-thread load as connecting. If the project changes again,
            # the result is dropped with its session.
            self._load_instance_database(app._session)
        elif self.monitoring:
            self._update_status_monitoring()

        # A dialog, not a status message, because the load rewrites the status line.
        if dropped_choice:
            app._dialogs.show(
                lambda: messagebox.showwarning(
                    "Workspace",
                    "Workspace setup closed because the project in CLICK changed. The location "
                    "you chose was not applied. Open Workspace setup and choose the location "
                    "again.",
                    parent=app.root,
                )
            )

    # -- The watch and the popup -----------------------------------------------

    def _handle_popup_window(self, window_id, window_class, edit_control):
        """Handle the detected popup window by showing or updating the nickname popup."""
        app = self._app
        session = app._session
        if session is None:
            return
        try:
            # Create overlay if it doesn't exist
            if not session.overlay:
                session.overlay = Overlay(
                    app.root,
                    app.nickname_manager,
                )
            # Update target window info
            session.overlay.set_target_window(window_id, window_class, edit_control)

            # Get allowed types for this window/control
            field_info = app.detector.update_window_info(window_class, edit_control, window_id)

            # Show the overlay with filtered nicknames
            session.overlay.show_combobox(field_info.allowed_address_types)

        except Exception as e:
            print(f"Error showing overlay: {e}")

    def _handle_popup_detection(self, session: ConnectionSession) -> None:
        """Check for Click.exe child popups and show/hide overlay accordingly."""
        detector = self._app.detector
        child_info = detector.detect_child_window(session.click.pid)
        if child_info:
            if not detector.field_has_text(child_info.edit_control, child_info.window_id):
                self._handle_popup_window(
                    child_info.window_id, child_info.window_class, child_info.edit_control
                )
        elif session.overlay:
            session.overlay.withdraw()

    def _monitor_task(self):
        """Run every 100 ms while a CLICK window is connected (the session's watch).

        Notice the window closing or changing project. While monitoring is on, also notice
        its instruction popups.

        Stop turns off only the popups. The watch ends when the session does. Popups need
        loaded data.

        On Windows, Tk runs this tick while a message box is open. While the data asks whether
        to save before it closes (``DataSession.confirming_close``), the tick handles no change
        and shows no popup. Handling a change would close the data that the question is about.
        The first tick after the question sees the change again. The window stays closed, and
        the title still names the new project.
        """
        app = self._app
        session = app._session
        if session is None:
            return
        click = session.click
        waiting = app._data is not None and app._data.confirming_close
        if not app.detector.check_window_exists(click.pid):
            self._on_window_gone(click)
            return

        current_title = app.detector.get_window_title(click.hwnd)
        new_filename = ClickWindowDetector.parse_click_filename(current_title)
        if current_title and not new_filename:
            # CLICK unloaded the project. File > New in an unsaved NewProject1.ckp makes
            # another NewProject1.ckp, so the file name alone cannot show the change. A title
            # that could not be read is None or empty, and it does not count.
            session.project_unloaded = True
        if waiting:
            # The flag above is set even now, because a title without a project lasts only a
            # moment.
            return
        if new_filename and (new_filename != click.filename or session.project_unloaded):
            try:
                self._handle_project_change(current_title, new_filename)
            finally:
                # Start the watch of the new project's session now, even if following the
                # project failed part way. The old session's watch ended when it closed.
                self._watch_connection()
            return

        # An editor outside ClickNick may change src/plc while ClickNick stays in front. The
        # look reads only the files' sizes and times, but on a network share that does not
        # answer it can still hold up the window. So the watch looks only while the main
        # window is active. The refresh when it becomes active again covers the rest.
        self._source_ticks += 1
        if self._source_ticks >= SOURCE_CHECK_TICKS:
            self._source_ticks = 0
            if app._main_window_active:
                try:
                    app._workspace.notice_source_change()
                except Exception:
                    # The popups below must still work. The next look tries again.
                    logger.exception("Could not look at src/plc")

        if self.monitoring and app._data is not None:
            if not (session.overlay and session.overlay.is_active()):
                self._handle_popup_detection(session)
        else:
            session.hide_overlay()

    def _watch_connection(self) -> None:
        """Start the connected session's watch (_monitor_task) unless it is already running."""
        session = self._app._session
        if session is not None:
            session.watch(self._app.root, self._monitor_task)

    # -- Redrawing CLICK's nicknames -------------------------------------------

    def after_sync(self) -> None:
        """Make CLICK redraw the nicknames that a Sync just wrote into its database.

        If the user turned Tools > Redraw Ladder in CLICK > Auto on Sync off, redraw
        nothing. The status line then says how to show the new names.
        """
        if self._app.settings.redraw_on_sync:
            self.redraw_nicknames(after_sync=True)
            return
        self._app._update_status(
            f"✓ Synced into CLICK's database. Use {REDRAW_NOW_PATH} "
            "to show the new names in CLICK's ladder",
            "connected",
        )

    def after_dataview_save(self, paths: list[Path]) -> None:
        """Make CLICK count its project as changed after the Data View Editor wrote *paths*.

        CLICK keeps an open project's Data Views in its window's DataView folder, and it
        writes them into the project when the user saves in CLICK. A file that ClickNick
        writes there does not make CLICK count the project as changed. CLICK was observed to
        close without asking to save, and the change was lost. After the redraw, CLICK asks.

        Do nothing unless a file in *paths* is in the connected window's DataView folder. If
        the user turned Tools > Redraw Ladder in CLICK > Auto on Sync off, redraw nothing.
        The status line then tells the user to save the project in CLICK. CLICK was observed
        to write a changed .cdv into the project on a plain save, with no redraw.

        Then, if CLICK has any of those Data Views open, one message names them all and tells
        the user to close them in CLICK first (``_warn_open_in_click``).
        """
        session = self._app._session
        if session is None:
            return
        from .data.cdv_file import click_dataview_folder

        folder = click_dataview_folder(session.click.hwnd)
        if folder is None:
            return
        inside = [path for path in paths if path_in_folder(path, folder)]
        if not inside:
            return
        if self._app.settings.redraw_on_sync:
            self.redraw_nicknames(after_sync=False, after_dataview_save=True)
        else:
            self._app._update_status(
                f"✓ Saved the Data View changes. {DATAVIEW_SAVE_STEPS}", "connected"
            )
        self._warn_open_in_click(session.click, inside)

    def _warn_open_in_click(self, click: ClickConnection, paths: list[Path]) -> None:
        """Warn the user if CLICK has a Data View open that ClickNick just saved in *paths*.

        If that Data View is open in CLICK, a File > Save in CLICK was observed to write
        CLICK's own copy over the file that ClickNick saved. Closing the Data View in CLICK
        first kept ClickNick's file. The file was saved as usual, so the message only says
        what to do.
        """
        from .detection.dataview_windows import open_in_click

        names = open_in_click(int(click.pid), [path.stem for path in paths])
        if not names:
            return
        if len(names) == 1:
            text = (
                f"The Data View {names[0]} is open in CLICK. Close it in CLICK before you save "
                "the project in CLICK. Otherwise CLICK writes its own copy over the changes "
                "that you saved in ClickNick."
            )
        else:
            text = (
                "These Data Views are open in CLICK:\n\n"
                + "\n".join(names)
                + "\n\nClose them in CLICK before you save the project in CLICK. Otherwise "
                "CLICK writes its own copies over the changes that you saved in ClickNick."
            )
        app = self._app

        def warn() -> None:
            # The Data View Editor may have closed while another message was open.
            data = app._data
            editor: Any = data.dataview_window if data is not None else None
            parent = editor if editor is not None and editor.winfo_exists() else app.root
            messagebox.showwarning("Data View Open in CLICK", text, parent=parent)

        app._dialogs.show(warn)

    def redraw_nicknames(self, *, after_sync: bool, after_dataview_save: bool = False) -> None:
        """Make the connected CLICK window redraw its nicknames from SC_.mdb.

        Run ``services.click_redraw.redraw_nicknames`` on a thread of its own and show the
        result in the status line. While the redraw runs, a notice (``RedrawSplash``) shows
        over CLICK's window. The notice goes before the status line shows the result. So it
        never hides a dialog that the redraw leaves to the user.

        Pass *after_sync* when a Sync has just written nicknames. If the redraw is skipped
        or fails, the status line then says that the nicknames are in CLICK's database and
        how to redraw them.

        Pass *after_dataview_save* when the Data View Editor has just saved into the
        window's DataView folder. If the redraw shows the names, the status line then says
        that CLICK asks to save its project. If the redraw is skipped or fails, the status
        line tells the user to save the project in CLICK.

        If you call this while a redraw runs, the request runs after that redraw ends. It
        waits because that redraw may have read SC_.mdb before the Sync wrote it. Several
        requests made meanwhile run once. Inside ``redraws_held``, the request waits until
        the block ends.

        If another CLICK window, or none, is connected when a redraw ends, the status line
        shows nothing, and the waiting request does not run. A project change opens a new
        session on the same window. The redraw then still shows its result, and the waiting
        request still runs.
        """
        session = self._app._session
        if session is None:
            self._app._update_status(NOT_CONNECTED, "error")
            return
        request = (session.click.hwnd, after_sync, after_dataview_save)
        if self._redraw_holds:
            self._redraw_held = _merge_requests(self._redraw_held, request)
            return
        if self._redraw_running:
            self._redraw_pending = _merge_requests(self._redraw_pending, request)
            return
        self._start_redraw(session, after_sync, after_dataview_save)

    @contextmanager
    def redraws_held(self) -> Iterator[None]:
        """Hold the redraw requests made in the block, and ask for one redraw when it ends.

        The save prompts before data closes can save the Data View Editor's files and then
        Sync. A redraw started by the Data View save would read SC_.mdb before the Sync
        writes it. The Sync's redraw would then wait for it, and nothing runs a waiting
        redraw once ClickNick closes or connects to another window. With the prompts in this
        block, one redraw starts after both writes, while the window is still connected.

        The request belongs to the window that was connected when it was made. If another
        window, or none, is connected when the block ends, the request is dropped. Blocks
        can nest, and only the outer one asks for the redraw.
        """
        self._redraw_holds += 1
        try:
            yield
        finally:
            self._redraw_holds -= 1
            if not self._redraw_holds:
                held, self._redraw_held = self._redraw_held, None
                session = self._app._session
                if held is not None and session is not None and session.click.hwnd == held[0]:
                    self.redraw_nicknames(after_sync=held[1], after_dataview_save=held[2])

    def _start_redraw(
        self, session: ConnectionSession, after_sync: bool, after_dataview_save: bool
    ) -> None:
        import queue

        from .services.click_redraw import RedrawOutcome, RedrawResult, redraw_nicknames

        self._redraw_running = True
        results: queue.Queue[RedrawResult] = queue.Queue(maxsize=1)
        click = session.click

        def work() -> None:
            try:
                from .utils.win32_desktop import Win32ClickDesktop

                result = redraw_nicknames(Win32ClickDesktop(), int(click.pid), click.hwnd)
            except Exception as exc:
                result = RedrawResult(RedrawOutcome.FAILED, str(exc) or type(exc).__name__)
            results.put(result)

        def finish() -> None:
            try:
                result = results.get_nowait()
            except queue.Empty:
                self._app.root.after(100, finish)
                return
            self._close_splash(splash)
            self._redraw_running = False
            current = self._app._session
            reported = current is not None and current.click.hwnd == click.hwnd
            if reported:
                self._report_redraw(result, after_sync, after_dataview_save)
            pending, self._redraw_pending = self._redraw_pending, None
            if pending is not None and current is not None and current.click.hwnd == pending[0]:
                self._start_redraw(current, pending[1], pending[2])
            if (
                reported
                and (after_sync or after_dataview_save)
                and result.outcome is RedrawOutcome.REFRESHED
            ):
                self._show_redraw_notice()

        splash = self._show_splash(click.hwnd)
        try:
            self._run_off_tk(work)
        except BaseException:
            self._close_splash(splash)
            self._redraw_running = False
            raise
        self._app.root.after(100, finish)

    def _show_redraw_notice(self) -> None:
        """Show the notice that explains the redraw after a Sync or a Data View save, if due.

        Show nothing if the notice has shown before, or if the user has set Tools > Redraw
        Ladder on Sync. The notice is saved as shown before it shows. So a redraw that ends
        while it is on screen does not show it again.
        """
        settings = self._app.settings
        if not settings.redraw_notice_due:
            return
        settings.mark_redraw_notice_shown()
        root = self._app.root
        self._app._dialogs.show(
            lambda: messagebox.showinfo(REDRAW_MENU, REDRAW_NOTICE, parent=root)
        )

    def _show_splash(self, click_hwnd: int) -> RedrawSplash | None:
        """Show the notice over the CLICK window *click_hwnd*, or return None if it fails.

        The redraw runs without the notice when it cannot be shown.
        """
        try:
            from .views.redraw_splash import RedrawSplash

            return RedrawSplash(self._app.root, click_hwnd)
        except Exception:
            logger.exception("Could not show the redraw notice")
            return None

    @staticmethod
    def _close_splash(splash: RedrawSplash | None) -> None:
        if splash is not None:
            splash.close()

    @staticmethod
    def _run_off_tk(work: Callable[[], None]) -> None:
        """Run *work* on a thread of its own.

        The thread is not a daemon, so a redraw started as ClickNick closes (the save
        prompt's Sync) runs to its end. Its waits are bounded. That takes about 20 seconds at
        worst, and under a second when CLICK answers.
        """
        import threading

        threading.Thread(target=work, name="clicknick-redraw").start()

    def _report_redraw(
        self, result: RedrawResult, after_sync: bool, after_dataview_save: bool
    ) -> None:
        from .services.click_redraw import RedrawOutcome

        app = self._app
        refreshed = result.outcome is RedrawOutcome.REFRESHED
        if refreshed and after_dataview_save:
            if after_sync:
                done = (
                    "✓ Synced the nicknames and saved the Data View changes. CLICK shows the new "
                    "names and asks to save its project when you close it"
                )
            else:
                done = (
                    "✓ Saved the Data View changes. CLICK asks to save its project when you "
                    "close it"
                )
            app._update_status(f"{done}. {NEW_DATAVIEW_STEPS}", "connected")
            return
        if refreshed:
            app._update_status("✓ CLICK shows the nicknames from its database", "connected")
            return
        busy = result.outcome is RedrawOutcome.BUSY
        if after_dataview_save:
            what = "CLICK was busy" if busy else "CLICK did not redraw its nicknames"
            if after_sync:
                message = (
                    "⚠ Synced the nicknames into CLICK's database and saved the Data View "
                    f"changes, but {what} ({result.detail}). Use {REDRAW_NOW_PATH} to "
                    f"show the names. {DATAVIEW_SAVE_STEPS}"
                )
            else:
                message = (
                    f"⚠ Saved the Data View changes, but {what} ({result.detail}). "
                    f"{DATAVIEW_SAVE_STEPS}"
                )
        elif after_sync:
            what = "CLICK was busy" if busy else "CLICK did not redraw them"
            message = (
                f"⚠ Synced the nicknames into CLICK's database, but {what} ({result.detail}). "
                f"Use {REDRAW_NOW_PATH} to show them"
            )
        elif busy:
            message = (
                f"⚠ CLICK is busy ({result.detail}). Close any open CLICK dialog or wait, then "
                "try again"
            )
        else:
            message = f"⚠ CLICK did not redraw its nicknames ({result.detail})"
        app._update_status(message, "error")

    # -- Monitoring ------------------------------------------------------------

    def cancel_monitoring_status(self) -> None:
        """Cancel the Monitoring status due a second after a load, if it is still pending."""
        if self._status_after_id is not None:
            self._app.root.after_cancel(self._status_after_id)
            self._status_after_id = None

    def _show_monitoring_button(self) -> None:
        self._app.start_button.configure(text="⏹ Stop" if self.monitoring else "▶ Start")

    def _update_status_monitoring(self):
        """Show the Monitoring status and update the button when monitoring is on."""
        self.cancel_monitoring_status()
        click = self._app._click
        if not self.monitoring or click is None:
            return
        self._app._update_status(f"⚡ Monitoring {click.filename}", "connected")
        self._show_monitoring_button()

    def _start_monitoring_internal(self) -> bool:
        """Start monitoring but do not show the Monitoring status.

        Return True if monitoring started, False otherwise.
        """
        # Validate connection to Click instance
        if self._app._click is None:
            self._app._update_status(NOT_CONNECTED, "error")
            return False

        try:
            self.monitoring = True
            self._watch_connection()
            return True
        except Exception as e:
            self._app._update_status(f"⚠ Monitoring failed: {str(e)}", "error")
            return False

    def button_start_monitoring(self):
        """Start monitoring with immediate status update."""
        if self._start_monitoring_internal():
            self._update_status_monitoring()

    def stop_monitoring(self):
        """Turn off popup detection. The connection watch keeps running."""
        self.monitoring = False
        self.cancel_monitoring_status()
        if self._app._session is not None:
            self._app._session.hide_overlay()
        self._app._update_status("⏹ Autocomplete stopped", "status")
        self._show_monitoring_button()

    def toggle_monitoring(self):
        """Start or stop monitoring."""
        if self.monitoring:
            self.stop_monitoring()
        else:
            self.button_start_monitoring()
