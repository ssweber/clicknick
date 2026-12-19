"""Issue #36: after a Sync into CLICK's database, the connected CLICK window redraws.

The window redraws its nicknames. After the first redraw, a notice explains it, once for
each Windows user. Tools > Redraw Ladder in CLICK > Now redraws by hand and shows no notice.
A Data View save into the connected window's DataView folder redraws too.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pyclickplc.addresses import get_addr_key

from clicknick.app import APP_POST_PUMP_MS, ClickNickApp
from clicknick.config import AppSettings
from clicknick.connection_controller import REDRAW_NOTICE, ConnectionController
from clicknick.connection_session import ClickConnection, ConnectionSession
from clicknick.data.address_store import AddressStore
from clicknick.models.address_row import AddressRow
from clicknick.services import click_redraw
from clicknick.services.click_redraw import RedrawOutcome, RedrawResult
from clicknick.services.settings_file import SavedSettings, read_settings, write_settings
from clicknick.utils import mdb_operations, win32_desktop
from clicknick.utils.dialog_queue import DialogQueue
from clicknick.utils.scheduling import UiInbox

CLICK = ClickConnection("111", 222, "Main.ckp")
C1 = get_addr_key("C", 1)


class FakeRoot:
    """Records after() callbacks so a test can run them."""

    def __init__(self) -> None:
        self.scheduled: list[tuple[int, object]] = []

    def after(self, delay, callback):
        self.scheduled.append((delay, callback))
        return f"after#{len(self.scheduled)}"

    def after_cancel(self, _after_id) -> None:
        pass

    def destroy(self) -> None:
        """Drop every callback. ClickNick has closed, and Tk runs none of them."""
        self.scheduled.clear()

    def run(self, delay: int, limit: int = 1000) -> None:
        """Run the callbacks scheduled with *delay*, and those they schedule with it.

        Fail after *limit* callbacks. A callback that keeps rescheduling itself, such as a redraw
        whose result never comes, then fails the test instead of hanging it.
        """
        ran = 0
        while due := [entry for entry in self.scheduled if entry[0] == delay]:
            for entry in due:
                ran += 1
                if ran > limit:
                    pytest.fail(f"after({delay}) callbacks did not settle in {limit} runs")
                self.scheduled.remove(entry)
                entry[1]()


class DatabaseSource:
    """CLICK's database, as the store sees it."""

    supports_used_field = True
    stored_row = staticmethod(mdb_operations.stored_row)
    is_database = True
    is_read_only = False
    file_path = ""  # There is nothing to monitor.

    def __init__(self) -> None:
        self.rows: dict[int, AddressRow] = {}
        self.fail = False

    def load_all_addresses(self):
        if self.fail:
            raise OSError("database locked")
        return dict(self.rows)

    def save_changes(self, rows, changed_fields):
        for row in rows:
            self.rows[row.addr_key] = AddressRow(
                memory_type=row.memory_type, address=row.address, nickname=row.nickname
            )
        return len(rows)


class CsvSource(DatabaseSource):
    supports_used_field = False
    stored_row = staticmethod(mdb_operations.stored_row)
    is_database = False


class FakeSettings:
    """AppSettings' Auto on Sync, without Tk. The notice has already shown."""

    def __init__(self, redraw_on_sync: bool = True) -> None:
        self.redraw_on_sync = redraw_on_sync
        self.redraw_notice_due = False


def _app(click: ClickConnection | None = CLICK) -> ClickNickApp:
    app = ClickNickApp.__new__(ClickNickApp)
    app.__dict__["_ui_refresh_id"] = None
    app._request_ui_refresh = MagicMock()
    app.root = FakeRoot()
    app._ui = UiInbox(app.root, APP_POST_PUMP_MS)
    app._dialogs = DialogQueue()
    app.settings = FakeSettings()
    app._session = ConnectionSession(click) if click is not None else None
    app._data = None
    app._update_status = MagicMock()
    app.nickname_manager = SimpleNamespace(set_store=MagicMock())
    app._connection = ConnectionController(app)
    return app


def _store(source: DatabaseSource) -> AddressStore:
    store = AddressStore(source)
    store.load_initial_data()
    return store


def _rename(store: AddressStore, nickname: str = "Pump") -> None:
    with store.edit_session("Rename") as session:
        session.set_field(C1, "nickname", nickname)


# -- The Sync hook -----------------------------------------------------------------------


@pytest.fixture
def redraws(monkeypatch) -> MagicMock:
    redraw = MagicMock()
    monkeypatch.setattr(ConnectionController, "redraw_nicknames", redraw)
    return redraw


def test_a_sync_into_clicks_database_redraws_its_nicknames(redraws) -> None:
    app = _app()
    store = _store(DatabaseSource())
    app._open_data(store)
    _rename(store)

    store.save_all_changes()  # The Address Editor's Sync and Sync and Close

    redraws.assert_called_once_with(after_sync=True)


def test_yes_to_the_save_prompt_redraws_too(redraws, monkeypatch) -> None:
    monkeypatch.setattr("tkinter.messagebox.askyesnocancel", lambda *a, **k: True)
    app = _app()
    store = _store(DatabaseSource())
    app._open_data(store)
    _rename(store)

    assert app._close_data(prompt_save=True)

    redraws.assert_called_once_with(after_sync=True)


def test_a_failed_sync_redraws_nothing(redraws) -> None:
    app = _app()
    source = DatabaseSource()
    store = _store(source)
    app._open_data(store)
    _rename(store)
    source.fail = True

    with pytest.raises(OSError):
        store.save_all_changes()

    redraws.assert_not_called()


def test_a_csv_save_redraws_nothing(redraws) -> None:
    app = _app()
    store = _store(CsvSource())
    app._open_data(store)
    _rename(store)

    store.save_all_changes()

    redraws.assert_not_called()


def test_no_redraw_without_a_connected_window(redraws) -> None:
    app = _app(click=None)
    store = _store(DatabaseSource())
    app._open_data(store)
    _rename(store)

    store.save_all_changes()

    redraws.assert_not_called()


def test_with_redraw_ladder_on_sync_off_a_sync_says_how_to_redraw(redraws) -> None:
    app = _app()
    app.settings.redraw_on_sync = False
    store = _store(DatabaseSource())
    app._open_data(store)
    _rename(store)

    store.save_all_changes()

    redraws.assert_not_called()
    app._update_status.assert_called_once_with(
        "✓ Synced into CLICK's database. Use Tools > Redraw Ladder in CLICK > Now "
        "to show the new names in CLICK's ladder",
        "connected",
    )


# -- The notice after the first redraw ---------------------------------------------------


@pytest.fixture
def notices(monkeypatch) -> list:
    """Return the title and text of each notice that ClickNick shows."""
    shown: list = []
    monkeypatch.setattr(
        "clicknick.connection_controller.messagebox.showinfo",
        lambda title, message, **_kwargs: shown.append((title, message)),
    )
    return shown


@pytest.fixture
def fresh(tk_root, tmp_path, desktop) -> SimpleNamespace:
    """Return an app with real AppSettings, read from a settings file that does not exist."""
    path = tmp_path / "settings.json"
    app = _app()
    app.settings = AppSettings(path)
    store = _store(DatabaseSource())
    app._open_data(store)
    return SimpleNamespace(app=app, store=store, path=path, desktop=desktop)


def _sync(fresh: SimpleNamespace, nickname: str, result=None) -> None:
    """Rename C1 and Sync. A redraw that runs ends with *result* (REFRESHED)."""
    fresh.desktop.results.append(result or RedrawResult(RedrawOutcome.REFRESHED))
    _rename(fresh.store, nickname)
    fresh.store.save_all_changes()
    fresh.app.root.run(100)


def test_the_first_redraw_after_a_sync_shows_the_notice_once(notices, fresh) -> None:
    _sync(fresh, "Pump")
    _sync(fresh, "Valve")

    assert fresh.desktop.calls == [(111, 222), (111, 222)]
    assert notices == [("Redraw Ladder in CLICK", REDRAW_NOTICE)]
    assert read_settings(fresh.path) == SavedSettings(redraw_notice_shown=True)
    # The next start reads the file and shows no notice.
    again = AppSettings(fresh.path)
    assert not again.redraw_notice_due
    assert again.redraw_on_sync


def test_the_notice_waits_for_a_redraw_that_shows_the_names(notices, fresh) -> None:
    _sync(fresh, "Pump", result=RedrawResult(RedrawOutcome.BUSY, "CLICK does not answer"))
    assert notices == []

    _sync(fresh, "Valve")

    assert len(notices) == 1


def test_a_sync_that_writes_nothing_shows_no_notice(notices, fresh) -> None:
    fresh.store.save_all_changes()  # No edits

    assert fresh.desktop.calls == []
    assert notices == []
    assert fresh.app.settings.redraw_notice_due
    assert not fresh.path.exists()


@pytest.mark.parametrize("value", [True, False], ids=["on", "off"])
def test_setting_the_menu_entry_first_means_no_notice(notices, fresh, value) -> None:
    # Tools > Redraw Ladder in CLICK > Auto on Sync
    fresh.app.settings.redraw_on_sync_var.set(value)

    _sync(fresh, "Pump")

    assert notices == []
    assert read_settings(fresh.path) == SavedSettings(redraw_on_sync=value)
    assert fresh.desktop.calls == ([(111, 222)] if value else [])


def test_turning_the_setting_off_lasts_across_starts(notices, tk_root, tmp_path) -> None:
    path = tmp_path / "settings.json"
    AppSettings(path).redraw_on_sync_var.set(False)

    again = AppSettings(path)

    assert not again.redraw_on_sync
    assert not again.redraw_notice_due


def test_the_menu_command_shows_no_notice(notices, fresh) -> None:
    fresh.desktop.results.append(RedrawResult(RedrawOutcome.REFRESHED))

    fresh.app._connection.redraw_nicknames(after_sync=False)
    fresh.app.root.run(100)

    assert fresh.desktop.calls == [(111, 222)]
    assert notices == []
    assert fresh.app.settings.redraw_notice_due


def test_a_saved_notice_is_not_shown_again(notices, tk_root, tmp_path, desktop) -> None:
    path = tmp_path / "settings.json"
    assert write_settings(SavedSettings(redraw_notice_shown=True), path)
    app = _app()
    app.settings = AppSettings(path)
    store = _store(DatabaseSource())
    app._open_data(store)

    _sync(SimpleNamespace(app=app, store=store, desktop=desktop), "Pump")

    assert desktop.calls == [(111, 222)]
    assert notices == []


# -- Running the redraw off the Tk thread ------------------------------------------------


class FakeSplash:
    """Records in *log* when the notice over CLICK's window shows and when it goes."""

    def __init__(self, log: list, click_hwnd: int) -> None:
        self.log = log
        log.append(("splash shown", click_hwnd))

    def close(self) -> None:
        self.log.append(("splash closed",))


@pytest.fixture
def desktop(monkeypatch) -> SimpleNamespace:
    """Return the result of each redraw run, in order, and the (pid, hwnd) each run was for.

    *log* lists what the redraw notice and the status line showed, in order.
    """
    found = SimpleNamespace(results=[], calls=[], threads=0, log=[])

    def redraw(_desktop, pid, main):
        found.calls.append((pid, main))
        result = found.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def run_off_tk(work):
        found.threads += 1
        work()

    monkeypatch.setattr(click_redraw, "redraw_nicknames", redraw)
    monkeypatch.setattr(win32_desktop, "Win32ClickDesktop", lambda: object())
    monkeypatch.setattr(ConnectionController, "_run_off_tk", staticmethod(run_off_tk))
    monkeypatch.setattr(
        ConnectionController, "_show_splash", lambda _self, hwnd: FakeSplash(found.log, hwnd)
    )
    return found


def _status(app: ClickNickApp) -> tuple[str, str]:
    return app._update_status.call_args.args


def _logged_app(desktop: SimpleNamespace) -> ClickNickApp:
    """Return an app whose status lines go into *desktop.log*."""
    app = _app()
    app._update_status.side_effect = lambda message, style="normal": desktop.log.append(
        ("status", style)
    )
    return app


@pytest.mark.parametrize(
    ("result", "style"),
    [
        (RedrawResult(RedrawOutcome.REFRESHED), "connected"),
        (RedrawResult(RedrawOutcome.BUSY, "CLICK does not answer"), "error"),
        (RedrawResult(RedrawOutcome.FAILED, 'CLICK showed "Open"'), "error"),
        (OSError("access denied"), "error"),
    ],
    ids=["refreshed", "busy", "failed", "raised"],
)
def test_the_notice_shows_while_the_redraw_runs_and_goes_before_the_status(
    desktop, result, style
) -> None:
    app = _logged_app(desktop)
    desktop.results.append(result)

    app._connection.redraw_nicknames(after_sync=True)
    app.root.run(100)

    assert desktop.log == [("splash shown", 222), ("splash closed",), ("status", style)]


def test_the_notice_goes_when_the_redraw_ends_on_another_window(desktop, monkeypatch) -> None:
    app = _logged_app(desktop)
    running = []
    monkeypatch.setattr(ConnectionController, "_run_off_tk", staticmethod(running.append))
    desktop.results.append(RedrawResult(RedrawOutcome.FAILED, "CLICK's window is closed"))

    app._connection.redraw_nicknames(after_sync=True)
    assert desktop.log == [("splash shown", 222)]
    app._session = ConnectionSession(ClickConnection("333", 444, "Other.ckp"))
    running.pop()()
    app.root.run(100)

    assert desktop.log == [("splash shown", 222), ("splash closed",)]


def test_the_notice_goes_when_the_redraw_cannot_start(desktop, monkeypatch) -> None:
    app = _logged_app(desktop)

    def no_thread(_work):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(ConnectionController, "_run_off_tk", staticmethod(no_thread))

    with pytest.raises(RuntimeError):
        app._connection.redraw_nicknames(after_sync=True)

    assert desktop.log == [("splash shown", 222), ("splash closed",)]
    assert not app._connection._redraw_running


def test_the_redraw_runs_when_the_notice_cannot_show(monkeypatch) -> None:
    from clicknick.views import redraw_splash

    refreshed = RedrawResult(RedrawOutcome.REFRESHED)
    monkeypatch.setattr(click_redraw, "redraw_nicknames", lambda *_a, **_k: refreshed)
    monkeypatch.setattr(win32_desktop, "Win32ClickDesktop", lambda: object())
    monkeypatch.setattr(ConnectionController, "_run_off_tk", staticmethod(lambda work: work()))

    def no_display(_root, _hwnd):
        raise RuntimeError("no display")

    monkeypatch.setattr(redraw_splash, "RedrawSplash", no_display)
    app = _app()

    app._connection.redraw_nicknames(after_sync=False)
    app.root.run(100)

    assert _status(app) == ("✓ CLICK shows the nicknames from its database", "connected")


def test_the_redraw_runs_when_the_notice_module_cannot_load(monkeypatch) -> None:
    """A redraw that stopped before it ran would leave every later request waiting."""
    refreshed = RedrawResult(RedrawOutcome.REFRESHED)
    monkeypatch.setattr(click_redraw, "redraw_nicknames", lambda *_a, **_k: refreshed)
    monkeypatch.setattr(win32_desktop, "Win32ClickDesktop", lambda: object())
    monkeypatch.setattr(ConnectionController, "_run_off_tk", staticmethod(lambda work: work()))
    monkeypatch.setitem(sys.modules, "clicknick.views.redraw_splash", None)  # Import fails
    app = _app()

    app._connection.redraw_nicknames(after_sync=False)
    app.root.run(100)

    assert _status(app) == ("✓ CLICK shows the nicknames from its database", "connected")
    assert not app._connection._redraw_running


def test_the_menu_command_redraws_with_redraw_ladder_on_sync_off(desktop) -> None:
    app = _app()
    app.settings.redraw_on_sync = False
    desktop.results.append(RedrawResult(RedrawOutcome.REFRESHED))

    app._connection.redraw_nicknames(after_sync=False)
    app.root.run(100)

    assert desktop.calls == [(111, 222)]
    assert _status(app) == ("✓ CLICK shows the nicknames from its database", "connected")


def test_a_redraw_reports_click_shows_the_names(desktop) -> None:
    app = _app()
    desktop.results.append(RedrawResult(RedrawOutcome.REFRESHED))

    app._connection.redraw_nicknames(after_sync=True)
    app.root.run(100)

    assert desktop.calls == [(111, 222)]
    assert _status(app) == ("✓ CLICK shows the nicknames from its database", "connected")


def test_a_busy_click_after_sync_says_the_names_are_synced_and_how_to_redraw(desktop) -> None:
    app = _app()
    desktop.results.append(RedrawResult(RedrawOutcome.BUSY, 'CLICK shows "Out"'))

    app._connection.redraw_nicknames(after_sync=True)
    app.root.run(100)

    message, style = _status(app)
    assert style == "error"
    assert message == (
        '⚠ Synced the nicknames into CLICK\'s database, but CLICK was busy (CLICK shows "Out"). '
        "Use Tools > Redraw Ladder in CLICK > Now to show them"
    )


def test_a_failed_redraw_after_sync_says_so(desktop) -> None:
    app = _app()
    desktop.results.append(OSError("access denied"))

    app._connection.redraw_nicknames(after_sync=True)
    app.root.run(100)

    message, style = _status(app)
    assert style == "error"
    assert message.startswith(
        "⚠ Synced the nicknames into CLICK's database, but CLICK did not redraw them"
    )
    assert "(access denied)" in message


def test_the_menu_command_on_a_busy_click_says_to_close_its_dialog(desktop) -> None:
    app = _app()
    desktop.results.append(RedrawResult(RedrawOutcome.BUSY, "CLICK's window is disabled"))

    app._connection.redraw_nicknames(after_sync=False)
    app.root.run(100)

    assert _status(app) == (
        "⚠ CLICK is busy (CLICK's window is disabled). Close any open CLICK dialog or wait, then try again",
        "error",
    )


def test_requests_while_a_redraw_runs_run_once_after_it(desktop) -> None:
    app = _app()
    desktop.results += [
        RedrawResult(RedrawOutcome.REFRESHED),
        RedrawResult(RedrawOutcome.BUSY, "CLICK does not answer"),
    ]

    app._connection.redraw_nicknames(after_sync=False)
    app._connection.redraw_nicknames(after_sync=True)  # A Sync while the first runs
    app._connection.redraw_nicknames(after_sync=False)
    assert desktop.threads == 1
    app.root.run(100)

    assert desktop.threads == 2
    assert desktop.results == []
    # The second run counts as after a Sync, because one of the requests it serves was one.
    message, _style = _status(app)
    assert message.startswith("⚠ Synced the nicknames into CLICK's database, but CLICK was busy")


def test_a_redraw_that_ends_on_another_window_shows_nothing(desktop, monkeypatch) -> None:
    app = _app()
    running = []
    monkeypatch.setattr(ConnectionController, "_run_off_tk", staticmethod(running.append))
    desktop.results += [
        RedrawResult(RedrawOutcome.FAILED, "CLICK's window is closed or hidden"),
        RedrawResult(RedrawOutcome.REFRESHED),
    ]

    app._connection.redraw_nicknames(after_sync=True)
    app._connection.redraw_nicknames(after_sync=False)  # This request is in the same session.
    app._session = ConnectionSession(ClickConnection("333", 444, "Other.ckp"))
    running.pop()()  # CLICK's window closed, and the redraw ends while another window is connected.
    app.root.run(100)

    app._update_status.assert_not_called()
    assert running == []  # The request for the closed window does not run.
    assert desktop.calls == [(111, 222)]

    app._connection.redraw_nicknames(after_sync=False)  # The new window's own request runs.
    running.pop()()
    app.root.run(100)

    assert desktop.calls == [(111, 222), (333, 444)]
    assert _status(app) == ("✓ CLICK shows the nicknames from its database", "connected")


def test_a_redraw_reports_on_a_new_session_of_the_same_window(desktop, monkeypatch) -> None:
    """A Save As that keeps the edits opens a new session on the same CLICK window."""
    app = _app()
    running = []
    monkeypatch.setattr(ConnectionController, "_run_off_tk", staticmethod(running.append))
    desktop.results += [
        RedrawResult(RedrawOutcome.REFRESHED),
        RedrawResult(RedrawOutcome.BUSY, "CLICK does not answer"),
    ]

    app._connection.redraw_nicknames(after_sync=False)
    app._connection.redraw_nicknames(after_sync=True)  # A Sync while the first runs
    app._session = ConnectionSession(ClickConnection("111", 222, "Copy.ckp"))
    first = running.pop()
    # The Sync's request then runs on the new session at once.
    monkeypatch.setattr(ConnectionController, "_run_off_tk", staticmethod(lambda work: work()))
    first()
    app.root.run(100)

    assert desktop.calls == [(111, 222), (111, 222)]
    shown = [call.args for call in app._update_status.call_args_list]
    assert shown[0] == ("✓ CLICK shows the nicknames from its database", "connected")
    assert shown[1][0].startswith(
        "⚠ Synced the nicknames into CLICK's database, but CLICK was busy"
    )
    assert len(shown) == 2


def test_the_menu_command_needs_a_connected_window(desktop) -> None:
    app = _app(click=None)

    app._connection.redraw_nicknames(after_sync=False)

    assert desktop.threads == 0
    assert _status(app) == ("⚠ Connect to a CLICK window first", "error")


# -- The menu entry ----------------------------------------------------------------------


@pytest.mark.parametrize(("click", "state"), [(CLICK, "normal"), (None, "disabled")])
def test_the_menu_entry_is_enabled_only_while_a_window_is_connected(click, state) -> None:
    app = _app(click)
    app.root = MagicMock()
    app.redraw_menu = MagicMock()
    app._redraw_now_index = 5

    app._refresh_ui()

    app.redraw_menu.entryconfigure.assert_called_once_with(5, state=state)


# -- The Data View save hook -------------------------------------------------------------
#
# CLICK was observed to close without asking to save after ClickNick changed a .cdv in its
# DataView folder, and the change was lost. After the redraw, CLICK asked to save, and the
# saved project held the change.


@pytest.fixture
def click_folder(monkeypatch, tmp_path, open_in_click) -> Path:
    """Return the DataView folder of the connected CLICK window (hwnd 222), in a temp folder.

    CLICK has no Data View open until a test adds one to *open_in_click*.
    """
    monkeypatch.setattr("clicknick.utils.click_temp.temp_root", lambda: tmp_path)
    folder = tmp_path / "CLICK (000000DE)" / "DataView"
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def open_in_click(monkeypatch) -> SimpleNamespace:
    """Return the stems of the Data Views that CLICK has open (*stems*) and each lookup (*calls*).

    No test lists the real desktop's windows.
    """
    found = SimpleNamespace(stems=[], calls=[])

    def lookup(pid, stems):
        found.calls.append((pid, list(stems)))
        return [stem for stem in stems if stem.casefold() in {s.casefold() for s in found.stems}]

    monkeypatch.setattr("clicknick.detection.dataview_windows.open_in_click", lookup)
    return found


@pytest.fixture
def warnings(monkeypatch) -> list:
    """Return the title and text of each warning that the controller shows."""
    shown: list = []
    monkeypatch.setattr(
        "clicknick.connection_controller.messagebox.showwarning",
        lambda title, message, **_kwargs: shown.append((title, message)),
    )
    return shown


def _dataview_app(click: ClickConnection | None = CLICK) -> ClickNickApp:
    """Return an app with CSV data loaded. A Data View save does not need the database."""
    app = _app(click)
    app._open_data(_store(CsvSource()))
    return app


def test_a_data_view_save_into_the_connected_folder_redraws_once(redraws, click_folder) -> None:
    app = _dataview_app()

    app._data.dataview_saved([click_folder / "One.cdv"])  # Save, or a close prompt's Yes

    redraws.assert_called_once_with(after_sync=False, after_dataview_save=True)


def test_a_save_all_into_the_connected_folder_redraws_once(redraws, click_folder) -> None:
    app = _dataview_app()

    app._data.dataview_saved([click_folder / "One.cdv", click_folder / "Two.cdv"])

    redraws.assert_called_once_with(after_sync=False, after_dataview_save=True)


def test_a_new_file_in_the_connected_folder_redraws_too(redraws, click_folder, tmp_path) -> None:
    """ClickNick cannot tell a file that CLICK knows from a new one, and does not try."""
    app = _dataview_app()

    app._data.dataview_saved([tmp_path / "elsewhere" / "One.cdv", click_folder / "New.cdv"])

    redraws.assert_called_once_with(after_sync=False, after_dataview_save=True)


def test_with_redraw_ladder_on_sync_off_a_data_view_save_says_what_to_do(
    redraws, click_folder
) -> None:
    app = _dataview_app()
    app.settings.redraw_on_sync = False

    app._data.dataview_saved([click_folder / "One.cdv"])

    redraws.assert_not_called()
    app._update_status.assert_called_once_with(
        "✓ Saved the Data View changes. Save the project in CLICK to keep the changes to "
        "its Data Views",
        "connected",
    )


def test_a_data_view_save_elsewhere_redraws_nothing(redraws, click_folder, tmp_path) -> None:
    app = _dataview_app()
    other_window = tmp_path / "CLICK (000001BC)" / "DataView"
    other_window.mkdir(parents=True)

    app._data.dataview_saved([tmp_path / "elsewhere" / "One.cdv", other_window / "One.cdv"])

    redraws.assert_not_called()
    app._update_status.assert_not_called()


def test_a_data_view_save_without_a_connected_window_redraws_nothing(redraws, click_folder) -> None:
    app = _dataview_app(click=None)

    app._data.dataview_saved([click_folder / "One.cdv"])

    redraws.assert_not_called()
    app._update_status.assert_not_called()


def test_a_data_view_save_into_a_closed_windows_folder_redraws_nothing(
    redraws, click_folder
) -> None:
    """The data recorded the folder when its window closed.

    Windows can give a new window the handle of a closed one. The connected window then has
    the closed window's folder name.
    """
    app = _dataview_app()
    app._data.click_window_closed(click_folder.parent)

    app._data.dataview_saved([click_folder / "One.cdv"])

    redraws.assert_not_called()
    app._update_status.assert_not_called()


def test_a_data_view_save_redraws_nothing_when_the_window_has_no_dataview_folder(
    redraws, click_folder
) -> None:
    app = _dataview_app()
    path = click_folder / "One.cdv"
    click_folder.rmdir()

    app._data.dataview_saved([path])

    redraws.assert_not_called()


def test_a_redraw_after_a_data_view_save_says_that_click_asks_to_save(
    notices, desktop, click_folder
) -> None:
    app = _dataview_app()
    app.settings.redraw_notice_due = True
    app.settings.mark_redraw_notice_shown = MagicMock()
    desktop.results.append(RedrawResult(RedrawOutcome.REFRESHED))

    app._data.dataview_saved([click_folder / "One.cdv"])
    app.root.run(100)

    assert desktop.calls == [(111, 222)]
    assert _status(app) == (
        "✓ Saved the Data View changes. CLICK asks to save its project when you close it. "
        "To add a new Data View to the project, import it in CLICK",
        "connected",
    )
    assert notices == [("Redraw Ladder in CLICK", REDRAW_NOTICE)]


def test_the_notice_shows_once_across_data_view_saves_and_syncs(
    notices, fresh, click_folder
) -> None:
    fresh.desktop.results.append(RedrawResult(RedrawOutcome.REFRESHED))
    fresh.app._data.dataview_saved([click_folder / "One.cdv"])
    fresh.app.root.run(100)

    _sync(fresh, "Pump")
    fresh.desktop.results.append(RedrawResult(RedrawOutcome.REFRESHED))
    fresh.app._data.dataview_saved([click_folder / "One.cdv"])
    fresh.app.root.run(100)

    assert fresh.desktop.calls == [(111, 222)] * 3
    assert notices == [("Redraw Ladder in CLICK", REDRAW_NOTICE)]


@pytest.mark.parametrize(
    ("result", "what"),
    [
        (RedrawResult(RedrawOutcome.BUSY, "CLICK does not answer"), "CLICK was busy"),
        (
            RedrawResult(RedrawOutcome.FAILED, 'CLICK showed "Open"'),
            "CLICK did not redraw its nicknames",
        ),
    ],
    ids=["busy", "failed"],
)
def test_a_failed_redraw_after_a_data_view_save_says_what_to_do(
    desktop, click_folder, result, what
) -> None:
    app = _dataview_app()
    desktop.results.append(result)

    app._data.dataview_saved([click_folder / "One.cdv"])
    app.root.run(100)

    assert _status(app) == (
        f"⚠ Saved the Data View changes, but {what} ({result.detail}). Save the project "
        "in CLICK to keep the changes to its Data Views",
        "error",
    )


def test_a_waiting_sync_and_data_view_save_report_both(desktop) -> None:
    app = _app()
    desktop.results += [
        RedrawResult(RedrawOutcome.REFRESHED),
        RedrawResult(RedrawOutcome.BUSY, "CLICK does not answer"),
    ]

    app._connection.redraw_nicknames(after_sync=False)
    app._connection.redraw_nicknames(after_sync=True)  # Both wait for the first redraw.
    app._connection.redraw_nicknames(after_sync=False, after_dataview_save=True)
    app.root.run(100)

    assert desktop.threads == 2
    assert _status(app) == (
        "⚠ Synced the nicknames into CLICK's database and saved the Data View changes, but "
        "CLICK was busy (CLICK does not answer). Use Tools > Redraw Ladder in CLICK > Now to "
        "show the names. Save the project in CLICK to keep the changes to its Data Views",
        "error",
    )


def test_a_sync_and_a_data_view_save_that_share_a_redraw_report_both(desktop) -> None:
    app = _app()
    desktop.results += [RedrawResult(RedrawOutcome.REFRESHED)] * 2

    app._connection.redraw_nicknames(after_sync=False)
    app._connection.redraw_nicknames(after_sync=True)  # Both wait for the first redraw.
    app._connection.redraw_nicknames(after_sync=False, after_dataview_save=True)
    app.root.run(100)

    assert desktop.threads == 2
    assert _status(app) == (
        "✓ Synced the nicknames and saved the Data View changes. CLICK shows the new names and "
        "asks to save its project when you close it. To add a new Data View to the project, "
        "import it in CLICK",
        "connected",
    )


# -- The close prompts: a Data View save, then a Sync ------------------------------------


class SavingDataviewWindow:
    """A Data View Editor with unsaved edits. Its Save All writes *path* and logs it in *log*."""

    def __init__(self, app: ClickNickApp, path: Path, log: list) -> None:
        self.app = app
        self.path = path
        self.log = log

    def commit_open_cell_editor(self) -> bool:
        return True

    def has_unsaved_changes(self) -> bool:
        return True

    def save_all(self, *, skip_failed: bool = False) -> bool:
        self.log.append("Data View written")
        self.app._data.dataview_saved([self.path])
        return True

    def close_without_prompt(self) -> None:
        pass

    def refresh_title(self) -> None:
        pass

    def winfo_exists(self) -> bool:
        return True


class LoggedDatabaseSource(DatabaseSource):
    """CLICK's database. A Sync's write is logged in *log*."""

    def __init__(self, log: list) -> None:
        super().__init__()
        self.log = log

    def save_changes(self, rows, changed_fields):
        self.log.append("SC_.mdb written")
        return super().save_changes(rows, changed_fields)


def _both_edits(desktop: SimpleNamespace, click_folder: Path, monkeypatch) -> ClickNickApp:
    """Return an app with an unsaved rename and an unsaved Data View. Yes answers each prompt.

    *desktop.calls* logs the writes and each redraw, in order.
    """
    monkeypatch.setattr("tkinter.messagebox.askyesnocancel", lambda *a, **k: True)
    app = _app()
    store = _store(LoggedDatabaseSource(desktop.calls))
    app._open_data(store)
    _rename(store)
    app._data.register_dataview_window(
        SavingDataviewWindow(app, click_folder / "One.cdv", desktop.calls)
    )
    desktop.results.append(RedrawResult(RedrawOutcome.REFRESHED))
    return app


def _switch(app: ClickNickApp, monkeypatch) -> None:
    """Connect to another CLICK window, whose database never loads."""
    controller = app._connection
    monkeypatch.setattr("clicknick.utils.mdb_shared.get_database_backend", lambda: "odbc")
    for name in ("_load_instance_database", "_show_instances", "_watch_connection"):
        monkeypatch.setattr(controller, name, lambda *_a, **_k: None)

    def open_session(click, **_kwargs) -> None:
        app._session = ConnectionSession(click)

    monkeypatch.setattr(controller, "_open_connection_session", open_session)
    controller.connect_to_instance("333", "Other.ckp - CLICK", "Other.ckp", 444)
    assert app._click == ClickConnection("333", 444, "Other.ckp")


@pytest.mark.parametrize("leave", ["exit", "switch"])
def test_yes_to_both_close_prompts_redraws_once_after_both_writes(
    desktop, click_folder, monkeypatch, leave
) -> None:
    """The redraw that CLICK runs reads SC_.mdb after the Sync wrote it.

    Nothing runs a waiting redraw once ClickNick closes or connects to another window.
    """
    app = _both_edits(desktop, click_folder, monkeypatch)

    if leave == "exit":
        app.on_closing()  # The window X or File > Exit
    else:
        _switch(app, monkeypatch)
    app.root.run(100)

    assert desktop.calls == ["Data View written", "SC_.mdb written", (111, 222)]
    assert desktop.threads == 1


def test_yes_to_both_close_prompts_reports_both_while_the_window_stays(
    desktop, click_folder, monkeypatch
) -> None:
    """Loading CSV data closes the database data, and the CLICK window stays connected."""
    app = _both_edits(desktop, click_folder, monkeypatch)

    assert app._open_data(_store(CsvSource()))
    app.root.run(100)

    assert desktop.calls == ["Data View written", "SC_.mdb written", (111, 222)]
    assert _status(app)[0].startswith("✓ Synced the nicknames and saved the Data View changes.")


def test_a_held_redraw_for_a_window_that_is_no_longer_connected_is_dropped(desktop) -> None:
    app = _app()

    with app._connection.redraws_held():
        app._connection.redraw_nicknames(after_sync=True)
        app._session = ConnectionSession(ClickConnection("333", 444, "Other.ckp"))

    assert desktop.threads == 0
    app._update_status.assert_not_called()


# -- A Data View that CLICK has open -----------------------------------------------------
#
# If a Data View is open in CLICK, a File > Save in CLICK was observed to write CLICK's own
# copy over ClickNick's file. Closing the Data View in CLICK first kept ClickNick's file.


@pytest.mark.parametrize("redraw_on_sync", [True, False], ids=["redraw", "no-redraw"])
def test_a_save_of_a_data_view_open_in_click_warns_after_the_save(
    redraws, click_folder, open_in_click, warnings, redraw_on_sync
) -> None:
    app = _dataview_app()
    app.settings.redraw_on_sync = redraw_on_sync
    open_in_click.stems.append("main")  # CLICK's title gives the stem in any case.

    app._data.dataview_saved([click_folder / "Main.cdv"])

    assert open_in_click.calls == [(111, ["Main"])]
    assert warnings == [
        (
            "Data View Open in CLICK",
            "The Data View Main is open in CLICK. Close it in CLICK before you save the project "
            "in CLICK. Otherwise CLICK writes its own copy over the changes that you saved in "
            "ClickNick.",
        )
    ]
    assert redraws.call_count == (1 if redraw_on_sync else 0)


def test_a_save_all_names_every_data_view_open_in_click_in_one_warning(
    redraws, click_folder, open_in_click, warnings, tmp_path
) -> None:
    app = _dataview_app()
    open_in_click.stems += ["Main", "Pumps", "Elsewhere"]

    app._data.dataview_saved(
        [
            click_folder / "Main.cdv",
            click_folder / "Tanks.cdv",
            click_folder / "Pumps.cdv",
            tmp_path / "Elsewhere.cdv",  # Not in CLICK's folder
        ]
    )

    assert open_in_click.calls == [(111, ["Main", "Tanks", "Pumps"])]
    assert warnings == [
        (
            "Data View Open in CLICK",
            "These Data Views are open in CLICK:\n\nMain\nPumps\n\nClose them in CLICK before "
            "you save the project in CLICK. Otherwise CLICK writes its own copies over the "
            "changes that you saved in ClickNick.",
        )
    ]


def test_a_save_of_a_data_view_that_click_does_not_show_warns_nothing(
    redraws, click_folder, open_in_click, warnings
) -> None:
    app = _dataview_app()
    open_in_click.stems.append("Pumps")

    app._data.dataview_saved([click_folder / "Main.cdv"])

    assert warnings == []
    redraws.assert_called_once_with(after_sync=False, after_dataview_save=True)


@pytest.mark.parametrize("where", ["elsewhere", "closed window", "no window"])
def test_a_save_outside_the_connected_folder_looks_for_no_click_window(
    redraws, click_folder, open_in_click, warnings, tmp_path, where
) -> None:
    app = _dataview_app(click=None if where == "no window" else CLICK)
    open_in_click.stems.append("Main")
    path = click_folder / "Main.cdv"
    if where == "elsewhere":
        path = tmp_path / "Main.cdv"
    elif where == "closed window":
        app._data.click_window_closed(click_folder.parent)

    app._data.dataview_saved([path])

    assert open_in_click.calls == []
    assert warnings == []
