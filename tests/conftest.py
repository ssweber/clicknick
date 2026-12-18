"""Shared fixtures."""

from __future__ import annotations

import gc
import itertools
import os
import time
import tkinter as tk
from pathlib import Path

import pytest

_settings_paths = itertools.count()


def _new_root() -> tk.Tk:
    """Create a Tk root. Try again if Tk fails to read init.tcl while other test processes start."""
    for attempt in range(5):
        try:
            return tk.Tk()
        except tk.TclError:
            if attempt == 4:
                raise
            time.sleep(1)
    raise AssertionError("unreachable")


@pytest.fixture(scope="module")
def tk_root():
    """One hidden Tk root per module, for tests that do not make their own.

    Modules that create their own roots destroy them. A root that outlives its module
    breaks the next module's. A machine with no display fails these tests. It does not
    skip them.
    """
    root = _new_root()
    root.withdraw()
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


@pytest.fixture(scope="session")
def _settings_root(tmp_path_factory):
    return tmp_path_factory.mktemp("settings")


def _real_clicknick_files() -> dict[str, tuple[int, int]]:
    """Return the size and mtime of every file under the real %LOCALAPPDATA%/ClickNick."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        return {}
    root = Path(local_app_data) / "ClickNick"
    files = {}
    for path in root.rglob("*"):
        # A running ClickNick writes live/ and compare/ itself.
        if path.relative_to(root).parts[0] in ("live", "compare"):
            continue
        try:
            if path.is_file():
                stat = path.stat()
                files[str(path)] = (stat.st_size, stat.st_mtime_ns)
        except OSError:
            continue
    return files


@pytest.fixture(scope="session", autouse=True)
def _real_local_app_data_is_untouched():
    """Fail the run if a test created, changed or deleted a file under the real ClickNick folder.

    The snapshot is taken before any fixture changes LOCALAPPDATA. It leaves out live/ and
    compare/, which a running ClickNick writes.
    """
    before = _real_clicknick_files()
    yield
    after = _real_clicknick_files()
    changed = sorted(
        path for path in before.keys() | after.keys() if before.get(path) != after.get(path)
    )
    if changed:
        pytest.fail(
            "Tests touched the real %LOCALAPPDATA%/ClickNick folder: "
            + ", ".join(changed)
            + ". A ClickNick that is running can change these files too. "
            "If it was open, rerun the tests.",
            pytrace=False,
        )


@pytest.fixture()
def tk_garbage_collected():
    """Collect garbage only on the main thread while the test runs real pyrung.

    A test that runs real pyrung starts DapService's reader thread. If Python collects a
    ``tkinter.Variable`` on that thread, its ``__del__`` calls Tcl. With no mainloop running,
    tkinter waits about a second for one before it raises, so about ten of them stall the
    reader past the request timeout. This failed in CI on Python 3.14 only. The fixture
    collects before the test, turns the collector off for the test and collects after it.
    """
    gc.collect()
    gc.disable()
    try:
        yield
    finally:
        gc.enable()
        gc.collect()


@pytest.fixture(autouse=True)
def _own_local_app_data(_settings_root, monkeypatch):
    """Point LOCALAPPDATA and APPDATA at a folder of the test's own.

    ClickNick keeps its settings, workspace index, simulator state, snapshots and popup
    flags under %LOCALAPPDATA%/ClickNick. Nothing is created until the test writes it.
    """
    from clicknick.live import session as live_session

    root = _settings_root / str(next(_settings_paths))
    root.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(root))
    monkeypatch.setenv("APPDATA", str(root))
    monkeypatch.setattr(live_session, "_LOCALAPPDATA", root)


class _NoClipboard:
    """Stands in for user32 in ``clicknick.ladder.clipboard``, so that no test uses the real one.

    The clipboard's change count never changes, and it never holds CLICK's rungs. So Review
    Changes never reads the clipboard in a test. A call that would open the clipboard fails
    the test, because it would wipe what the user copied. ``pytest.fail`` is not an
    ``Exception``, so code that catches errors cannot hide the failure.
    """

    def GetClipboardSequenceNumber(self) -> int:  # noqa: N802 - the Windows name
        return 0

    def IsClipboardFormatAvailable(self, _format: int) -> bool:  # noqa: N802
        return False

    def __getattr__(self, name: str):
        pytest.fail(f"A test called the real clipboard ({name}). Fake it.", pytrace=False)


@pytest.fixture(autouse=True)
def _no_real_clipboard(monkeypatch):
    """Keep every test off the real clipboard, through ``clicknick.ladder.clipboard`` or Tk."""
    import win32clipboard

    from clicknick.ladder import clipboard

    def _refuse(*_args):
        pytest.fail("A test opened the real clipboard. Fake it.", pytrace=False)

    monkeypatch.setattr(clipboard, "_user32", _NoClipboard())
    # Each test starts with no copy of ClickNick's own on record
    monkeypatch.setattr(clipboard, "_own_copy", None)
    monkeypatch.setattr(win32clipboard, "OpenClipboard", _refuse)

    # Tk's clipboard is the real one too. Each test gets a clipboard of its own instead, which
    # starts empty, so a test that copies or pastes text never wipes what the user copied.
    held: list[str] = []

    def _clear(_widget, **_options) -> None:
        held.clear()

    def _append(_widget, string, **_options) -> None:
        held.append(str(string))

    def _get(_widget, **_options) -> str:
        if not held:
            raise tk.TclError('CLIPBOARD selection doesn\'t exist or form "STRING" not defined')
        return "".join(held)

    monkeypatch.setattr(tk.Misc, "clipboard_clear", _clear)
    monkeypatch.setattr(tk.Misc, "clipboard_append", _append)
    monkeypatch.setattr(tk.Misc, "clipboard_get", _get)
