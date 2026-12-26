from __future__ import annotations

import os
import tkinter as tk
from ctypes import windll
from pathlib import Path
from tkinter import PhotoImage, filedialog, font, messagebox, ttk
from typing import TYPE_CHECKING, Any, overload

from .config import AppSettings
from .connection_controller import (
    REDRAW_MENU,
    REDRAW_NOW,
    REDRAW_ON_SYNC,
    ConnectionController,
)
from .connection_session import (
    ClickConnection,
    SavedProgram,
    no_database_reason,
    no_workspace_reason,
)
from .data.address_store import AddressStore
from .data.nickname_manager import NicknameManager
from .detection.window_detector import ClickWindowDetector
from .detection.window_mapping import CLICK_PLC_WINDOW_MAPPING
from .resources.action_icons import ActionIconCache
from .resources.icon_data import ICON_PNG_BASE64
from .utils.click_temp import scr_files
from .utils.dialog_queue import DialogQueue
from .utils.filters import (  # preserve lru_cache
    ContainsFilter,
    ContainsPlusFilter,
    NoneFilter,
    PrefixFilter,
)
from .utils.mdb_shared import database_access_off
from .utils.scheduling import TkGarbageCollector, UiInbox
from .views.dialogs import AboutDialog, OdbcWarningDialog
from .widgets.long_message import LongMessageWindow, fits_message_box, show_message
from .widgets.tooltip import bind_tooltip
from .workspace_controller import WorkspaceController

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Self

    from .connection_session import ConnectionSession
    from .data_session import DataSession
    from .views.review_changes_window import ProposalSource

# Set DPI awareness for better UI rendering
windll.shcore.SetProcessDpiAwareness(1)

_MATCH_MODES = ("none", "prefix", "contains", "containsplus")
_MATCH_LABELS = ("None", "Prefix", "Contains", "Fuzzy")
# The status line when a command needs nicknames and none are loaded
_NO_NICKNAMES = (
    "No nicknames loaded. Connect to a CLICK window, or use File > Load Nicknames from CSV"
)
# The popup names this many legacy-encoded rungs and only counts the rest
_LEGACY_LISTED = 10
#: How often the Tk thread runs the callbacks that other threads posted (``UiInbox``)
APP_POST_PUMP_MS = 50


class _ShownState[T]:
    """An App attribute that the main window displays. Assigning it schedules one UI refresh.

    The value lives in the instance ``__dict__`` under the same name. This class is a data
    descriptor, so it still takes precedence when Python looks the attribute up.
    """

    @overload
    def __get__(self, app: None, owner: Any = None) -> Self: ...
    @overload
    def __get__(self, app: object, owner: Any = None) -> T: ...
    def __get__(self, app, owner=None):
        if app is None:
            return self
        try:
            return app.__dict__[self._name]
        except KeyError:
            raise AttributeError(self._name) from None

    def __set__(self, app, value: T) -> None:
        app.__dict__[self._name] = value
        app._request_ui_refresh()

    def __set_name__(self, owner, name: str) -> None:
        self._name = name


def get_version():
    """Get version from package metadata."""
    try:
        from importlib.metadata import version

        return version("clicknick")  # Replace with your actual package name
    except Exception:
        return "Development"


class ClickNickApp:
    """Main application for the ClickNick App."""

    # The window title and the Workspace details are computed from these attributes.
    # Changing any of them refreshes both (see _refresh_ui).
    _data: _ShownState[DataSession | None] = _ShownState()
    _session: _ShownState[ConnectionSession | None] = _ShownState()

    @property
    def _click(self) -> ClickConnection | None:
        """Return the connected CLICK window from its session, or None when none is connected."""
        session = self._session
        return session.click if session is not None else None

    def _project_session(self) -> ConnectionSession | None:
        """Return the session once ClickNick has read CLICK's database for it, else None.

        Building the workspace, simulating, Review Changes and Workspace setup all need that
        session. When this returns None, they call ``_report_no_project_session``.
        """
        session = self._session
        return session if session is not None and session.has_database else None

    def _report_no_project_session(self, *, nicknames_needed: bool = False) -> None:
        """Show in the status line why ``_project_session`` returned None, and what to do.

        With *nicknames_needed*, the command needs only nicknames, and the text also offers a
        CSV file.
        """
        reason = no_database_reason(self._session, nicknames_needed=nicknames_needed)
        self._update_status(f"⚠ {reason}", "error")

    def _report_no_data(self) -> None:
        """Show in the status line why no nicknames are loaded, and what to do.

        With a CLICK window connected, the reason is its database: still loading, or not
        loaded. With none, the user can connect or load a CSV file.
        """
        if self._session is None:
            self._update_status(_NO_NICKNAMES, "error")
        else:
            self._report_no_project_session(nicknames_needed=True)

    @staticmethod
    def _format_workspace_time(value) -> str:
        return value.astimezone().strftime("%x %X") if value is not None else "Not available"

    def _poll_workspace_ui(self) -> None:
        self._workspace_refresh_after_id = None
        self._refresh_ui()

    def _window_title(self) -> str:
        """Return the title for the current connection, data source and sync count."""
        if self._click is None:
            return "ClickNick"

        if self._data is None:
            source = ""
        elif self.using_database:
            source = "DB"
        else:
            source = "CSV"
        title = f"ClickNick - {self._click.filename}"
        if source:
            title += f" - {source}"

        pending = self._session.synced_pending if self._session else 0
        if pending > 0:
            noun = "tag" if pending == 1 else "tags"
            title += f" ({pending} {noun} synced - Save in CLICK)"
        return title

    def _simulation_summary(self) -> tuple[str, str]:
        """Return the Test group's legend and its simulation button's label."""
        session = self._session
        simulation = session.simulation if session is not None else None
        if simulation is None or not simulation.enabled:
            return "Test - Sim off", "Start"
        return f"Test - Sim {simulation.summary_text}", "Stop"

    def _click_filename(self) -> str:
        """Return the connected CLICK window's project filename ("" when none is connected)."""
        return self._click.filename if self._click else ""

    def _refresh_ui(self) -> None:
        """Bring the titles and status/details variables up to date (no widget rebuilds)."""
        self.root.title(self._window_title())
        if self._data is not None:
            dataview = self._data.dataview_window
            for window in (*self._data.editors, *([dataview] if dataview else [])):
                # A window being destroyed may still be registered
                try:
                    if window.winfo_exists():
                        window.refresh_title()
                except tk.TclError:
                    pass
        redraw_menu = getattr(self, "redraw_menu", None)
        if redraw_menu is not None:
            redraw_menu.entryconfigure(
                self._redraw_now_index,
                state=tk.NORMAL if self._click is not None else tk.DISABLED,
            )
        if not hasattr(self, "workspace_status_var"):
            return

        from .services.workspace_service import WorkspaceState

        workspace = self._workspace.status()
        self._workspace.refresh_review_state(workspace)
        self.workspace_status_var.set(workspace.label)
        self.workspace_detail_var.set(workspace.detail or "")
        self.workspace_group_title_var.set(f"Workspace - {workspace.label}")
        self.project_name_var.set(self._click.filename if self._click else "Not connected")
        repairs_menu = getattr(self, "repairs_menu", None)
        repair_index = getattr(self, "_repairs_system_nicknames_index", None)
        if repairs_menu is not None and repair_index is not None:
            session = getattr(self, "_session", None)
            analysis = session.analysis if session else None
            has_repairs = bool(analysis and analysis.system_nickname_repairs)
            repairs_menu.entryconfigure(
                repair_index,
                state=tk.NORMAL if has_repairs else tk.DISABLED,
            )

        if workspace.state is WorkspaceState.PREPARING:
            if self._workspace_refresh_after_id is None:
                self._workspace_refresh_after_id = self.root.after(500, self._poll_workspace_ui)
        elif self._workspace_refresh_after_id is not None:
            try:
                self.root.after_cancel(self._workspace_refresh_after_id)
            except tk.TclError:
                pass
            self._workspace_refresh_after_id = None

        active_dir = self._workspace.display_dir()
        pairing = self._workspace.pairing
        self.mirror_status_var.set("Durable" if pairing.config else "Temporary")
        self.mirror_detail_var.set(pairing.error or "")
        self.mirror_path_var.set(str(active_dir) if active_dir else "Not available")
        self.workspace_folder_var.set(
            f"Folder: {pairing.config.workspace_path}" if pairing.config else ""
        )

        info = self._workspace.directory_info()
        self.plc_name_var.set(self._workspace.plc_name() or "Not available")
        test_title, simulation_action = self._simulation_summary()
        self.test_group_title_var.set(test_title)
        self.simulation_action_var.set(simulation_action)
        self.generated_dir_var.set(
            str(info.generated_dir) if info.generated_dir else "Not available"
        )
        self.workspace_config_path_var.set(
            str(info.config_path) if info.config_path else "Not configured"
        )
        self.last_regenerated_var.set(self._format_workspace_time(info.last_regenerated_at))
        self.last_backup_var.set(self._format_workspace_time(info.last_backup_at))
        self._workspace.refresh_menu_states()
        self._workspace.refresh_setup_window()

    def _run_requested_ui_refresh(self) -> None:
        self._ui_refresh_id = None
        self._refresh_ui()

    def _request_ui_refresh(self) -> None:
        """Schedule one _refresh_ui for when Tk is idle. Repeated requests merge into one.

        Assigning any _ShownState attribute makes this request, so code that changes what the
        window shows needs no refresh call. The other inputs (sync count, analysis progress,
        staged rungs) are ConnectionSession events, and their handlers make the request.
        """
        if self._ui_refresh_id is None:
            self._ui_refresh_id = self.root.after_idle(self._run_requested_ui_refresh)

    def _setup_variables(self):
        """Initialize Tkinter variables."""
        self.status_var = tk.StringVar(value="Not connected")
        self.selected_instance_var = tk.StringVar()  # Add this line
        try:
            match_index = _MATCH_MODES.index(self.settings.search_mode)
        except ValueError:
            match_index = 2
        self.match_mode_index_var = tk.DoubleVar(value=float(match_index))
        self.workspace_status_var = tk.StringVar(value="Unavailable")
        # Why the workspace status is what it is, such as the reason a build failed
        self.workspace_detail_var = tk.StringVar(value="")
        self.workspace_group_title_var = tk.StringVar(value="Workspace - Unavailable")
        self.project_name_var = tk.StringVar(value="Not connected")
        self.mirror_status_var = tk.StringVar(value="Not configured")
        self.mirror_detail_var = tk.StringVar(value="")
        self.mirror_path_var = tk.StringVar(value="Not configured")
        # The folder of the workspace that the project uses, in the Workspace group
        self.workspace_folder_var = tk.StringVar(value="")
        self.generated_dir_var = tk.StringVar(value="Not available")
        self.workspace_config_path_var = tk.StringVar(value="Not configured")
        self.plc_name_var = tk.StringVar(value="Not available")
        self.test_group_title_var = tk.StringVar(value="Test - Sim off")
        self.simulation_action_var = tk.StringVar(value="Start")
        self.last_regenerated_var = tk.StringVar(value="Not available")
        self.last_backup_var = tk.StringVar(value="Not available")
        self._workspace_refresh_after_id = None
        self._project_info_window = None

    def _setup_styles(self):
        """Configure ttk styles for the application."""
        style = ttk.Style()

        # Configure common styles
        style.configure("TButton", padding=6)
        style.configure("TLabel", padding=2)

        # Headings are bold and the text under them is in the normal font. No text is blue.
        bold_font = (self._default_family, self._default_size, "bold")
        style.configure("Heading.TLabel", font=bold_font)
        style.configure("TLabelframe.Label", font=bold_font)

        style.configure(
            "Error.TLabel",
            foreground="#D32F2F",  # Red 700 (Material error color)
            font=bold_font,
        )

    def _create_click_instances_section(self, parent):
        """Create the Click.exe instances section."""
        instances_frame = ttk.LabelFrame(
            parent, text="CLICK Windows", padding="10"
        )  # Reduce from 15 to 10

        # Create frame for combobox and refresh button
        selection_frame = ttk.Frame(instances_frame)

        # Instance selection combobox
        instance_label = ttk.Label(selection_frame, text="Select Window:")
        self.instances_combobox = ttk.Combobox(
            selection_frame, textvariable=self.selected_instance_var, state="readonly", width=30
        )

        # Refresh button with icon-like text
        refresh_button = ttk.Button(
            selection_frame, text="⟳", width=3, command=self._connection.refresh_click_instances
        )
        self.start_button = ttk.Button(
            selection_frame,
            text="⏹ Stop" if self._connection.monitoring else "▶ Start",
            command=self._connection.toggle_monitoring,
        )

        # Bind combobox selection to auto-connect
        self.instances_combobox.bind("<<ComboboxSelected>>", self._connection.on_instance_selected)

        # Layout
        instance_label.pack(side=tk.LEFT, padx=(0, 8))  # Reduce from 10 to 8
        self.instances_combobox.pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8)
        )  # Reduce from 10 to 8
        refresh_button.pack(side=tk.RIGHT)
        self.start_button.pack(side=tk.RIGHT)

        selection_frame.pack(fill=tk.X)  # Remove pady

        # Pack the main frame
        instances_frame.pack(fill=tk.X, pady=(0, 12))  # Reduce from 15 to 12

    def _create_status_bar(self) -> None:
        """Create the status line along the bottom of the main window, under everything else."""
        bar = ttk.Frame(self.root)
        ttk.Separator(bar, orient=tk.HORIZONTAL).pack(fill=tk.X)
        # A width of one character keeps a long message from widening the window. The label
        # fills the window's width and cuts off the end of a message that does not fit.
        self.status_label = ttk.Label(
            bar,
            textvariable=self.status_var,
            style="TLabel",
            width=1,
            anchor=tk.W,
            padding=(15, 3),
        )
        self.status_label.pack(fill=tk.X)
        bind_tooltip(self.status_label, self._cut_off_status)
        # Packed before the main frame, so that a smaller window shrinks the groups and not
        # the status line.
        bar.pack(side=tk.BOTTOM, fill=tk.X)

    def _cut_off_status(self) -> str:
        """Return the status message if the status line cuts it off, or an empty string."""
        label = self.status_label
        message = self.status_var.get()
        style = str(label.cget("style")) or "TLabel"
        shown_font = font.Font(font=ttk.Style().lookup(style, "font") or self._default_font)
        if shown_font.measure(message) + 30 <= label.winfo_width():
            return ""
        return message

    def _on_sort_option_changed(self):
        """Handle changes to the sort option."""
        self.nickname_manager.invalidate()

    def _on_match_mode_changed(self, value) -> None:
        """Map the four-stop slider onto the existing filter strategies."""
        index = max(0, min(len(_MATCH_MODES) - 1, round(float(value))))
        self.match_mode_index_var.set(float(index))
        self.settings.search_var.set(_MATCH_MODES[index])

    def _populate_autocomplete_options_menu(self, menu: tk.Menu) -> None:
        """Add the compact checkable preferences to the Autocomplete menu."""
        menu.add_checkbutton(
            label="Sort A→Z",
            variable=self.settings.sort_by_nickname_var,
            command=self._on_sort_option_changed,
        )
        menu.add_checkbutton(
            label="Show Tooltips",
            variable=self.settings.show_info_tooltip_var,
        )
        menu.add_checkbutton(
            label="Exclude SC/SD Addresses",
            variable=self.settings.exclude_sc_sd_var,
        )

    def _create_options_section(self, parent):
        """Create the compact, frequently used autocomplete controls."""
        options_frame = ttk.LabelFrame(parent, padding=10)
        options_header = ttk.Frame(options_frame)
        ttk.Label(options_header, text="Autocomplete", style="Heading.TLabel").pack(side=tk.LEFT)
        options_button = ttk.Menubutton(options_header, text="Options")
        options_menu = tk.Menu(options_button, tearoff=0)
        self._populate_autocomplete_options_menu(options_menu)
        options_button.configure(menu=options_menu)
        options_button.pack(side=tk.LEFT, padx=(8, 0))
        options_frame.configure(labelwidget=options_header)
        self.autocomplete_options_menu = options_menu

        match_frame = ttk.Frame(options_frame)
        for column, label in enumerate(_MATCH_LABELS):
            match_frame.columnconfigure(column, weight=1, uniform="match-mode")
            ttk.Label(match_frame, text=label, anchor=tk.CENTER).grid(
                row=0, column=column, sticky="ew"
            )
        self.match_mode_scale = ttk.Scale(
            match_frame,
            from_=0,
            to=len(_MATCH_MODES) - 1,
            orient=tk.HORIZONTAL,
            variable=self.match_mode_index_var,
            command=self._on_match_mode_changed,
        )
        self.match_mode_scale.grid(row=1, column=0, columnspan=4, sticky="ew")
        match_frame.pack(fill=tk.X, pady=(0, 8))

        # Exclude nicknames containing entry
        exclude_frame_entry = ttk.Frame(options_frame)
        exclude_label = ttk.Label(exclude_frame_entry, text="Exclude nicknames containing:")
        exclude_entry = ttk.Entry(
            exclude_frame_entry, textvariable=self.settings.exclude_nicknames_var
        )

        # Placeholder text logic
        placeholder_text = AppSettings.EXCLUDE_PLACEHOLDER_TEXT

        def on_entry_focus_in(event):
            if exclude_entry.get() == placeholder_text:
                self.settings.exclude_nicknames_var.set("")
                exclude_entry.config(foreground="black")

        def on_entry_focus_out(event):
            if not exclude_entry.get().strip():
                self.settings.exclude_nicknames_var.set(placeholder_text)
                exclude_entry.config(foreground="gray")

        if not self.settings.exclude_nicknames_var.get():
            self.settings.exclude_nicknames_var.set(placeholder_text)
            exclude_entry.config(foreground="gray")

        exclude_entry.bind("<FocusIn>", on_entry_focus_in)
        exclude_entry.bind("<FocusOut>", on_entry_focus_out)

        exclude_label.pack(side=tk.LEFT, padx=(0, 8))
        exclude_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        exclude_frame_entry.pack(fill=tk.X)

        # Pack the main frame
        options_frame.pack(fill=tk.X, pady=(0, 12))

    def _update_status(self, message, style="normal"):
        """Update status message with appropriate style."""
        # The status line has one line. A message with line breaks would make it taller.
        self.status_var.set(" ".join(str(message).splitlines()))
        if style == "error":
            self.status_label.configure(style="Error.TLabel")
        else:
            self.status_label.configure(style="TLabel")

    def _get_store(self):
        """Return the current AddressStore regardless of data source."""
        return self._data.store if self._data is not None else None

    def _live_mdb_path(self):
        """Resolve the MDB path from the currently connected Click instance."""
        if self._click is None:
            return None
        from .utils.mdb_shared import find_click_database

        db_path = find_click_database(click_hwnd=self._click.hwnd)
        return Path(db_path) if db_path else None

    def _start_analysis_build(self) -> None:
        """Build the workspace in the background if a CLICK window is connected."""
        if self._session is None:
            return
        self._session.start_analysis(self.root)
        self._request_ui_refresh()

    def _apply_active_filter(self, candidates: list[str], search_text: str) -> list[str]:
        mode = self.settings.search_mode
        strategy = self.filter_strategies.get(mode, self.filter_strategies["contains"])
        return strategy.filter_matches(candidates, search_text)

    def _focus_simulator(self, session: ConnectionSession) -> bool:
        """Raise the session's open Simulator window, if any."""
        window = session.simulator
        if window is None:
            return False
        try:
            window.lift()
            window.focus_force()
            return True
        except tk.TclError:
            session.simulator = None
            return False

    def _on_simulation_event(self, event) -> None:
        if event.kind in ("status", "modbus"):
            self._request_ui_refresh()

    def _simulation_for_window(self, title: str, purpose: str):
        """Check the project can be simulated and return its SimulationSession.

        The Simulator and the Test group's Start button call this. The project must be saved.
        A conversion that already failed will not fix itself when a window opens, so this
        says so up front instead of showing a window that does nothing.
        """
        session = self._project_session()
        if session is None:
            self._report_no_project_session()
            return None

        mdb_path = self._live_mdb_path()
        if mdb_path is None or not scr_files(mdb_path.parent):
            self._update_status(
                "The project has no saved program. Save it in CLICK first.",
                "error",
            )
            return None

        analysis = session.analysis
        if analysis is None or not analysis.is_available:
            self._start_analysis_build()
            analysis = session.analysis

        if analysis is not None and not analysis.is_available:
            from .services.analysis_service import AnalysisStatus

            if analysis.status is AnalysisStatus.FAILED:
                messagebox.showerror(
                    title,
                    f"{purpose} needs the workspace.\n\n{no_workspace_reason(self._session)}",
                    parent=self.root,
                )
                return None

        simulation = session.ensure_simulation(
            self.root, on_retry_analysis=self._start_analysis_build
        )
        simulation.add_listener(self._on_simulation_event)
        return simulation

    def _toggle_simulation(self) -> None:
        """Start or stop the simulation when the user clicks Start/Stop in the Test group.

        Only this button and closing the connection (``ConnectionController.close_session``)
        stop the simulation. Closing a window does not.
        """
        session = self._session
        simulation = session.simulation if session is not None else None
        if simulation is not None and simulation.enabled:
            simulation.turn_off()
            return
        simulation = self._simulation_for_window("Cannot Simulate", "The simulation")
        if simulation is not None:
            simulation.turn_on()

    @property
    def _csv_path(self) -> str | None:
        """Return the file the loaded CSV data comes from (None for database data or no data)."""
        data = self._data
        if data is None or data.store.is_database:
            return None
        return data.store._data_source.file_path

    def _dataview_folder(self) -> Path | None:
        """Return the DataView folder that the Data View Editor shows.

        That is the connected CLICK window's folder. With no window connected, it is the
        loaded CSV's folder, unless that folder is a CLICK temp folder or is gone. In that
        case it returns None. It never returns another ``CLICK (hwnd)`` folder, because that
        one holds another project's .cdv files.
        """
        from .data.cdv_file import click_dataview_folder, csv_dataview_folder

        if self._click is not None:
            return click_dataview_folder(self._click.hwnd)
        csv_path = self._csv_path
        return csv_dataview_folder(csv_path) if csv_path else None

    def _open_dataview_editor(self):
        """Open the Data View Editor window, or focus it if it is already open.

        The Data View Editor creates and edits CLICK DataView files (.cdv). Only one
        DataviewEditorWindow can be open at a time.
        """
        data = self._data
        if data is None:
            self._report_no_data()
            return

        window = data.dataview_window
        if window is not None:
            try:
                window.lift()
                window.focus_force()
                return
            except tk.TclError:
                data.unregister_dataview_window(window)

        try:
            from .data.shared_dataview import SharedDataviewData
            from .views.dataview_editor.window import DataviewEditorWindow

            if data.dataview is None:
                data.dataview = SharedDataviewData(
                    data.store,
                    get_folder=self._dataview_folder,
                    filter_func=self._apply_active_filter,
                )

            DataviewEditorWindow(
                self.root,
                session=data,
                get_title_suffix=self._click_filename,
                get_simulation=lambda: self._session.simulation if self._session else None,
            )

        except Exception as e:
            import traceback

            traceback.print_exc()
            self._update_status(f"Could not open the Data View Editor: {e}", "error")

    def _open_simulator(self):
        """Open the Simulator window, or focus if already open."""
        session = self._session
        if session is not None and self._focus_simulator(session):
            return
        simulation = self._simulation_for_window("Cannot Simulate", "The simulation")
        if session is None or simulation is None:
            return

        from .views.simulator_window import SimulatorWindow

        session.simulator = SimulatorWindow(
            self.root,
            simulation=simulation,
            get_store=self._get_store,
            get_analysis=lambda: session.analysis,
            open_dataview=self._open_dataview_editor,
            filter_func=self._apply_active_filter,
            on_destroy=lambda: setattr(session, "simulator", None),
            title_suffix=session.click.filename,
            open_workspace_setup=self._workspace.open_setup_window,
        )
        simulation.turn_on()

    def _show_odbc_warning(self):
        """Show a database warning unless CSV mode was explicitly selected."""
        from .utils.mdb_shared import get_database_backend

        if get_database_backend() != "none":
            OdbcWarningDialog(self.root)

    def _on_editor_synced(self, addr_keys: set[int]) -> None:
        # Only a database Sync puts tags into CLICK; a CSV save does not.
        if self._session is not None and self.using_database:
            self._session.record_sync(addr_keys)
            analysis = self._session.analysis
            if analysis is not None and (
                analysis.system_nickname_repairs or analysis.needs_comment_upgrade
            ):
                self._start_analysis_build()

    def _sync_edits(self) -> set[int] | None:
        """Write every edit in the store to CLICK's database, as the Address Editor's Sync does.

        Return the keys that the Sync wrote. Review Changes calls this from its Tags row. If a
        cell in an Address Editor is still being edited, the editor says so, and this returns
        None and writes nothing.
        """
        if self._data is None or not self._data.commit_open_cell_editors():
            return None
        synced = self._get_store().save_all_changes()
        self._on_editor_synced(synced)
        return synced

    def _on_database_synced(self, _addr_keys: set[int]) -> None:
        """Tell CLICK to redraw the nicknames that a Sync wrote into its database (issue #36).

        Every Sync goes through ``AddressStore.save_all_changes``, which calls this. That
        covers the Address Editor's Sync and Sync and Close, and Yes to a save prompt.
        If the user turned Tools > Redraw Ladder in CLICK > Auto on Sync off,
        ``ConnectionController.after_sync`` redraws nothing.
        """
        if self._click is not None:
            self._connection.after_sync()

    def _on_store_changed(self, store: AddressStore, _addr_keys: set[int] | None) -> None:
        """Request a refresh when the first edit that is not synced appears in the store.

        Also request one when a Sync or a discard removes the last one.

        Review Changes stays enabled while the data holds unsynced edits
        (``WorkspaceController.review_changes_state``). Other edits request no refresh.
        """
        if store is not self._get_store():
            return
        has_edits = store.has_unsaved_changes()
        if has_edits != self._store_had_edits:
            self._store_had_edits = has_edits
            self._request_ui_refresh()

    def _on_activate(self, event: tk.Event) -> None:
        """Request a refresh when the main window becomes the active window."""
        if event.widget is self.root:
            self._main_window_active = True
            self._request_ui_refresh()

    def _on_deactivate(self, event: tk.Event) -> None:
        """Record that the main window is no longer the active window.

        The connection watch then stops looking at src/plc on disk until the main window is
        active again (``ConnectionController._monitor_task``).
        """
        if event.widget is self.root:
            self._main_window_active = False

    def _on_dataview_saved(self, paths: list[Path]) -> None:
        """Make CLICK count its project as changed after a Data View save into its folder.

        The data session calls this once for each save command in the Data View Editor,
        with the files that the command wrote. ``ConnectionController.after_dataview_save``
        acts only on a file in the connected window's DataView folder.
        """
        self._connection.after_dataview_save(paths)

    def _open_address_editor(
        self, initial_filter: str | None = None, *, close_after_sync: bool = False
    ):
        """Open the Address Editor window.

        Multiple windows can be opened and they will share the same data.
        Changes made in one window are automatically reflected in others.

        Args:
            initial_filter: If given (e.g. "changed"), the new window's first tab
                is switched to that row filter once its data has loaded.
            close_after_sync: The window is opened to Sync edits staged elsewhere;
                its Sync button reads "Sync and Close".
        """
        # Check for a native or fallback database backend
        if self._data is None and not self.nickname_manager.has_database_backend():
            self._show_odbc_warning()
            return

        data = self._data
        if data is None:
            self._report_no_data()
            return

        try:
            from .views.address_editor.window import AddressEditorWindow

            window = AddressEditorWindow(
                self.root,
                session=data,
                get_click_filename=self._click_filename,
                get_analysis_service=lambda: self._session.analysis if self._session else None,
                on_synced=self._on_editor_synced,
                get_synced_pending=lambda: self._session.synced_pending if self._session else 0,
                close_after_sync=close_after_sync,
            )
            if initial_filter:
                window.apply_row_filter(initial_filter)

        except Exception as e:
            import traceback

            traceback.print_exc()
            self._update_status(f"Could not open the Address Editor: {e}", "error")

    def _repair_system_nicknames(self) -> None:
        """Stage documented system nickname fixes for review and Sync."""

        store = self._get_store()
        if store is None:
            self._report_no_data()
            return

        from .services.system_nickname_service import stage_system_nickname_repairs

        repairs = stage_system_nickname_repairs(store)
        if not repairs:
            self._update_status("No system nickname needs a known repair", "connected")
            return

        self._open_address_editor("changed")
        staged = (
            "1 system nickname repair. Review it"
            if len(repairs) == 1
            else f"{len(repairs)} system nickname repairs. Review them"
        )
        self._update_status(
            f"Staged {staged} in the Address Editor, then Sync.",
            "connected",
        )

    def _refresh_upgrade_entry(self) -> None:
        """Enable Upgrade Project while a comment holds an old annotation form.

        Runs as the Repairs menu opens, so it sees the comments as they are now.
        """
        from .services.comment_upgrade_service import find_comment_upgrades

        store = self._get_store()
        needed = store is not None and bool(find_comment_upgrades(store))
        self.repairs_menu.entryconfigure(
            self._repairs_upgrade_project_index,
            state=tk.NORMAL if needed else tk.DISABLED,
        )

    def _upgrade_project(self) -> None:
        """Stage pyrung's rewrites of old annotation forms for review and Sync."""
        store = self._get_store()
        if store is None:
            self._report_no_data()
            return

        from .services.comment_upgrade_service import stage_comment_upgrades

        upgrades = stage_comment_upgrades(store)
        staged = sum(1 for upgrade in upgrades if upgrade.staged)
        problems = [
            f"{upgrade.display_address}: {upgrade.problem}"
            for upgrade in upgrades
            if upgrade.problem
        ]
        flag_warnings = [
            f"{upgrade.display_address}: {upgrade.warning}"
            for upgrade in upgrades
            if upgrade.staged and upgrade.warning
        ]
        if staged:
            self._open_address_editor("changed")
        sections = []
        if problems:
            sections.append(
                "Upgrade Project left these comments unchanged, because pyrung would still "
                "refuse them. Edit them in the Address Editor.\n\n" + "\n".join(problems)
            )
        if flag_warnings:
            sections.append(
                "Upgrade Project staged these comments with a flag that pyrung does not "
                "know.\n\n" + "\n".join(flag_warnings)
            )
        if sections:
            messagebox.showwarning("Upgrade Project", "\n\n".join(sections), parent=self.root)
        if not staged:
            if problems:
                self._update_status("No comment upgrade staged", "error")
            else:
                self._update_status("Every annotation is already in the current form", "connected")
            return
        what = (
            "1 comment upgrade. Review it"
            if staged == 1
            else f"{staged} comment upgrades. Review them"
        )
        self._update_status(
            f"Staged {what} in the Address Editor, then Sync.",
            "connected",
        )

    def _run_program_checks(self):
        """Validate the current connection for an initial report or an in-window rerun."""
        analysis = self._session.analysis if self._session else None
        if analysis is None or not analysis.is_available:
            from .services.analysis_service import AnalysisStatus

            failed = analysis is not None and analysis.status is AnalysisStatus.FAILED
            show = messagebox.showerror if failed else messagebox.showinfo
            show(
                "Check Program",
                f"Check Program needs the workspace.\n\n{no_workspace_reason(self._session)}",
                parent=self.root,
            )
            return

        try:
            run = analysis.run_validation()
        except Exception as exc:
            messagebox.showerror(
                "Check Program",
                f"Could not run the checks: {exc}",
                parent=self.root,
            )
            return
        self._report_dropped_checks()

        # clicknick-cli groups the findings the same way, with pyrung's grouped().
        report = run.report if run is not None else None
        grouped = report.grouped() if report is not None else {}

        from .services.program_check import check_stop_notes
        from .views.analysis_report_window import AnalysisReportData

        return AnalysisReportData(
            grouped_findings=grouped,
            project_name=self._click.filename if self._click else "",
            checked_rules=report.checked_rules if report is not None else frozenset(),
            stop_notes=tuple(check_stop_notes(run.stops if run is not None else ())),
        )

    def _choose_program_checks(self, parent, on_saved) -> None:
        from .views.check_selection_window import CheckSelectionWindow

        analysis = self._session.analysis if self._session else None
        selection = analysis.check_selection if analysis is not None else None
        if selection is None:
            messagebox.showinfo(
                "Choose Checks",
                f"Choose Checks needs the workspace.\n\n{no_workspace_reason(self._session)}",
                parent=parent,
            )
            return
        try:
            CheckSelectionWindow(parent, selection, on_saved)
        except (OSError, ValueError) as exc:
            messagebox.showerror(
                "Choose Checks", f"Could not open Choose Checks: {exc}", parent=parent
            )
        self._report_dropped_checks(parent)

    def _analyze_program(self) -> None:
        """Run program validation and show a report that you can refresh in place."""
        from .views.analysis_report_window import AnalysisReportWindow

        data = self._run_program_checks()
        if data is not None:
            AnalysisReportWindow(
                self.root,
                data,
                rerun=self._run_program_checks,
                choose_checks=self._choose_program_checks,
            )

    def _details_value(self, parent, label: str, variable: tk.StringVar) -> None:
        ttk.Label(parent, text=label, style="Heading.TLabel").pack(anchor=tk.W, pady=(4, 0))
        ttk.Label(
            parent,
            textvariable=variable,
            wraplength=440,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, fill=tk.X)

    def _create_action_section(self, parent) -> None:
        """Create the primary Edit, Test, and Workspace action groups."""
        actions = ttk.Frame(parent)
        for column in range(3):
            actions.columnconfigure(column, weight=1, uniform="main-actions")

        edit = ttk.LabelFrame(actions, padding=10)
        edit_header = ttk.Frame(edit)
        ttk.Label(edit_header, text="Edit", style="Heading.TLabel").pack(side=tk.LEFT)
        edit_header_spacer = ttk.Frame(edit_header, width=1, height=1)
        edit_header_spacer.pack(side=tk.LEFT)
        edit.configure(labelwidget=edit_header)
        ttk.Button(
            edit,
            text="Address Editor",
            image=self._action_icons.get("address_editor"),
            compound=tk.LEFT,
            command=self._open_address_editor,
        ).pack(fill=tk.X, pady=(0, 8))
        ttk.Button(
            edit,
            text="Data View Editor",
            image=self._action_icons.get("data_view"),
            compound=tk.LEFT,
            command=self._open_dataview_editor,
        ).pack(fill=tk.X)

        test = ttk.LabelFrame(actions, padding=10)
        # Like Workspace: the legend carries the state, with its control beside it.
        # The simulation runs headless until you stop it here or the project closes.
        # Closing the Simulator leaves it running.
        test_header = ttk.Frame(test)
        ttk.Label(test_header, textvariable=self.test_group_title_var, style="Heading.TLabel").pack(
            side=tk.LEFT
        )
        test_header_spacer = ttk.Frame(test_header, width=1, height=1)
        test_header_spacer.pack(side=tk.LEFT)
        # Flat, like Workspace's Options, so the legends stay the same height.
        simulation_button = ttk.Button(
            test_header,
            textvariable=self.simulation_action_var,
            style="Toolbutton",
            cursor="hand2",
            command=self._toggle_simulation,
        )
        simulation_button.pack(side=tk.LEFT, padx=(8, 0))
        bind_tooltip(
            simulation_button,
            "Start or stop the simulated PLC. It keeps running after the\n"
            "Simulator closes, so the Data View Editor or an HMI can stay connected.",
        )
        test.configure(labelwidget=test_header)
        ttk.Button(
            test,
            text="Check Program",
            image=self._action_icons.get("check_program"),
            compound=tk.LEFT,
            command=self._analyze_program,
        ).pack(fill=tk.X, pady=(0, 8))
        # Simulate opens the Simulator window and starts the simulation, as Tools > Simulate...
        # does. The Start/Stop button in this group's header starts the simulation without the
        # window. The Console is a pane inside the Simulator window.
        ttk.Button(
            test,
            text="Simulate",
            image=self._action_icons.get("console"),
            compound=tk.LEFT,
            command=self._open_simulator,
        ).pack(fill=tk.X)

        workspace = ttk.LabelFrame(actions, padding=10)
        workspace_header = ttk.Frame(workspace)
        # The title carries the state, such as "Workspace - 6 changed rungs". A frame cuts
        # off its legend at its own width, so where the state does not fit, the title is
        # only "Workspace" and the Options button stays whole.
        workspace_title = ttk.Label(workspace_header, style="Heading.TLabel")
        workspace_title.pack(side=tk.LEFT)
        workspace_options_button = ttk.Menubutton(workspace_header, text="Options")
        workspace_options_menu = tk.Menu(workspace_options_button, tearoff=0)
        self._workspace.populate_options_menu(workspace_options_menu)
        workspace_options_button.configure(menu=workspace_options_menu)
        workspace_options_button.pack(side=tk.LEFT, padx=(8, 0))
        workspace.configure(labelwidget=workspace_header)

        def fit_legend(*_args: object) -> None:
            self._fit_legend(
                workspace_title, workspace_options_button, self.workspace_group_title_var.get()
            )

        workspace.bind("<Configure>", fit_legend, add="+")
        self.workspace_group_title_var.trace_add("write", fit_legend)
        fit_legend()

        # Give all three legends the same theme-derived height.  The invisible
        # spacers make Edit/Test use the Workspace menubutton's height while
        # leaving their visible labels centered on the same baseline.
        workspace_options_button.update_idletasks()
        header_height = workspace_options_button.winfo_reqheight()
        edit_header_spacer.configure(height=header_height)
        test_header_spacer.configure(height=header_height)
        review_button = ttk.Button(
            workspace,
            text="Review Changes",
            image=self._action_icons.get("review_changes"),
            compound=tk.LEFT,
            command=self._workspace.review_changes,
            state=tk.DISABLED,
        )
        review_button.pack(fill=tk.X, pady=(0, 8))
        self._workspace.add_review_button(review_button)
        ttk.Button(
            workspace,
            text="Reload from CLICK",
            image=self._action_icons.get("reload_from_click"),
            compound=tk.LEFT,
            command=self._workspace.reload_from_click,
        ).pack(fill=tk.X)
        # The folder of the workspace that the project uses. The label shows only while
        # the project has one.
        folder_note = ttk.Label(
            workspace,
            textvariable=self.workspace_folder_var,
            wraplength=220,
            justify=tk.LEFT,
        )

        def show_folder_note(*_args: object) -> None:
            if self.workspace_folder_var.get():
                folder_note.pack(fill=tk.X, pady=(8, 0))
            else:
                folder_note.pack_forget()

        self.workspace_folder_var.trace_add("write", show_folder_note)
        show_folder_note()
        # Why the project has no workspace of its own, such as a folder that holds other
        # files. The label shows only while there is a reason.
        pairing_note = ttk.Label(
            workspace,
            textvariable=self.mirror_detail_var,
            style="Error.TLabel",
            wraplength=220,
            justify=tk.LEFT,
        )

        def show_pairing_note(*_args: object) -> None:
            if self.mirror_detail_var.get():
                pairing_note.pack(fill=tk.X, pady=(8, 0))
            else:
                pairing_note.pack_forget()

        self.mirror_detail_var.trace_add("write", show_pairing_note)

        def wrap_notes(event: tk.Event) -> None:
            for note in (folder_note, pairing_note):
                note.configure(wraplength=max(event.width - 24, 100))

        workspace.bind("<Configure>", wrap_notes, add="+")
        show_pairing_note()

        edit.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        test.grid(row=0, column=1, sticky="nsew", padx=5)
        workspace.grid(row=0, column=2, sticky="nsew", padx=(5, 0))
        actions.pack(fill=tk.BOTH, expand=True)

    @staticmethod
    def _fit_legend(title: ttk.Label, button: tk.Widget, whole: str) -> None:
        """Show *whole* in the Workspace group's legend if it fits beside *button*.

        Otherwise show only "Workspace". The legend starts a little in from the group's left
        edge, and keeps as much room at the right.
        """
        header = title.master
        room = header.master.winfo_width() - 2 * max(header.winfo_x(), 0)
        needed = (
            font.Font(font=ttk.Style().lookup("Heading.TLabel", "font")).measure(whole)
            + 8
            + button.winfo_reqwidth()
        )
        title.configure(text=whole if room <= 1 or needed <= room else "Workspace")

    def _close_project_info_window(self) -> None:
        window = self._project_info_window
        self._project_info_window = None
        if window is not None:
            window.destroy()

    def _create_project_info_contents(self, parent) -> None:
        """Create the read-only CLICK project and Workspace summary."""
        project = ttk.LabelFrame(parent, text="CLICK Project", padding=8)
        self._details_value(project, "Project", self.project_name_var)
        self._details_value(project, "PLC name", self.plc_name_var)
        self._details_value(
            project,
            "Workspace file",
            self.workspace_config_path_var,
        )
        project.pack(fill=tk.X, pady=(0, 10))

        mirror = ttk.LabelFrame(parent, text="Workspace", padding=8)
        self._details_value(mirror, "Workspace status", self.workspace_status_var)
        ttk.Label(
            mirror,
            textvariable=self.workspace_detail_var,
            style="Error.TLabel",
            wraplength=440,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, fill=tk.X)
        self._details_value(mirror, "Workspace type", self.mirror_status_var)
        self._details_value(mirror, "Workspace folder", self.mirror_path_var)
        mirror_detail_label = ttk.Label(
            mirror,
            textvariable=self.mirror_detail_var,
            style="Error.TLabel",
            wraplength=440,
            justify=tk.LEFT,
        )
        mirror_detail_label.pack(anchor=tk.W, fill=tk.X)
        self._details_value(mirror, "Last regenerated", self.last_regenerated_var)
        self._details_value(mirror, "Last backup", self.last_backup_var)
        mirror.pack(fill=tk.X, pady=(0, 10))

        ttk.Button(parent, text="Close", command=self._close_project_info_window).pack(anchor=tk.E)

    def _open_project_info_window(self) -> None:
        """Open or focus the current CLICK project's information window."""
        if self._project_info_window is not None:
            try:
                self._project_info_window.lift()
                self._project_info_window.focus_force()
                return
            except tk.TclError:
                self._project_info_window = None

        window = tk.Toplevel(self.root)
        window.title("About CLICK Project")
        window.transient(self.root)
        window.minsize(520, 0)
        window.protocol("WM_DELETE_WINDOW", self._close_project_info_window)
        contents = ttk.Frame(window, padding=12)
        self._create_project_info_contents(contents)
        contents.pack(fill=tk.BOTH, expand=True)
        self._project_info_window = window
        self._request_ui_refresh()

    def _create_about_dialog(self):
        """Create and show the About dialog."""
        AboutDialog(self.root, get_version(), db_path=self._live_mdb_path())

    def _live_open_address_editor(self, initial_filter: str = "changed") -> None:
        """Open or focus the Address Editor filtered to *initial_filter*.

        Callback for ``clicknick-cli tag apply``. Reuses an already-open editor
        (they all share one store) rather than stacking new windows on repeat
        applies. Runs on the Tk main thread (the live server marshals it there).
        """
        if self._data is not None:
            from .views.address_editor.window import AddressEditorWindow

            for win in self._data.editors:
                if isinstance(win, AddressEditorWindow) and win.winfo_exists():
                    win.apply_row_filter(initial_filter)
                    return
        self._open_address_editor(initial_filter=initial_filter)

    def _database_store(self, command: str) -> AddressStore | None:
        """Return the store of the connected CLICK window's database, for *command*.

        If no database is loaded, show why in the status line and return None. *command* is
        the menu entry's name.
        """
        data = self._data
        if data is not None and data.store.is_database:
            return data.store
        session = self._session
        if (
            data is not None
            and session is not None
            and not session.reading_database
            and not database_access_off()
        ):
            self._update_status(
                f"⚠ {command} needs CLICK's database, and the nicknames loaded come from a "
                "CSV file. Select the window in the CLICK Windows list to load the database",
                "error",
            )
        else:
            self._report_no_project_session()
        return None

    def _verify_mdb_and_cdv(self):
        """Check the addresses in CLICK's database and the entries in its .cdv files."""
        store = self._database_store("Verify MDB & CDV")
        if store is None or self._click is None:
            return

        from tkinter import messagebox, scrolledtext

        from .data.cdv_file import click_dataview_folder
        from .utils.verification import run_verification

        result = run_verification(store, click_dataview_folder(self._click.hwnd))

        if result.passed:
            messagebox.showinfo(
                "Verification Complete",
                f"All checks passed!\n\n"
                f"MDB addresses verified: {result.total_addresses}\n"
                f"CDV files verified: {result.cdv_files_checked}",
                parent=self.root,
            )
        else:
            # Create a dialog with scrollable text
            dialog = tk.Toplevel(self.root)
            dialog.title("Verification Results")
            dialog.geometry("700x500")
            dialog.transient(self.root)

            summary = (
                f"Found {result.total_issues} issue(s)\n"
                f"MDB issues: {len(result.mdb_issues)} (of {result.total_addresses} addresses)\n"
                f"CDV issues: {len(result.cdv_issues)} (in {result.cdv_files_checked} files)"
            )
            ttk.Label(dialog, text=summary, padding=10).pack(fill=tk.X)

            ttk.Button(dialog, text="Close", command=dialog.destroy).pack(
                side=tk.BOTTOM, pady=(0, 10)
            )

            text_area = scrolledtext.ScrolledText(dialog, wrap=tk.WORD, width=80, height=20)
            text_area.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
            text_area.insert(tk.END, "\n".join(result.all_issues))
            text_area.config(state=tk.DISABLED)

            dialog.grab_set()
            dialog.focus_set()

    def _clean_mdb(self):
        """Clean MDB database by removing empty, unused rows.

        Loads rows directly from MDB (no placeholders) and deletes any rows where
        needs_full_delete is True (no content, not used).
        """
        store = self._database_store("Clean MDB")
        if store is None:
            return

        from tkinter import messagebox

        from .data.data_source import MdbDataSource

        mdb_path = store._data_source.file_path

        # Create a fresh MdbDataSource to load directly from MDB
        try:
            fresh_source = MdbDataSource(db_path=mdb_path)
            all_rows = fresh_source.load_all_addresses()
        except Exception as e:
            self._update_status(f"⚠ Could not read CLICK's database: {e}", "error")
            return

        # Find rows that need deletion (no content, not used)
        rows_to_delete = [row for row in all_rows.values() if row.needs_full_delete(is_dirty=True)]

        if not rows_to_delete:
            messagebox.showinfo(
                "Clean MDB",
                "No empty, unused rows found to clean.",
                parent=self.root,
            )
            return

        # Confirm with user
        if not messagebox.askyesno(
            "Clean MDB",
            f"Found {len(rows_to_delete)} empty, unused rows to delete.\n\n"
            "These are rows in the database that have no nickname, no comment, "
            "default initial value, default retentive, and are not used by the PLC program.\n\n"
            "Proceed with deletion?",
            parent=self.root,
        ):
            return

        # Delete the rows
        try:
            # Every row is deleted, so no field is changed.
            deleted_count = fresh_source.save_changes(rows_to_delete, {})
            noun = "row" if deleted_count == 1 else "rows"
            messagebox.showinfo(
                "Clean MDB",
                f"Deleted {deleted_count} {noun} from CLICK's database.",
                parent=self.root,
            )
        except Exception as e:
            self._update_status(f"⚠ Could not delete the rows from CLICK's database: {e}", "error")

    def _export_pyrung_project(self):
        """Copy the connected project's ready workspace."""
        from .services.analysis_service import AnalysisStatus

        analysis = self._session.analysis if self._session else None
        if analysis is None:
            messagebox.showinfo(
                "Export Workspace",
                f"There is no workspace to export.\n\n{no_workspace_reason(self._session)}",
                parent=self.root,
            )
            return
        if analysis.status is AnalysisStatus.BUILDING:
            messagebox.showinfo(
                "Export Workspace",
                "The workspace is still being prepared. Try again in a moment.",
                parent=self.root,
            )
            return
        build_error = self._workspace.earlier_save_build_error()
        if build_error is not None:
            messagebox.showerror(
                "Export Workspace",
                "Could not build the workspace from CLICK's last save. There is no current "
                "workspace to export.\n\n" + build_error,
                parent=self.root,
            )
            return
        if analysis.project_dir is None:
            messagebox.showinfo(
                "Export Workspace",
                "Save the project in CLICK, then try again.",
                parent=self.root,
            )
            return

        output = filedialog.askdirectory(
            title="Export Workspace — choose a parent folder",
            parent=self.root,
            mustexist=False,
        )
        if not output:
            return

        destination = Path(output) / "pyrung_project"
        try:
            file_count = analysis.export_project(destination)
        except Exception as exc:
            messagebox.showerror(
                "Export Workspace",
                f"Could not export the workspace to {destination}: {exc}",
                parent=self.root,
            )
            return

        self._update_status(
            f"Exported workspace ({file_count} files) to {destination}",
            "connected",
        )

    def _export_stripped_project(self):
        """Write a copy of the connected project to share, without its names and comments."""
        title = "Export Stripped Project"
        session = self._session
        if session is None or not session.has_database:
            messagebox.showinfo(
                title,
                f"There is no project to export.\n\n{no_database_reason(session)}.",
                parent=self.root,
            )
            return
        output = filedialog.askdirectory(
            title=f"{title} — choose a parent folder",
            parent=self.root,
            mustexist=True,
        )
        if not output:
            return
        if self._session is not session:
            # Tk follows a project change while the folder dialog is open
            messagebox.showinfo(
                title,
                "The connected CLICK project changed while you chose the folder, so nothing "
                "was exported. Choose Export Stripped Project again.",
                parent=self.root,
            )
            return

        destination = Path(output) / "stripped_project"
        self._update_status("Exporting the stripped project…", "connected")
        self.root.update_idletasks()
        try:
            result = session.export_stripped_project(destination)
        except Exception as exc:
            self._update_status("⚠ Could not export the stripped project", "error")
            show_message(
                self.root,
                title,
                f"Could not export the stripped project to {destination}.",
                str(exc),
                kind="error",
            )
            return
        self._update_status(
            f"Exported stripped project ({result.file_count} files) to {destination}",
            "connected",
        )
        summary = f"Exported to {destination}."
        if headline := result.headline():
            summary += f"\n\n{headline}"
        kind = "info" if result.exact else "warning"
        show_message(self.root, title, summary, result.details(), kind=kind)

    def _load_ladder_csv(self):
        """Load a single ladder CSV file onto the clipboard, for the connected CLICK window."""
        click = self._click
        if click is None:
            # What is copied depends on the CLICK it goes into, and its version
            messagebox.showinfo(
                "Load Ladder CSV",
                "Not connected to CLICK. Connect to the CLICK window to paste into, "
                "then load the CSV again.",
                parent=self.root,
            )
            return
        csv_file = filedialog.askopenfilename(
            title="Load Ladder CSV to Clipboard",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            parent=self.root,
        )
        if not csv_file:
            return

        from .ladder.clipboard import copy_to_clipboard, is_click_v4
        from .ladder.program import prepare_csv_load

        csv_path = Path(csv_file)
        mdb_path = self._live_mdb_path()

        try:
            click_v4 = is_click_v4(click.hwnd)
            result = prepare_csv_load(csv_path, click_v4=click_v4, mdb_path=mdb_path)
        except (ValueError, RuntimeError) as exc:
            messagebox.showerror(
                "Load Ladder CSV",
                f"Could not copy {csv_path.name}: {exc}",
                parent=self.root,
            )
            return

        try:
            copy_to_clipboard(result.payload, owner_hwnd=click.hwnd)
        except RuntimeError as exc:
            messagebox.showerror(
                "Load Ladder CSV",
                str(exc),
                parent=self.root,
            )
            return

        rungs = f"{result.rung_count} rung{'s' if result.rung_count != 1 else ''}"
        self._update_status(
            f"Copied {rungs} from {csv_path.name} to clipboard",
            "connected",
        )

    def _save_clipboard_csv(self):
        """Save Click clipboard data to a CSV file."""
        csv_file = filedialog.asksaveasfilename(
            title="Save Clipboard to CSV",
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            parent=self.root,
        )
        if not csv_file:
            return

        from pathlib import Path

        from .ladder.clipboard import read_from_clipboard
        from .ladder.program import decode_to_csv

        try:
            data = read_from_clipboard()
        except RuntimeError as exc:
            messagebox.showerror(
                "Save Clipboard to CSV",
                str(exc),
                parent=self.root,
            )
            return

        csv_path = Path(csv_file)
        try:
            decode_to_csv(data, csv_path)
        except Exception as exc:
            messagebox.showerror(
                "Save Clipboard to CSV",
                f"Could not decode clipboard data:\n\n{exc}",
                parent=self.root,
            )
            return

        self._update_status(
            f"Saved clipboard to {csv_path.name}",
            "connected",
        )

    def _close_workspace_reviews(self) -> None:
        """Close the Review Changes windows offering the workspace's edits."""
        for window in self._review_changes_windows.values():
            if window.winfo_exists() and window.shows_workspace_proposal:
                window.destroy()

    def _workspace_review_open(self) -> bool:
        """Return True while a Review Changes window offers the workspace's edits."""
        return any(
            window.winfo_exists() and window.shows_workspace_proposal
            for window in self._review_changes_windows.values()
        )

    def _show_review_changes(
        self,
        folder: Path,
        source_dir: Path | None = None,
        program: str | None = None,
        rungs: list[int] | None = None,
        create: bool = True,
        *,
        source: ProposalSource | None = None,
        refresh_source: Callable[[], None] | None = None,
    ) -> None:
        """Show *folder* in Review Changes. There is one window per folder.

        Showing a folder again reloads its window. Review Changes (``rung apply``) passes the
        workspace source that the folder was exported from. It may also name a program to
        start on and the rungs of that program to paste. With *create* off, this only brings
        up to date a window that already shows the folder. *source* says where the folder
        comes from. If you do not give it, the source is the workspace or the folder itself.
        *refresh_source* copies the folder again from that source.
        """
        from .views.review_changes_window import ProposalSource, ReviewChangesWindow

        if source is None:
            source = ProposalSource.of(folder, source_dir)
        self._review_changes_windows = {
            path: window
            for path, window in self._review_changes_windows.items()
            if window.winfo_exists()
        }
        select = (program, rungs) if program else None
        key = folder.resolve()
        window = self._review_changes_windows.get(key)
        if window is not None:
            window.reload(
                source, source_dir=source_dir, refresh_source=refresh_source, select=select
            )
        elif create:
            window = self._review_changes_windows[key] = ReviewChangesWindow(
                self.root,
                folder,
                get_mdb_path=self._live_mdb_path,
                get_click_hwnd=lambda: self._click.hwnd if self._click else None,
                get_saved_program=lambda: (
                    self._session.saved_program() if self._session else SavedProgram()
                ),
                get_project_store=lambda: self._get_store() if self.using_database else None,
                open_staged_nicknames=lambda: self._open_address_editor(
                    "changed", close_after_sync=True
                ),
                source=source,
                source_dir=source_dir,
                refresh_source=refresh_source,
                select=select,
                on_pasted=lambda message: self._update_status(message, "connected"),
                restore_edits=lambda parent: self._workspace.restore_edits(parent),
                sync_edits=self._sync_edits,
            )
        if window is not None and create:
            window.after_idle(window.show)

    def _compare_with_folder(self):
        """Compare CLICK's program with a folder of ladder CSVs, in Review Changes."""
        folder = filedialog.askdirectory(
            title="Compare with — choose a folder of ladder CSVs",
            parent=self.root,
        )
        if folder:
            self._show_review_changes(Path(folder))

    def _compare_with_click_window(self, hwnd: int, filename: str) -> None:
        """Compare CLICK's program with what another CLICK window last saved.

        ClickNick copies that window's save and nicknames to a ClickNick folder. Review
        Changes shows the folder as a copy of another PLC. Refresh copies them again, as
        long as that window still has the same project open.
        """
        from .services.click_snapshot import snapshot_click_program, snapshot_dir
        from .utils.click_temp import click_temp_dir
        from .views.review_changes_window import ProposalSource

        open_now = {
            instance.hwnd: instance.filename for instance in self.detector.get_click_instances()
        }
        if open_now.get(hwnd) != filename:
            messagebox.showerror(
                "Compare with",
                f"The CLICK window that had {filename} open is closed, or has another project "
                "open now. Choose a window under Ladder > Compare with > Other CLICK window.",
                parent=self.root,
            )
            return
        project = filename.removesuffix(".ckp")
        dest = snapshot_dir(hwnd)
        self._update_status(f"Reading {filename}'s program…", "status")
        self.root.configure(cursor="watch")
        self.root.update_idletasks()
        try:
            note = snapshot_click_program(click_temp_dir(hwnd), dest)
        except FileNotFoundError:
            messagebox.showerror(
                "Compare with",
                f"{filename} has no saved program to compare with. Save it in CLICK first.",
                parent=self.root,
            )
            return
        except (OSError, ValueError) as exc:  # A save or copy ClickNick cannot read or replace
            messagebox.showerror(
                "Compare with", f"Could not read {filename}'s program: {exc}", parent=self.root
            )
            return
        finally:
            self.root.configure(cursor="")
        self._update_status(
            f"Compared with {filename}" + (f"; {note}" if note else ""),
            "error" if note else "connected",
        )
        self._show_review_changes(
            dest,
            source=ProposalSource.other_click(project),
            refresh_source=lambda: self._compare_with_click_window(hwnd, filename),
        )

    def _fill_other_click_menu(self, menu: tk.Menu) -> None:
        """List the CLICK windows other than the connected one, so you can compare with them."""
        menu.delete(0, tk.END)
        connected = self._click.hwnd if self._click else None
        others = [
            instance
            for instance in self.detector.get_click_instances()
            if instance.hwnd != connected
        ]
        if not others:
            menu.add_command(label="(no other CLICK window open)", state=tk.DISABLED)
        for instance in others:
            menu.add_command(
                label=instance.filename,
                command=lambda instance=instance: self._compare_with_click_window(
                    instance.hwnd, instance.filename
                ),
            )

    def _create_menu_bar(self):
        """Create the application menu bar."""
        menubar = tk.Menu(self.root)
        self.root.config(menu=menubar)

        # File menu
        file_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="File", menu=file_menu)
        file_menu.add_command(label="Load Nicknames from CSV...", command=self.browse_and_load_csv)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self.on_closing)

        # Tools menu
        tools_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Tools", menu=tools_menu)
        tools_menu.add_command(label="Address Editor...", command=self._open_address_editor)
        tools_menu.add_command(label="Data View Editor...", command=self._open_dataview_editor)
        tools_menu.add_command(label="Check Program", command=self._analyze_program)
        tools_menu.add_command(label="Simulate...", command=self._open_simulator)
        tools_menu.add_separator()
        redraw_menu = tk.Menu(tools_menu, tearoff=0)
        tools_menu.add_cascade(label=REDRAW_MENU, menu=redraw_menu)
        redraw_menu.add_command(
            label=REDRAW_NOW,
            command=lambda: self._connection.redraw_nicknames(after_sync=False),
            state=tk.DISABLED,  # _refresh_ui enables it while a CLICK window is connected
        )
        self.redraw_menu = redraw_menu
        self._redraw_now_index = redraw_menu.index(tk.END)
        redraw_menu.add_checkbutton(label=REDRAW_ON_SYNC, variable=self.settings.redraw_on_sync_var)
        self.tools_menu = tools_menu
        repairs_menu = tk.Menu(tools_menu, tearoff=0, postcommand=self._refresh_upgrade_entry)
        tools_menu.add_cascade(label="Repairs", menu=repairs_menu)
        repairs_menu.add_command(
            label="System Nicknames",
            command=self._repair_system_nicknames,
            state=tk.DISABLED,
        )
        repairs_menu.add_command(
            label="Upgrade Project",
            command=self._upgrade_project,
            state=tk.DISABLED,
        )
        self.repairs_menu = repairs_menu
        self._repairs_system_nicknames_index = 0
        self._repairs_upgrade_project_index = 1
        repairs_menu.add_separator()
        repairs_menu.add_command(label="Verify MDB & CDV...", command=self._verify_mdb_and_cdv)
        repairs_menu.add_command(label="Clean MDB...", command=self._clean_mdb)

        # Workspace menu. Main-screen placement arrives in the focused UI
        # refresh; these commands own the stable behavior in the meantime.
        workspace_menu = tk.Menu(menubar, tearoff=0, postcommand=self._workspace.refresh_review_now)
        menubar.add_cascade(label="Workspace", menu=workspace_menu)
        self._workspace.add_review_entry(workspace_menu)
        workspace_menu.add_command(
            label="Reload from CLICK...", command=self._workspace.reload_from_click
        )
        workspace_menu.add_separator()
        self._workspace.add_open_entry(workspace_menu)
        workspace_menu.add_command(label="Export Workspace...", command=self._export_pyrung_project)
        workspace_menu.add_separator()
        workspace_menu.add_command(
            label="View/Setup Workspace...",
            command=self._workspace.open_setup_window,
        )

        # Ladder menu
        ladder_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Ladder", menu=ladder_menu)
        ladder_menu.add_command(
            label="Load Ladder CSV to Clipboard...", command=self._load_ladder_csv
        )
        compare_menu = tk.Menu(ladder_menu, tearoff=0)
        ladder_menu.add_cascade(label="Compare with", menu=compare_menu)
        compare_menu.add_command(label="Folder...", command=self._compare_with_folder)
        other_click_menu = tk.Menu(compare_menu, tearoff=0)
        other_click_menu.configure(
            postcommand=lambda: self._fill_other_click_menu(other_click_menu)
        )
        compare_menu.add_cascade(label="Other CLICK window", menu=other_click_menu)
        ladder_menu.add_separator()
        ladder_menu.add_command(label="Save Clipboard to CSV...", command=self._save_clipboard_csv)

        # Help menu
        help_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Help", menu=help_menu)
        help_menu.add_command(
            label="About CLICK Project...",
            command=self._open_project_info_window,
        )
        help_menu.add_command(label="About ClickNick...", command=self._create_about_dialog)
        help_menu.add_separator()
        help_menu.add_command(
            label="GitHub Repository",
            command=lambda: self.open_url("https://github.com/ssweber/clicknick"),
        )
        help_menu.add_command(
            label="Export Stripped Project...", command=self._export_stripped_project
        )
        help_menu.add_command(
            label="Report Issue",
            command=lambda: self.open_url("https://github.com/ssweber/clicknick/issues"),
        )
        help_menu.add_separator()
        help_menu.add_command(label="Open Settings Folder", command=self._open_settings_folder)

    def _create_widgets(self):
        """Create all UI widgets."""
        self._create_menu_bar()

        self._create_status_bar()
        main_frame = ttk.Frame(self.root, padding="15")
        primary = ttk.Frame(main_frame)
        primary.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self._create_click_instances_section(primary)
        self._create_options_section(primary)
        self._create_action_section(primary)

        main_frame.pack(fill=tk.BOTH, expand=True)
        self._request_ui_refresh()

    def _live_session_dir(self):
        """Directory the live server advertises its port file in.

        Co-locate with the connected CLICK instance (next to SC_.mdb) when a
        window is connected; otherwise a ClickNick-owned fallback. A connected
        CLICK window always has a temp folder, even without ODBC/CSV access.
        """
        from .live.session import fallback_dir
        from .utils.click_temp import click_temp_dir

        hwnd = self._click.hwnd if self._click else None
        if hwnd:
            click_dir = click_temp_dir(hwnd)
            if click_dir.is_dir():
                return click_dir
        return fallback_dir()

    def _record_staged_rungs(self, count: int) -> None:
        if self._session is not None:
            self._session.record_rung_stage(count)
        self._request_ui_refresh()

    def __init__(self):
        # Create main window
        self.root = tk.Tk()
        self.root.title("ClickNick App")

        # Define your base font (family, size, weight)
        self._default_font = font.nametofont("TkDefaultFont")
        self._default_family = self._default_font.cget("family")
        self._default_size = self._default_font.cget("size")

        # Create a style object
        style = ttk.Style(self.root)

        # Set the default font for all ttk widgets
        style.configure(".", font=self._default_font)  # Applies to all widgets

        # Hide the window immediately
        self.root.withdraw()
        self._main_window_shown = False

        # Initialize settings first
        self.settings = AppSettings()

        # Pending idle refresh of the title and Workspace details (_request_ui_refresh)
        self._ui_refresh_id = None

        # The build worker and other threads post their results here, and the Tk thread
        # runs them. No thread but Tk's calls Tk.
        self._ui = UiInbox(self.root, APP_POST_PUMP_MS)

        # The message boxes that a build, a Sync or the connection opens wait here for each
        # other, so that only one shows at a time. src/clicknick/CONNECTION.md lists them.
        self._dialogs = DialogQueue()

        self.filter_strategies = {
            "none": NoneFilter(),
            "prefix": PrefixFilter(),
            "contains": ContainsFilter(),
            "containsplus": ContainsPlusFilter(),
        }

        # Initialize core components
        self.nickname_manager = NicknameManager(self.settings, self.filter_strategies)
        self.detector = ClickWindowDetector(CLICK_PLC_WINDOW_MAPPING, self)

        # Connection session: the connected CLICK window and everything scoped to
        # its project (analysis, ScrWatcher, simulation, Simulator). Made on
        # connect, replaced on a project change, closed when the window goes.
        self._session = None

        # The loaded address data (CSV or database) and the windows bound to it.
        self._data = None
        # Whether the loaded data held unsynced edits when _on_store_changed last looked
        self._store_had_edits = False
        # Whether the main window is the active window. _on_activate and _on_deactivate set it.
        self._main_window_active = True

        # Open Review Changes windows by the folder each shows
        self._review_changes_windows = {}

        # The Workspace group, its menu entries and Workspace setup
        self._workspace = WorkspaceController(self)

        # The CLICK window list, connecting, the connection watch and monitoring
        self._connection = ConnectionController(self)

        # Live editing server: lets `clicknick-cli` push edits into this
        # running instance. Holds getters (not snapshots) so it always targets
        # the current store and advertises in the current session directory,
        # both of which change on reconnect/project-switch.
        from .live import LiveServer

        self._live_server = LiveServer(
            self.root,
            self._get_store,
            self._live_session_dir,
            lambda: self._click.project_name if self._click else None,
            lambda: self._session.analysis if self._session else None,
            get_session=lambda: self._session,
            get_workspace_dir=self._workspace.source_dir,
            show_proposal=self._show_review_changes,
            get_mdb_path=self._live_mdb_path,
            get_synced_pending=lambda: self._session.synced_pending if self._session else 0,
            get_staged_rungs=lambda: self._session.staged_rungs if self._session else 0,
            record_staged_rungs=self._record_staged_rungs,
            get_pyrung_live_available=lambda: bool(
                self._session and self._session.simulation and self._session.simulation.is_ready
            ),
            open_editor=self._live_open_address_editor,
        )
        try:
            self._live_server.start()
        except Exception as exc:  # noqa: BLE001 - never block app startup
            print(f"The server for clicknick-cli did not start: {exc}")

        # Set the icon
        try:
            icon = PhotoImage(data=ICON_PNG_BASE64)
            self.root.iconphoto(True, icon)
            # Keep a reference to prevent garbage collection
            self.root._icon = icon
        except tk.TclError:
            pass  # Continue without icon if it fails

        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        # The user may come back from an editor that changed src/plc.
        self.root.bind("<Activate>", self._on_activate, add="+")
        self.root.bind("<Deactivate>", self._on_deactivate, add="+")

        # Setup variables
        self._setup_variables()

        # Setup UI styles
        self._setup_styles()

        # Tk images must be retained for as long as their buttons exist.
        self._action_icons = ActionIconCache(self.root)

        # Create UI components
        self._create_widgets()

    def _remove_stale_compare_copies(self, open_hwnds: set[int]) -> None:
        """Delete the copies (``_compare_with_click_window``) of CLICK windows not in
        *open_hwnds*. Keep a copy that an open Review Changes window shows."""
        from .services.click_snapshot import remove_stale_snapshots

        shown = [
            folder
            for folder, window in self._review_changes_windows.items()
            if window.winfo_exists()
        ]
        remove_stale_snapshots(open_hwnds, shown)

    @property
    def using_database(self) -> bool:
        """Return True when the loaded data is CLICK's project database (derived, never stored)."""
        return self._data is not None and self._data.store.is_database

    def _open_data(
        self, store: AddressStore, *, still_wanted: Callable[[], bool] | None = None
    ) -> bool:
        """Make *store* the current data, closing the previous data first.

        This offers to save unsaved edits, then closes the previous data's windows. If the
        user cancels, it returns False and leaves the previous data in place. It also
        returns False, without opening *store*, when *still_wanted* says after that prompt
        that the store is no longer wanted.
        """
        from .data_session import DataSession

        if self._data is not None:
            # A Yes can save the Data View Editor's files and then Sync. One redraw follows both.
            with self._connection.redraws_held():
                closed = self._data.close(self.root, prompt_save=True)
            if not closed:
                return False
            self._data = None
        if still_wanted is not None and not still_wanted():
            # The previous data closed: autocomplete must not keep offering it
            self.nickname_manager.set_store(None)
            return False
        store.start_file_monitoring(self.root)
        store.add_sync_listener(self._on_database_synced)
        self._store_had_edits = store.has_unsaved_changes()
        store.add_observer(self._on_store_changed)
        self._data = DataSession(store, on_dataview_saved=self._on_dataview_saved)
        self.nickname_manager.set_store(store)
        return True

    def _close_data(self, *, prompt_save: bool) -> bool:
        """Close the current data and its windows. Return False if the user cancels."""
        if self._data is not None:
            if prompt_save:
                # A Yes can save the Data View Editor's files and then Sync. One redraw
                # follows both, before ClickNick closes or connects to another window.
                with self._connection.redraws_held():
                    closed = self._data.close(self.root, prompt_save=True)
                if not closed:
                    return False
            else:
                self._data.force_close()
            self._data = None
        self.nickname_manager.set_store(None)
        return True

    def _show_main_window(self) -> None:
        """Show the main window at the size that its widgets ask for. Later calls do nothing."""
        if self._main_window_shown:
            return
        self.root.update_idletasks()
        width = self.root.winfo_reqwidth()
        height = self.root.winfo_reqheight()
        self.root.geometry(f"{width}x{height}")
        self.root.deiconify()
        self._main_window_shown = True

    def _report_legacy_encodings(self) -> None:
        """Tell the user which rungs and programs in CLICK's last save to paste again or fix.

        The message lists three kinds of finding:

        - A rung that ClickNick cannot read. The workspace holds laddercodec's UNDECODED
          marker in its place. Inside a For loop, it holds an empty stand-in rung. The user
          must paste the rung from their own copy of the program.
        - A program whose CSV laddercodec cannot read. The user must paste it from their own
          copy.
        - A rung that an older ClickNick pasted in an old encoding. It reads the same as the
          workspace rung, so no other check shows that CLICK runs it differently. The
          message offers Review Changes, which pastes the rung again.

        ``ConnectionSession.legacy_encodings_to_report`` returns nothing unless a finding is
        new. So the message shows once for each set of findings. The findings are read when
        the box opens. A box that waits for another box shows what the latest build found.
        """
        self._dialogs.show(self._show_legacy_encodings)

    def _show_legacy_encodings(self) -> None:
        from .ladder.program import (
            clear_before_paste,
            compare_lists_in_red,
            describe_legacy_encoding,
            stand_in_fix,
        )

        found = self._session.legacy_encodings_to_report() if self._session else ()
        if not found:
            return

        def _listed(items: list) -> str:
            lines = [f"  {describe_legacy_encoding(item)}" for item in items[:_LEGACY_LISTED]]
            if len(items) > _LEGACY_LISTED:
                lines.append(f"  ...and {len(items) - _LEGACY_LISTED} more")
            return "\n".join(lines)

        legacy = [item for item in found if not item.unreadable]
        unreadable = [item for item in found if item.unreadable and item.rung is not None]
        copies = [item for item in found if item.unreadable and item.rung is None]
        parts: list[str] = []
        if unreadable:
            one = len({(item.file, item.rung) for item in unreadable}) == 1
            fix = stand_in_fix(unreadable, one=one)
            if fix:
                fix += f" {compare_lists_in_red(one=one)}"
            parts.append(
                "ClickNick cannot copy these rungs from CLICK as they are:\n\n"
                + _listed(unreadable)
                + "\n\nThe workspace holds an UNDECODED marker in place of each one. Inside a"
                " For loop, the workspace holds an empty rung instead." + (f" {fix}" if fix else "")
            )
        if copies:
            parts.append(
                "ClickNick cannot read these programs in CLICK:\n\n"
                + _listed(copies)
                + "\n\nPaste them into CLICK again from your own copy, or fix them in CLICK. "
                "Ladder > Compare with > Folder on that copy lists them in red. "
                + clear_before_paste()
            )
        if legacy:
            parts.append(
                "An older ClickNick pasted these rungs into CLICK in an old encoding. "
                "CLICK runs them differently from how they read:\n\n"
                + _listed(legacy)
                + "\n\nPaste them into CLICK again. Review Changes lists them in red."
            )
        message = "\n\n".join(parts)
        if not legacy:
            messagebox.showwarning("Paste Again", message, parent=self.root)
            return
        message += "\n\nOpen Review Changes now?"
        if messagebox.askyesno("Paste Again", message, icon=messagebox.WARNING, parent=self.root):
            # Review Changes opens its window once Tk is idle. Queued, it opens after the
            # boxes that wait, and not while one of them is open.
            self._dialogs.show(self._workspace.review_changes)

    def _report_dropped_checks(self, parent: tk.Misc | None = None) -> None:
        """Tell the user which rule names ClickNick removed from a saved check selection.

        The names are read when the box opens. If *parent* has closed by then, the box opens
        over the main window.
        """

        def show() -> None:
            found = self._session.dropped_checks_to_report() if self._session else ()
            if not found:
                return
            message = "\n\n".join(item.describe() for item in found)
            owner = parent if parent is not None and parent.winfo_exists() else self.root
            messagebox.showwarning("Check Program", message, parent=owner)

        self._dialogs.show(show)

    def _report_build_warning(self) -> None:
        """Tell the user what the latest build went on without, once for each warning.

        The warning is read when the box opens.
        """
        self._dialogs.show(self._show_build_warning)

    def _show_build_warning(self) -> None:
        warning = self._session.build_warning_to_report() if self._session else None
        if not warning:
            return
        if fits_message_box(warning):
            messagebox.showwarning("Workspace", warning, parent=self.root)
        else:
            summary = "ClickNick built the workspace, but it has these warnings."
            LongMessageWindow(self.root, "Workspace", summary, warning).wait()

    def _on_build_finished(self) -> None:
        """Show the build's result. This runs on the build worker's thread.

        After the window closes, the inbox drops these posts.
        """
        self._ui.post(self._request_ui_refresh)
        self._ui.post(self._report_legacy_encodings)
        self._ui.post(self._report_dropped_checks)
        self._ui.post(self._report_build_warning)
        self._ui.post(self._workspace.place_after_build)

    def post_to_ui(self, callback: Callable[[], object]) -> bool:
        """Run *callback* on the Tk thread, from any thread. Return False if it never will."""
        return self._ui.post(callback)

    def _on_sync_status_changed(self, _pending: int) -> None:
        self._request_ui_refresh()
        if self._data is not None:
            for window in self._data.editors:
                if hasattr(window, "refresh_sync_status"):
                    window.refresh_sync_status()

    def _check_odbc_drivers_and_warn(self):
        """Check database backend candidates and warn if none are available."""
        if not self.nickname_manager.has_database_backend():
            self._show_odbc_warning()
            return False
        return True

    def browse_and_load_csv(self):
        """Browse for and load CSV file from menu."""
        filepath = filedialog.askopenfilename(
            title="Select Nickname CSV",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if filepath:
            self._connection.load_csv(filepath)

    def _open_settings_folder(self) -> None:
        """Open the folder that holds ClickNick's settings in File Explorer."""
        folder = self.settings.folder
        if not folder.is_dir():
            messagebox.showinfo(
                "Open Settings Folder",
                f"ClickNick has not saved any settings yet, so {folder} does not exist.",
                parent=self.root,
            )
            return
        try:
            os.startfile(folder)  # noqa: S606 - explicit user action on Windows
        except OSError as exc:
            messagebox.showerror(
                "Open Settings Folder", f"Could not open {folder}: {exc}", parent=self.root
            )

    def open_url(self, url):
        """Open URL in default browser."""
        import webbrowser

        try:
            webbrowser.open(url)
        except Exception as e:
            self._update_status(f"⚠ Could not open browser: {e}", "error")

    def on_closing(self):
        """Close ClickNick (window X, File > Exit), after offering to save unsaved
        Address Editor and Data View edits. Cancel, or a failed save, keeps it open."""
        if not self._close_data(prompt_save=True):
            return
        self._connection.cancel_monitoring_status()
        # Ends the connection watch and hides the popup; root.destroy() destroys it
        self._connection.close_session()
        live_server = getattr(self, "_live_server", None)
        if live_server is not None:
            live_server.stop()
        if self._ui_refresh_id is not None:
            self.root.after_cancel(self._ui_refresh_id)
            self._ui_refresh_id = None
        # A build's report or a backup check that a thread posts now has no window to show in.
        self._ui.close(run_pending=False)
        self.root.destroy()

    def run(self):
        """Run the ClickNick Application"""
        # Before anything here starts a thread. It works until ClickNick exits.
        self._garbage_collector = TkGarbageCollector(self.root)
        self._connection.refresh_click_instances()
        self._show_main_window()
        self.root.mainloop()


def main(argv: list[str] | None = None) -> None:
    """Entry point for the application."""
    import argparse

    from .utils.mdb_shared import get_database_backend

    parser = argparse.ArgumentParser(description="CLICK nickname and project tools")
    parser.add_argument(
        "--db-backend",
        choices=("auto", "odbc", "jet", "none"),
        help="Database backend. auto prefers ODBC. odbc or jet forces that backend. "
        "none forces CSV mode. Defaults to CLICKNICK_DB_BACKEND or auto.",
    )
    args = parser.parse_args(argv)
    if args.db_backend is not None:
        os.environ["CLICKNICK_DB_BACKEND"] = args.db_backend
    try:
        get_database_backend()
    except ValueError as exc:
        parser.error(str(exc))
    app = ClickNickApp()
    app.run()


if __name__ == "__main__":
    main()  # Call the main function when run directly
