"""The main window's Workspace: its status, its folder, Workspace setup and its commands.

The facts live elsewhere. The connected session (``ClickNickApp._session``) holds the
workspace pairing, the setup window and the choice that is not applied yet. Its analysis
holds the build. ``WorkspaceController`` reads them through the app each time, so it
follows a project change. It keeps only the Open Workspace menu entries that it updates and
the setup window's list of workspaces (``_config_combobox``).
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from .config import AppSettings
    from .connection_session import ConnectionSession
    from .live import LiveServer
    from .services.settings_file import WorkspaceHome
    from .services.unreadable_file import UnreadableFileError
    from .services.workspace_mirror import (
        ProjectWorkspaceConfig,
        WorkspaceDirectoryInfo,
        WorkspacePairing,
    )
    from .services.workspace_service import WorkspaceStatus
    from .utils.dialog_queue import DialogQueue


def _holds_files(folder: Path) -> str:
    """Return the message that refuses *folder* as a new workspace.

    Workspace setup shows it when *folder* holds files and is not a ClickNick workspace.
    """
    return (
        f"{folder} already holds files, and it is not a ClickNick workspace.\n\n"
        "Pick an empty folder or make a new one."
    )


class WorkspaceHost(Protocol):
    """The parts of the app (``ClickNickApp``) that WorkspaceController uses."""

    root: tk.Tk
    # Holds where ClickNick makes new workspaces (workspace_home)
    settings: AppSettings
    _live_server: LiveServer | None
    # The message boxes that wait for each other
    _dialogs: DialogQueue
    # The details that Workspace setup shows. The main window shows them too.
    plc_name_var: tk.StringVar
    mirror_setup_status_var: tk.StringVar
    mirror_detail_var: tk.StringVar
    # Workspace setup's form: the workspace that was chosen and the action that applies it
    mirror_project_selection_var: tk.StringVar
    mirror_location_selection_var: tk.StringVar
    workspace_setup_action_var: tk.StringVar

    @property
    def _session(self) -> ConnectionSession | None: ...

    def _project_session(self) -> ConnectionSession | None: ...

    def _report_no_project_session(self) -> None: ...

    def _update_status(self, message: str, style: str = "normal") -> None: ...

    def _request_ui_refresh(self) -> None: ...

    def _start_analysis_build(self) -> None: ...

    def _close_workspace_reviews(self) -> None: ...


class WorkspaceController:
    """The connected project's workspace, as the main window shows and changes it."""

    def __init__(self, app: WorkspaceHost) -> None:
        self._app = app
        # Each menu's Open Workspace entry, as (menu, index). Each entry follows the workspace.
        self._open_entries: list[tuple[tk.Menu, int]] = []
        # Workspace setup's list of known workspaces, set once the window has been built
        self._config_combobox: ttk.Combobox | None = None

    # -- Status and folders --------------------------------------------------

    @property
    def pairing(self) -> WorkspacePairing:
        """Return the connected project's durable workspace, as its session holds it."""
        from .services.workspace_mirror import WorkspacePairing

        session = self._app._session
        return session.pairing if session is not None else WorkspacePairing()

    def status(self) -> WorkspaceStatus:
        """Return reusable status for the current CLICK workspace."""
        from .services.workspace_service import get_workspace_status

        session = self._app._session
        return get_workspace_status(
            session.analysis if session else None,
            staged_rungs=session.staged_rungs if session else 0,
        )

    def source_dir(self) -> Path | None:
        """Return the workspace that the last build published, or None."""
        session = self._app._session
        analysis = session.analysis if session else None
        return analysis.project_dir if analysis else None

    def configured_dir(self) -> Path | None:
        """Return the paired durable workspace's folder, or None if none is paired."""
        config = self.pairing.config
        return config.workspace_path if config is not None else None

    def display_dir(self) -> Path | None:
        """Return the active path, or the configured target while a rebuild runs."""
        return self.source_dir() or self.configured_dir()

    def plc_name(self) -> str | None:
        """Return CLICK's configured PLC name from its active temp workspace.

        Return None when the project has no name or its Project.ini cannot be read.
        """
        session = self._app._session
        return session.plc_name() if session is not None else None

    def directory_info(self) -> WorkspaceDirectoryInfo:
        """Return paths and timestamps for the Workspace details."""
        from .services.workspace_mirror import get_workspace_directory_info

        return get_workspace_directory_info(self.pairing.config, self.source_dir())

    def refused_for_earlier_save(self, mirror_path: Path) -> str | None:
        """Return the build error that makes `_apply_setup` refuse a move to *mirror_path*.

        Return None when `_apply_setup` does not refuse. It refuses when the build of CLICK's
        last save failed and the workspace would move to another folder.
        """
        source = self.source_dir()
        if source is None or source.resolve() == mirror_path.resolve():
            return None
        return self.earlier_save_build_error()

    def earlier_save_build_error(self) -> str | None:
        """Return the build's error if it failed and the workspace is an old save's, else None."""
        from .services.analysis_service import AnalysisStatus

        session = self._app._session
        analysis = session.analysis if session else None
        if analysis is None or analysis.status is not AnalysisStatus.FAILED:
            return None
        if analysis.project_is_current:
            return None
        return analysis.error or "The build failed."

    # -- Menus ---------------------------------------------------------------

    def open_entry_options(self) -> tuple[str, str]:
        """Return the label and state for opening the active workspace."""
        label = "Open Workspace" if self.pairing.config is not None else "Open Temporary Workspace"
        workspace_dir = self.display_dir()
        state = tk.NORMAL if workspace_dir is not None and workspace_dir.is_dir() else tk.DISABLED
        return label, state

    def add_open_entry(self, menu: tk.Menu) -> None:
        """Add Open Workspace to *menu*; ``refresh_menu_states`` keeps it current."""
        label, state = self.open_entry_options()
        menu.add_command(label=label, command=self.open_workspace, state=state)
        self._open_entries.append((menu, menu.index(tk.END)))

    def refresh_menu_states(self) -> None:
        """Follow the active temporary or durable workspace directory."""
        label, state = self.open_entry_options()
        for menu, index in self._open_entries:
            try:
                menu.entryconfigure(index, label=label, state=state)
            except tk.TclError:
                pass

    def populate_options_menu(self, menu: tk.Menu) -> None:
        """Add active-directory commands to the Workspace options menu."""
        from .views.workspace_home_dialog import TITLE as WORKSPACE_HOME_TITLE

        self.add_open_entry(menu)
        menu.add_separator()
        menu.add_command(label="View/Setup Workspace...", command=self.open_setup_window)
        menu.add_command(label="Restore Edits from Backup...", command=self.restore_edits)
        menu.add_separator()
        menu.add_command(label=f"{WORKSPACE_HOME_TITLE}...", command=self.choose_workspace_home)

    # -- Commands ------------------------------------------------------------

    def review_changes(self) -> None:
        """Review workspace changes through the reviewed proposal flow."""
        app = self._app
        if app._project_session() is None:
            app._report_no_project_session()
            return
        if app._live_server is None:
            return
        if self._offer_backup():
            return

        try:
            app._live_server.dispatch_now("rung apply")
        except Exception as exc:
            messagebox.showerror(
                "Review Changes", f"Could not open Review Changes: {exc}", parent=app.root
            )
            app._update_status("Could not open Review Changes", "error")
            return

        status = self.status()
        if status.changed_rungs:
            app._update_status(f"Reviewing {status.label}", "connected")
        else:
            app._update_status("No changed rungs to review", "connected")

    def _offer_backup(self) -> bool:
        """Offer the backup of src/plc when src/plc holds no edits but the backup does.

        A build backs up the edits before a save in CLICK or Reload from CLICK replaces
        them. Review Changes would then show nothing. Return True if the user restored the
        backup, which opens Review Changes on it.
        """
        session = self._app._project_session()
        project_dir = getattr(getattr(session, "analysis", None), "project_dir", None)
        if session is None or project_dir is None:
            return False

        from .live.rung_commands import backup_differs_from_click
        from .services.project_workspace import plc_source_is_modified

        try:
            if plc_source_is_modified(project_dir):
                return False
        except OSError:
            return False
        click_dir = session.saved_program().csv_dir
        if click_dir is None or not backup_differs_from_click(project_dir, click_dir):
            return False
        return self.restore_edits(
            question="src\\plc holds no edits to review. The backup of your edits holds "
            "rungs that CLICK does not have."
        )

    def restore_edits(self, parent: tk.Misc | None = None, *, question: str = "") -> bool:
        """Put the newest backup of src/plc back, then open Review Changes on it.

        This is ``clicknick-cli restore``. It backs up the edits in src/plc first.
        *question* goes before the question whether to restore. Return True if the backup
        was restored.
        """
        app = self._app
        parent = parent or app.root
        session = app._project_session()
        if session is None:
            app._report_no_project_session()
            return False
        if app._live_server is None:
            return False

        from .services.project_workspace import plc_backup_time

        project_dir = getattr(session.analysis, "project_dir", None)
        when = plc_backup_time(project_dir) if project_dir is not None else None
        if when is None:
            messagebox.showinfo(
                "Restore Edits",
                "The workspace has no backup of src\\plc yet. ClickNick backs up your edits "
                "before a save in CLICK or Reload from CLICK replaces them.",
                parent=parent,
            )
            return False
        confirmed = messagebox.askokcancel(
            "Restore Edits",
            (f"{question}\n\n" if question else "")
            + f"Put back the edits backed up on {when.astimezone():%Y-%m-%d at %H:%M}?\n\n"
            "This replaces the workspace's src\\plc folder with that backup. If src\\plc "
            "holds other edits, ClickNick backs them up first. Review Changes then opens on "
            "the restored edits.",
            parent=parent,
        )
        if not confirmed:
            return False
        try:
            app._live_server.dispatch_now("restore")
        except Exception as exc:
            messagebox.showerror(
                "Restore Edits", f"Could not restore the edits: {exc}", parent=parent
            )
            app._update_status("Could not restore the edits", "error")
            return False
        app._update_status("Restored the edits from the backup", "connected")
        self.review_changes()
        return True

    def _reload_finished(self, success: bool, error: str | None) -> None:
        """Report completion of an explicit CLICK-to-workspace reload."""
        app = self._app
        if success:
            if app._session is not None:
                app._session.record_rung_stage(0)
            # The edits were thrown away, so close the window that offers to paste them.
            app._close_workspace_reviews()
            app._update_status("Workspace reloaded from CLICK", "connected")
            app._request_ui_refresh()
            return
        message = error or "ClickNick could not reload the workspace from CLICK."
        app._dialogs.show(
            lambda: messagebox.showerror("Reload from CLICK", message, parent=app.root)
        )
        app._update_status("Reload from CLICK failed", "error")
        app._request_ui_refresh()

    def reload_from_click(self) -> None:
        """Explicitly replace active workspace source from the saved CLICK project."""
        app = self._app
        session = app._project_session()
        if session is None:
            app._report_no_project_session()
            return

        from .services.workspace_service import WorkspaceState

        if self.status().state is WorkspaceState.PREPARING:
            app._update_status(
                "ClickNick is still building the workspace. Try again when it finishes.", "error"
            )
            return

        confirmed = messagebox.askokcancel(
            "Reload from CLICK",
            "Reload the workspace from the saved CLICK project?\n\n"
            "This replaces the program in the workspace's src\\plc folder with the program "
            "that CLICK last saved. If you edited src\\plc, ClickNick first copies your "
            "version to backup\\src\\plc in the workspace.",
            parent=app.root,
        )
        if not confirmed:
            return

        app._update_status("Reloading workspace from CLICK...", "connected")

        def _finished(success: bool, error: str | None) -> None:
            if app._session is session:
                self._reload_finished(success, error)

        session.reload_workspace_from_click(app.root, _finished)
        app._request_ui_refresh()

    def _open_folder(self, path: Path | None, *, title: str, unavailable: str) -> None:
        """Open one explicit workspace location in File Explorer."""
        if path is None or not path.is_dir():
            self._app._update_status(unavailable, "error")
            return
        try:
            import os

            os.startfile(path)  # noqa: S606 - explicit user action on Windows
        except OSError as exc:
            messagebox.showerror(title, f"Could not open {path}: {exc}", parent=self._app.root)

    def open_workspace(self) -> None:
        """Open the one active workspace used by Review Changes and the Simulator."""
        self._open_folder(
            self.display_dir(),
            title="Open Workspace",
            unavailable="Workspace is not available",
        )

    # -- Where new workspaces go ---------------------------------------------

    def _workspace_home(self) -> tuple[WorkspaceHome | None, UnreadableFileError | None]:
        """Return where the user chose to make new workspaces, and the error from reading it.

        The choice is None if the user has not chosen, or if the settings file cannot be
        read. In the second case, the error says why, and ClickNick offers no workspace
        (``AppSettings.workspace_home``).
        """
        from .services.unreadable_file import UnreadableFileError

        try:
            return self._app.settings.workspace_home, None
        except UnreadableFileError as exc:
            return None, exc

    def _ask_workspace_home(self, parent: tk.Misc) -> WorkspaceHome | None:
        """Ask where ClickNick makes new workspaces, and save the answer.

        Return the answer, or None if the user closed the question without one. Then nothing
        is saved, and ClickNick asks again the next time.
        """
        from .views.workspace_home_dialog import ask_workspace_home

        settings = self._app.settings
        home = ask_workspace_home(parent, self._workspace_home()[0])
        if home is not None:
            settings.set_workspace_home(home)
        return home

    def choose_workspace_home(self) -> None:
        """Ask where ClickNick makes new workspaces, from the Workspace's Options menu.

        The answer changes nothing for a workspace that exists, or for the connected project.
        """
        self._ask_workspace_home(self._setup_parent())

    def _pair_again(
        self,
        session: ConnectionSession,
        home: Path | None,
        home_error: UnreadableFileError | None = None,
    ) -> None:
        """Pair *session*'s project again, as a connect does (``pair_workspace``).

        Workspace setup calls this when it opens, because the PLC name, the answer to where
        workspaces go, or a file that could not be read may have changed since the connect.
        *home* and *home_error* are as in ``pair_workspace``.

        Do nothing if the project has a workspace, waits for an answer, has known workspaces
        to choose from, waits for a build to end before its workspace is made, or has no PLC
        name. If a workspace is found once ClickNick has read CLICK's database, the project
        uses it and builds into it. The pairing's offer only fills in Workspace setup. The
        question whether to make it is asked only when the session opens.
        """
        from .services.workspace_mirror import pair_workspace

        pairing = session.pairing
        if (
            pairing.config is not None
            or pairing.matches
            or pairing.unconfirmed is not None
            or session.workspace_after_build is not None
        ):
            return
        plc_name = session.plc_name()
        if not plc_name:
            return
        app = self._app
        fresh = pair_workspace(plc_name, session.click.filename, home, home_error)
        if fresh.config is not None and app._project_session() is session:
            session.use_workspace(fresh.config)
            app._update_status(f"Workspace: {fresh.config.workspace_path}", "connected")
            app._request_ui_refresh()
            app._start_analysis_build()
            return
        session.pairing = fresh
        app._request_ui_refresh()
        if fresh.unconfirmed is not None:
            self.ask_to_share_workspace(session)

    @staticmethod
    def _building(session: ConnectionSession) -> bool:
        """Return True while a build of *session*'s project runs."""
        from .services.analysis_service import AnalysisStatus

        analysis = session.analysis
        return analysis is not None and analysis.status is AnalysisStatus.BUILDING

    def ask_to_add_workspace(self, session: ConnectionSession) -> None:
        """Ask whether to make the workspace that *session*'s pairing offers, and make it on Yes.

        The offer is ``session.pairing.offer``, the PLC's folder in the folder for all PLCs.
        ``_open_connection_session`` queues this question once for each connection. Ask
        nothing if the session has closed, or if the project has a workspace or no offer by
        then. Drop the answer if the session closed or the offer changed while the question
        was open. If the user answers No, ClickNick writes nothing, and the project keeps the
        temporary workspace. Yes makes the workspace (``_add_workspace``).
        """
        app = self._app
        offer = session.pairing.offer
        if offer is None or session.pairing.config is not None or app._session is not session:
            return
        add = messagebox.askyesno(
            "Workspace",
            f'Add PLC "{offer.plc_name}" to your workspace folder?\n\n'
            f"ClickNick will make its workspace at {offer.workspace_path} and copy the "
            "temporary workspace into it. If you choose No, this project uses a temporary "
            "workspace. You can make one later in Workspace > View/Setup Workspace.",
            parent=app.root,
        )
        if not add or app._session is not session:
            return
        if session.pairing.offer != offer or session.pairing.config is not None:
            return
        self._add_workspace(session, offer)

    def _add_workspace(self, session: ConnectionSession, offer: ProjectWorkspaceConfig) -> None:
        """Make the offered workspace, copy the temporary workspace into it, and use it.

        This does what Create Workspace does for the folder (``_apply_setup``), with two
        differences. The sidecar is created only if it does not exist yet
        (``make_home_workspace``), and no missing workspace is forgotten.

        While a build writes the temporary workspace, the copy would fail. If the last build
        failed on an earlier save, the copy would take an old workspace. In both cases the
        session keeps the offer (``workspace_after_build``), and ``place_after_build`` makes
        the workspace after a build that succeeds. Before ClickNick has read CLICK's
        database, nothing has been built, so there is nothing to copy. If ClickNick may not
        make the workspace there, an error box says why, and so does the Workspace group.
        """
        from dataclasses import replace

        from .services.unreadable_file import UnreadableFileError
        from .services.workspace_mirror import (
            make_home_workspace,
            sync_workspace_to_mirror,
            unreadable_message,
        )

        app = self._app
        folder = offer.workspace_path
        if self._building(session):
            session.workspace_after_build = offer
            session.pairing = replace(
                session.pairing,
                error=f"ClickNick will make this PLC's workspace at {folder} when it has "
                "finished building the temporary workspace.",
            )
            app._request_ui_refresh()
            return
        if self.earlier_save_build_error() is not None:
            session.workspace_after_build = offer
            session.pairing = replace(
                session.pairing,
                error=f"ClickNick will make this PLC's workspace at {folder} when CLICK's "
                "project builds. Fix the build error and save the project in CLICK.",
            )
            app._request_ui_refresh()
            return
        session.workspace_after_build = None
        try:
            config = make_home_workspace(offer, session.click.filename)
        except UnreadableFileError as exc:
            error = unreadable_message(offer.plc_name, exc)
        except ValueError as exc:
            error = str(exc)
        except OSError as exc:
            error = f"Could not make the workspace at {folder}: {exc}"
        else:
            error = None
        if error is not None:
            session.pairing = replace(session.pairing, offer=None, error=error)
            app._request_ui_refresh()
            messagebox.showerror("Workspace", error, parent=app.root)
            return

        source = self.source_dir()
        copy_error = None
        if source is not None:
            try:
                sync_workspace_to_mirror(source, config.workspace_path)
            except (OSError, ValueError) as exc:
                copy_error = exc
        session.use_workspace(config)
        session.record_rung_stage(0)
        app._request_ui_refresh()
        app._start_analysis_build()
        if copy_error is not None:
            app._update_status("Could not copy the temporary workspace", "error")
            messagebox.showerror(
                "Workspace",
                f"ClickNick made the workspace at {folder}, but could not copy the temporary "
                f"workspace into it: {copy_error}\n\nThe project uses the new workspace. "
                f"The files that you added to the temporary workspace are still in {source}.",
                parent=app.root,
            )
            return
        app._update_status(f"Workspace configured: {folder}", "connected")

    def place_after_build(self) -> None:
        """Make the workspace that ``_add_workspace`` left for the end of the build.

        Run on the Tk thread after each build. If another build has started, wait for it.
        If the build failed, the pairing says so, and the next build that succeeds makes the
        workspace. If the user has set up a workspace in Workspace setup meanwhile, make
        nothing. The boxes that this opens go through the dialog queue (``_dialogs``).
        """
        app = self._app
        session = app._session
        if session is None or session.workspace_after_build is None or self._building(session):
            return
        offer = session.workspace_after_build
        if session.pairing.config is not None:
            session.workspace_after_build = None
            return

        def add() -> None:
            if app._session is session and session.workspace_after_build == offer:
                self._add_workspace(session, offer)

        app._dialogs.show(add)

    def ask_to_share_workspace(self, session: ConnectionSession) -> None:
        """Ask whether *session*'s project uses the workspace that was made for another project.

        The workspace is ``session.pairing.unconfirmed``. Yes records the project's file name
        in the workspace's sidecar and pairs the workspace. No leaves the project on the
        temporary workspace, and Workspace setup can then pick a folder for this project
        only. Either answer starts the build that waited for it. Ask nothing if the session
        has closed or the question has been answered.

        If the sidecar names no project file, ClickNick could not record the first one at
        connect, so it cannot tell which project the workspace is for. The question says so.
        If Yes cannot record the file either, the project still uses the workspace, and the
        status line says that the file was not recorded. If the sidecar names another PLC by
        then, Yes is refused, because two PLCs never share a folder, and the project keeps
        the temporary workspace.
        """
        from .services.workspace_mirror import (
            WorkspacePairing,
            WorkspaceTakenError,
            record_project_file,
        )

        app = self._app
        config = session.pairing.unconfirmed
        if config is None or app._session is not session:
            return
        filename = session.click.filename
        if config.project_files:
            made_for = ", ".join(config.project_files)
            known = (
                f'The workspace for PLC "{config.plc_name}" at {config.workspace_path} was '
                f"made for {made_for}."
            )
        else:
            known = (
                f"ClickNick could not record which project uses the workspace for PLC "
                f'"{config.plc_name}" at {config.workspace_path}.'
            )
        use = messagebox.askyesno(
            "Workspace",
            f"{known} Use the same workspace for {filename}?\n\n"
            "If you choose No, this project gets a temporary workspace. You can then choose "
            "a folder for it in Workspace > View/Setup Workspace.",
            parent=app.root,
        )
        if app._session is not session or session.pairing.unconfirmed is not config:
            return
        if use:
            try:
                recorded = record_project_file(config, filename)
            except WorkspaceTakenError as exc:
                # Two PLCs never share a folder, so Yes cannot apply.
                messagebox.showerror(
                    "Workspace",
                    f"{exc}\n\nChoose a folder for this project in Workspace > View/Setup "
                    "Workspace.",
                    parent=app.root,
                )
                if app._session is session:
                    session.pairing = WorkspacePairing(
                        None,
                        [
                            match
                            for match in session.pairing.matches
                            if match.sidecar_path != config.sidecar_path
                        ],
                        error=f"This project uses a temporary workspace. {exc}",
                    )
                    app._request_ui_refresh()
                    app._start_analysis_build()
                return
            if recorded is not None:
                session.use_workspace(recorded)
                app._update_status(f"Workspace: {recorded.workspace_path}", "connected")
            else:
                session.use_workspace(config.with_project_file(filename))
                app._update_status(
                    f"This project uses the workspace, but ClickNick could not record "
                    f"{filename} in {config.sidecar_path}.",
                    "error",
                )
        else:
            session.pairing = WorkspacePairing(
                None,
                session.pairing.matches,
                error=f"This project uses a temporary workspace. {known} Choose a folder for "
                "this project in Workspace > View/Setup Workspace.",
            )
        app._request_ui_refresh()
        app._start_analysis_build()

    # -- Workspace setup -----------------------------------------------------

    def _setup_parent(self):
        """Return Workspace setup's window while it is open, else the main window.

        The returned window is the parent of the setup dialogs.
        """
        session = self._app._session
        window = session.setup_window if session is not None else None
        return window or self._app.root

    def _setup_unchanged(self, session: ConnectionSession, window) -> bool:
        """Return True when *session* is still the connected one and *window* is its setup window.

        A dialog runs Tk's loop. While it runs, CLICK's window can close or show another
        project, which closes the session and its setup window. Workspace setup acts after a
        dialog only when this check passes. It therefore never writes one project's choice
        into another project's session, and never parents a dialog to a closed window.
        """
        return session is self._app._session and session.setup_window is window

    def _ensure_plc_name(self) -> str | None:
        """Return the project's PLC name.

        If the project has none, prompt for one and write it to Project.ini. If the project
        has a name, also write it where CLICK 4 reads it (``_show_plc_name_in_click``).
        Return None if the user cancels the prompt or the project closes. If the project has
        no name, also return None when ClickNick has not read CLICK's database or cannot
        write the name. The status line then says why.
        """
        plc_name = self.plc_name()
        if plc_name:
            self._show_plc_name_in_click(plc_name)
            return plc_name

        from pyclickplc.project import write_plc_name
        from pyclickplc.validation import validate_click_name

        app = self._app
        session = app._project_session()
        if session is None:
            app._report_no_project_session()
            return None

        window = session.setup_window
        parent = self._setup_parent()
        while True:
            # Check before each prompt too, because the error box before it is a dialog.
            if not self._setup_unchanged(session, window):
                return None
            value = simpledialog.askstring(
                "Name PLC",
                "This project needs a PLC name before ClickNick can set up a workspace "
                "folder for it.\n\nEnter a name of up to 24 characters:",
                parent=parent,
            )
            if value is None or not self._setup_unchanged(session, window):
                return None
            plc_name = value.strip()
            is_valid, error = validate_click_name(plc_name)
            if not is_valid:
                messagebox.showerror("Invalid PLC Name", error, parent=parent)
                continue
            try:
                write_plc_name(session.project_ini, plc_name)
            except (OSError, ValueError) as exc:
                messagebox.showerror("Name PLC", str(exc), parent=parent)
                app._update_status(f"PLC name could not be set: {exc}", "error")
                return None
            app.plc_name_var.set(plc_name)
            messagebox.showinfo(
                "PLC Name Added",
                f'CLICK now identifies this PLC as "{plc_name}".\n\n'
                "Save the project in CLICK to preserve the name.",
                parent=parent,
            )
            return plc_name

    def _show_plc_name_in_click(self, plc_name: str) -> None:
        """Write *plc_name* to Project.ini where CLICK shows it, if it is not there yet.

        ClickNick 0.24.1 wrote the name of a new CLICK 4 project to ``[PLCName]``. CLICK 4
        ignores that section and shows ``[Sec20] Key1``. ``write_plc_name`` writes the name
        to ``[Sec20] Key1`` and leaves ``[PLCName]`` as it was. It leaves the file alone when
        ``[Sec20]`` already holds the name. If the write fails, the status line reports it
        and Workspace setup goes on. ClickNick already has the name that it needs.

        The method writes nothing if ``validate_click_name`` rejects the name. ClickNick
        never wrote such a name, and ``write_plc_name`` would raise ``ValueError`` for it.
        """
        from pyclickplc.project import write_plc_name
        from pyclickplc.validation import validate_click_name

        app = self._app
        session = app._project_session()
        if session is None or not validate_click_name(plc_name)[0]:
            return
        try:
            write_plc_name(session.project_ini, plc_name)
        except (OSError, ValueError) as exc:
            reason = str(exc).rstrip()
            if not reason.endswith("."):
                reason += "."
            app._update_status(
                f"Could not write the PLC name to Project.ini: {reason} CLICK may show no "
                "name. Enter the name in CLICK's System Configuration.",
                "error",
            )

    def _set_pending(self, session: ConnectionSession, config: ProjectWorkspaceConfig) -> None:
        """Show one candidate configuration in *session*'s setup form."""
        app = self._app
        session.pending_workspace = config
        matches = session.pairing.matches
        if all(known.sidecar_path != config.sidecar_path for known in matches):
            matches.append(config)
        if config.sidecar_path.is_file():
            app.mirror_project_selection_var.set(str(config.workspace_path))
            app.mirror_location_selection_var.set("")
            app.workspace_setup_action_var.set("Use Workspace")
        else:
            app.mirror_project_selection_var.set("")
            app.mirror_location_selection_var.set(str(config.workspace_path))
            app.workspace_setup_action_var.set("Create Workspace")
        if self._config_combobox is not None:
            self._config_combobox.configure(values=[str(match.workspace_path) for match in matches])

    @staticmethod
    def _holds_other_files(session: ConnectionSession, mirror_path: Path) -> bool:
        """Return True when *mirror_path* holds files and is not the paired workspace.

        `_apply_setup` then refuses the folder, or asks before it uses a workspace there.
        Raise OSError when the folder cannot be listed.
        """
        from .services.workspace_mirror import folder_holds_files

        if not folder_holds_files(mirror_path):
            return False
        current = session.pairing.config
        return current is None or mirror_path.resolve() != current.workspace_path.resolve()

    def _offer_to_apply(
        self, session: ConnectionSession, window, config: ProjectWorkspaceConfig
    ) -> None:
        """Ask whether to apply the choice that a folder picker just returned.

        Yes does what the Create Workspace or Use Workspace button does. No leaves the choice
        in the form. If *config* is the paired workspace and its `.clicknick.toml` still exists,
        this method asks nothing and applies nothing. If the folder already contains files, or
        cannot be listed, or `_apply_setup` will refuse because of the earlier save's build
        error, this method asks nothing and calls `_apply_setup`. That method asks about the
        workspace in the folder, or shows the refusal or the error.
        """
        if config == session.pairing.config and config.sidecar_path.is_file():
            return
        parent = self._setup_parent()
        mirror_path = config.workspace_path.resolve()
        refused = self.refused_for_earlier_save(mirror_path) is not None
        try:
            holds_files = self._holds_other_files(session, mirror_path)
        except OSError:
            holds_files = True
        if not (refused or holds_files):
            if config.sidecar_path.is_file():
                question = f"Use the workspace at {config.workspace_path}?"
            else:
                question = f"Create the {config.plc_name} workspace at {config.workspace_path}?"
            if not messagebox.askyesno("Workspace", question, parent=parent):
                return
            if not self._setup_unchanged(session, window):
                return
        self._apply_setup()

    def _select_existing(self) -> None:
        """Browse an existing workspace folder and verify its PLC identity."""
        session = self._app._session
        if session is None:
            return
        window = session.setup_window
        plc_name = self._ensure_plc_name()
        if plc_name is None or not self._setup_unchanged(session, window):
            return
        parent = self._setup_parent()
        pending = session.pending_workspace
        selected = filedialog.askdirectory(
            title=f"Find an existing workspace for {plc_name}",
            initialdir=pending.workspace_path.parent if pending is not None else None,
            mustexist=True,
            parent=parent,
        )
        if not selected or not self._setup_unchanged(session, window):
            return

        from .services.workspace_mirror import (
            load_project_workspace_config,
            sidecar_path_for,
        )

        try:
            config = load_project_workspace_config(sidecar_path_for(Path(selected)))
        except ValueError as exc:
            messagebox.showerror("Workspace", str(exc), parent=parent)
            return
        if config.plc_name.casefold() != plc_name.casefold():
            messagebox.showerror(
                "Workspace",
                f'The workspace you chose belongs to PLC "{config.plc_name}", not "{plc_name}". '
                f'Choose a workspace for "{plc_name}".',
                parent=parent,
            )
            return
        self._set_pending(session, config)
        self._offer_to_apply(session, window, config)

    def _select_location(self) -> None:
        """Choose the folder that becomes the PLC's workspace.

        The folder must be empty or hold a workspace. ClickNick appends nothing to it. A
        folder that holds other files is refused at once.
        """
        session = self._app._session
        if session is None:
            return
        window = session.setup_window
        plc_name = self._ensure_plc_name()
        if plc_name is None or not self._setup_unchanged(session, window):
            return
        parent = self._setup_parent()
        pending = session.pending_workspace
        home = self._workspace_home()[0]
        if pending is not None:
            initial_dir = pending.workspace_path.parent
        else:
            initial_dir = home.folder if home is not None else None
        selected = filedialog.askdirectory(
            title=f"Choose an empty folder for the {plc_name} workspace",
            initialdir=initial_dir,
            mustexist=True,
            parent=parent,
        )
        if not selected or not self._setup_unchanged(session, window):
            return

        from .services.workspace_mirror import (
            ProjectWorkspaceConfig,
            load_project_workspace_config,
            sidecar_path_for,
        )

        sidecar = sidecar_path_for(Path(selected))
        workspace_path = sidecar.parent
        if sidecar.is_file():
            try:
                config = load_project_workspace_config(sidecar)
            except ValueError as exc:
                messagebox.showerror("Workspace", str(exc), parent=parent)
                return
        else:
            try:
                holds_files = self._holds_other_files(session, workspace_path)
            except OSError as exc:
                messagebox.showerror(
                    "Workspace", f"Could not list {workspace_path}: {exc}", parent=parent
                )
                return
            if holds_files:
                messagebox.showerror("Workspace", _holds_files(workspace_path), parent=parent)
                return
            config = ProjectWorkspaceConfig(
                plc_name=plc_name,
                workspace_path=workspace_path,
            )
        self._set_pending(session, config)
        self._offer_to_apply(session, window, config)

    def _on_config_selected(self, _event=None) -> None:
        """Preview a known matching workspace selected by the user."""
        session = self._app._session
        if session is None:
            return
        selected = self._app.mirror_project_selection_var.get().strip()
        config = next(
            (match for match in session.pairing.matches if str(match.workspace_path) == selected),
            None,
        )
        if config is not None:
            self._set_pending(session, config)

    def _apply_setup(self) -> None:
        """Make the selected durable directory the active project workspace.

        The locator then forgets every workspace whose sidecar is missing. Only a choice
        that the user applies here does that.
        """
        app = self._app
        dialog_parent = self._setup_parent()
        session = app._project_session()
        if session is None:
            app._report_no_project_session()
            return
        window = session.setup_window
        config = session.pending_workspace
        if config is None:
            messagebox.showinfo(
                "Workspace",
                "Choose an existing workspace, or click Choose Folder... to create a new one.",
                parent=dialog_parent,
            )
            return
        mirror_path = config.workspace_path.resolve()
        source = self.source_dir()
        changing_location = source is not None and source.resolve() != mirror_path
        # Refuse before asking for a PLC name, because the name is written into CLICK's folder.
        build_error = self.refused_for_earlier_save(mirror_path)
        if build_error is not None:
            messagebox.showerror(
                "Workspace",
                "Could not build the workspace from CLICK's last save. ClickNick will not copy "
                "the workspace of an earlier save into the new folder.\n\n"
                + build_error
                + "\n\nFix the error and save the project in CLICK. Then try again once the "
                "workspace builds.",
                parent=dialog_parent,
            )
            return
        # If _ensure_plc_name returns None, the user cancelled the prompt or the project
        # closed, or the method has already shown why in the status line.
        plc_name = self._ensure_plc_name()
        if plc_name is None:
            return
        if not self._setup_unchanged(session, window):
            return
        if config.plc_name.casefold() != plc_name.casefold():
            messagebox.showerror(
                "Workspace",
                f'The workspace you chose belongs to PLC "{config.plc_name}", not "{plc_name}". '
                f'Choose a workspace for "{plc_name}".',
                parent=dialog_parent,
            )
            return

        try:
            holds_files = self._holds_other_files(session, mirror_path)
        except OSError as exc:
            messagebox.showerror(
                "Workspace", f"Could not set up the workspace: {exc}", parent=dialog_parent
            )
            app._update_status("Could not set up the workspace", "error")
            return
        has_sidecar = config.sidecar_path.is_file()
        if holds_files and not has_sidecar:
            messagebox.showerror("Workspace", _holds_files(mirror_path), parent=dialog_parent)
            return
        chosen, home_error = self._workspace_home()
        # Creating a workspace is the second place where ClickNick asks this once. If the
        # settings file cannot be read, it does not ask, because saving the answer would
        # replace that file.
        if not has_sidecar and chosen is None and home_error is None:
            if self._ask_workspace_home(dialog_parent) is None:
                return
            if not self._setup_unchanged(session, window):
                return
        if holds_files:
            confirmed = messagebox.askokcancel(
                "Use Existing Workspace Folder?",
                f"Use the workspace at {mirror_path}?\n\n"
                "ClickNick will replace the files in src/plc and csv, and the files "
                "nicknames.csv, project_to_csv.py, run.py, AGENTS.pyrung.md, "
                "README.pyrung.md, AGENTS.clicknick.md and README.clicknick.md. It will not "
                "delete other files, "
                "and it will not replace your tests, documentation or editor settings. If you "
                "edited src/plc there, ClickNick first copies it to backup/src/plc.",
                parent=dialog_parent,
            )
            if not confirmed or not self._setup_unchanged(session, window):
                return

        from .services.unreadable_file import UnreadableFileError
        from .services.workspace_mirror import (
            check_locator_readable,
            load_project_workspace_config,
            remember_project_sidecar,
            save_project_workspace_config,
            sync_workspace_to_mirror,
            validate_mirror_destination,
        )

        try:
            # A locator that cannot be read is never written over, so check it before the
            # sidecar is written.
            check_locator_readable()
            if has_sidecar:
                # Keep the project files that the sidecar names now, and add this one.
                config = load_project_workspace_config(config.sidecar_path)
            config = config.with_project_file(session.click.filename)
            if changing_location:
                validate_mirror_destination(source, mirror_path)
            mirror_path.mkdir(parents=True, exist_ok=True)
            if changing_location:
                sync_workspace_to_mirror(source, mirror_path)
            remember_project_sidecar(
                save_project_workspace_config(config),
                preferred_for=plc_name,
            )
        except (OSError, ValueError, UnreadableFileError) as exc:
            messagebox.showerror(
                "Workspace", f"Could not set up the workspace: {exc}", parent=dialog_parent
            )
            app._update_status("Could not set up the workspace", "error")
            return

        app.mirror_project_selection_var.set(str(mirror_path.resolve()))
        app.mirror_location_selection_var.set("")
        app.workspace_setup_action_var.set("Use Workspace")
        session.use_workspace(config)
        session.record_rung_stage(0)
        app._request_ui_refresh()
        app._update_status(f"Workspace configured: {mirror_path}", "connected")
        app._start_analysis_build()

    def close_setup_window(self) -> None:
        """Close Workspace setup, dropping the choice not applied yet."""
        session = self._app._session
        if session is not None:
            session.close_setup_window()

    def _create_setup_contents(self, parent) -> None:
        """Create task-oriented controls for using or creating a workspace."""
        app = self._app
        summary = ttk.LabelFrame(parent, text="Workspace", padding=8)
        ttk.Label(
            summary,
            textvariable=app.mirror_setup_status_var,
            style="Connected.TLabel",
        ).pack(anchor=tk.W)
        plc_row = ttk.Frame(summary)
        ttk.Label(plc_row, text="PLC name").pack(side=tk.LEFT)
        ttk.Label(plc_row, textvariable=app.plc_name_var, style="Status.TLabel").pack(
            side=tk.LEFT, padx=(8, 0)
        )
        plc_row.pack(fill=tk.X, pady=(6, 0))
        summary.pack(fill=tk.X, pady=(0, 10))

        existing = ttk.LabelFrame(parent, text="Use an existing workspace", padding=8)
        ttk.Label(
            existing,
            text="Choose a known workspace, or find a workspace folder on this computer.",
            style="Status.TLabel",
        ).pack(anchor=tk.W, pady=(0, 6))
        existing_row = ttk.Frame(existing)
        self._config_combobox = ttk.Combobox(
            existing_row,
            textvariable=app.mirror_project_selection_var,
            state="readonly",
            values=[str(match.workspace_path) for match in self.pairing.matches],
        )
        self._config_combobox.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._config_combobox.bind("<<ComboboxSelected>>", self._on_config_selected)
        ttk.Button(
            existing_row,
            text="Find Existing...",
            command=self._select_existing,
        ).pack(side=tk.LEFT, padx=(8, 0))
        existing_row.pack(fill=tk.X)
        existing.pack(fill=tk.X, pady=(0, 10))

        new = ttk.LabelFrame(parent, text="Create a new workspace", padding=8)
        ttk.Label(
            new,
            text="Pick an empty folder or make a new one. That folder becomes the workspace.",
            style="Status.TLabel",
        ).pack(anchor=tk.W, pady=(0, 6))
        new_row = ttk.Frame(new)
        ttk.Entry(
            new_row,
            textvariable=app.mirror_location_selection_var,
            state="readonly",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(
            new_row,
            text="Choose Folder...",
            command=self._select_location,
        ).pack(side=tk.LEFT, padx=(8, 0))
        new_row.pack(fill=tk.X)
        new.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(
            parent,
            textvariable=app.mirror_detail_var,
            style="Error.TLabel",
            wraplength=520,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, fill=tk.X, pady=(0, 8))

        buttons = ttk.Frame(parent)
        ttk.Button(
            buttons,
            textvariable=app.workspace_setup_action_var,
            command=self._apply_setup,
        ).pack(side=tk.LEFT)
        ttk.Button(buttons, text="Close", command=self.close_setup_window).pack(side=tk.RIGHT)
        buttons.pack(fill=tk.X)

    def open_setup_window(self) -> None:
        """Show workspace details before offering setup or reconfiguration.

        The window belongs to the connected session and closes with it. If the user has not
        chosen where ClickNick makes new workspaces, ask first. If the settings file cannot be
        read, ask nothing. A project that has no workspace is then paired again
        (``_pair_again``), which covers a PLC name that the user has just entered and a file
        that ClickNick could not read at connect. If the pairing offers a workspace in the
        folder for all PLCs, the form holds it, and Create Workspace makes it.
        """
        app = self._app
        session = app._session
        if session is not None and session.setup_window is not None:
            try:
                session.setup_window.lift()
                session.setup_window.focus_force()
                return
            except tk.TclError:
                session.setup_window = None

        if self._ensure_plc_name() is None:
            return
        # A PLC name comes from the connected window's Project.ini
        session = app._session
        if session is None:
            return
        home, home_error = self._workspace_home()
        if home is None and home_error is None:
            home = self._ask_workspace_home(app.root)
            if app._session is not session:
                return
        self._pair_again(session, home.folder if home is not None else None, home_error)
        if app._session is not session:
            return

        config = session.pairing.config
        offer = session.pairing.offer if config is None else None
        session.pending_workspace = config or offer
        app.mirror_project_selection_var.set(str(config.workspace_path) if config else "")
        app.mirror_location_selection_var.set(str(offer.workspace_path) if offer else "")
        app.workspace_setup_action_var.set("Use Workspace" if config else "Create Workspace")
        window = tk.Toplevel(app.root)
        window.title("Workspace")
        window.transient(app.root)
        window.minsize(640, 0)
        window.protocol("WM_DELETE_WINDOW", self.close_setup_window)
        contents = ttk.Frame(window, padding=12)
        self._create_setup_contents(contents)
        contents.pack(fill=tk.BOTH, expand=True)
        session.setup_window = window
        app._request_ui_refresh()
