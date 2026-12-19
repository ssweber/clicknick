"""Tests of a ConnectionSession from connect to close.

ClickNick creates the session on connect, before CLICK's database loads.
"""

from __future__ import annotations

from unittest.mock import MagicMock

from clicknick.connection_session import (
    NO_DATABASE,
    ClickConnection,
    ConnectionSession,
    SavedProgram,
    _BuildRequest,
)
from clicknick.services.analysis_service import AnalysisStatus
from clicknick.services.project_workspace import WorkspaceMissingError


class _Root:
    def after(self, _delay, callback):
        callback()


def _saved_project(tmp_path, monkeypatch) -> None:
    """Make a CLICK folder that holds a database and a saved program."""
    db_path = tmp_path / "SC_.mdb"
    db_path.write_text("db", encoding="utf-8")
    (tmp_path / "Scr1.tmp").write_text("ladder", encoding="utf-8")
    monkeypatch.setattr(
        "clicknick.utils.mdb_shared.find_click_database", lambda **_kwargs: str(db_path)
    )


def test_a_session_without_its_database_builds_nothing(tmp_path, monkeypatch) -> None:
    """Before the database loads, or with no database backend, nothing is built or watched."""
    _saved_project(tmp_path, monkeypatch)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"))
    session._start_analysis_thread = MagicMock()
    callback = MagicMock()

    session.start_analysis(_Root())
    assert session.reload_workspace_from_click(lambda posted: posted(), callback) is False

    session._start_analysis_thread.assert_not_called()
    assert session.analysis is None
    assert session.scr_watcher is None
    callback.assert_called_once_with(False, NO_DATABASE)
    # Review Changes has nothing to compare with. Its note says why, and not "Connect to CLICK".
    assert session.saved_program() == SavedProgram(
        note="ClickNick has not loaded CLICK's database for this project. Select the window in "
        "the CLICK Windows list to load it"
    )
    session.begin_load()
    assert session.saved_program() == SavedProgram(
        note="ClickNick is still reading CLICK's database. Try again when it has finished"
    )


def test_a_session_builds_once_its_database_is_read(tmp_path, monkeypatch) -> None:
    _saved_project(tmp_path, monkeypatch)
    monkeypatch.setattr("clicknick.services.scr_watcher.ScrWatcher.start", MagicMock())
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"))
    session._start_analysis_thread = MagicMock()

    session.has_database = True
    session.start_analysis(_Root())

    session._start_analysis_thread.assert_called_once_with(tmp_path, tmp_path / "SC_.mdb")
    assert session.scr_watcher is not None
    assert session.saved_program().session is session


def test_a_build_whose_workspace_is_gone_reports_the_text_without_the_class_name(
    tmp_path,
) -> None:
    missing = WorkspaceMissingError(tmp_path / "Prewash1")
    analysis = MagicMock(status=AnalysisStatus.BUILDING)
    analysis.build.side_effect = missing
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"))
    session.analysis = analysis
    callback = MagicMock()

    session._run_build(_BuildRequest(tmp_path, tmp_path / "SC_.mdb", [(None, callback)]))

    callback.assert_called_once_with(False, str(missing))
    assert analysis.mark_failed.call_args.args[0] == str(missing)


class _Scheduler:
    """Records after() callbacks so a test can run them."""

    def __init__(self) -> None:
        self.scheduled: dict[str, object] = {}

    def after(self, delay, callback):
        assert delay == 100
        after_id = f"after#{len(self.scheduled)}-{id(callback)}"
        self.scheduled[after_id] = callback
        return after_id

    def after_cancel(self, after_id) -> None:
        del self.scheduled[after_id]

    def run_pending(self) -> None:
        pending, self.scheduled = list(self.scheduled.values()), {}
        for callback in pending:
            callback()


def test_the_watch_runs_until_the_session_closes() -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"))
    scheduler = _Scheduler()
    tick = MagicMock()

    session.watch(scheduler, tick)
    session.watch(scheduler, tick)  # Each session has one watch.
    assert tick.call_count == 1
    scheduler.run_pending()
    assert tick.call_count == 2 and len(scheduler.scheduled) == 1

    overlay = MagicMock()
    session.overlay = overlay
    session.close()

    assert scheduler.scheduled == {}
    overlay.withdraw.assert_called_once_with()
    overlay.destroy.assert_called_once_with()
    assert session.overlay is None
    session.watch(scheduler, tick)
    assert tick.call_count == 2


def test_hiding_the_popup_destroys_it() -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"))
    overlay = MagicMock()
    session.overlay = overlay

    session.hide_overlay()

    overlay.withdraw.assert_called_once_with()
    overlay.destroy.assert_called_once_with()
    assert session.overlay is None


def test_closing_the_session_closes_workspace_setup() -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"))
    window = MagicMock()
    session.setup_window = window
    session.pending_workspace = object()

    session.close()

    window.destroy.assert_called_once_with()
    assert session.setup_window is None and session.pending_workspace is None


def test_a_tick_that_closes_the_session_is_its_last() -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"))
    scheduler = _Scheduler()

    session.watch(scheduler, session.close)

    assert scheduler.scheduled == {}


def test_a_cancelled_or_closed_load_no_longer_counts() -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"))

    first = session.begin_load()
    assert session.loads(first)
    session.cancel_load()
    assert not session.loads(first)

    second = session.begin_load()
    assert session.loads(second) and not session.loads(first)
    session.close()
    assert not session.loads(second)
