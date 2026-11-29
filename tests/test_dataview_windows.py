"""Find the Data Views that CLICK shows in its own windows, from fake window lists.

CLICK 4.00 was observed to show an open Data View in a window of class ``TfrmDataView``,
titled ``Data View -[<file stem>]``.
"""

from __future__ import annotations

from clicknick.detection.dataview_windows import dataview_stems, open_in_click
from clicknick.models.desktop import Window
from clicknick.utils import win32_desktop


def _window(cls: str, title: str) -> Window:
    return Window(hwnd=1, cls=cls, title=title, enabled=True)


WINDOWS = [
    _window("Afx:00810000:8:00010005:00000000:5A230C27", "CLICK Programming Software"),
    _window("TfrmDataView", "Data View -[DvImport]"),
    _window("TfrmDataView", "Data View -[Main Pumps]"),
    _window("TfrmDataView", "Data View"),  # No stem
    _window("#32770", "Data View -[NotADataView]"),  # Another class
]


def test_the_stems_come_from_clicks_data_view_windows_only() -> None:
    assert dataview_stems(WINDOWS) == ["DvImport", "Main Pumps"]


class FakeDesktop:
    """Lists WINDOWS for pid 111, and nothing for any other process."""

    def windows(self, pid: int) -> list[Window]:
        return WINDOWS if pid == 111 else []


def test_open_in_click_ignores_case_and_keeps_the_saved_names(monkeypatch) -> None:
    monkeypatch.setattr(win32_desktop, "Win32ClickDesktop", FakeDesktop)

    found = open_in_click(111, ["dvimport", "Tanks", "MAIN PUMPS"])

    assert found == ["dvimport", "MAIN PUMPS"]
    assert open_in_click(222, ["DvImport"]) == []


def test_open_in_click_finds_nothing_when_the_windows_cannot_be_listed(monkeypatch, caplog) -> None:
    class Broken:
        def windows(self, _pid: int) -> list[Window]:
            raise OSError("access denied")

    monkeypatch.setattr(win32_desktop, "Win32ClickDesktop", Broken)

    assert open_in_click(111, ["DvImport"]) == []
    assert "Could not list CLICK's Data View windows" in caplog.text
