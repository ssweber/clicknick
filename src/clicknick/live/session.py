"""Session discovery for live editing.

A running ClickNick advertises its live TCP port by writing
``clicknick-live.port`` into its *current* session directory:

- the connected CLICK instance's temp folder (next to ``SC_.mdb``), so the
  port file sits with the project it edits and is keyed per instance; or
- a ClickNick-owned fallback (``%LOCALAPPDATA%\\ClickNick\\live``) when no
  CLICK window is connected (e.g. a standalone CSV loaded from disk).

The file also identifies the process that wrote it. A client skips a port file if that process is
not running, or if the file cannot be read. Clients never delete a port file, because a running
ClickNick could take the file over just before the deletion.
Only ``os``, ``pathlib`` and ``ctypes``, so the lightweight CLI need not import pyodbc.
The ``CLICK (hwnd)`` folders are found by ``utils.click_temp``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import NamedTuple

from ..utils.click_temp import temp_root

PORT_FILENAME = "clicknick-live.port"
LABEL_FILENAME = "clicknick-live.label"
WORKSPACE_FILENAME = "clicknick-live.workspace"

_LOCALAPPDATA = Path(os.environ.get("LOCALAPPDATA") or Path.home())


def fallback_dir() -> Path:
    """ClickNick-owned dir for sessions with no connected CLICK window."""
    return _LOCALAPPDATA / "ClickNick" / "live"


def label_for_dir(directory: Path) -> str:
    """Human/CLI label for a session directory.

    Reads ``clicknick-live.label`` if present (contains .ckp stem), otherwise
    falls back to ``CLICK (000A1B2C)`` -> ``000A1B2C``; fallback -> ``standalone``.
    """
    label_file = directory / LABEL_FILENAME
    if label_file.is_file():
        try:
            label = label_file.read_text(encoding="utf-8").strip()
            if label:
                return label
        except OSError:
            pass
    name = directory.name
    if name.startswith("CLICK (") and name.endswith(")"):
        return name[len("CLICK (") : -1]
    return "standalone"


def workspace_for_port_file(port_file: Path) -> Path | None:
    """Read the active workspace advertised beside one live port file."""
    workspace_file = port_file.parent / WORKSPACE_FILENAME
    try:
        value = workspace_file.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return Path(value) if value else None


def iter_session_dirs() -> list[Path]:
    """All directories that may contain a live port file."""
    dirs: list[Path] = []
    temp = temp_root()
    if temp.is_dir():
        dirs.extend(p for p in temp.glob("CLICK (*)") if p.is_dir())
    fb = fallback_dir()
    if fb.is_dir():
        dirs.append(fb)
    return dirs


def process_start_time(pid: int) -> int | None:
    """Return the start time of process *pid*, as a Windows FILETIME number.

    Return None if the process is not running, or if Windows does not let ClickNick open it.
    """
    import ctypes
    from ctypes import wintypes

    process_query_limited_information = 0x1000
    still_active = 259
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    filetime_pointer = ctypes.POINTER(wintypes.FILETIME)
    kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE, *(filetime_pointer,) * 4)

    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return None
    try:
        # A process that ended can still be opened while another process has a handle to it.
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return None
        if exit_code.value != still_active:
            return None
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            return None
        return (created.dwHighDateTime << 32) | created.dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


class PortFile(NamedTuple):
    """The contents of a port file: the live port and the process that listens on it.

    Windows reuses process ids, so the file also stores when the process started.
    """

    port: int
    pid: int
    started: int

    @property
    def owner_is_running(self) -> bool:
        return process_start_time(self.pid) == self.started

    def to_text(self) -> str:
        return f"{self.port} {self.pid} {self.started}"


def own_port_file(port: int) -> PortFile:
    """Return the port file contents for this process, listening on *port*."""
    pid = os.getpid()
    started = process_start_time(pid)
    if started is None:
        raise OSError("Could not read when this process started.")
    return PortFile(port, pid, started)


def read_port_file(path: Path) -> PortFile | None:
    """Read the port file at *path*. Return None if it is missing or cannot be read."""
    try:
        port, pid, started = (int(word) for word in path.read_text(encoding="utf-8").split())
    except (ValueError, OSError):
        return None
    return PortFile(port, pid, started)


def find_sessions() -> list[tuple[str, int, Path]]:
    """Return ``(label, port, port_file)`` for each running live session.

    Skip a port file that cannot be read or whose owner is not running, and leave the file in
    place.
    """
    found: list[tuple[str, int, Path]] = []
    for directory in iter_session_dirs():
        path = directory / PORT_FILENAME
        contents = read_port_file(path)
        if contents is not None and contents.owner_is_running:
            found.append((label_for_dir(directory), contents.port, path))
    return found


def list_sessions() -> list[str]:
    """Labels of all running live sessions."""
    return sorted(label for label, _, _ in find_sessions())


def resolve_address(label: str | None = None) -> tuple[str, int]:
    """Resolve a session *label* (or the sole active one) to ``('localhost', port)``.

    Raises ``FileNotFoundError`` when nothing matches and ``LookupError`` when
    *label* is omitted but several sessions are active.
    """
    sessions = find_sessions()
    if label is not None:
        for lbl, port, _ in sessions:
            if lbl == label:
                return ("localhost", port)
        raise FileNotFoundError(
            f"No running ClickNick has the session {label!r}. Run 'clicknick-cli list' to see"
            " the sessions."
        )
    if not sessions:
        raise FileNotFoundError("Found no running ClickNick. Start ClickNick and try again.")
    if len(sessions) > 1:
        labels = ", ".join(lbl for lbl, _, _ in sessions)
        raise LookupError(f"Multiple sessions are active ({labels}). Pick one with --session.")
    return ("localhost", sessions[0][1])
