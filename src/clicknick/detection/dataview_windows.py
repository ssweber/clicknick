"""Find the Data Views that a CLICK window has open in its own Data View windows.

If a Data View is open in CLICK, a File > Save in CLICK was observed to write CLICK's own copy
of the .cdv over the file that ClickNick saved. Closing the Data View window in CLICK first
kept ClickNick's file. CLICK 4.00 was observed to show each open Data View in a window of
class ``TfrmDataView``, titled ``Data View -[<file stem>]``, that CLICK's main window owns.
"""

from __future__ import annotations

import logging
import os
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

    from ..models.desktop import Window

logger = logging.getLogger(__name__)

DATAVIEW_WINDOW_CLASS = "TfrmDataView"
_DATAVIEW_TITLE = re.compile(r"Data View -\[(.+)\]")


def dataview_stems(windows: Iterable[Window]) -> list[str]:
    """Return the file stem of each Data View that *windows* shows, in their order."""
    stems = []
    for window in windows:
        if window.cls != DATAVIEW_WINDOW_CLASS:
            continue
        match = _DATAVIEW_TITLE.fullmatch(window.title)
        if match:
            stems.append(match.group(1))
    return stems


def open_in_click(pid: int, stems: Iterable[str]) -> list[str]:
    """Return each of *stems* that the CLICK process *pid* has open in a Data View window.

    The stems compare as Windows compares file names, ignoring case. If the windows cannot be
    listed, log the error and return an empty list.
    """
    try:
        from ..utils.win32_desktop import Win32ClickDesktop

        shown = dataview_stems(Win32ClickDesktop().windows(pid))
    except Exception:
        logger.exception("Could not list CLICK's Data View windows")
        return []
    open_stems = {os.path.normcase(stem) for stem in shown}
    return [stem for stem in stems if os.path.normcase(stem) in open_stems]
