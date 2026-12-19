"""The main window's Workspace: its status, its folder, Workspace setup and its commands.

The facts live elsewhere. The connected session (``ClickNickApp._session``) holds the
workspace pairing, the setup window and the choice that is not applied yet. Its analysis
holds the build. ``WorkspaceController`` reads them through the app each time, so it
follows a project change. It keeps only the Open Workspace menu entries and the Review
Changes controls that it updates, the open Workspace setup window (``_setup_view``), which it
refreshes, and the stamp of src/plc from its last look (``_source_stamp``).
"""

from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable

    from .config import AppSettings
    from .connection_session import ConnectionSession
    from .data.address_store import AddressStore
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
    from .views.workspace_setup_window import SetupView, WorkspaceSetupWindow


def _holds_files(folder: Path) -> str:
    """Return the message that refuses *folder* as a new workspace.

    Workspace setup shows it when *folder* holds files and is not a ClickNick workspace.
    """
    return (
        f"{folder} already holds files, and it is not a ClickNick workspace.\n\n"
        "Pick an empty folder or make a new one."
    )


# What the next build replaces in a workspace that holds files. Workspace setup asks before it
# pairs such a workspace.
_BUILD_REPLACES = (
    "ClickNick will replace the files in src/plc and csv, and the files nicknames.csv, "
    "nicknames.pyrung.csv, project_to_csv.py, run.py, AGENTS.pyrung.md, README.pyrung.md, "
    "AGENTS.clicknick.md and README.clicknick.md. It will not delete other files, and it will not replace your tests, "
    "documentation or editor settings. If you edited src/plc there, ClickNick keeps your edits, "
    "and nicknames.pyrung.csv beside them, if CLICK's program and nicknames have not changed "
    "since that workspace's last build. Otherwise it copies them to backup/src/plc first."
)


def _same_folder(first: Path, second: Path) -> bool:
    """Return True if *first* and *second* name the same folder."""
    return first.resolve() == second.resolve()


class WorkspaceHost(Protocol):
    """The parts of the app (``ClickNickApp``) that WorkspaceController uses."""

    root: tk.Tk
    # Holds where ClickNick makes new workspaces (workspace_home)
    settings: AppSettings
    _live_server: LiveServer | None
    # The message boxes that wait for each other
    _dialogs: DialogQueue
    # The PLC name that the main window shows
    plc_name_var: tk.StringVar

    @property
    def _session(self) -> ConnectionSession | None: ...

    def _project_session(self) -> ConnectionSession | None: ...

    def _report_no_project_session(self) -> None: ...

    def _get_store(self) -> AddressStore | None: ...

    def _update_status(self, message: str, style: str = "normal") -> None: ...

    def _request_ui_refresh(self) -> None: ...

    def post_to_ui(self, callback: Callable[[], object]) -> bool: ...

    def _start_analysis_build(self) -> None: ...

    def _close_workspace_reviews(self) -> None: ...

    def _workspace_review_open(self) -> bool: ...


class WorkspaceController:
    """The connected project's workspace, as the main window shows and changes it."""

    def __init__(self, app: WorkspaceHost) -> None:
        self._app = app
        # Each menu's Open Workspace entry, as (menu, index). Each entry follows the workspace.
        self._open_entries: list[tuple[tk.Menu, int]] = []
        # The open Workspace setup window, or None
        self._setup_view: WorkspaceSetupWindow | None = None
        # The Review Changes button and menu entries. Each one takes a Tk state.
        self._review_controls: list[Callable[[str], None]] = []
        # The stamp of src/plc that notice_source_change saw last
        self._source_stamp: tuple[object, ...] | None = None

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

    def add_review_entry(self, menu: tk.Menu) -> None:
        """Add Review Changes to *menu*; ``refresh_review_state`` enables or disables it."""
        menu.add_command(label="Review Changes", command=self.review_changes, state=tk.DISABLED)
        index = menu.index(tk.END)

        def set_state(state: str) -> None:
            menu.entryconfigure(index, state=state)

        self._review_controls.append(set_state)

    def add_review_button(self, button: tk.Widget) -> None:
        """Let ``refresh_review_state`` enable or disable *button*, a Review Changes button."""
        self._review_controls.append(lambda state: button.configure(state=state))

    def refresh_review_state(self, status: WorkspaceStatus) -> None:
        """Enable or disable each Review Changes control, for the workspace's *status*."""
        state = self.review_changes_state(status)
        for set_state in self._review_controls:
            try:
                set_state(state)
            except tk.TclError:
                pass

    def refresh_review_now(self) -> None:
        """Bring each Review Changes control up to date with src/plc as it is on disk now.

        The Workspace menu calls this as it opens, so the entry is right before it shows.
        """
        self.refresh_review_state(self.status())

    def notice_source_change(self) -> None:
        """Request a refresh of the main window if src/plc changed on disk since the last look.

        An editor outside ClickNick changes src/plc, and nothing else tells the main window.
        The connection watch calls this every few seconds. It compares only the size and the
        modification time of each file (``plc_source_stamp``).
        """
        from .services.project_workspace import plc_source_stamp

        project_dir = self.source_dir()
        stamp = (project_dir, plc_source_stamp(project_dir)) if project_dir is not None else None
        if stamp == self._source_stamp:
            return
        self._source_stamp = stamp
        self._app._request_ui_refresh()

    def review_changes_state(self, status: WorkspaceStatus) -> str:
        """Return the Tk state of Review Changes for the workspace's *status*.

        Review Changes is disabled while the Workspace group's title says that there is
        nothing to review: "Unavailable" or "Clean". On a clean workspace it stays enabled
        while the loaded data holds edits that are not synced yet, because Review Changes
        shows them on its Tags row. It also stays enabled while a click would offer the
        backup of src/plc (``_offer_backup``). That offer is the only way back to the edits
        in the backup. While a build runs, or after one failed, Review Changes stays enabled,
        and a click says why it cannot open.
        """
        from .services.workspace_service import WorkspaceState

        if status.state is WorkspaceState.UNAVAILABLE:
            return tk.DISABLED
        if status.state is not WorkspaceState.CLEAN:
            return tk.NORMAL
        store = self._app._get_store()
        if store is not None and store.has_unsaved_changes():
            return tk.NORMAL
        return tk.NORMAL if self._backup_may_be_offered() else tk.DISABLED

    def _backup_may_be_offered(self) -> bool:
        """Return True if a click on Review Changes may offer the backup of src/plc.

        Call this only while src/plc holds no edits. The answer comes from the check that
        ``_offer_backup`` makes (``backup_differs_from_click``). That check exports the
        backup, so it runs on a thread. The session keeps the answer
        (``ConnectionSession.backup_offer``) until the build, CLICK's save or the backup's
        time changes. A build, ``clicknick-cli backup`` and ``clicknick-cli restore`` each
        change the time of the backup. Until the check returns, this returns True, and a
        click makes the check itself. When the check returns, the main window refreshes.
        """
        from .services.project_workspace import plc_backup_time

        session = self._app._project_session()
        analysis = getattr(session, "analysis", None)
        project_dir = getattr(analysis, "project_dir", None)
        if session is None or project_dir is None:
            return False
        click_dir = session.saved_program().csv_dir
        if click_dir is None:
            return False
        backup_time = plc_backup_time(project_dir)
        key = (project_dir, click_dir, getattr(analysis, "generation", None), backup_time)
        if session.backup_offer is not None and session.backup_offer[0] == key:
            return session.backup_offer[1]
        if backup_time is None:
            session.backup_offer = (key, False)
            return False
        session.backup_offer = (key, True)
        post = self._app.post_to_ui

        def check() -> None:
            from .live.rung_commands import backup_differs_from_click

            try:
                differs = backup_differs_from_click(project_dir, click_dir)
            except Exception:  # noqa: BLE001 - a click makes the check again and reports it
                differs = True
            # If ClickNick closed while the check ran, the post is dropped.
            post(lambda: self._backup_checked(session, key, differs))

        threading.Thread(target=check, name="clicknick-backup-check", daemon=True).start()
        return True

    def _backup_checked(
        self, session: ConnectionSession, key: tuple[object, ...], differs: bool
    ) -> None:
        """Keep the answer of the backup check for *key* on *session*, and refresh the window."""
        if session.backup_offer is None or session.backup_offer[0] != key:
            return
        session.backup_offer = (key, differs)
        self._app._request_ui_refresh()

    def populate_options_menu(self, menu: tk.Menu) -> None:
        """Add active-directory commands to the Workspace options menu."""
        self.add_open_entry(menu)
        menu.add_separator()
        menu.add_command(label="View/Setup Workspace...", command=self.open_setup_window)
        menu.add_command(label="Restore Edits from Backup...", command=self.restore_edits)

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
            reply = app._live_server.dispatch_now("rung apply")
        except Exception as exc:
            messagebox.showerror(
                "Review Changes", f"Could not open Review Changes: {exc}", parent=app.root
            )
            app._update_status("Could not open Review Changes", "error")
            return
        from .live.tag_commands import TAGS_NOT_STAGED

        # The rungs go on to Review Changes. The user must hear that the tag edits did not.
        for line in reply.splitlines():
            if line.startswith(f"NOTE: {TAGS_NOT_STAGED}"):
                messagebox.showwarning(
                    "Review Changes", line.removeprefix("NOTE: "), parent=app.root
                )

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

        session.reload_workspace_from_click(app.post_to_ui, _finished)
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

    def choose_home(self, choice: str) -> None:
        """Save the user's pick in Workspace setup's "Where new workspaces go" group.

        *choice* is "one" for one folder for all PLCs, or "each" for a folder for each PLC.
        One folder takes the folder that the group shows (``_setup_view``). Then pair the
        project again with the answer (``_pair_after_choice``). If the choice is the one
        saved already, do nothing.
        """
        from .services.settings_file import WorkspaceHome

        current, error = self._workspace_home()
        if error is not None:
            return
        if choice == "each":
            home = WorkspaceHome()
        else:
            home = WorkspaceHome(self._shown_home_folder(current))
        if home != current:
            self._save_home(home)

    def change_home_folder(self) -> None:
        """Ask for the folder for all PLCs, from Workspace setup's Change... button.

        The answer also chooses one folder for all PLCs. If the user picks a folder, pair
        the project again with it (``_pair_after_choice``).
        """
        from .services.settings_file import WorkspaceHome

        session = self._app._session
        if session is None:
            return
        window = session.setup_window
        current, error = self._workspace_home()
        if error is not None:
            return
        folder = self._shown_home_folder(current)
        selected = filedialog.askdirectory(
            title="Choose the folder for all your PLCs' workspaces",
            initialdir=folder if folder.is_dir() else folder.parent,
            mustexist=False,
            parent=self._setup_parent(),
        )
        if not selected or not self._setup_unchanged(session, window):
            return
        home = WorkspaceHome(Path(selected))
        if home != current:
            self._save_home(home)

    @staticmethod
    def _shown_home_folder(home: WorkspaceHome | None) -> Path:
        """Return the folder for all PLCs in *home*, or ClickNick's default folder."""
        from .services.workspace_mirror import default_workspace_home

        if home is not None and home.folder is not None:
            return home.folder
        return default_workspace_home()

    def _save_home(self, home: WorkspaceHome) -> None:
        """Save *home* as where ClickNick makes new workspaces, and pair the project again."""
        app = self._app
        app.settings.set_workspace_home(home)
        session = app._session
        if session is not None:
            self._pair_after_choice(session, home)
        self.refresh_setup_window()

    def _pair_after_choice(self, session: ConnectionSession, home: WorkspaceHome) -> None:
        """Pair *session*'s project again with *home*, the answer that the user just chose.

        If the new pairing offers a workspace in the folder for all PLCs, ask at once whether
        to make it (``ask_to_add_workspace``), through the dialog queue. The user has just
        chosen that folder, so ClickNick asks even if the connect asked already. If
        ``_pair_again`` made no new pairing, ask nothing. An offer that the project held
        before the choice may name a folder in the old answer. Ask nothing either when
        ``_adds_nothing`` returns True.
        """
        fresh = self._pair_again(session, home.folder)
        if fresh is None or session.pairing is not fresh or self._adds_nothing(session):
            return
        if fresh.offer is not None or fresh.offer_home is not None:
            self._app._dialogs.show(lambda: self.ask_to_add_workspace(session))

    def _pair_again(
        self,
        session: ConnectionSession,
        home: Path | None,
        home_error: UnreadableFileError | None = None,
    ) -> WorkspacePairing | None:
        """Pair *session*'s project again, as a connect does (``workspace_pairing``).

        Workspace setup calls this when it opens, because the PLC name, the answer to where
        workspaces go, or a file that could not be read may have changed since the connect.
        So does a new answer to where workspaces go (``_pair_after_choice``). *home* and
        *home_error* are as in ``pair_workspace``.

        Do nothing if the project has a workspace, waits for an answer, has known workspaces
        to choose from, or waits for a build to end before its workspace is made. Then
        return None. Otherwise return the new pairing, which is used as ``_take_pairing``
        says. This method asks nothing about the pairing's offer.
        """
        pairing = session.pairing
        if (
            pairing.config is not None
            or pairing.matches
            or pairing.unconfirmed is not None
            or session.workspace_after_build is not None
        ):
            return None
        fresh = session.workspace_pairing(home, home_error)
        self._take_pairing(session, fresh)
        return fresh

    def _take_pairing(self, session: ConnectionSession, fresh: WorkspacePairing) -> None:
        """Make *fresh* the pairing of *session*'s project.

        If *fresh* pairs a workspace once ClickNick has read CLICK's database, the project
        uses it and builds into it. If the workspace was made for another project file, ask
        whether this project uses it too (``ask_to_share_workspace``).
        """
        app = self._app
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

    @staticmethod
    def _adds_nothing(session: ConnectionSession) -> bool:
        """Return True when ClickNick offers to make no workspace for *session*'s project.

        ClickNick offers none once the project has a workspace, and none while a workspace
        that the user said Yes to waits for a build (``workspace_after_build``). It offers
        none either once Find Existing... has read a workspace for the PLC during this
        connection (``found_workspace``). The user has just seen that workspace, so a second
        one would surprise them. Choose Folder... still makes one.
        """
        return (
            session.pairing.config is not None
            or session.workspace_after_build is not None
            or session.found_workspace is not None
        )

    def ask_to_add_workspace(self, session: ConnectionSession) -> None:
        """Ask whether to make the workspace that *session*'s pairing offers, and make it on Yes.

        The offer is ``session.pairing.offer``, the PLC's folder in the folder for all PLCs.
        If the project has no PLC name, the pairing holds only the folder for all PLCs
        (``offer_home``), and one window asks for the name too (``_name_and_add``).

        ``_open_connection_session`` queues this question once for each connection.
        ``_pair_after_choice`` asks it when the user chooses where workspaces go. Ask
        nothing if the session has closed, if the pairing has no offer by then, or if
        ``_adds_nothing`` returns True. Drop the answer if the session closed or the offer
        changed while the question was open. If the user answers No, ClickNick writes
        nothing, and the project keeps the temporary workspace. Yes makes the workspace
        (``_add_workspace``).
        """
        app = self._app
        pairing = session.pairing
        if app._session is not session or self._adds_nothing(session):
            return
        offer = pairing.offer
        if offer is None:
            if pairing.offer_home is not None:
                self._name_and_add(session, pairing.offer_home)
            return
        add = messagebox.askyesno(
            "Workspace",
            f'Add PLC "{offer.plc_name}" to your workspace folder?\n\n'
            f"ClickNick will make its workspace at {offer.workspace_path} and copy the "
            "temporary workspace into it. If you choose No, this project uses a temporary "
            "workspace. You can make one later in Workspace > View/Setup Workspace.",
            parent=self._setup_parent(),
        )
        if not add or app._session is not session:
            return
        if session.pairing.offer != offer or self._adds_nothing(session):
            return
        self._add_workspace(session, offer)

    def _name_and_add(self, session: ConnectionSession, home: Path) -> None:
        """Ask for the PLC name of *session*'s project and whether to add the PLC to *home*.

        One window asks both (``views/add_plc_dialog.py``). The name must pass
        ``validate_click_name``, and Windows must allow a folder of that name. Otherwise the
        window says why and stays open. Yes writes the name to Project.ini, as
        ``_ensure_plc_name`` does, and pairs the project again with it. If the PLC has a
        workspace, the project uses it (``_take_pairing``). Otherwise ClickNick makes the
        workspace that the pairing offers, without a second question (``_add_workspace``).
        If the pairing offers none, an error box says why. No writes nothing.
        """
        from pyclickplc.project import read_plc_name, write_plc_name
        from pyclickplc.validation import validate_click_name

        from .services.workspace_mirror import pair_workspace, workspace_folder_name
        from .views.add_plc_dialog import ask_to_name_and_add

        app = self._app

        def accept(name: str) -> str | None:
            is_valid, error = validate_click_name(name)
            if not is_valid:
                return error
            try:
                workspace_folder_name(name)
            except ValueError:
                return (
                    f'Windows keeps the name "{name}" for a device, so no folder can have it. '
                    "Enter another name."
                )
            if app._session is not session:
                # The project closed or changed. The answer is dropped after the window closes.
                return None
            # The connect may have found no name only because Project.ini could not be read
            # then. Never write over a name that the file holds.
            try:
                current = read_plc_name(session.project_ini)
            except (OSError, ValueError) as exc:
                return f"Could not read Project.ini: {exc}"
            if current:
                return (
                    f'This project has the PLC name "{current}" already. Choose No, then open '
                    "Workspace setup to add the PLC."
                )
            try:
                write_plc_name(session.project_ini, name)
            except (OSError, ValueError) as exc:
                return f"Could not write the PLC name to Project.ini: {exc}"
            return None

        name = ask_to_name_and_add(self._setup_parent(), home, accept)
        if name is None or app._session is not session or self._adds_nothing(session):
            return
        app.plc_name_var.set(name)
        fresh = pair_workspace(name, session.click.filename, home)
        self._take_pairing(session, fresh)
        if fresh.offer is not None:
            self._add_workspace(session, fresh.offer)
        elif fresh.config is None and fresh.unconfirmed is None and fresh.error:
            messagebox.showerror("Workspace", fresh.error, parent=self._setup_parent())

    def _add_workspace(self, session: ConnectionSession, offer: ProjectWorkspaceConfig) -> None:
        """Make the offered workspace, copy the temporary workspace into it, and use it.

        This does what ``_apply_setup`` does for a folder that the user picked, with two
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
            messagebox.showerror("Workspace", error, parent=self._setup_parent())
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
                parent=self._setup_parent(),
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
        """Hold *config* as *session*'s choice in Workspace setup, until it is applied or dropped.

        The pairing is left as it is. ``_apply_setup`` pairs *config* only if the user applies it.
        """
        session.pending_workspace = config
        self.refresh_setup_window()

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
        """Ask whether to apply the choice that a folder picker or the list just returned.

        Yes applies the choice (``_apply_setup``). Afterwards the choice is dropped, whether
        or not it was applied. If *config* is the paired workspace and its `.clicknick.toml`
        still exists, this method asks nothing and applies nothing. If the folder already
        contains files, or cannot be listed, or `_apply_setup` will refuse because of the
        earlier save's build error, this method asks nothing and calls `_apply_setup`. That
        method asks about the workspace in the folder, or shows the refusal or the error.
        """
        self._apply_if_confirmed(session, window, config)
        # Workspace setup has no place to show a choice that waits to be applied. So the
        # choice is dropped here, whether or not it was applied.
        if self._setup_unchanged(session, window):
            session.pending_workspace = None
            self.refresh_setup_window()

    @staticmethod
    def _switches(session: ConnectionSession, config: ProjectWorkspaceConfig) -> bool:
        """Return True if *config* would replace the workspace that *session*'s project uses.

        Only Use Another Workspace... offers such a choice, because **Set up this PLC**
        shows only while the project has no workspace. *config* at the paired folder makes
        that workspace again and is not a switch.
        """
        current = session.pairing.config
        return current is not None and not _same_folder(
            current.workspace_path, config.workspace_path
        )

    def _apply_if_confirmed(
        self, session: ConnectionSession, window, config: ProjectWorkspaceConfig
    ) -> None:
        """Ask whether to apply *config*, as ``_offer_to_apply`` says, and apply it on Yes.

        A choice from Use Another Workspace... (``_switches``) asks nothing here.
        ``_apply_setup`` asks its own question.
        """
        if config == session.pairing.config and config.sidecar_path.is_file():
            return
        if self._switches(session, config):
            self._apply_setup()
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
        session.found_workspace = config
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

        from .services.unreadable_file import UnreadableFileError
        from .services.workspace_mirror import (
            ProjectWorkspaceConfig,
            enclosing_workspace,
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
                holder = enclosing_workspace(workspace_path)
            except (OSError, UnreadableFileError) as exc:
                messagebox.showerror(
                    "Workspace", f"Could not check {workspace_path}: {exc}", parent=parent
                )
                return
            if holds_files:
                messagebox.showerror("Workspace", _holds_files(workspace_path), parent=parent)
                return
            if holder is not None:
                messagebox.showerror(
                    "Workspace",
                    f"{workspace_path} is inside the workspace at {holder}. A build of that "
                    "workspace may delete it.\n\nChoose a folder that is not inside a workspace.",
                    parent=parent,
                )
                return
            config = ProjectWorkspaceConfig(
                plc_name=plc_name,
                workspace_path=workspace_path,
            )
        self._set_pending(session, config)
        self._offer_to_apply(session, window, config)

    def _on_config_selected(self, selected: str) -> None:
        """Offer to use the known workspace at *selected*, which the user picked in the list."""
        session = self._app._session
        if session is None:
            return
        config = next(
            (match for match in session.pairing.matches if str(match.workspace_path) == selected),
            None,
        )
        if config is not None:
            self._set_pending(session, config)
            self._offer_to_apply(session, session.setup_window, config)

    def _apply_setup(self) -> None:
        """Make the selected durable directory the active project workspace.

        The locator then forgets every workspace whose sidecar is missing. Only a choice
        that the user applies here does that.

        While the project uses a temporary workspace, ClickNick copies it into the chosen
        folder (``sync_workspace_to_mirror``). While the project has a workspace, the choice
        comes from Use Another Workspace... and must be an existing workspace. ClickNick
        then copies nothing, and leaves the workspace that the project used as it is. The
        next build fills the chosen workspace's generated files.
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
        current = session.pairing.config
        switching = self._switches(session, config)
        source = self.source_dir()
        changing_location = not switching and source is not None and source.resolve() != mirror_path
        # Refuse before asking for a PLC name, because the name is written into CLICK's folder.
        build_error = None if switching else self.refused_for_earlier_save(mirror_path)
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
        if switching and not has_sidecar:
            messagebox.showerror(
                "Use Another Workspace",
                f"{mirror_path} holds no workspace now. It has no .clicknick.toml.",
                parent=dialog_parent,
            )
            return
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
        if switching and current is not None:
            confirmed = messagebox.askokcancel(
                "Use Another Workspace?",
                f"This project will use the workspace at {mirror_path}.\n\n"
                f"The workspace at {current.workspace_path} stays where it is, and ClickNick "
                "changes nothing in it.\n\n"
                f"The next build writes into {mirror_path}. {_BUILD_REPLACES}",
                parent=dialog_parent,
            )
            if not confirmed or not self._setup_unchanged(session, window):
                return
            if session.pairing.config != current:
                return
        elif holds_files:
            confirmed = messagebox.askokcancel(
                "Use Existing Workspace Folder?",
                f"Use the workspace at {mirror_path}?\n\n{_BUILD_REPLACES}",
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
            if not switching:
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

        session.use_workspace(config)
        session.record_rung_stage(0)
        app._request_ui_refresh()
        app._update_status(f"Workspace configured: {mirror_path}", "connected")
        app._start_analysis_build()

    def close_setup_window(self) -> None:
        """Close Workspace setup, dropping the choice not applied yet."""
        session = self._app._session
        self._setup_view = None
        if session is not None:
            session.close_setup_window()

    def _setup_view_state(self, session: ConnectionSession) -> SetupView:
        """Return what Workspace setup shows for *session*'s project."""
        from .views.workspace_setup_window import SetupView

        pairing = session.pairing
        config = pairing.config
        home, home_error = self._workspace_home()
        add_button = None
        add_detail = ""
        if not self._adds_nothing(session):
            if pairing.offer is not None:
                folder = pairing.offer.workspace_path
                add_button = f"Add to {folder.parent.name or folder.parent} folder"
                add_detail = f"Makes {folder}"
            elif pairing.offer_home is not None:
                folder = pairing.offer_home
                add_button = f"Add to {folder.name or folder} folder"
                add_detail = f"Asks for a PLC name, then makes a folder for the PLC in {folder}"
        if home is None:
            choice = ""
        else:
            choice = "one" if home.folder is not None else "each"
        return SetupView(
            plc_name=session.plc_name(),
            workspace=config.workspace_path if config is not None else None,
            note=pairing.error or "",
            add_button=add_button,
            add_detail=add_detail,
            known=tuple(str(match.workspace_path) for match in pairing.matches if match != config),
            home_choice=choice,
            home_folder=self._shown_home_folder(home),
            home_error=None
            if home_error is None
            else f"{home_error}. ClickNick keeps this choice in that file. Repair or delete "
            "the file to change it.",
        )

    def refresh_setup_window(self) -> None:
        """Show the connected project's workspace in Workspace setup, if the window is open.

        ``ClickNickApp._refresh_ui`` calls this, so the window follows every change that
        requests a refresh.
        """
        view = self._setup_view
        if view is None:
            return
        session = self._app._session
        if session is None or session.setup_window is not view.window:
            self._setup_view = None
            return
        try:
            view.show(self._setup_view_state(session))
        except tk.TclError:
            # The window is being destroyed
            self._setup_view = None

    def _add_from_setup(self) -> None:
        """Make the workspace that the pairing offers, from Workspace setup's add button.

        This does what Yes to the question at connect does (``ask_to_add_workspace``). If
        the project has no PLC name, the same window asks for it (``_name_and_add``).
        """
        session = self._app._session
        if session is None:
            return
        pairing = session.pairing
        if self._adds_nothing(session):
            return
        if pairing.offer is not None:
            self._add_workspace(session, pairing.offer)
        elif pairing.offer_home is not None:
            self._name_and_add(session, pairing.offer_home)
        self.refresh_setup_window()

    def _open_paired_folder(self) -> None:
        """Open the paired workspace's folder in File Explorer, from Workspace setup."""
        self._open_folder(
            self.configured_dir(),
            title="Open Folder",
            unavailable="Workspace folder is not available",
        )

    def _move_refusal(self, session: ConnectionSession) -> str | None:
        """Return why ClickNick cannot move *session*'s workspace now, or None if it can."""
        simulation = session.simulation
        if simulation is not None and simulation.enabled:
            return "The simulation runs from this workspace. Stop it in the Test group first."
        if session.simulator is not None:
            return "The Simulator shows this workspace. Close the Simulator first."
        if self._building(session) or session.build_running:
            return "ClickNick is building the workspace. Try again when it finishes."
        if self._app._workspace_review_open():
            return "Review Changes shows files in this workspace. Close Review Changes first."
        return None

    def _move_or_rename(self) -> None:
        """Move or rename the paired workspace's folder, from Workspace setup's This PLC group.

        A window asks for the folder to move into and the new name. It starts with the
        folder that holds the workspace and the PLC's folder name (``workspace_folder_name``).
        ``move_workspace`` moves the folder and updates the locator. The project then uses the
        workspace at its new folder, with no build (``ConnectionSession.workspace_moved``).

        The move is refused while the simulation runs or the Simulator is open, while a build
        runs, and while Review Changes shows the workspace's files. If the move fails, the
        window shows why and stays open. The workspace then stays where it was. If the folder
        moved and ClickNick could neither record the move nor move the folder back
        (``WorkspaceLostError``), the project drops the workspace
        (``ConnectionSession.workspace_moved``). Workspace setup then offers the folder in
        **Set up this PLC**.
        """
        from .services.unreadable_file import UnreadableFileError
        from .services.workspace_mirror import (
            ProjectWorkspaceConfig,
            WorkspaceLostError,
            move_workspace,
            workspace_folder_name,
        )
        from .views.move_workspace_dialog import ask_where_to_move

        app = self._app
        session = app._session
        config = session.pairing.config if session is not None else None
        if session is None or config is None:
            return
        window = session.setup_window
        parent = self._setup_parent()
        refusal = self._move_refusal(session)
        if refusal is not None:
            messagebox.showerror("Move or Rename Workspace", refusal, parent=parent)
            return
        try:
            name = workspace_folder_name(config.plc_name)
        except ValueError:
            name = config.workspace_path.name
        leftover: list[str] = []

        def accept(target: Path) -> str | None:
            if not self._setup_unchanged(session, window):
                return "CLICK closed or opened another project. ClickNick moved nothing."
            if session.pairing.config != config:
                return (
                    "The project uses another workspace now. ClickNick moved nothing. Close "
                    "this window and open Move or Rename... again."
                )
            refusal = self._move_refusal(session)
            if refusal is not None:
                return refusal
            session.save_simulator_settings()
            try:
                moved = move_workspace(config, target)
            except UnreadableFileError as exc:
                fix = (
                    "Repair or delete the file."
                    if exc.damaged
                    else "If another program has the file open, close it."
                )
                return f"{exc}. ClickNick moved nothing. {fix}"
            except WorkspaceLostError as exc:
                lost = ProjectWorkspaceConfig(config.plc_name, exc.workspace, config.project_files)
                session.workspace_moved(
                    lost,
                    error=f"The workspace is at {exc.workspace}, but ClickNick could not record "
                    'it there. To use it again, pick it under "Use an existing one".',
                )
                app._update_status(f"Could not record the workspace at {exc.workspace}", "error")
                app._request_ui_refresh()
                return str(exc)
            except ValueError as exc:
                return str(exc)
            except OSError as exc:
                return f"Could not move the workspace to {target}: {exc}"
            session.workspace_moved(moved.config)
            if moved.leftover is not None:
                leftover.append(moved.leftover)
            app._update_status(f"Moved the workspace to {moved.config.workspace_path}", "connected")
            app._request_ui_refresh()
            return None

        ask_where_to_move(parent, config.workspace_path, name, accept)
        if leftover:
            messagebox.showwarning(
                "Move or Rename Workspace", leftover[0], parent=self._setup_parent()
            )

    def open_setup_window(self) -> None:
        """Open Workspace setup for the connected project.

        The window belongs to the connected session and closes with it. If the user has not
        chosen where ClickNick makes new workspaces, ask first. If the settings file cannot be
        read, ask nothing. An answer pairs the project again, and with one folder for all
        PLCs, ClickNick asks at once whether to add the PLC to it (``_pair_after_choice``).
        If the project has no PLC name, that question asks for one. The window itself opens
        without asking for a name. Its buttons ask for one when they need it.

        A project that has no workspace is then paired again (``_pair_again``), which covers
        a PLC name that the user has just entered and a file that ClickNick could not read at
        connect.
        """
        from .views.workspace_setup_window import SetupActions, WorkspaceSetupWindow

        app = self._app
        session = app._session
        if session is None:
            app._report_no_project_session()
            return
        if session.setup_window is not None:
            try:
                session.setup_window.lift()
                session.setup_window.focus_force()
                return
            except tk.TclError:
                session.setup_window = None

        if self.plc_name():
            # With a name, this only writes it where CLICK 4 shows it, and asks nothing.
            self._ensure_plc_name()
        home, home_error = self._workspace_home()
        if home is None and home_error is None:
            home = self._ask_workspace_home(app.root)
            if app._session is not session:
                return
            if home is not None:
                self._pair_after_choice(session, home)
                if app._session is not session:
                    return
        self._pair_again(session, home.folder if home is not None else None, home_error)
        if app._session is not session:
            return

        def queued(action: Callable[..., None]) -> Callable[..., None]:
            # The buttons open dialogs. The queue holds back the boxes that a build or a Sync
            # opens until those dialogs close (``utils/dialog_queue.py``).
            return lambda *args: app._dialogs.show(lambda: action(*args))

        view = WorkspaceSetupWindow(
            app.root,
            SetupActions(
                open_folder=queued(self._open_paired_folder),
                move=queued(self._move_or_rename),
                add=queued(self._add_from_setup),
                known_selected=queued(self._on_config_selected),
                find_existing=queued(self._select_existing),
                choose_folder=queued(self._select_location),
                choose_home=queued(self.choose_home),
                change_home_folder=queued(self.change_home_folder),
                close=self.close_setup_window,
            ),
        )
        session.setup_window = view.window
        self._setup_view = view
        self.refresh_setup_window()
        app._request_ui_refresh()
