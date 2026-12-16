"""Find the ladder grids that a CLICK window shows, and whether another window covers part of one.

CLICK's main window holds an MDIClient. Each open program has a window in it, and the
program's name is that window's title. The user can tile or cascade the program windows, so
several grids can show at once. The ladder grid is the program window's visible child whose
class starts with ``AfxFrameOrView``. In CLICK 2.60, 3.71 and 4.00, the active program window
was observed to be the first child of the MDIClient. CLICK 2.60 was observed to use the class
``AfxFrameOrView42u``, and CLICK 3.71 and 4.00 ``AfxFrameOrView100u``.

The lookup of the grids sends CLICK no message, so a CLICK that hangs cannot hang ClickNick.
``capture_screen`` reads the grid's pixels from the screen and sends CLICK no message either.
"""

from __future__ import annotations

import ctypes
from collections.abc import Collection
from ctypes import wintypes
from dataclasses import dataclass
from functools import cache
from typing import Literal

import win32con
import win32gui

_MDI_CLIENT = "MDIClient"
_GRID_CLASS = "AfxFrameOrView"

# What lies over part of a grid: nothing (""), another of CLICK's windows, or another program
Cover = Literal["", "click", "other"]


@dataclass(frozen=True)
class LadderGrid:
    """The ladder grid of a program window in CLICK."""

    # The title of the program's window, which is CLICK's name for the program
    title: str
    # The edges of the grid's client area on the screen
    left: int
    top: int
    right: int
    bottom: int
    # The grid's window
    hwnd: int = 0


def _children(parent: int) -> list[int]:
    """Return the child windows of *parent*, from the top of the z-order down."""
    found = []
    child = win32gui.GetWindow(parent, win32con.GW_CHILD)
    while child:
        found.append(child)
        child = win32gui.GetWindow(child, win32con.GW_HWNDNEXT)
    return found


def _grid(program: int) -> LadderGrid | None:
    """Return the ladder grid of the program window *program*, or None if it shows none."""
    # A program window minimised inside CLICK stays visible, as a title bar at the bottom
    if not win32gui.IsWindowVisible(program) or win32gui.IsIconic(program):
        return None
    grids = [
        child
        for child in _children(program)
        if win32gui.GetClassName(child).startswith(_GRID_CLASS) and win32gui.IsWindowVisible(child)
    ]
    if len(grids) != 1:
        return None
    grid = grids[0]
    _left, _top, width, height = win32gui.GetClientRect(grid)
    # CLICK runs without DPI awareness. On a scaled display, the size from GetClientRect may
    # be in CLICK's pixels, not ClickNick's. So both corners go through ClientToScreen.
    left, top = win32gui.ClientToScreen(grid, (0, 0))
    right, bottom = win32gui.ClientToScreen(grid, (width, height))
    return LadderGrid(win32gui.GetWindowText(program), left, top, right, bottom, grid)


def find_ladder_grids(click_hwnd: int) -> list[LadderGrid]:
    """Return the ladder grids that the CLICK window *click_hwnd* shows, the active one first.

    Return an empty list if the window is gone, hidden or minimised. A program window that is
    minimised inside CLICK, or that shows no single grid, has no grid in the list. If the
    active program window has none, the list is empty, because the strip has no grid to fall
    back on.
    """
    try:
        if not win32gui.IsWindowVisible(click_hwnd) or win32gui.IsIconic(click_hwnd):
            return []
        client = win32gui.FindWindowEx(click_hwnd, 0, _MDI_CLIENT, None)
        if not client:
            return []
        grids = [_grid(program) for program in _children(client)]
        if not grids or grids[0] is None:
            return []
        return [grid for grid in grids if grid is not None]
    except win32gui.error:
        # The window closed during the lookup
        return []


def cover(
    grid_hwnd: int, left: int, top: int, right: int, bottom: int, *, skip: Collection[int] = ()
) -> Cover:
    """Return what lies over the rectangle on the grid *grid_hwnd*.

    Return "" if the grid shows at every point, "click" if another of CLICK's windows lies over
    part of it, and "other" if a window of another program does. A maximised program window
    in CLICK lies over the program windows behind it, so their grids return "click".

    It checks six points: the left end, the middle and the right end of the rectangle, near
    its top and near its bottom. Windows skips a window that the mouse passes through, so the
    strip itself never counts. The strip's buttons take clicks, so Windows finds them. A point
    where a top-level window in *skip* lies counts as a point where the grid shows.
    """
    found: Cover = ""
    xs = (left + 1, (left + right) // 2, right - 2)
    ys = (top + 2, bottom - 3)
    try:
        click = win32gui.GetAncestor(grid_hwnd, win32con.GA_ROOT)
        for x in xs:
            for y in ys:
                hit = win32gui.WindowFromPoint((x, y))
                if hit == grid_hwnd or (hit and win32gui.IsChild(grid_hwnd, hit)):
                    continue
                root = win32gui.GetAncestor(hit, win32con.GA_ROOT) if hit else 0
                if root and root in skip:
                    continue
                if root != click:
                    return "other"
                found = "click"
    except win32gui.error:
        # The grid closed during the check
        return "other"
    return found


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


@cache
def _gdi() -> tuple[ctypes.WinDLL, ctypes.WinDLL]:
    """Return user32 and gdi32, with the types of the functions that ``capture_screen`` calls."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.c_void_p,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.BitBlt.argtypes = [
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.DWORD,
    ]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    return user32, gdi32


def capture_screen(left: int, top: int, width: int, height: int) -> bytes | None:
    """Return the screen's pixels in a rectangle, or None if Windows cannot copy them.

    The pixels come in rows from the top down, four bytes each: blue, green, red and a byte
    that is not used. The copy shows whatever window lies on top at each pixel.
    """
    if width <= 0 or height <= 0:
        return None
    user32, gdi32 = _gdi()
    header = _BitmapInfoHeader()
    header.biSize = ctypes.sizeof(_BitmapInfoHeader)
    header.biWidth = width
    header.biHeight = -height  # Rows from the top down
    header.biPlanes = 1
    header.biBitCount = 32  # Four bytes a pixel at any display depth
    bits = ctypes.c_void_p()
    screen = user32.GetDC(None)
    if not screen:
        return None
    memory = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateDIBSection(screen, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
    try:
        if not memory or not bitmap or not bits.value:
            return None
        previous = gdi32.SelectObject(memory, bitmap)
        copied = gdi32.BitBlt(memory, 0, 0, width, height, screen, left, top, win32con.SRCCOPY)
        gdi32.SelectObject(memory, previous)
        if not copied:
            return None
        return ctypes.string_at(bits.value, width * height * 4)
    finally:
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if memory:
            gdi32.DeleteDC(memory)
        user32.ReleaseDC(None, screen)
