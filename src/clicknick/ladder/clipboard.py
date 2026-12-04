"""Clipboard I/O for Click PLC Programming Software.

Uses Win32 API to read/write Click's private clipboard format (format 522).
Requires pywin32.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import re
import time

CLICK_CLIPBOARD_FORMAT = 522  # 0x020A
_CLIPBOARD_OPEN_RETRIES = 20
_CLIPBOARD_OPEN_DELAY_S = 0.05

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_kernel32.GlobalAlloc.restype = ctypes.c_void_p
_kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
_kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
_kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
_user32.SetClipboardData.restype = ctypes.c_void_p
_user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
_user32.OpenClipboard.argtypes = [ctypes.c_void_p]
_user32.GetClipboardOwner.restype = ctypes.c_void_p
_user32.EmptyClipboard.restype = ctypes.c_bool
_user32.CloseClipboard.restype = ctypes.c_bool
_user32.GetClipboardSequenceNumber.restype = ctypes.c_uint32
_user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
_user32.IsClipboardFormatAvailable.restype = ctypes.c_bool
GMEM_MOVEABLE = 0x0002

#: "CLICK Programming Software (Version4.00) - Project.ckp - [Main Program]"
_CLICK_VERSION_RE = re.compile(r"\(Version(\d+)\.")


def find_click_hwnds() -> list[int]:
    """Find all visible Click Programming Software main window handles."""
    import win32gui

    results: list[int] = []

    def callback(hwnd, _):
        if "CLICK Programming Software" in win32gui.GetWindowText(hwnd):
            results.append(hwnd)
        return True

    win32gui.EnumWindows(callback, None)
    # Deterministic ordering simplifies click:<index> selection at call-sites.
    return sorted(results)


def find_click_hwnd() -> int:
    """Find Click Programming Software's main window handle."""

    results = find_click_hwnds()
    if not results:
        raise RuntimeError(
            "Could not find a CLICK Programming Software window. Start CLICK and try again."
        )
    return results[0]


def parse_click_major_version(title: str) -> int | None:
    """Return CLICK's major version from its main window title, or None if the title has none."""
    match = _CLICK_VERSION_RE.search(title)
    return int(match.group(1)) if match else None


def is_click_v4(hwnd: int | None = None) -> bool:
    """Return True if the CLICK window *hwnd* is v4 or later.

    If *hwnd* is None, check the window that ``copy_to_clipboard`` would pick, which is the
    first CLICK found.
    """
    import win32gui

    major = parse_click_major_version(win32gui.GetWindowText(hwnd or find_click_hwnd()))
    return major is not None and major >= 4


def _open_clipboard_with_retry(owner_hwnd: int | None = None) -> None:
    owner = owner_hwnd or 0
    for _ in range(_CLIPBOARD_OPEN_RETRIES):
        if _user32.OpenClipboard(owner):
            return
        time.sleep(_CLIPBOARD_OPEN_DELAY_S)
    if owner_hwnd:
        raise RuntimeError(
            f"Could not open the clipboard for window 0x{owner_hwnd:08X} after "
            f"{_CLIPBOARD_OPEN_RETRIES} attempts. Another program may hold it open. Try again."
        )
    raise RuntimeError(
        f"Could not open the clipboard after {_CLIPBOARD_OPEN_RETRIES} attempts. "
        "Another program may hold it open. Try again."
    )


def clear_clipboard(owner_hwnd: int | None = None) -> None:
    """Clear all clipboard formats with retry for transient clipboard locks."""
    _open_clipboard_with_retry(owner_hwnd)
    try:
        if not _user32.EmptyClipboard():
            raise RuntimeError(
                "Could not empty the clipboard. The Windows call EmptyClipboard failed."
            )
    finally:
        _user32.CloseClipboard()


def _copy_failed(call: str) -> str:
    """Return the error text for a copy to the clipboard in which the Windows *call* failed."""
    return f"Could not copy the rungs to the clipboard. The Windows call {call} failed."


def copy_to_clipboard(data: bytes, owner_hwnd: int | None = None) -> None:
    """Place bytes on clipboard in Click's private format.

    Args:
        data: Clipboard payload bytes.
        owner_hwnd:
            - None: auto-spoof first CLICK window HWND (current behavior).
            - 0: no owner spoof (OpenClipboard(0)).
            - non-zero: explicit owner HWND.
    """
    hwnd = find_click_hwnd() if owner_hwnd is None else owner_hwnd
    _open_clipboard_with_retry(hwnd)
    try:
        if not _user32.EmptyClipboard():
            raise RuntimeError(_copy_failed("EmptyClipboard"))

        hmem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hmem:
            raise RuntimeError(_copy_failed("GlobalAlloc"))

        ptr = _kernel32.GlobalLock(hmem)
        if not ptr:
            _kernel32.GlobalFree(hmem)
            raise RuntimeError(_copy_failed("GlobalLock"))

        ctypes.memmove(ptr, data, len(data))
        _kernel32.GlobalUnlock(hmem)

        if not _user32.SetClipboardData(CLICK_CLIPBOARD_FORMAT, hmem):
            _kernel32.GlobalFree(hmem)
            raise RuntimeError(_copy_failed("SetClipboardData"))
    finally:
        _user32.CloseClipboard()
    global _own_copy
    _own_copy = clipboard_sequence()


# The clipboard's change count just after this process last wrote CLICK's rungs to it
_own_copy: int | None = None


def clipboard_sequence() -> int:
    """Return the number that Windows adds 1 to at each change of the clipboard.

    The call does not open the clipboard and does not read what is on it.
    """
    return int(_user32.GetClipboardSequenceNumber())


def holds_click_rungs() -> bool:
    """Return whether the clipboard holds CLICK's own format. The clipboard stays closed."""
    return bool(_user32.IsClipboardFormatAvailable(CLICK_CLIPBOARD_FORMAT))


def holds_own_copy() -> bool:
    """Return whether the clipboard still holds the rungs that this process last copied.

    ``copy_to_clipboard`` writes them, for Review Changes and for Load Ladder CSV. Another
    process, such as ``clicknick-rung load``, is not seen. The clipboard stays closed.
    """
    return _own_copy is not None and _own_copy == clipboard_sequence()


def read_from_clipboard() -> bytes:
    """Read Click clipboard data.

    Raises RuntimeError if Click's clipboard format is not present.
    """
    import win32clipboard

    win32clipboard.OpenClipboard()
    try:
        raw = win32clipboard.GetClipboardData(CLICK_CLIPBOARD_FORMAT)
        return bytes(raw) if not isinstance(raw, bytes) else raw
    except TypeError:
        raise RuntimeError(
            "The clipboard holds no CLICK rungs. Copy the rungs in CLICK first."
        ) from None
    finally:
        win32clipboard.CloseClipboard()
