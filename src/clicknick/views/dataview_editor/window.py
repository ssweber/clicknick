"""Main window for the Dataview Editor.

Provides a file list sidebar and tabbed interface for editing DataViews.
"""

from __future__ import annotations

import os
import threading
import tkinter as tk
from collections.abc import Callable, Mapping
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import TYPE_CHECKING

from pyclickplc import ConnectionState, ModbusService, ReconnectConfig
from pyclickplc.addresses import get_addr_key
from pyclickplc.banks import INTERLEAVED_PAIRS

from ...utils.click_temp import path_in_folder
from ...utils.scheduling import UiInbox
from ...widgets.custom_notebook import CustomNotebook
from ...widgets.new_dataview_dialog import NewDataviewDialog
from ...widgets.nickname_combobox import NicknameCombobox
from ..nav_window.window import NavWindow
from .panel import DataviewPanel

if TYPE_CHECKING:
    from ...data_session import DataSession
    from ...simulation_session import SimEvent, SimulationSession


PlcValue = bool | int | float | str


#: How often to check whether a simulation started or stopped.
SIM_ATTACH_CHECK_MS = 1000
#: How often the Tk thread runs the results that the Modbus threads posted (``UiInbox``)
MODBUS_POST_PUMP_MS = 20


class DataviewEditorWindow(tk.Toplevel):
    """Main window for the Dataview Editor.

    Features:
    - Left sidebar: List of CDV files in the project's DataView folder
    - Right panel: Notebook with tabs for open dataviews
    - Menu bar: File operations (New, Open, Save, Export)
    """

    def _setup_window(self) -> None:
        """Configure window properties."""
        self.refresh_title()
        self.geometry("800x600")
        self.minsize(800, 400)

    def _get_current_panel(self) -> DataviewPanel | None:
        """Get the currently active panel."""
        try:
            current = self.notebook.select()
            if current:
                return self.notebook.nametowidget(current)
        except tk.TclError:
            pass
        return None

    def _update_tab_title(self, panel: DataviewPanel) -> None:
        """Update the tab title for a panel."""
        for i in range(self.notebook.index("end")):
            if self.notebook.nametowidget(self.notebook.tabs()[i]) == panel:
                title = panel.name
                if panel.is_dirty:
                    title = f"*{title}"
                self.notebook.tab(i, text=title)
                break

    def _on_panel_modified(self, panel: DataviewPanel) -> None:
        """Retitle the panel's tab.

        It need not be the current tab, for example after the user answers Yes to Reload.
        """
        self._update_tab_title(panel)

    def _iter_open_panels(self) -> list[DataviewPanel]:
        """Return panel widgets currently attached to notebook tabs.

        The tabs are the only record of what is open, including untitled dataviews.
        """
        panels: list[DataviewPanel] = []
        try:
            for tab_id in self.notebook.tabs():
                panel = self.notebook.nametowidget(tab_id)
                if isinstance(panel, DataviewPanel):
                    panels.append(panel)
        except tk.TclError:
            pass
        return panels

    def _panel_for_path(self, file_path: Path) -> DataviewPanel | None:
        """Return the open tab bound to *file_path*, or None if there is none."""
        return next(
            (panel for panel in self._iter_open_panels() if panel.file_path == file_path), None
        )

    def _is_modbus_connected(self) -> bool:
        return self._connection_state == ConnectionState.CONNECTED

    def _set_modbus_error_text(self, text: str = "") -> None:
        if text:
            messagebox.showerror("Modbus Error", text, parent=self)

    def _update_modbus_controls(self) -> None:
        """Refresh connection/write control state."""
        connected = self._is_modbus_connected()
        connecting = self._connection_state == ConnectionState.CONNECTING
        busy = self._modbus_busy
        write_busy = self._modbus_write_busy
        action_busy = busy or write_busy

        if connecting:
            self._modbus_toggle_var.set("Connecting…")
        elif connected and busy:
            self._modbus_toggle_var.set("Disconnecting…")
        elif connected:
            self._modbus_toggle_var.set("Disconnect")
        else:
            self._modbus_toggle_var.set("Connect")
        attached = self._sim is not None
        self._target_var.set("Simulator" if attached else "")
        self.write_checked_button.config(
            state=(tk.NORMAL if connected and not action_busy else tk.DISABLED)
        )
        self.write_all_button.config(
            state=(tk.NORMAL if connected and not action_busy else tk.DISABLED)
        )
        self.modbus_connect_button.config(
            state=(tk.DISABLED if connecting or action_busy else tk.NORMAL)
        )
        self.host_entry.config(
            state=(tk.DISABLED if connected or connecting or action_busy or attached else tk.NORMAL)
        )
        self.port_entry.config(
            state=(tk.DISABLED if connected or connecting or action_busy or attached else tk.NORMAL)
        )

        if hasattr(self, "connection_menu"):
            self.connection_menu.entryconfig(
                "Connect", state=(tk.DISABLED if connected or action_busy else tk.NORMAL)
            )
            self.connection_menu.entryconfig(
                "Disconnect", state=(tk.NORMAL if connected and not action_busy else tk.DISABLED)
            )

    @staticmethod
    def _run_background(target, *args) -> None:
        """Run a Modbus action in a daemon worker thread."""
        threading.Thread(target=target, args=args, daemon=True).start()

    def _open_inbox(self) -> UiInbox:
        """Return the inbox that the Modbus threads post to. Create it on first use.

        The Tk thread calls this before it starts a Modbus thread, so the inbox exists before
        a thread posts to it.
        """
        if self._inbox is None:
            self._inbox = UiInbox(self, MODBUS_POST_PUMP_MS)
        return self._inbox

    def _schedule_ui(self, callback: Callable[[], None]) -> None:
        """Run *callback* on the Tk thread. Any thread may call this.

        The callback goes through the inbox, because a thread that calls Tk waits for the Tk
        thread, and waits forever once Tk's loop has stopped. After the window closes,
        nothing runs.
        """
        inbox = self._inbox
        if inbox is not None:
            inbox.post(callback)

    def _run_modbus_action(
        self,
        action: Callable[[], object | None],
        on_complete: Callable[[object | None, Exception | None], None],
    ) -> None:
        """Run a blocking Modbus *action* on a worker thread.

        Then call *on_complete* on the Tk thread with the result and any exception.
        """

        def _worker() -> None:
            result: object | None = None
            error: Exception | None = None
            try:
                result = action()
            except Exception as exc:
                error = exc
            self._schedule_ui(lambda: on_complete(result, error))

        self._open_inbox()
        self._run_background(_worker)

    def _apply_modbus_state(self, state: ConnectionState, error: Exception | None) -> None:
        self._connection_state = state

        if error is not None:
            self._set_modbus_error_text(str(error))

        self._update_modbus_controls()

    def _on_modbus_state_callback(self, state: ConnectionState, error: Exception | None) -> None:
        """Pass a connection state change to the Tk thread.

        ModbusService calls this on a background thread.
        """
        self._schedule_ui(lambda: self._apply_modbus_state(state, error))

    def _apply_modbus_values(self, values: Mapping[str, PlcValue]) -> None:
        panel = self._get_current_panel()
        if panel is not None:
            panel.update_live_values(values)

    def _on_modbus_values_callback(self, values: Mapping[str, PlcValue]) -> None:
        """Pass polled values to the Tk thread.

        ModbusService calls this on a background thread.
        """
        self._schedule_ui(lambda: self._apply_modbus_values(values))

    def _ensure_modbus_service(self) -> ModbusService:
        """Return the ModbusService, and create it on first use."""
        if self._modbus is None:
            self._open_inbox()
            self._modbus = ModbusService(
                on_state=self._on_modbus_state_callback,
                on_values=self._on_modbus_values_callback,
                reconnect=ReconnectConfig(delay_s=0.5, max_delay_s=5.0),
            )
        return self._modbus

    def _sync_poll_addresses_from_active_tab(self, *, force: bool = False) -> None:
        """Set the service's poll list to the addresses in the active tab."""
        if self._modbus is None:
            return
        if not force and not self._is_modbus_connected():
            return

        panel = self._get_current_panel()
        self._active_panel = panel

        if panel is None:
            self._modbus.clear_poll_addresses()
            return

        addresses = panel.get_poll_addresses()
        if addresses:
            self._modbus.set_poll_addresses(addresses)
        else:
            self._modbus.clear_poll_addresses()

    def _clear_live_values_all_panels(self) -> None:
        for panel in self._iter_open_panels():
            panel.clear_live_values()

    def _on_panel_addresses_changed(self, panel: DataviewPanel) -> None:
        """Refresh poll list when active tab addresses change."""
        if panel is not self._get_current_panel():
            return
        self._sync_poll_addresses_from_active_tab()

    def _parse_host_port(self) -> tuple[str, int] | None:
        host = self._modbus_host_var.get().strip()
        port_text = self._modbus_port_var.get().strip()

        if not host:
            self._set_modbus_error_text("Host is required.")
            return None

        try:
            port = int(port_text)
        except ValueError:
            self._set_modbus_error_text("Port must be an integer.")
            return None

        if not 1 <= port <= 65535:
            self._set_modbus_error_text("Port must be between 1 and 65535.")
            return None

        return host, port

    def _on_connect_modbus_complete(self, error: Exception | None) -> None:
        self._modbus_busy = False
        if error is not None:
            self._connection_state = ConnectionState.ERROR

            self._set_modbus_error_text(str(error))
            self._update_modbus_controls()
            return

        self._connection_state = ConnectionState.CONNECTED
        self._set_modbus_error_text("")
        self._sync_poll_addresses_from_active_tab(force=True)
        self._update_modbus_controls()

    def _connect_modbus(self) -> None:
        if self._modbus_busy:
            return

        endpoint = self._parse_host_port()
        if endpoint is None:
            return

        host, port = endpoint
        service = self._ensure_modbus_service()
        self._modbus_busy = True
        self._connection_state = ConnectionState.CONNECTING
        self._set_modbus_error_text("")
        self._update_modbus_controls()

        self._run_modbus_action(
            lambda: service.connect(host, port, timeout=3),
            lambda _result, error: self._on_connect_modbus_complete(error),
        )

    @staticmethod
    def _disconnect_modbus_service(service: ModbusService) -> Exception | None:
        error: Exception | None = None
        try:
            service.clear_poll_addresses()
        except Exception as exc:
            error = exc
        try:
            service.disconnect()
        except Exception as exc:
            if error is None:
                error = exc
        return error

    def _on_disconnect_modbus_complete(self, error: Exception | None) -> None:
        self._modbus_busy = False
        self._connection_state = ConnectionState.DISCONNECTED
        self._set_modbus_error_text("" if error is None else str(error))
        self._update_modbus_controls()

    def _on_disconnect_modbus_action_complete(
        self,
        result: object | None,
        error: Exception | None,
    ) -> None:
        final_error = error
        if final_error is None and isinstance(result, Exception):
            final_error = result
        self._on_disconnect_modbus_complete(final_error)

    def _disconnect_modbus(self) -> None:
        if self._modbus_busy:
            return
        if self._modbus_write_busy:
            return

        service = self._modbus
        self._modbus_busy = True
        self._set_modbus_error_text("")
        self._clear_live_values_all_panels()
        self._update_modbus_controls()

        if service is None:
            self._on_disconnect_modbus_complete(None)
            return

        self._run_modbus_action(
            lambda: self._disconnect_modbus_service(service),
            self._on_disconnect_modbus_action_complete,
        )

    def _toggle_modbus_connection(self) -> None:
        if self._is_modbus_connected():
            self._disconnect_modbus()
        else:
            self._connect_modbus()

    def _execute_write_payload(self, rows: list[tuple[str, PlcValue]]):
        if self._modbus is None:
            raise OSError("Not connected")
        return self._modbus.write(rows)

    def _on_write_payload_complete(
        self,
        panel: DataviewPanel,
        results,
        error: Exception | None,
    ) -> None:
        self._modbus_write_busy = False
        if error is not None:
            # Transport-level failure — assume connection is lost.
            self._connection_state = ConnectionState.DISCONNECTED
            self._clear_live_values_all_panels()
            self._set_modbus_error_text(str(error))
            self._update_modbus_controls()
            return

        results = results or []
        if results and all(result.get("ok") for result in results):
            if panel in self._iter_open_panels():
                panel.clear_write_checks()
            self._set_modbus_error_text("")
        else:
            first_error = next(
                (result.get("error") for result in results if not result.get("ok")), None
            )
            if first_error:
                self._set_modbus_error_text(str(first_error))
        self._update_modbus_controls()

    def _write_payload(self, rows: list[tuple[str, PlcValue]]) -> None:
        panel = self._get_current_panel()
        if (
            panel is None
            or not rows
            or self._modbus is None
            or not self._is_modbus_connected()
            or self._modbus_busy
            or self._modbus_write_busy
        ):
            return

        self._modbus_write_busy = True
        self._set_modbus_error_text("")
        self._update_modbus_controls()
        self._run_modbus_action(
            lambda: self._execute_write_payload(rows),
            lambda result, error: self._on_write_payload_complete(panel, result, error),
        )

    def _commit_cell_editor(self, panel: DataviewPanel) -> bool:
        """Commit the text typed in *panel*'s open cell editor.

        If the editor stays open, warn the user and return False.

        tksheet commits nothing while the focus is outside ClickNick, so text typed
        before switching to CLICK is still in the editor.
        """
        mt = panel.sheet.MT
        # If a New Value was refused and its cell has not reopened yet, the edit is still
        # open. reopen_rejected_edit() warns the user and reopens the cell.
        if panel.reopen_rejected_edit():
            return False
        if not mt.text_editor.open:
            return True
        mt.mouseclick_outside_editor_or_dropdown_all_canvases()
        if mt.text_editor.open:
            self.focus_force()
            mt.mouseclick_outside_editor_or_dropdown_all_canvases()
        if panel.reopen_rejected_edit():
            return False
        if mt.text_editor.open:
            messagebox.showwarning(
                "Cell Being Edited",
                "A cell is still being edited. Press Enter to keep the edit or Esc to "
                "cancel it, then try again.",
                parent=self,
            )
            return False
        return True

    def _write_checked(self) -> None:
        panel = self._get_current_panel()
        # A button click leaves the focus in the cell editor. Commit the value typed there,
        # then write it.
        if panel is None or not self._commit_cell_editor(panel):
            return
        self._write_payload(panel.get_write_rows())

    def _write_all(self) -> None:
        panel = self._get_current_panel()
        if panel is None or not self._commit_cell_editor(panel):
            return
        self._write_payload(panel.get_write_all_rows())

    # ------------------------------------------------------------------
    # Simulator attachment
    # ------------------------------------------------------------------

    def _sync_panel_simulation(self, panel: DataviewPanel) -> None:
        sim = self._sim
        panel.set_force_column_visible(sim is not None)
        if sim is None:
            panel.update_forces({})
        else:
            panel.update_forces(sim.forces, sim.waiting_forces)

    def _show_force_error(self, text: str) -> None:
        messagebox.showerror("Force", text, parent=self)

    def _on_panel_force(self, address: str, value: PlcValue | None) -> None:
        sim = self._sim
        if sim is None:
            return
        if value is None:
            sim.release_force(address)
        else:
            sim.force(address, value, on_error=self._show_force_error)

    def _open_dataview(self, file_path: Path) -> None:
        """Open a dataview file in a new tab.

        Args:
            file_path: Path to the CDV file
        """
        # Switch to the tab if it is already open
        open_panel = self._panel_for_path(file_path)
        if open_panel is not None:
            self.notebook.select(open_panel)
            return

        panel = DataviewPanel(
            self.notebook,
            file_path=file_path,
            on_modified=self._on_panel_modified,
            on_addresses_changed=self._on_panel_addresses_changed,
            nickname_lookup=self.shared_data.lookup_nickname,
            address_normalizer=self.shared_data.normalize_address,
            on_force=self._on_panel_force,
        )
        if panel.load_error is not None:
            # Do not keep a tab here. A tab of empty rows bound to the file could be saved over it.
            panel.destroy()
            messagebox.showerror(
                "Open Data View",
                f"Could not read '{file_path.name}': {panel.load_error}",
                parent=self,
            )
            return
        self._sync_panel_simulation(panel)

        # Sync Modbus column visibility before adding tab
        if not self._modbus_toolbar_var.get():
            panel.set_modbus_columns_visible(False)

        self.notebook.add(panel, text=file_path.stem)
        self.notebook.select(panel)

    def _new_dataview(self) -> None:
        """Create a new unsaved dataview."""
        dialog = NewDataviewDialog(self)
        name = dialog.show()

        if not name:
            return  # User cancelled

        panel = DataviewPanel(
            self.notebook,
            file_path=None,
            on_modified=self._on_panel_modified,
            on_addresses_changed=self._on_panel_addresses_changed,
            nickname_lookup=self.shared_data.lookup_nickname,
            address_normalizer=self.shared_data.normalize_address,
            name=name,
            on_force=self._on_panel_force,
        )
        self._sync_panel_simulation(panel)

        # Sync Modbus column visibility before adding tab
        if not self._modbus_toolbar_var.get():
            panel.set_modbus_columns_visible(False)

        self.notebook.add(panel, text=name)
        self.notebook.select(panel)

    def _in_closed_click_folder(self, path: Path) -> bool:
        """Return True if *path* is in the temp folder of a CLICK window that closed.

        CLICK deletes that folder, and a file saved there never reaches the project. The
        data session records the folder when ClickNick sees the window close.
        """
        gone = self._session.closed_click_folder
        return gone is not None and path_in_folder(path, gone)

    def _refuse_closed_click_folder(self, folder: Path, title: str) -> bool:
        """Tell the user and return True if *folder* is in a closed CLICK window's temp folder."""
        if not self._in_closed_click_folder(folder):
            return False
        messagebox.showerror(
            title,
            f"{folder} is in the temp folder of the CLICK window that closed. CLICK deletes "
            "that folder. Choose another folder.",
            parent=self,
        )
        return True

    def _dialog_folder(self) -> Path:
        """Return the folder where Open, Save As and Export start.

        This is the project's DataView folder if it exists. Otherwise it is the folder last
        used in this window, then Documents, then the home folder. A folder in the temp
        folder of a CLICK window that closed is skipped.
        """
        folder = self.shared_data.dataview_folder
        if folder is not None and folder.is_dir() and not self._in_closed_click_folder(folder):
            return folder
        last = self._last_folder
        if last is not None and last.is_dir() and not self._in_closed_click_folder(last):
            return last
        documents = Path.home() / "Documents"
        return documents if documents.is_dir() else Path.home()

    def _open_file(self) -> None:
        """Open a CDV file via file dialog."""
        initial_dir = self._dialog_folder()

        file_path = filedialog.askopenfilename(
            parent=self,
            title="Open Data View",
            initialdir=initial_dir,
            filetypes=[("Data View files", "*.cdv"), ("All files", "*.*")],
        )

        if file_path:
            self._last_folder = Path(file_path).parent
            self._open_dataview(Path(file_path))

    def _save_as(self, panel: DataviewPanel) -> bool:
        """Save a dataview into a folder the user picks, named after the dataview.

        Return False, with the dataview still unsaved, if the user cancels, picks a folder
        in the temp folder of a CLICK window that closed, the file is open in another tab,
        or the save fails.
        """
        self.notebook.select(panel)
        initial_dir = self._dialog_folder()

        folder_path = filedialog.askdirectory(
            parent=self,
            title=f"Select Folder to Save '{panel.name}'",
            initialdir=initial_dir,
        )
        if not folder_path:
            return False
        if self._refuse_closed_click_folder(Path(folder_path), "Save Data View"):
            return False
        self._last_folder = Path(folder_path)

        new_path = Path(folder_path) / f"{panel.name}.cdv"

        other = self._panel_for_path(new_path)
        if other is not None and other is not panel:
            messagebox.showerror(
                "Save Data View",
                f"'{new_path.name}' is open in another tab. Close that tab first.",
                parent=self,
            )
            return False

        if new_path.exists() and new_path != panel.file_path:
            result = messagebox.askyesno(
                "File Exists",
                f"'{new_path.name}' already exists. Overwrite?",
                parent=self,
            )
            if not result:
                return False

        saved = panel.save_as(new_path)
        self._update_tab_title(panel)
        if saved:
            self._report_saved(new_path)

        # Refresh file list if saved to dataview folder
        if (
            saved
            and self.shared_data.dataview_folder
            and new_path.parent == self.shared_data.dataview_folder
        ):
            self.refresh_file_list()
        return saved

    def _save_panel(self, panel: DataviewPanel) -> bool:
        """Save a dataview to its file, or ask where to save an untitled one.

        Also ask where to save a dataview whose file is in the temp folder of a CLICK window
        that closed.
        """
        # CLICK deletes a window's temp folder when that window closes. If the file's
        # folder is gone, or is about to go, ask where to save.
        path = panel.file_path
        if path is None or not path.parent.is_dir() or self._in_closed_click_folder(path):
            return self._save_as(panel)
        saved = panel.save()
        self._update_tab_title(panel)
        if saved:
            self._report_saved(path)
        return saved

    def _report_saved(self, path: Path) -> None:
        """Tell the data session that a save wrote *path*.

        A Save All reports its files together when it ends.
        """
        if self._saved_by_save_all:
            self._saved_by_save_all[-1].append(path)
        else:
            self._session.dataview_saved([path])

    def _save_current(self) -> None:
        """Save the current dataview."""
        panel = self._get_current_panel()
        if panel is not None and self._commit_cell_editor(panel):
            self._save_panel(panel)

    def _export(self) -> None:
        """Export the current dataview to a new location."""
        panel = self._get_current_panel()
        if not panel or not self._commit_cell_editor(panel):
            return

        initial_dir = self._dialog_folder()

        folder_path = filedialog.askdirectory(
            parent=self,
            title="Select Folder to Export Data View",
            initialdir=initial_dir,
        )

        if not folder_path:
            return
        if self._refuse_closed_click_folder(Path(folder_path), "Export Data View"):
            return
        self._last_folder = Path(folder_path)

        export_path = Path(folder_path) / f"{panel.name}.cdv"

        # Exporting to the same bound path is equivalent to Save.
        if panel.file_path and export_path == panel.file_path:
            if panel.save():
                self._report_saved(export_path)
            self._update_tab_title(panel)
            return

        other = self._panel_for_path(export_path)
        if other is not None:
            messagebox.showerror(
                "Export Data View",
                f"'{export_path.name}' is open in another tab. Close that tab first.",
                parent=self,
            )
            return

        if export_path.exists():
            result = messagebox.askyesno(
                "File Exists",
                f"'{export_path.name}' already exists. Overwrite?",
                parent=self,
            )
            if not result:
                return

        if panel.export(export_path):
            self._report_saved(export_path)

        # Refresh file list if exported to dataview folder
        if (
            self.shared_data.dataview_folder
            and export_path.parent == self.shared_data.dataview_folder
        ):
            self.refresh_file_list()

    def _close_tab_at_index(self, tab_index: int) -> None:
        """Close the tab at the given index.

        Args:
            tab_index: Index of the tab to close
        """
        try:
            self.notebook._try_close_tab(tab_index)  # pyright: ignore[reportAttributeAccessIssue]
        except (AttributeError, tk.TclError, IndexError):
            pass

    def _close_current_tab(self) -> None:
        """Close the current tab."""
        try:
            tab_id = self.notebook.select()
            if not tab_id:
                return
            tab_index = self.notebook.index(tab_id)
        except tk.TclError:
            return
        self._close_tab_at_index(tab_index)

    def _clear_selected_rows(self) -> None:
        """Clear selected rows in the current panel."""
        panel = self._get_current_panel()
        if not panel:
            return

        panel.clear_rows(panel.get_selected_rows())

    def _refresh_nicknames(self) -> None:
        """Refresh nicknames in all open panels."""
        for panel in self._iter_open_panels():
            panel.refresh_nicknames()

    def _on_close(self) -> None:
        """Handle window close."""
        # Commit text still in a cell editor, because it is an edit. A cell that won't commit
        # stops the close.
        if not self.commit_open_cell_editor():
            return
        if self.has_unsaved_changes():
            result = messagebox.askyesnocancel(
                "Unsaved Changes",
                "You have unsaved changes. Save before closing?",
                parent=self,
            )
            if result is None:  # Cancel
                return
            if result and not self.save_all():
                return

        self.close_without_prompt()

    def _refresh_navigation(self) -> None:
        """Refresh the navigation window with current data."""
        if self._nav_window is None:
            return

        address_shared = self.shared_data.address_store
        if address_shared:
            self._nav_window.refresh(address_shared.visible_state)

    def _insert_addresses(self, addresses: list[tuple[str, int]]) -> None:
        """Insert addresses into the current dataview.

        Args:
            addresses: List of (memory_type, address) tuples to insert
        """
        address_shared = self.shared_data.address_store
        if not address_shared:
            return

        panel = self._get_current_panel()
        if panel is None:
            return
        rows = (
            address_shared.visible_state.get(get_addr_key(memory_type, address))
            for memory_type, address in addresses
        )
        # One undo step for the whole folder or block
        panel.add_addresses([row.display_address for row in rows if row is not None])

    def _on_outline_select(self, path: str, leaves: list[tuple[str, int]]) -> None:
        """Handle outline selection from NavWindow - insert addresses into current dataview.

        For single leaf nodes: inserts one address.
        For folder nodes: inserts all child addresses.

        Args:
            path: Filter prefix (unused for dataview - we always insert)
            leaves: List of (memory_type, address) tuples
        """
        self._insert_addresses(leaves)

    @staticmethod
    def _get_paired_prompt_type(leaves: list[tuple[str, int]]) -> tuple[str, str] | None:
        """Return (source_type, paired_type) when paired insert prompt should be shown."""
        memory_types = {memory_type for memory_type, _address in leaves}
        if len(memory_types) != 1:
            return None

        source_type = next(iter(memory_types))
        if source_type not in ("T", "CT"):
            return None

        return source_type, INTERLEAVED_PAIRS[source_type]

    def _on_block_select(self, leaves: list[tuple[str, int]]) -> None:
        """Handle block selection from NavWindow - insert all block addresses.

        For T/CT blocks, offers to include paired TD/CTD addresses (interleaved).

        Args:
            leaves: List of (memory_type, address) tuples for all addresses in the block
        """
        if not leaves:
            return

        include_paired = False
        paired_type = None
        pair_prompt = self._get_paired_prompt_type(leaves)
        if pair_prompt is not None:
            source_type, paired_type = pair_prompt
            include_paired = messagebox.askyesno(
                "Include Paired Type",
                f"Also insert {paired_type} addresses with this {source_type} block?",
                parent=self,
            )

        # Build address list, interleaving if paired type requested
        if include_paired and paired_type:
            addresses_to_insert = []
            for orig_type, address in leaves:
                addresses_to_insert.append((orig_type, address))
                addresses_to_insert.append((paired_type, address))
        else:
            addresses_to_insert = list(leaves)

        self._insert_addresses(addresses_to_insert)

    def _toggle_nav(self) -> None:
        """Toggle the navigation window visibility."""
        if self._nav_window is None:
            # Create navigation window with double-click insert behavior
            self._nav_window = NavWindow(
                self,
                on_outline_select=self._on_outline_select,
                on_block_select=self._on_block_select,
                on_rename=None,
            )
            self._refresh_navigation()
            self._tag_browser_var.set(True)
        elif self._nav_window.winfo_viewable():
            self._nav_window.withdraw()
            self._tag_browser_var.set(False)
        else:
            self._refresh_navigation()
            self._nav_window.deiconify()
            self._nav_window._dock_to_parent()
            self._tag_browser_var.set(True)

    def _on_sim_event(self, event: SimEvent) -> None:
        if event.kind in ("frame", "desired"):
            for panel in self._iter_open_panels():
                self._sync_panel_simulation(panel)
        elif event.kind in ("status", "modbus"):
            self._check_simulation()

    def _toggle_modbus_toolbar(self) -> None:
        """Toggle Modbus toolbar and column visibility."""
        visible = self._modbus_toolbar_var.get()

        if visible:
            self.modbus_toolbar.pack(fill=tk.X, padx=5, pady=(2, 0), before=self.notebook)
        else:
            self.modbus_toolbar.pack_forget()

        for panel in self._iter_open_panels():
            panel.set_modbus_columns_visible(visible)

        # Widen window when showing Modbus columns, shrink when hiding
        if visible:
            w = max(self.winfo_width(), 1100)
            self.geometry(f"{w}x{self.winfo_height()}")
        else:
            w = max(self.winfo_width() - 300, 800)
            self.geometry(f"{w}x{self.winfo_height()}")

    def _attach_simulation(self, sim: SimulationSession) -> None:
        """Use the running simulation as this editor's PLC."""
        if self._is_modbus_connected() or self._modbus_busy:
            self._disconnect_modbus()
        self._sim = sim
        sim.add_listener(self._on_sim_event)
        self._plc_address_before_sim = (
            self._modbus_host_var.get(),
            self._modbus_port_var.get(),
        )
        self._modbus_host_var.set("127.0.0.1")
        self._modbus_port_var.set(str(sim.modbus_info.get("port") or sim.modbus_port))
        if not self._modbus_toolbar_var.get():
            self._modbus_toolbar_var.set(True)
            self._toggle_modbus_toolbar()
        for panel in self._iter_open_panels():
            self._sync_panel_simulation(panel)
        self.refresh_title()
        self._update_modbus_controls()
        self._pending_sim_connect = True

    def _detach_simulation(self) -> None:
        sim = self._sim
        self._sim = None
        self._pending_sim_connect = False
        if sim is not None:
            sim.remove_listener(self._on_sim_event)
        for panel in self._iter_open_panels():
            self._sync_panel_simulation(panel)
        if self._is_modbus_connected():
            self._disconnect_modbus()
        if self._plc_address_before_sim is not None:
            host, port = self._plc_address_before_sim
            self._plc_address_before_sim = None
            self._modbus_host_var.set(host)
            self._modbus_port_var.set(port)
        self.refresh_title()
        self._update_modbus_controls()

    def _check_simulation(self) -> None:
        """Attach to the simulation while it serves Modbus, and detach when it stops."""
        sim = self._get_simulation() if self._get_simulation is not None else None
        available = sim is not None and sim.modbus_available
        if self._sim is not None and (not available or sim is not self._sim):
            self._detach_simulation()
        if available and self._sim is None and sim is not None:
            self._attach_simulation(sim)
        if self._pending_sim_connect and not self._modbus_busy:
            self._pending_sim_connect = False
            if not self._is_modbus_connected():
                self._connect_modbus()

    def _poll_simulation(self) -> None:
        self._sim_after_id = None
        self._check_simulation()
        self._sim_after_id = self.after(SIM_ATTACH_CHECK_MS, self._poll_simulation)

    def _create_menu(self) -> None:
        """Create the menu bar."""
        menubar = tk.Menu(self)
        self.config(menu=menubar)

        # File menu
        file_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="File", menu=file_menu)

        file_menu.add_command(
            label="New Data View", command=self._new_dataview, accelerator="Ctrl+N"
        )
        file_menu.add_command(label="Open...", command=self._open_file, accelerator="Ctrl+O")
        file_menu.add_separator()
        file_menu.add_command(label="Save", command=self._save_current, accelerator="Ctrl+S")
        file_menu.add_command(label="Export...", command=self._export)
        file_menu.add_separator()
        file_menu.add_command(
            label="Close Tab", command=self._close_current_tab, accelerator="Ctrl+W"
        )
        file_menu.add_separator()
        file_menu.add_command(label="Close Window", command=self._on_close)

        # Bind keyboard shortcuts
        self.bind("<Control-n>", lambda e: self._new_dataview())
        self.bind("<Control-o>", lambda e: self._open_file())
        self.bind("<Control-s>", lambda e: self._save_current())
        self.bind("<Control-w>", lambda e: self._close_current_tab())

        # Edit menu
        edit_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Edit", menu=edit_menu)
        edit_menu.add_command(label="Clear Selected Rows", command=self._clear_selected_rows)
        edit_menu.add_separator()
        edit_menu.add_command(label="Refresh Nicknames", command=self._refresh_nicknames)

        # View menu
        view_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="View", menu=view_menu)
        view_menu.add_command(label="Refresh File List", command=self.refresh_file_list)
        view_menu.add_separator()

        # Tag Browser toggle (checkbutton)
        self._tag_browser_var = tk.BooleanVar(value=False)
        view_menu.add_checkbutton(
            label="Tag Browser",
            variable=self._tag_browser_var,
            command=self._toggle_nav,
        )
        view_menu.add_checkbutton(
            label="Modbus Toolbar",
            variable=self._modbus_toolbar_var,
            command=self._toggle_modbus_toolbar,
        )

        # Connection menu (secondary entry points for toolbar connection actions)
        self.connection_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Connection", menu=self.connection_menu)
        self.connection_menu.add_command(label="Connect", command=self._connect_modbus)
        self.connection_menu.add_command(label="Disconnect", command=self._disconnect_modbus)

    def _open_selected(self) -> None:
        """Open the selected file from the list."""
        selection = self.file_listbox.curselection()
        if not selection:
            return

        idx = selection[0]
        if idx < len(self._file_paths):
            self._open_dataview(self._file_paths[idx])

    def _on_file_double_click(self, event) -> None:
        """Handle double-click on file list."""
        self._open_selected()

    def _on_tab_changed(self, event) -> None:
        """Handle tab change event."""
        current_panel = self._get_current_panel()
        if self._active_panel is not None and self._active_panel is not current_panel:
            self._active_panel.clear_live_values()

        self._active_panel = current_panel
        self._sync_poll_addresses_from_active_tab()

    def _on_tab_close_request(self, tab_index: int) -> bool:
        """Handle close button click on a tab.

        Args:
            tab_index: Index of the tab being closed

        Returns:
            True to allow close, False to cancel
        """
        try:
            tab_id = self.notebook.tabs()[tab_index]
            panel = self.notebook.nametowidget(tab_id)

            if not self._commit_cell_editor(panel):
                return False
            if panel.is_dirty:
                result = messagebox.askyesnocancel(
                    "Unsaved Changes",
                    f"'{panel.name}' has unsaved changes. Save before closing?",
                    parent=self,
                )
                if result is None:  # Cancel
                    return False
                if result and not self._save_panel(panel):
                    # The user cancelled the save, or it failed. Keep the tab open.
                    return False

            self._pending_closed_panel = panel

            return True

        except (tk.TclError, IndexError):
            return True

    def _on_tab_closed(self, event) -> None:
        """Handle tab closed event (after the tab is removed)."""
        if self._pending_closed_panel is not None:
            self._pending_closed_panel.clear_live_values()
            try:
                self._pending_closed_panel.destroy()
            except Exception:
                pass
            self._pending_closed_panel = None

        self._active_panel = self._get_current_panel()
        self._sync_poll_addresses_from_active_tab()

    def _on_tab_right_click(self, event) -> None:
        """Handle right-click on notebook tab - show close menu."""
        try:
            clicked_tab = self.notebook.identify(event.x, event.y)
            if clicked_tab != "label":
                return

            tab_index = self.notebook.index(f"@{event.x},{event.y}")
            if tab_index is None:
                return

            menu = tk.Menu(self, tearoff=0)
            menu.add_command(label="Close", command=lambda: self._close_tab_at_index(tab_index))
            menu.post(event.x_root, event.y_root)
        except tk.TclError:
            pass

    def _provide_filtered_nicknames(self, search_text: str) -> list[str]:
        """Return the nicknames that match *search_text*, for the NicknameCombobox.

        Args:
            search_text: The current search text from the combobox

        Returns:
            List of matching nickname strings
        """
        address_shared = self.shared_data.address_store
        if not address_shared:
            return []

        candidates = sorted(
            row.nickname for row in address_shared.visible_state.values() if row.nickname
        )

        if self.shared_data.filter_func is not None:
            return self.shared_data.filter_func(candidates, search_text)

        search_upper = search_text.strip().upper()
        if not search_upper:
            return candidates
        return [n for n in candidates if search_upper in n.upper()]

    def _address_for_nickname(self, nickname: str) -> str | None:
        """Return the address with this nickname, or None. Match exactly first, then ignore case."""
        store = self.shared_data.address_store
        addr_keys = store.get_addr_keys_for_nickname(nickname)
        if not addr_keys:
            addr_keys = store.get_addr_keys_for_nickname_insensitive(nickname)
        if not addr_keys:
            return None
        row = store.visible_state.get(min(addr_keys))
        return row.display_address if row is not None else None

    def _on_nickname_selected(self, text: str) -> None:
        """Insert the address the Nickname box names into the current dataview.

        The text must be a nickname or an address. The editor refuses anything else and
        leaves it in the box.

        Args:
            text: The nickname or address from the combobox
        """
        text = text.strip()
        if not text:
            return
        panel = self._get_current_panel()
        if panel is None:
            return

        address = self._address_for_nickname(text) or text
        if not panel.add_address(address):
            messagebox.showwarning(
                "Insert",
                f"'{text}' is not a nickname or an address.",
                parent=self,
            )
            return
        self.nickname_combo.reset()

    def _on_insert_button_clicked(self) -> None:
        """Handle Insert button click - finalize current combobox entry."""
        self.nickname_combo.finalize_entry()

    def _create_widgets(self) -> None:
        """Create the main UI widgets."""
        # Main paned window for sidebar + content
        self.paned = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        self.paned.pack(fill=tk.BOTH, expand=True)

        # Left sidebar: File list
        sidebar = ttk.Frame(self.paned)
        self.paned.add(sidebar, weight=0)

        ttk.Label(sidebar, text="Project Data Views", font=("TkDefaultFont", 10, "bold")).pack(
            pady=(5, 2), padx=5, anchor=tk.W
        )

        # File listbox with scrollbar
        list_frame = ttk.Frame(sidebar)
        list_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        self.file_listbox = tk.Listbox(list_frame, width=20)
        scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.file_listbox.yview)
        self.file_listbox.config(yscrollcommand=scrollbar.set)

        self.file_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.file_listbox.bind("<Double-1>", self._on_file_double_click)

        # Buttons below file list
        btn_frame = ttk.Frame(sidebar)
        btn_frame.pack(fill=tk.X, padx=5, pady=(0, 5))

        ttk.Button(btn_frame, text="New", command=self._new_dataview, width=7).pack(
            side=tk.LEFT, padx=2
        )
        ttk.Button(btn_frame, text="Open", command=self._open_selected, width=7).pack(
            side=tk.LEFT, padx=2
        )
        ttk.Button(btn_frame, text="⟳", command=self.refresh_file_list, width=2).pack(
            side=tk.LEFT, padx=2
        )

        # Right panel: Notebook with tabs
        self.main_area = ttk.Frame(self.paned)
        self.paned.add(self.main_area, weight=1)

        # Top toolbar with nickname combobox and insert button
        toolbar = ttk.Frame(self.main_area)
        toolbar.pack(fill=tk.X, padx=5, pady=(5, 0))

        ttk.Label(toolbar, text="Nickname:").pack(side=tk.LEFT, padx=(0, 5))

        # Frame to hold combobox (NicknameCombobox calls master.withdraw())
        self.combobox_frame = ttk.Frame(toolbar)
        self.combobox_frame.pack(side=tk.LEFT, padx=(0, 5))
        # Add dummy withdraw method since Frame doesn't have one
        self.combobox_frame.withdraw = lambda: None

        self.nickname_combo = NicknameCombobox(self.combobox_frame, width=30)
        self.nickname_combo.pack()

        self.nickname_combo.set_data_provider(self._provide_filtered_nicknames)
        self.nickname_combo.set_selection_callback(self._on_nickname_selected)

        ttk.Button(toolbar, text="Insert", command=self._on_insert_button_clicked, width=8).pack(
            side=tk.LEFT, padx=(0, 5)
        )

        # Modbus toggle (right side of toolbar)
        modbus_cb = ttk.Checkbutton(
            toolbar,
            text="⚡ Modbus",
            variable=self._modbus_toolbar_var,
            command=self._toggle_modbus_toolbar,
        )
        modbus_cb.configure(style="Modbus.TCheckbutton")
        ttk.Style().configure("Modbus.TCheckbutton", font=("TkDefaultFont", 9, "bold"))
        modbus_cb.pack(side=tk.RIGHT, padx=(5, 0))

        # Modbus toolbar (separate row, hidden by default)
        self.modbus_toolbar = ttk.Frame(self.main_area)

        ttk.Label(self.modbus_toolbar, text="Host:").pack(side=tk.LEFT)
        self.host_entry = ttk.Entry(
            self.modbus_toolbar, textvariable=self._modbus_host_var, width=16
        )
        self.host_entry.pack(side=tk.LEFT, padx=(3, 6))

        ttk.Label(self.modbus_toolbar, text="Port:").pack(side=tk.LEFT)
        self.port_entry = ttk.Entry(
            self.modbus_toolbar, textvariable=self._modbus_port_var, width=6
        )
        self.port_entry.pack(side=tk.LEFT, padx=(3, 6))
        ttk.Label(
            self.modbus_toolbar, textvariable=self._target_var, font=("TkDefaultFont", 9, "bold")
        ).pack(side=tk.LEFT, padx=(0, 6))

        self.modbus_connect_button = ttk.Button(
            self.modbus_toolbar,
            textvariable=self._modbus_toggle_var,
            command=self._toggle_modbus_connection,
            width=10,
        )
        self.modbus_connect_button.pack(side=tk.LEFT, padx=(0, 6))

        self.write_checked_button = ttk.Button(
            self.modbus_toolbar,
            text="💾 Write",
            command=self._write_checked,
        )
        self.write_checked_button.pack(side=tk.LEFT, padx=(0, 4))

        self.write_all_button = ttk.Button(
            self.modbus_toolbar,
            text="💾 Write All",
            command=self._write_all,
        )
        self.write_all_button.pack(side=tk.LEFT)

        # Notebook for tabs (with close buttons)
        self.notebook = CustomNotebook(self.main_area, on_close_callback=self._on_tab_close_request)
        self.notebook.pack(fill=tk.BOTH, expand=True, pady=(5, 0))

        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        self.notebook.bind("<<NotebookTabClosed>>", self._on_tab_closed)
        self.notebook.bind("<Button-3>", self._on_tab_right_click)

        # Initial sash position (sidebar width)
        self._sash_after_id = self.after(100, lambda: self.paned.sashpos(0, 180))

    @staticmethod
    def _get_dataview_editor_popup_flag() -> Path:
        """Get path to the flag indicating the Dataview Editor popup has been seen."""
        base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        return base / "ClickNick" / "dataview_editor_popup_seen"

    def _show_dataview_editor_popup(self) -> None:
        """Show first-run tips for the Dataview Editor (appears once per user)."""
        flag_path = self._get_dataview_editor_popup_flag()

        if flag_path.exists():
            return

        popup_text = (
            "Data View Editor\n\n"
            "While ClickNick is connected to CLICK, this editor changes the .cdv files in "
            "CLICK's temporary copy of the project.\n"
            "CLICK keeps your changes only when you save the project in CLICK. "
            "To undo every change, close CLICK without saving.\n\n"
            "To use a Data View that you create here, import it in CLICK."
        )

        messagebox.showinfo("First-Time Tips", popup_text, parent=self)

        # Mark as shown so we don't bother the user again
        flag_path.parent.mkdir(parents=True, exist_ok=True)
        flag_path.touch()

    def _on_address_store_changed(self, sender=None, affected_keys=None) -> None:
        """Refresh the nicknames in every open panel and the Tag Browser.

        The AddressStore calls this after its data changes.
        """
        self._refresh_nicknames()
        self._refresh_navigation()

    def __init__(
        self,
        parent: tk.Widget,
        session: DataSession,
        get_title_suffix: Callable[[], str] = lambda: "",
        get_simulation: Callable[[], SimulationSession | None] | None = None,
    ):
        """Initialize the Dataview Editor window.

        Args:
            parent: Parent widget (usually the main app window)
            session: DataSession providing the Dataview model and AddressStore
            get_title_suffix: The window title's suffix (the connected project's name)
            get_simulation: The connection's simulation, if any. While it serves
                Modbus the editor connects to it and shows a Force column.
        """
        super().__init__(parent)

        if session.dataview is None:
            raise ValueError("DataSession has no Dataview model")
        self._session = session
        self.shared_data = session.dataview
        self._get_title_suffix = get_title_suffix
        self._get_simulation = get_simulation
        self._sim: SimulationSession | None = None
        self._pending_sim_connect = False
        self._last_folder: Path | None = None
        self._sim_after_id: str | None = None

        # Navigation window
        self._nav_window: NavWindow | None = None
        self._active_panel: DataviewPanel | None = None
        self._pending_closed_panel: DataviewPanel | None = None
        # The files that each running Save All has written, the innermost last
        self._saved_by_save_all: list[list[Path]] = []

        # Modbus integration state
        self._modbus: ModbusService | None = None
        # The Modbus threads post their results here, from the first Modbus action on
        self._inbox: UiInbox | None = None
        self._modbus_busy = False
        self._modbus_write_busy = False
        self._connection_state = ConnectionState.DISCONNECTED
        self._modbus_host_var = tk.StringVar(value="127.0.0.1")
        self._modbus_port_var = tk.StringVar(value="502")
        self._plc_address_before_sim: tuple[str, str] | None = None
        self._modbus_toggle_var = tk.StringVar(value="Connect")
        self._modbus_toolbar_var = tk.BooleanVar(value=False)
        self._target_var = tk.StringVar(value="")

        self._setup_window()
        self._create_menu()
        self._create_widgets()

        # Register with the session and follow store changes for nickname refresh
        session.register_dataview_window(self)
        self.shared_data.address_store.add_observer(self._on_address_store_changed)

        self.refresh_file_list()

        self._show_dataview_editor_popup()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # Open Tag Browser by default
        self._init_after_id = self.after(100, self._toggle_nav)

        self._update_modbus_controls()
        self._poll_simulation()

    def refresh_file_list(self) -> None:
        """Refresh the file list from the dataview folder."""
        self.file_listbox.delete(0, tk.END)

        files = self.shared_data.get_cdv_files()
        for file_path in files:
            self.file_listbox.insert(tk.END, file_path.stem)

        # Store paths for lookup
        self._file_paths = files

    def refresh_title(self) -> None:
        """Set the window title to name the project that CLICK has open.

        The title also says when the editor is attached to the simulator. The app calls this
        when the project changes.
        """
        title = "ClickNick Data View Editor"
        title_suffix = self._get_title_suffix()
        if title_suffix:
            title += f" - {title_suffix}"
        if self._sim is not None:
            title += " - Simulator"
        self.title(title)

    def close_without_prompt(self) -> None:
        """Clean up resources and destroy window without save prompts."""
        sim = self._sim
        self._sim = None
        if sim is not None:
            sim.remove_listener(self._on_sim_event)
        inbox, self._inbox = self._inbox, None
        if inbox is not None:
            # A pending Modbus error would open a box on a window that is closing
            inbox.close(run_pending=False)
        for after_id in (self._sash_after_id, self._init_after_id, self._sim_after_id):
            if after_id is not None:
                self.after_cancel(after_id)
        self._sash_after_id = None
        self._init_after_id = None

        if self._nav_window is not None:
            self._nav_window.destroy()
            self._nav_window = None

        service = self._modbus
        self._modbus = None
        self._clear_live_values_all_panels()
        if service is not None:
            self._run_background(self._disconnect_modbus_service, service)

        self.shared_data.address_store.remove_observer(self._on_address_store_changed)
        self._session.unregister_dataview_window(self)
        self.destroy()

    def commit_open_cell_editor(self) -> bool:
        """Commit the text typed in every tab's open cell editor, so that it counts as an edit.

        Closing, saving and the app's question when the project changes call this first. If
        an editor stays open, warn the user and return False.
        """
        return all(self._commit_cell_editor(panel) for panel in self._iter_open_panels())

    def drop_open_cell_editors(self) -> list[str]:
        """Commit the text typed in each tab's cell editor, and cancel those that do not commit.

        Show no warning. Return a line for each cancelled cell, with its tab, address,
        column and text. The app calls this when the CLICK window has closed, because the
        user cannot finish the edit in a window that is about to close.
        """
        dropped = []
        for panel in self._iter_open_panels():
            mt = panel.sheet.MT
            if mt.text_editor.open:
                mt.mouseclick_outside_editor_or_dropdown_all_canvases()
                if mt.text_editor.open:
                    # tksheet commits nothing while the focus is outside ClickNick
                    self.focus_force()
            line = panel.drop_cell_editor()
            if line is not None:
                dropped.append(line)
        return dropped

    def has_unsaved_changes(self) -> bool:
        """Check if any open dataviews have unsaved changes."""
        return any(panel.is_dirty for panel in self._iter_open_panels())

    def save_all(self, *, skip_failed: bool = False) -> bool:
        """Save every modified dataview, asking where to save untitled ones.

        A dataview whose file is in the temp folder of a CLICK window that closed is saved
        only into a folder that the user picks. A dataview is not saved when the user cancels
        or the save fails, and a failed save tells the user why. Then this method returns
        False. It stops at that dataview, unless *skip_failed* is True. A caller that is
        closing the window then closes nothing. Text still in a cell editor is saved too.
        If a cell editor will not commit, nothing is saved.
        """
        if not self.commit_open_cell_editor():
            return False
        # A message box during a save runs Tk events, and one of them can start another
        # Save All. That one ends first, and it reports its own files when it ends.
        written: list[Path] = []
        self._saved_by_save_all.append(written)
        try:
            saved = True
            for panel in self._iter_open_panels():
                if panel.is_dirty and not self._save_panel(panel):
                    if not skip_failed:
                        return False
                    saved = False
            return saved
        finally:
            self._saved_by_save_all.pop()
            if written:
                self._session.dataview_saved(written)
