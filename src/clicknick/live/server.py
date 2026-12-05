"""LiveServer: out-of-process command attachment embedded in the GUI.

A background daemon thread accepts localhost connections. Each command is
pushed onto a thread-safe queue and executed on the Tk main thread by a
periodic ``root.after`` drain loop, because tkinter is single-threaded and
the edit triggers observer refreshes that touch widgets.

The socket thread blocks (only itself) on a per-request ``threading.Event``
until the Tk thread has produced a result, then ships it back.

The TCP listener lives for the whole app lifetime (one port), but the *port
file* that advertises it follows the connection: a second, slower ``after``
loop republishes it into the current session directory (the connected CLICK
instance's folder, else the ClickNick fallback) whenever that changes. The loop
also writes the file again if it is missing or unreadable, or if the process that
wrote it is no longer running. If two running ClickNicks share a folder, clients
see the one that published there last.
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable, Mapping
from functools import partial
from multiprocessing.connection import Listener
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..utils.click_temp import scr_files
from .dispatch import DispatchContext, dispatch
from .session import (
    LABEL_FILENAME,
    PORT_FILENAME,
    WORKSPACE_FILENAME,
    PortFile,
    fallback_dir,
    own_port_file,
    read_port_file,
)

if TYPE_CHECKING:
    import tkinter as tk

    from ..connection_session import ConnectionSession
    from ..data.address_store import AddressStore
    from ..services.analysis_service import AnalysisService

# How often the Tk thread drains queued commands (ms). Low for CLI snappiness.
_DRAIN_INTERVAL_MS = 50
# How often the Tk thread re-checks where to advertise the port file (ms).
_ADVERTISE_INTERVAL_MS = 1000
# Max time the socket thread waits for the Tk thread to run a command (s).
_REQUEST_TIMEOUT_S = 60.0
# How many clients can wait to connect while a command runs.
_BACKLOG = 16
# How long the socket thread waits after a failed accept (s).
_ACCEPT_RETRY_S = 0.1


class _Request:
    """One queued command awaiting execution on the Tk thread."""

    __slots__ = ("command", "done", "result")

    def __init__(self, command: str) -> None:
        self.command = command
        self.done = threading.Event()
        self.result: str = "ERROR: timed out waiting for the app"


def _tag_key(tags: Mapping[str, int], store: AddressStore | None, name: str) -> int | None:
    """Return the addr_key of *name* in *tags*, or of the system point that has it as nickname.

    The workspace names a system point by its system tag, so its nickname is not in *tags*.
    """
    key = tags.get(name)
    if key is not None or store is None:
        return key
    from ..services.tag_names import system_tag_keys

    points = store.get_addr_keys_for_nickname(name) & system_tag_keys()
    return next(iter(points)) if len(points) == 1 else None


class LiveServer:
    """TCP command server embedded in the running ClickNick app.

    Args:
        root: The Tk root (used for ``after`` scheduling on the main thread).
        get_store: Callable returning the *current* ``AddressStore`` (or None).
            A callable, not a snapshot, because the store is recreated on
            reconnect/project-switch and is None when nothing is loaded.
        get_session_dir: Callable returning the directory to advertise the port
            file in (or None to advertise nowhere). Re-checked periodically so
            the port file follows the active CLICK connection.
        get_session: Callable returning the connected window's ``ConnectionSession``, or
            None when no window is connected. A command reads it to say why it cannot run.
    """

    def __init__(
        self,
        root: tk.Tk,
        get_store: Callable[[], AddressStore | None],
        get_session_dir: Callable[[], Path | None],
        get_session_label: Callable[[], str | None] | None = None,
        get_analysis: Callable[[], AnalysisService | None] | None = None,
        get_session: Callable[[], ConnectionSession | None] | None = None,
        get_workspace_dir: Callable[[], Path | None] | None = None,
        show_proposal: Callable[[Path, Path, str | None, list[int] | None, bool], None]
        | None = None,
        get_mdb_path: Callable[[], Path | None] | None = None,
        get_synced_pending: Callable[[], int] | None = None,
        get_staged_rungs: Callable[[], int] | None = None,
        record_staged_rungs: Callable[[int], None] | None = None,
        get_pyrung_live_available: Callable[[], bool] | None = None,
        open_editor: Callable[[str], None] | None = None,
    ) -> None:
        self._root = root
        self._get_store = get_store
        self._get_session_dir = get_session_dir
        self._get_session_label = get_session_label
        self._get_analysis = get_analysis
        self._get_session = get_session or (lambda: None)
        self._get_workspace_dir = get_workspace_dir
        self._show_proposal = show_proposal
        self._get_mdb_path = get_mdb_path
        self._get_synced_pending = get_synced_pending
        self._get_staged_rungs = get_staged_rungs
        self._record_staged_rungs = record_staged_rungs
        self._get_pyrung_live_available = get_pyrung_live_available
        self._open_editor = open_editor
        self._listener: Listener | None = None
        self._accept_thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._queue: queue.Queue[_Request] = queue.Queue()
        self._port: int | None = None
        self._drain_after_id: str | None = None
        self._advertise_after_id: str | None = None
        self._own_file: PortFile | None = None
        self._published_dir: Path | None = None
        self._save_prompt_shown = False

    @property
    def port(self) -> int | None:
        return self._port

    def _handle(self, conn: Any) -> None:
        raw = conn.recv_bytes()
        command = raw.decode("utf-8").strip()
        if not command:
            conn.send_bytes(b"ERROR: empty command")
            return

        request = _Request(command)
        self._queue.put(request)
        request.done.wait(timeout=_REQUEST_TIMEOUT_S)
        conn.send_bytes(request.result.encode("utf-8"))

    # -- socket thread ------------------------------------------------------

    def _accept_loop(self) -> None:
        listener = self._listener
        assert listener is not None
        while not self._stop.is_set():
            try:
                conn = listener.accept()
            except OSError:
                # stop() closed the listener, or a client reset its connection.
                self._stop.wait(_ACCEPT_RETRY_S)
                continue
            try:
                self._handle(conn)
            except Exception:
                pass
            finally:
                conn.close()

    def _show_save_prompt(self, title: str, message: str) -> None:
        """Show the save reminder after the drain returns, one at a time.

        The dialog is modal. If it were shown inside the drain, it would hold every
        queued command, and the CLI waiting on this one, until the user closes it.
        """
        if self._save_prompt_shown:
            return
        self._save_prompt_shown = True

        def _show() -> None:
            from tkinter import messagebox

            try:
                messagebox.showinfo(title, message, parent=self._root)
            finally:
                self._save_prompt_shown = False

        self._root.after(0, _show)

    # -- Tk main thread -----------------------------------------------------

    def _build_context(self) -> DispatchContext:
        """Build a fresh dispatch context from current getter values."""
        analysis = self._get_analysis() if self._get_analysis else None
        mdb_path = self._get_mdb_path() if self._get_mdb_path else None
        project_saved = None if mdb_path is None else bool(scr_files(mdb_path.parent))
        resolve_tag = None
        if analysis is not None and analysis.project_tag_to_addr_key:
            # Resolve tag names against the workspace's names. A build that fails after
            # publishing the workspace keeps the previous build's analysis, and that
            # analysis has the previous build's names.
            resolve_tag = partial(_tag_key, analysis.project_tag_to_addr_key, self._get_store())

        show_address_editor = self._open_editor

        show_save_prompt = None
        if self._root is not None:
            show_save_prompt = self._show_save_prompt

        synced_pending = self._get_synced_pending() if self._get_synced_pending else 0
        staged_rungs = self._get_staged_rungs() if self._get_staged_rungs else 0
        pyrung_live_available = (
            self._get_pyrung_live_available() if self._get_pyrung_live_available else False
        )

        return DispatchContext(
            store=self._get_store(),
            resolve_tag=resolve_tag,
            analysis=analysis,
            get_session=self._get_session,
            show_proposal=self._show_proposal,
            show_address_editor=show_address_editor,
            show_save_prompt=show_save_prompt,
            record_staged_rungs=self._record_staged_rungs,
            synced_pending=synced_pending,
            staged_rungs=staged_rungs,
            project_saved=project_saved,
            pyrung_live_available=pyrung_live_available,
        )

    def dispatch_now(self, command: str) -> str:
        """Run a command immediately from the Tk thread.

        Main-window actions use this to share the exact reviewed workflows
        exposed by the live CLI without making a socket round trip.
        """
        return dispatch(self._build_context(), command)

    def _drain(self) -> None:
        """Execute queued commands on the Tk thread, then reschedule."""
        try:
            while True:
                request = self._queue.get_nowait()
                try:
                    ctx = self._build_context()
                    request.result = dispatch(ctx, request.command)
                except Exception as exc:  # noqa: BLE001 - reported back to client
                    request.result = f"ERROR: {exc}"
                finally:
                    request.done.set()
        except queue.Empty:
            pass
        if not self._stop.is_set():
            self._drain_after_id = self._root.after(_DRAIN_INTERVAL_MS, self._drain)

    def _owns_port_file(self) -> bool:
        """Return True if the port file in the published directory is this server's."""
        return (
            self._published_dir is not None
            and self._own_file is not None
            and read_port_file(self._published_dir / PORT_FILENAME) == self._own_file
        )

    def _unpublish(self) -> None:
        """Remove this server's files from the directory they were last published to.

        If another ClickNick wrote the port file there, leave all the files in place.
        """
        if self._published_dir is not None and self._owns_port_file():
            for fname in (PORT_FILENAME, LABEL_FILENAME, WORKSPACE_FILENAME):
                try:
                    (self._published_dir / fname).unlink(missing_ok=True)
                except OSError:
                    pass
        self._published_dir = None

    def _refresh_workspace_metadata(self) -> None:
        """Advertise the active path without coupling it to port discovery."""
        if self._published_dir is None or not self._owns_port_file():
            return
        workspace_file = self._published_dir / WORKSPACE_FILENAME
        workspace = self._get_workspace_dir() if self._get_workspace_dir else None
        if workspace is None:
            workspace_file.unlink(missing_ok=True)
        else:
            workspace_file.write_text(str(workspace), encoding="utf-8")

    def _publish(self, target: Path) -> None:
        """Write the label and port files into *target*."""
        if self._port is None:
            return
        if self._own_file is None:
            self._own_file = own_port_file(self._port)
        # CLICK deletes its folder when its window closes. Only the fallback may be created.
        if target == fallback_dir():
            target.mkdir(parents=True, exist_ok=True)
        # The port file comes last, so the label is in place when a client finds the port.
        label = self._get_session_label() if self._get_session_label else None
        try:
            if label:
                (target / LABEL_FILENAME).write_text(label, encoding="utf-8")
            else:
                (target / LABEL_FILENAME).unlink(missing_ok=True)
        except OSError:
            pass  # The label is only a display name
        (target / PORT_FILENAME).write_text(self._own_file.to_text(), encoding="utf-8")

    def _advertise(self) -> None:
        """Publish if the session dir changed or no running process owns the port file."""
        try:
            target = self._get_session_dir()
        except Exception:
            target = None
        moved = target != self._published_dir
        if moved:
            self._unpublish()
            self._published_dir = target
        if target is None:
            return
        # Leave another running ClickNick's file alone. Otherwise the two would overwrite each
        # other on every tick.
        current = read_port_file(target / PORT_FILENAME)
        if moved or current is None or not current.owner_is_running:
            self._publish(target)
        self._refresh_workspace_metadata()

    def _refresh_advertisement(self) -> None:
        """Check the port file, then reschedule. After an error, the next tick tries again."""
        try:
            self._advertise()
        except Exception:
            pass
        if not self._stop.is_set():
            self._advertise_after_id = self._root.after(
                _ADVERTISE_INTERVAL_MS, self._refresh_advertisement
            )

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        """Open the socket and begin serving + advertising.

        Must be called from the Tk thread (it schedules the ``after`` loops).
        """
        if self._listener is not None:
            return
        self._listener = Listener(("localhost", 0), family="AF_INET", backlog=_BACKLOG)
        self._port = int(self._listener.address[1])

        self._accept_thread = threading.Thread(
            target=self._accept_loop,
            daemon=True,
            name="clicknick-live",
        )
        self._accept_thread.start()
        self._drain_after_id = self._root.after(_DRAIN_INTERVAL_MS, self._drain)
        self._refresh_advertisement()  # publish immediately, then reschedule

    def stop(self) -> None:
        """Stop serving, remove the port file, and close the socket."""
        self._stop.set()
        for after_id in (self._drain_after_id, self._advertise_after_id):
            if after_id is not None:
                try:
                    self._root.after_cancel(after_id)
                except Exception:
                    pass
        self._drain_after_id = None
        self._advertise_after_id = None
        self._unpublish()
        if self._listener is not None:
            self._listener.close()  # unblocks accept() with OSError
            self._listener = None
