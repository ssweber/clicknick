"""Test workspace status and main-window workflow ownership."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest

from clicknick.app import APP_POST_PUMP_MS, ClickNickApp
from clicknick.connection_session import ClickConnection, ConnectionSession
from clicknick.live.dispatch import DispatchContext
from clicknick.live.rung_commands import _get_project_dir
from clicknick.services.analysis_service import AnalysisStatus
from clicknick.services.project_workspace import record_generated_plc_source
from clicknick.services.rung_diff import WORKSPACE_SOURCE
from clicknick.services.workspace_guide import BUILD_FAILED_FILE
from clicknick.services.workspace_mirror import ProjectWorkspaceConfig, WorkspacePairing
from clicknick.services.workspace_service import (
    WorkspaceState,
    get_workspace_status,
)
from clicknick.utils.scheduling import UiInbox
from clicknick.views.review_changes_window import ProposalSource
from clicknick.workspace_controller import WorkspaceController


def _analysis(
    status,
    project_dir: Path | None = None,
    error: str | None = None,
    system_nickname_repairs=(),
    needs_comment_upgrade=False,
):
    return SimpleNamespace(
        status=status,
        project_dir=project_dir,
        error=error,
        system_nickname_repairs=system_nickname_repairs,
        needs_comment_upgrade=needs_comment_upgrade,
        is_available=status is AnalysisStatus.READY,
        project_is_current=project_dir is not None,
    )


def _clean_workspace(tmp_path: Path) -> Path:
    project = tmp_path / "pyrung_project"
    source = project / "src" / "plc"
    source.mkdir(parents=True)
    (source / "main.py").write_text("generated\n", encoding="utf-8")
    record_generated_plc_source(project)
    return project


def test_workspace_status_covers_unavailable_preparing_and_failure() -> None:
    assert get_workspace_status(None).state is WorkspaceState.UNAVAILABLE
    assert (
        get_workspace_status(_analysis(AnalysisStatus.BUILDING)).state is WorkspaceState.PREPARING
    )

    failed = get_workspace_status(_analysis(AnalysisStatus.FAILED, error="conversion broke"))
    assert failed.state is WorkspaceState.FAILED
    assert failed.label == "Could not build the workspace"
    assert failed.detail == "conversion broke"

    repairable = get_workspace_status(
        _analysis(
            AnalysisStatus.FAILED,
            error="system nickname mismatch",
            system_nickname_repairs=(object(),),
        )
    )
    assert repairable.label == "Run Tools > Repairs > System Nicknames"

    old_form = get_workspace_status(
        _analysis(AnalysisStatus.FAILED, error="old annotation form", needs_comment_upgrade=True)
    )
    assert old_form.label == "Run Tools > Repairs > Upgrade Project"
    assert old_form.detail == "old annotation form"


def test_workspace_status_reports_clean_modified_and_changed_rungs(tmp_path: Path) -> None:
    project = _clean_workspace(tmp_path)
    analysis = _analysis(AnalysisStatus.READY, project)

    assert get_workspace_status(analysis).label == "Clean"

    (project / "src" / "plc" / "main.py").write_text("proposal\n", encoding="utf-8")
    assert get_workspace_status(analysis).label == "Modified"

    changed = get_workspace_status(analysis, staged_rungs=4)
    assert changed.state is WorkspaceState.MODIFIED
    assert changed.label == "4 changed rungs"
    assert changed.changed_rungs == 4


def test_generated_workspace_opens_after_analysis_failure(tmp_path: Path) -> None:
    project = _clean_workspace(tmp_path)
    analysis = _analysis(AnalysisStatus.FAILED, project, error="reset needs a condition")
    status = get_workspace_status(analysis)
    assert status.label == "Could not build the workspace"
    assert status.detail == "reset needs a condition"

    workspace = WorkspaceController(
        SimpleNamespace(_session=SimpleNamespace(analysis=analysis, pairing=WorkspacePairing()))
    )
    workspace._open_folder = MagicMock()

    assert workspace.open_entry_options() == ("Open Temporary Workspace", "normal")
    workspace.open_workspace()
    workspace._open_folder.assert_called_once_with(
        project, title="Open Workspace", unavailable="Workspace is not available"
    )


def _run_now(callback) -> None:
    """Stand in for ClickNickApp.post_to_ui, and run the callback at once."""
    callback()


def test_connection_session_reload_uses_saved_click_project(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "SC_.mdb"
    db_path.write_text("db", encoding="utf-8")
    (tmp_path / "Scr1.tmp").write_text("ladder", encoding="utf-8")
    monkeypatch.setattr(
        "clicknick.utils.mdb_shared.find_click_database", lambda **_kwargs: str(db_path)
    )

    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session._start_analysis_thread = MagicMock()
    callback = MagicMock()
    assert session.reload_workspace_from_click(_run_now, callback) is True
    session._start_analysis_thread.assert_called_once_with(
        tmp_path,
        db_path,
        post=_run_now,
        on_complete=callback,
        replace_edits=True,
    )


def test_connection_session_reload_reports_unsaved_click_project(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "SC_.mdb"
    db_path.write_text("db", encoding="utf-8")
    monkeypatch.setattr(
        "clicknick.utils.mdb_shared.find_click_database", lambda **_kwargs: str(db_path)
    )

    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    callback = MagicMock()

    assert session.reload_workspace_from_click(_run_now, callback) is False
    callback.assert_called_once_with(
        False,
        "The project folder has no Scr*.tmp ladder files. Save the project in CLICK first.",
    )


def test_a_request_without_scr_files_marks_the_temporary_workspace_older(
    tmp_path, monkeypatch
) -> None:
    db_path = tmp_path / "SC_.mdb"
    db_path.write_text("db", encoding="utf-8")
    monkeypatch.setattr(
        "clicknick.utils.mdb_shared.find_click_database", lambda **_kwargs: str(db_path)
    )
    (tmp_path / "pyrung_project" / "src" / "plc").mkdir(parents=True)
    session = ConnectionSession(ClickConnection("1", 2, "Conveyor.ckp"), has_database=True)

    assert session.reload_workspace_from_click(_run_now, MagicMock()) is False

    note = (tmp_path / "pyrung_project" / BUILD_FAILED_FILE).read_text(encoding="utf-8")
    assert "    The project folder has no Scr*.tmp ladder files." in note


def test_connection_session_builds_into_configured_workspace(tmp_path, monkeypatch) -> None:
    scr_folder = tmp_path / "click-temp"
    workspace = tmp_path / "durable" / "Example Workspace"
    db_path = scr_folder / "SC_.mdb"
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.pairing = WorkspacePairing(ProjectWorkspaceConfig("Example", workspace))
    session.analysis = MagicMock()

    class _InlineThread:
        def __init__(self, *, target, daemon):
            self.target = target
            self.daemon = daemon

        def start(self):
            self.target()

    monkeypatch.setattr("clicknick.connection_session.threading.Thread", _InlineThread)

    session._start_analysis_thread(scr_folder, db_path)

    session.analysis.build.assert_called_once_with(
        scr_folder,
        db_path,
        persist_dir=workspace.resolve(),
        workspace_kind="persistent",
        serves=session.analysis.mark_building.return_value,
        replace_edits=False,
    )


def test_connection_session_labels_click_folder_as_temporary(tmp_path, monkeypatch) -> None:
    scr_folder = tmp_path / "click-temp"
    db_path = scr_folder / "SC_.mdb"
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.analysis = MagicMock()

    class _InlineThread:
        def __init__(self, *, target, daemon):
            self.target = target
            self.daemon = daemon

        def start(self):
            self.target()

    monkeypatch.setattr("clicknick.connection_session.threading.Thread", _InlineThread)

    session._start_analysis_thread(scr_folder, db_path)

    session.analysis.build.assert_called_once_with(
        scr_folder,
        db_path,
        persist_dir=scr_folder / "pyrung_project",
        workspace_kind="temporary",
        serves=session.analysis.mark_building.return_value,
        replace_edits=False,
    )


class _InlineThread:
    def __init__(self, *, target, daemon):
        self.target = target

    def start(self):
        self.target()


@pytest.mark.parametrize("reload_first", [True, False])
def test_a_build_that_serves_a_reload_replaces_the_edits(
    tmp_path, monkeypatch, reload_first
) -> None:
    """Reload from CLICK replaces edits, also when its request merges with a save's."""

    class _NotStarted(_InlineThread):
        def start(self):
            pass

    monkeypatch.setattr("clicknick.connection_session.threading.Thread", _NotStarted)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.analysis = MagicMock()

    for replace_edits in (reload_first, not reload_first):
        session._start_analysis_thread(tmp_path, tmp_path / "db", replace_edits=replace_edits)

    assert session._next_build is not None
    assert session._next_build.replace_edits is True


def test_a_build_for_a_save_or_a_connect_does_not_ask_to_replace_edits(
    tmp_path, monkeypatch
) -> None:
    class _NotStarted(_InlineThread):
        def start(self):
            pass

    monkeypatch.setattr("clicknick.connection_session.threading.Thread", _NotStarted)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.analysis = MagicMock()

    session._start_analysis_thread(tmp_path, tmp_path / "db")
    session._start_analysis_thread(tmp_path, tmp_path / "db")

    assert session._next_build is not None
    assert session._next_build.replace_edits is False


def test_queued_build_reads_as_preparing_before_its_thread_runs(tmp_path, monkeypatch) -> None:
    """A queued build reads as PREPARING, not as the old failure, before its thread starts.

    A refresh that saw the old failure in that time would stop polling, and the window would
    go out of date.
    """
    from clicknick.services.analysis_service import AnalysisService

    class _NotStarted(_InlineThread):
        def start(self):
            pass

    monkeypatch.setattr("clicknick.connection_session.threading.Thread", _NotStarted)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.analysis = AnalysisService()
    session.analysis.mark_failed("Save the project in Click Software first.")

    session._start_analysis_thread(tmp_path, tmp_path / "db")

    assert get_workspace_status(session.analysis).state is WorkspaceState.PREPARING
    assert session.analysis.error is None


def test_finished_build_tells_the_app_with_the_result_in_place(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("clicknick.connection_session.threading.Thread", _InlineThread)
    seen: list[bool] = []
    session = ConnectionSession(
        ClickConnection("1", 2, "Example.ckp"),
        has_database=True,
        on_build_finished=lambda: seen.append(session.analysis.build.called),
    )
    session.analysis = MagicMock()

    session._start_analysis_thread(tmp_path, tmp_path / "db")

    assert seen == [True]


def test_app_refreshes_on_the_tk_thread_when_a_build_finishes() -> None:
    ran: list[str] = []

    def step(name: str) -> MagicMock:
        return MagicMock(side_effect=lambda: ran.append(name))

    app = ClickNickApp.__new__(ClickNickApp)
    app.root = MagicMock()
    app._request_ui_refresh = step("refresh")
    app._report_legacy_encodings = step("legacy")
    app._report_dropped_checks = step("dropped")
    app._report_build_warning = step("warning")
    app._workspace = SimpleNamespace(place_after_build=step("place"))
    app._ui = UiInbox(app.root, APP_POST_PUMP_MS)
    app.root.reset_mock()

    app._on_build_finished()

    # The build thread only posts. It never calls Tk.
    app.root.after.assert_not_called()
    assert ran == []

    assert app._ui.pump() == 5
    assert ran == ["refresh", "legacy", "dropped", "warning", "place"]


def test_a_build_that_ends_after_clicknick_closed_posts_nothing() -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app.root = MagicMock()
    app._request_ui_refresh = MagicMock()
    app._workspace = MagicMock()
    app._ui = UiInbox(app.root, APP_POST_PUMP_MS)
    app._ui.close(run_pending=False)

    assert app.post_to_ui(app._request_ui_refresh) is False
    app._on_build_finished()

    assert app._ui.pump() == 0
    app._request_ui_refresh.assert_not_called()


def test_failure_before_the_build_starts_does_not_stay_preparing(tmp_path, monkeypatch) -> None:
    from clicknick.services.analysis_service import AnalysisService

    monkeypatch.setattr("clicknick.connection_session.threading.Thread", _InlineThread)

    def broken_selection(_workspace):
        raise OSError("selection unreadable")

    monkeypatch.setattr(
        "clicknick.services.program_check_selection.ProgramCheckSelection", broken_selection
    )
    finished = MagicMock()
    session = ConnectionSession(
        ClickConnection("1", 2, "Example.ckp"), has_database=True, on_build_finished=finished
    )
    session.analysis = AnalysisService()
    results: list[tuple[bool, str | None]] = []

    session._start_analysis_thread(
        tmp_path, tmp_path / "db", on_complete=lambda ok, error: results.append((ok, error))
    )

    assert session.analysis.status is AnalysisStatus.FAILED
    assert session.analysis.error == "OSError: selection unreadable"
    assert results == [(False, "OSError: selection unreadable")]
    finished.assert_called_once_with()
    assert session._build_running is False


def test_new_session_builds_after_the_closed_sessions_build(tmp_path) -> None:
    """If you open another project in one window, both sessions write the same folder."""
    old = ConnectionSession(ClickConnection("1", 2, "Old.ckp"), has_database=True)
    new = ConnectionSession(ClickConnection("1", 2, "New.ckp"), has_database=True)
    old_building = threading.Event()
    release_old = threading.Event()
    order: list[str] = []

    def old_build(*_args, **_kwargs):
        order.append("old start")
        old_building.set()
        release_old.wait(5)
        order.append("old end")
        return False

    def new_build(*_args, **_kwargs):
        order.append("new")
        return True

    old.analysis = MagicMock(build=old_build)
    new.analysis = MagicMock(build=new_build)
    new_done = threading.Event()

    old._start_analysis_thread(tmp_path, tmp_path / "db")
    assert old_building.wait(5)
    old.close()
    new._start_analysis_thread(
        tmp_path, tmp_path / "db", on_complete=lambda _ok, _error: new_done.set()
    )
    assert not new_done.wait(0.1)
    release_old.set()

    assert new_done.wait(5)
    assert order == ["old start", "old end", "new"]


def test_closed_session_drops_its_queued_build_and_tells_the_caller(tmp_path) -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.analysis = MagicMock()
    results: list[tuple[bool, str | None]] = []
    done = threading.Event()

    def finished(ok: bool, error: str | None) -> None:
        results.append((ok, error))
        done.set()

    session.close()
    session._start_analysis_thread(tmp_path, tmp_path / "db", on_complete=finished)

    assert done.wait(5)
    session.analysis.build.assert_not_called()
    assert results == [
        (
            False,
            "The project or its workspace changed while ClickNick was building the "
            "workspace. ClickNick dropped that build.",
        )
    ]


def _settle(watcher) -> None:
    """The watcher counts a save once the files stay the same for two more checks."""
    watcher._check()
    watcher._check()
    watcher._check()


def test_scr_files_appearing_after_connect_start_the_build(tmp_path, monkeypatch) -> None:
    """CLICK may still be writing the project when the new session starts."""
    db_path = tmp_path / "SC_.mdb"
    db_path.write_text("db", encoding="utf-8")
    monkeypatch.setattr(
        "clicknick.utils.mdb_shared.find_click_database", lambda **_kwargs: str(db_path)
    )
    monkeypatch.setattr("clicknick.utils.click_temp.click_temp_dir", lambda _hwnd: tmp_path)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session._start_analysis_thread = MagicMock()
    root = MagicMock()

    session.start_analysis(root)
    session._start_analysis_thread.assert_not_called()
    assert session.analysis.status is AnalysisStatus.FAILED

    (tmp_path / "Scr1.tmp").write_text("ladder", encoding="utf-8")
    _settle(session.scr_watcher)
    session._start_analysis_thread.assert_called_once_with(tmp_path, db_path)
    session.scr_watcher.stop()


def test_the_watcher_follows_the_folder_clicks_database_turns_up_in(tmp_path, monkeypatch) -> None:
    """Where %TEMP% and %LOCALAPPDATA%/Temp differ, the first guess may be the wrong folder."""
    guessed, found = tmp_path / "guessed", tmp_path / "found"
    guessed.mkdir()
    found.mkdir()
    database: list[str] = []
    monkeypatch.setattr(
        "clicknick.utils.mdb_shared.find_click_database",
        lambda **_kwargs: database[0] if database else None,
    )
    monkeypatch.setattr("clicknick.utils.click_temp.click_temp_dir", lambda _hwnd: guessed)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session._start_analysis_thread = MagicMock()
    root = MagicMock()
    session.start_analysis(root)
    session.record_sync({1, 2})
    assert session.scr_watcher.folder == guessed

    (found / "SC_.mdb").write_text("db", encoding="utf-8")
    (found / "Scr1.tmp").write_text("ladder", encoding="utf-8")
    database.append(str(found / "SC_.mdb"))
    session.start_analysis(root)

    assert session.scr_watcher.folder == found
    assert session.synced_pending == 2
    session._start_analysis_thread.reset_mock()
    (found / "Scr2.tmp").write_text("saved", encoding="utf-8")
    _settle(session.scr_watcher)
    session._start_analysis_thread.assert_called_once_with(found, found / "SC_.mdb")
    session.scr_watcher.stop()


def _saved_click_project(tmp_path, monkeypatch) -> Path:
    db_path = tmp_path / "SC_.mdb"
    db_path.write_text("db", encoding="utf-8")
    (tmp_path / "Scr1.tmp").write_text("ladder", encoding="utf-8")
    monkeypatch.setattr(
        "clicknick.utils.mdb_shared.find_click_database", lambda **_kwargs: str(db_path)
    )
    monkeypatch.setattr("clicknick.utils.click_temp.click_temp_dir", lambda _hwnd: tmp_path)
    return db_path


def test_save_count_counts_only_the_saves_click_makes(tmp_path, monkeypatch) -> None:
    """The save count is the one signal that CLICK saved. Nothing ClickNick does bumps it."""
    _saved_click_project(tmp_path, monkeypatch)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session._start_analysis_thread = MagicMock()
    root = MagicMock()
    session.start_analysis(root)
    assert session.saved_program().save_count == 0

    (tmp_path / "Scr2.tmp").write_text("saved", encoding="utf-8")
    _settle(session.scr_watcher)
    assert session.saved_program().save_count == 1

    # A Sync with repairs rebuilds. So do Reload from CLICK and a workspace change.
    session.analysis.mark_failed("needs repairs")
    session.start_analysis(root)
    session.reload_workspace_from_click(root)
    session.simulation = None
    session.use_workspace(ProjectWorkspaceConfig("Line1", tmp_path / "Line1 Workspace"))
    session.start_analysis(root)
    _settle(session.scr_watcher)
    assert session.saved_program().save_count == 1

    # The save count does not change when a build starts or fails.
    serves = session.analysis.mark_building()
    assert session.saved_program().save_count == 1
    session.analysis.mark_failed("pyrung cannot convert this rung", serves=serves)
    failed = session.saved_program()
    assert failed.save_count == 1
    assert failed.csv_dir is None

    (tmp_path / "Scr1.tmp").write_text("saved again", encoding="utf-8")
    _settle(session.scr_watcher)
    assert session.saved_program().save_count == 2
    session.scr_watcher.stop()


def test_rebuilding_analysis_keeps_the_synced_count(tmp_path, monkeypatch) -> None:
    """A rebuild after a Sync with repairs must still say "N tags synced - Save in CLICK"."""
    db_path = _saved_click_project(tmp_path, monkeypatch)
    counts: list[int] = []
    session = ConnectionSession(
        ClickConnection("1", 2, "Example.ckp"),
        has_database=True,
        on_sync_status_changed=counts.append,
    )
    session._start_analysis_thread = MagicMock()
    root = MagicMock()
    session.start_analysis(root)
    session.record_sync({1, 2, 3})
    session.record_rung_stage(4)
    watcher = session.scr_watcher

    session.analysis.mark_failed("needs repairs")
    session.start_analysis(root)

    assert session.scr_watcher is watcher
    assert session.synced_pending == 3
    assert session.staged_rungs == 4
    assert counts == [3]
    assert session._start_analysis_thread.call_args_list == [call(tmp_path, db_path)] * 2
    watcher.stop()


def test_asking_for_analysis_while_it_builds_does_not_queue_another(tmp_path, monkeypatch) -> None:
    _saved_click_project(tmp_path, monkeypatch)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session._start_analysis_thread = MagicMock()
    root = MagicMock()
    session.start_analysis(root)
    session.analysis.mark_building()

    session.start_analysis(root)

    session._start_analysis_thread.assert_called_once()
    assert session.analysis.status is AnalysisStatus.BUILDING
    session.scr_watcher.stop()


def _save_when_a_build_starts(session, scr: Path) -> MagicMock:
    """Replace the build thread. Each build that starts sees CLICK save *scr* at that moment."""

    def build(_folder, _db):
        session.analysis.mark_building()
        if start.call_count == 1:
            scr.write_text("the next save, which is longer", encoding="utf-8")

    start = MagicMock(side_effect=build)
    session._start_analysis_thread = start
    return start


def test_a_save_as_the_first_build_starts_is_counted(tmp_path, monkeypatch) -> None:
    """The build may already have read the file that CLICK then saves again."""
    db_path = _saved_click_project(tmp_path, monkeypatch)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    start = _save_when_a_build_starts(session, tmp_path / "Scr1.tmp")

    session.start_analysis(MagicMock())
    assert start.call_count == 1
    _settle(session.scr_watcher)
    _settle(session.scr_watcher)

    assert session._save_count == 1
    assert start.call_args_list == [call(tmp_path, db_path)] * 2
    session.scr_watcher.stop()


def test_a_save_as_the_build_in_another_folder_starts_is_counted(tmp_path, monkeypatch) -> None:
    guessed, found = tmp_path / "guessed", tmp_path / "found"
    guessed.mkdir()
    found.mkdir()
    db_path = _saved_click_project(found, monkeypatch)
    database: list[str] = []
    monkeypatch.setattr(
        "clicknick.utils.mdb_shared.find_click_database",
        lambda **_kwargs: database[0] if database else None,
    )
    monkeypatch.setattr("clicknick.utils.click_temp.click_temp_dir", lambda _hwnd: guessed)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.start_analysis(MagicMock())
    assert session.scr_watcher.folder == guessed
    database.append(str(db_path))
    start = _save_when_a_build_starts(session, found / "Scr1.tmp")

    session.start_analysis(MagicMock())
    _settle(session.scr_watcher)
    _settle(session.scr_watcher)

    assert session._save_count == 1
    assert start.call_args_list == [call(found, db_path)] * 2
    session.scr_watcher.stop()


def test_a_save_between_the_snapshot_and_the_build_costs_one_more_build(
    tmp_path, monkeypatch
) -> None:
    from clicknick.services.scr_watcher import ScrWatcher

    _saved_click_project(tmp_path, monkeypatch)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session._start_analysis_thread = MagicMock()
    start = ScrWatcher.start

    def start_then_save(watcher, root):
        start(watcher, root)
        (tmp_path / "Scr1.tmp").write_text("the next save", encoding="utf-8")

    monkeypatch.setattr(ScrWatcher, "start", start_then_save)
    session.start_analysis(MagicMock())
    _settle(session.scr_watcher)
    _settle(session.scr_watcher)

    assert session._start_analysis_thread.call_count == 2
    session.scr_watcher.stop()


def test_no_build_starts_until_the_watcher_exists(tmp_path, monkeypatch) -> None:
    """If the watcher cannot read the folder, the next request starts both, once each."""
    from clicknick.services.scr_watcher import ScrWatcher

    _saved_click_project(tmp_path, monkeypatch)
    # The temporary workspace that an earlier build wrote
    (tmp_path / "pyrung_project" / "src" / "plc").mkdir(parents=True)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session._start_analysis_thread = MagicMock()
    snapshot = ScrWatcher._snapshot
    monkeypatch.setattr(ScrWatcher, "_snapshot", MagicMock(side_effect=OSError("denied")))

    session.start_analysis(MagicMock())
    session._start_analysis_thread.assert_not_called()
    assert session.scr_watcher is None
    assert session.analysis.status is AnalysisStatus.FAILED
    assert session.analysis.error == "ClickNick could not watch the CLICK project's folder: denied"
    note = (tmp_path / "pyrung_project" / BUILD_FAILED_FILE).read_text(encoding="utf-8")
    assert "    ClickNick could not watch the CLICK project's folder: denied" in note

    monkeypatch.setattr(ScrWatcher, "_snapshot", snapshot)
    session.start_analysis(MagicMock())
    session._start_analysis_thread.assert_called_once()
    session.scr_watcher.stop()


@pytest.mark.parametrize("moved", [False, True], ids=["first folder", "another folder"])
def test_files_that_appear_before_the_snapshot_are_built(tmp_path, monkeypatch, moved) -> None:
    """The first look finds no Scr*.tmp. CLICK finishes its save before the snapshot."""
    from clicknick.services.scr_watcher import ScrWatcher

    db_path = _saved_click_project(tmp_path, monkeypatch)
    (tmp_path / "Scr1.tmp").unlink()
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session._start_analysis_thread = MagicMock()
    if moved:
        guessed = tmp_path / "guessed"
        guessed.mkdir()
        monkeypatch.setattr("clicknick.utils.click_temp.click_temp_dir", lambda _hwnd: guessed)
        session.scr_watcher = ScrWatcher(guessed, session._on_scr_changed)
    snapshot = ScrWatcher._snapshot

    def save_then_look(watcher):
        (tmp_path / "Scr1.tmp").write_text("ladder", encoding="utf-8")
        return snapshot(watcher)

    monkeypatch.setattr(ScrWatcher, "_snapshot", save_then_look)
    session.start_analysis(MagicMock())

    session._start_analysis_thread.assert_called_once_with(tmp_path, db_path)
    assert session.scr_watcher.folder == tmp_path
    session.scr_watcher.stop()


def _hide(path: Path):
    """Take *path* away. Return a function that puts it back with the same time and size."""
    aside = path.with_name("aside.bin")
    path.rename(aside)
    return lambda: aside.rename(path)


def test_files_that_vanish_as_a_save_is_counted_are_built_when_they_return(
    tmp_path, monkeypatch
) -> None:
    db_path = _saved_click_project(tmp_path, monkeypatch)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session._start_analysis_thread = MagicMock()
    session.start_analysis(MagicMock())
    session._start_analysis_thread.reset_mock()
    scr = tmp_path / "Scr1.tmp"
    scr.write_text("the next save", encoding="utf-8")
    find = session._analysis_paths
    put_back: list = []

    def find_nothing():
        put_back.append(_hide(scr))
        return find()

    monkeypatch.setattr(session, "_analysis_paths", find_nothing)
    _settle(session.scr_watcher)
    monkeypatch.setattr(session, "_analysis_paths", find)
    session._start_analysis_thread.assert_not_called()
    put_back[0]()
    _settle(session.scr_watcher)

    session._start_analysis_thread.assert_called_once_with(tmp_path, db_path)
    assert session._save_count == 1
    session.scr_watcher.stop()


def test_a_build_that_lost_a_file_runs_again_when_the_file_returns(tmp_path, monkeypatch) -> None:
    """The file returns with the same time and size, so the watcher sees no save."""
    from clicknick.ladder import program

    _saved_click_project(tmp_path, monkeypatch)
    scr = tmp_path / "Scr1.tmp"
    put_back: list = []
    builds: list[str] = []

    def save(*_args, **_kwargs):
        builds.append("build")
        if len(builds) == 1:
            put_back.append(_hide(scr))
        raise FileNotFoundError(2, "No such file", str(scr)) if len(builds) == 1 else ValueError

    monkeypatch.setattr(program, "program_save", save)
    monkeypatch.setattr("clicknick.services.analysis_service._read_nickname_rows", lambda _db: {})
    finished = threading.Semaphore(0)
    session = ConnectionSession(
        ClickConnection("1", 2, "Example.ckp"),
        has_database=True,
        on_build_finished=finished.release,
    )
    session.start_analysis(MagicMock())
    assert finished.acquire(timeout=20)
    assert session.analysis.error.partition(": ")[2].startswith("Scr1.tmp disappeared from")
    put_back[0]()
    _settle(session.scr_watcher)
    assert finished.acquire(timeout=20)

    # The second build fails for another reason, so nothing tries it again
    _settle(session.scr_watcher)
    _settle(session.scr_watcher)
    assert builds == ["build", "build"]
    assert session._save_count == 0
    session.scr_watcher.stop()


def test_a_failed_move_to_another_folder_is_tried_again(tmp_path, monkeypatch) -> None:
    from clicknick.services.scr_watcher import ScrWatcher

    found = tmp_path / "found"
    found.mkdir()
    (tmp_path / "Scr1.tmp").write_text("other", encoding="utf-8")
    watcher = ScrWatcher(tmp_path, MagicMock())
    snapshot = ScrWatcher._snapshot
    monkeypatch.setattr(ScrWatcher, "_snapshot", MagicMock(side_effect=OSError("denied")))
    with pytest.raises(OSError, match="denied"):
        watcher.watch(found)
    assert watcher.folder == tmp_path
    monkeypatch.setattr(ScrWatcher, "_snapshot", snapshot)
    watcher.watch(found)
    assert watcher.folder == found


def test_watching_starts_with_a_build_when_one_already_runs(tmp_path, monkeypatch) -> None:
    """That build may have read CLICK's files before the watcher's first look at them."""
    _saved_click_project(tmp_path, monkeypatch)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session._start_analysis_thread = MagicMock()
    root = MagicMock()
    session.reload_workspace_from_click(root)
    session.analysis.mark_building()

    session.start_analysis(root)
    assert session._start_analysis_thread.call_count == 2
    session.start_analysis(root)
    assert session._start_analysis_thread.call_count == 2
    session.scr_watcher.stop()


def test_saved_program_reports_what_can_be_compared(tmp_path) -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    assert session.saved_program().csv_dir is None

    project = tmp_path / "pyrung_project"
    session.analysis = _analysis(AnalysisStatus.BUILDING, project)
    session.analysis.generation = 3
    (project / "csv").mkdir(parents=True)
    building = session.saved_program()
    assert building.building is True
    assert building.csv_dir is None

    session.analysis.status = AnalysisStatus.READY
    ready = session.saved_program()
    assert ready.csv_dir == project / "csv"
    assert ready.generation == 3
    assert ready != building

    session.analysis = _analysis(AnalysisStatus.FAILED, error="broken")
    session.analysis.generation = 4
    failed = session.saved_program()
    assert failed.csv_dir is None
    assert failed.note == "Could not build the workspace. Help > About CLICK Project shows why."


@pytest.mark.parametrize("first_fails", [False, True])
def test_a_save_during_a_build_reads_as_building_until_its_own_build(
    tmp_path, monkeypatch, first_fails
) -> None:
    """If CLICK saves during a build, the workspace reads as building until the save's own build.

    The earlier build finishes first, whether it succeeds or fails. Its csv/ was built from the
    files before the save, so no reader may use it as the saved program.
    """
    from clicknick.services.analysis_service import AnalysisService

    _saved_click_project(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "clicknick.services.program_check_selection.ProgramCheckSelection",
        lambda _workspace: MagicMock(),
    )
    project = tmp_path / "pyrung_project"
    (project / "csv").mkdir(parents=True)
    first_running, release_first = threading.Event(), threading.Event()
    builds: list[int] = []

    def build_graph(*_args, on_project_generated, **_kwargs):
        builds.append(len(builds) + 1)
        if len(builds) == 1:
            first_running.set()
            assert release_first.wait(timeout=10)
        on_project_generated(project, ({}, {}))
        if first_fails and len(builds) == 1:
            raise ValueError("graph failed")
        return MagicMock(), MagicMock(), project, ({}, {})

    monkeypatch.setattr("clicknick.services.analysis_service._build_graph", build_graph)
    readings = []
    both_done = threading.Event()

    def rung_apply_workspace():
        try:
            return _get_project_dir(DispatchContext(analysis=session.analysis))
        except ValueError as exc:
            return str(exc)

    def finished() -> None:
        readings.append(
            (
                session.saved_program(),
                get_workspace_status(session.analysis).state,
                rung_apply_workspace(),
            )
        )
        if len(readings) == 2:
            both_done.set()

    session = ConnectionSession(
        ClickConnection("1", 2, "Example.ckp"), has_database=True, on_build_finished=finished
    )
    session.analysis = AnalysisService()
    session._start_analysis_thread(tmp_path, tmp_path / "SC_.mdb")
    assert first_running.wait(timeout=10)

    session._on_scr_changed()  # CLICK saves while the first build runs
    release_first.set()
    assert both_done.wait(timeout=10)

    (pre_save, pre_save_state, pre_save_workspace), (saved, state, workspace) = readings
    assert pre_save.save_count == 1
    assert pre_save.building is True
    assert pre_save.csv_dir is None
    # The workspace status and the commands that read the workspace, such as ``rung apply``,
    # also wait for the save's own build.
    assert pre_save_state is WorkspaceState.PREPARING
    assert "Try again when it finishes" in pre_save_workspace
    assert saved.save_count == 1
    assert saved.building is False
    assert saved.csv_dir == project / "csv"
    assert state is not WorkspaceState.PREPARING
    assert workspace == project


def test_a_save_that_cannot_be_read_during_a_build_reads_as_building_until_it_finishes(
    tmp_path, monkeypatch
) -> None:
    """If CLICK saves during a build and no database is found, the workspace stays building.

    Until the build finishes, the analysis reads as BUILDING, and the commands that read the
    workspace refuse it. Then the analysis fails because it found no database.
    """
    from clicknick.services.analysis_service import AnalysisService

    _saved_click_project(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "clicknick.services.program_check_selection.ProgramCheckSelection",
        lambda _workspace: MagicMock(),
    )
    project = tmp_path / "pyrung_project"
    (project / "csv").mkdir(parents=True)
    running, release = threading.Event(), threading.Event()

    def build_graph(*_args, on_project_generated, **_kwargs):
        on_project_generated(project, ({}, {}))
        running.set()
        assert release.wait(timeout=10)
        return MagicMock(), MagicMock(), project, ({}, {})

    monkeypatch.setattr("clicknick.services.analysis_service._build_graph", build_graph)
    outcomes: list[tuple[bool, str | None]] = []
    done = threading.Event()

    def finished(ok: bool, error: str | None) -> None:
        outcomes.append((ok, error))
        done.set()

    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.analysis = AnalysisService()
    session._start_analysis_thread(tmp_path, tmp_path / "SC_.mdb", on_complete=finished)
    assert running.wait(timeout=10)

    # CLICK saves while the build runs, and ClickNick cannot find the database for that save.
    monkeypatch.setattr("clicknick.utils.mdb_shared.find_click_database", lambda **_kwargs: None)
    session._on_scr_changed()
    try:
        assert session.analysis.status is AnalysisStatus.BUILDING
        with pytest.raises(ValueError, match="Try again when it finishes"):
            _get_project_dir(DispatchContext(analysis=session.analysis))
    finally:
        release.set()
    assert done.wait(timeout=10)

    assert outcomes == [(True, None)], "the build was discarded"
    assert session.analysis.status is AnalysisStatus.FAILED
    assert session.analysis.error == (
        "Could not find the database, SC_.mdb, of the connected CLICK project."
    )
    assert session.saved_program().csv_dir is None


def test_a_rebuild_that_fails_before_publishing_has_nothing_to_compare(
    tmp_path, monkeypatch
) -> None:
    """Review Changes must not compare with the save before the one that failed."""
    from clicknick.services.analysis_service import AnalysisService

    project = tmp_path / "pyrung_project"
    (project / "csv").mkdir(parents=True)

    def publishes(fails: bool):
        def build_graph(*_args, on_project_generated, **_kwargs):
            on_project_generated(project, ({}, {}))
            if fails:
                raise ValueError("graph failed")
            return MagicMock(), MagicMock(), project, ({}, {})

        return build_graph

    def fails_before_publishing(*_args, **_kwargs):
        raise ValueError("pyrung cannot convert this rung")

    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.analysis = AnalysisService()
    monkeypatch.setattr("clicknick.services.analysis_service._build_graph", publishes(False))
    session.analysis.build(tmp_path, None, persist_dir=project)
    assert session.saved_program().csv_dir == project / "csv"

    monkeypatch.setattr("clicknick.services.analysis_service._build_graph", fails_before_publishing)
    with pytest.raises(ValueError):
        session.analysis.build(tmp_path, None, persist_dir=project)
    failed = session.saved_program()
    assert failed.csv_dir is None
    assert failed.note == "Could not build the workspace. Help > About CLICK Project shows why."

    # If the build fails after it generated the workspace, Review Changes still compares
    # with this save.
    monkeypatch.setattr("clicknick.services.analysis_service._build_graph", publishes(True))
    with pytest.raises(ValueError):
        session.analysis.build(tmp_path, None, persist_dir=project)
    assert session.saved_program().csv_dir == project / "csv"


def test_switching_workspace_moves_and_restarts_the_simulation(tmp_path, monkeypatch) -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.analysis = MagicMock()
    session.simulation = MagicMock()
    monkeypatch.setattr(session, "_simulation_key", lambda: "Line1")
    workspace = tmp_path / "Example Workspace"
    known = ProjectWorkspaceConfig("Line1", tmp_path / "Other Workspace")
    session.pairing = WorkspacePairing(None, [known], "Several workspaces are known")

    session.use_workspace(ProjectWorkspaceConfig("Line1", workspace))

    assert session.workspace_dir == workspace.resolve()
    assert session.pairing == WorkspacePairing(
        ProjectWorkspaceConfig("Line1", workspace),
        [known, ProjectWorkspaceConfig("Line1", workspace)],
    )
    session.analysis.invalidate.assert_called_once_with()
    session.simulation.set_state_location.assert_called_once_with("Line1", workspace.resolve())
    session.simulation.relaunch.assert_called_once_with()
    assert session.workspace_dir == workspace.resolve()


def test_moving_the_workspace_keeps_the_simulator_settings_in_use(tmp_path, monkeypatch) -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.simulation = MagicMock()
    monkeypatch.setattr(session, "_simulation_key", lambda: "Line1")
    session.pairing = WorkspacePairing(ProjectWorkspaceConfig("Line1", tmp_path / "old"), [])

    session.workspace_moved(ProjectWorkspaceConfig("Line1", tmp_path / "new"))

    session.simulation.set_state_location.assert_called_once_with(
        "Line1", (tmp_path / "new").resolve(), moved=True
    )
    session.simulation.relaunch.assert_not_called()


def test_closing_the_connection_closes_the_simulator_first() -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    order: list[str] = []
    session.simulator = MagicMock(_on_close=lambda: order.append("simulator"))
    simulation = MagicMock(close=lambda: order.append("simulation"))
    session.simulation = simulation

    session.close()

    assert order == ["simulator", "simulation"]
    assert session.simulation is None


def test_main_window_review_changes_uses_consolidated_workflow() -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app._request_ui_refresh = MagicMock()
    app.root = MagicMock()
    app._update_status = MagicMock()
    app._live_server = SimpleNamespace(dispatch_now=MagicMock(return_value="opened"))
    app._session = SimpleNamespace(
        analysis=_analysis(AnalysisStatus.READY),
        has_database=True,
        staged_rungs=4,
    )
    workspace = WorkspaceController(app)
    workspace.status = MagicMock(
        return_value=SimpleNamespace(label="4 changed rungs", changed_rungs=4)
    )

    workspace.review_changes()

    app._live_server.dispatch_now.assert_called_once_with("rung apply")
    app._update_status.assert_called_once_with("Reviewing 4 changed rungs", "connected")


def test_review_changes_shows_each_folder_in_one_window(monkeypatch, tmp_path: Path) -> None:
    opened: list[MagicMock] = []

    def _open(*_args, **kwargs) -> MagicMock:
        opened.append(MagicMock(opened_with=kwargs))
        return opened[-1]

    monkeypatch.setattr("clicknick.views.review_changes_window.ReviewChangesWindow", _open)
    app = ClickNickApp.__new__(ClickNickApp)
    app.root = MagicMock()
    app._review_changes_windows = {}
    folder, source = tmp_path / "csv_output", tmp_path / "src" / "plc"

    # With nothing to paste and no window showing the folder, no window opens.
    app._show_review_changes(folder, source, None, None, False)
    assert opened == []

    app._show_review_changes(folder, source, "main.csv", [3], True)
    assert len(opened) == 1
    assert opened[0].opened_with["source_dir"] == source
    assert opened[0].opened_with["select"] == ("main.csv", [3])

    assert opened[0].opened_with["source"] == ProposalSource(WORKSPACE_SOURCE)
    # When the folder is exported again, the window that shows it reads it again.
    app._show_review_changes(folder, source, None, None, True)
    assert len(opened) == 1
    opened[0].reload.assert_called_once_with(
        ProposalSource(WORKSPACE_SOURCE), source_dir=source, refresh_source=None, select=None
    )

    # A closed window is forgotten, so its folder gets a new window. Another folder gets its
    # own window.
    opened[0].winfo_exists.return_value = False
    app._show_review_changes(folder)
    app._show_review_changes(tmp_path / "other")
    assert len(opened) == 3
    assert opened[1].opened_with["source_dir"] is None


def test_successful_main_window_reload_clears_changed_rung_count() -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app._request_ui_refresh = MagicMock()
    app._update_status = MagicMock()
    app._session = SimpleNamespace(record_rung_stage=MagicMock())
    proposal = MagicMock(shows_workspace_proposal=True)
    folder = MagicMock(shows_workspace_proposal=False)
    app._review_changes_windows = {Path("csv_output"): proposal, Path("export"): folder}

    WorkspaceController(app)._reload_finished(True, None)

    app._session.record_rung_stage.assert_called_once_with(0)
    app._update_status.assert_called_once_with("Workspace reloaded from CLICK", "connected")
    # The window that offered the discarded edits for pasting closes. A window on an
    # unrelated folder stays open.
    proposal.destroy.assert_called_once_with()
    folder.destroy.assert_not_called()


def test_main_window_reload_ignores_completion_from_replaced_session(monkeypatch) -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app._request_ui_refresh = MagicMock()
    app.root = MagicMock()
    app._update_status = MagicMock()
    workspace = WorkspaceController(app)
    workspace.status = MagicMock(return_value=SimpleNamespace(state=WorkspaceState.MODIFIED))
    old_session = SimpleNamespace(has_database=True, reload_workspace_from_click=MagicMock())
    app._session = old_session
    monkeypatch.setattr(
        "clicknick.workspace_controller.messagebox.askokcancel", lambda *_a, **_k: True
    )

    workspace.reload_from_click()
    callback = old_session.reload_workspace_from_click.call_args.args[1]
    app._session = SimpleNamespace(record_rung_stage=MagicMock())
    workspace._reload_finished = MagicMock()

    callback(True, None)

    workspace._reload_finished.assert_not_called()


def test_analysis_builds_run_one_at_a_time_and_coalesce(tmp_path) -> None:
    """While a build runs, later requests wait, and only the latest of them builds next.

    Every caller still gets a result.
    """
    import threading

    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    first_started = threading.Event()
    release_first = threading.Event()
    calls = []

    def build(scr_folder, db_path, **_kwargs):
        calls.append(scr_folder)
        if len(calls) == 1:
            first_started.set()
            assert release_first.wait(timeout=10)
        return True

    session.analysis = MagicMock()
    session.analysis.build.side_effect = build
    results = []
    done = threading.Event()

    def record(name):
        def on_complete(ok, error):
            results.append((name, ok, error))
            if len(results) == 3:
                done.set()

        return on_complete

    session._start_analysis_thread(tmp_path / "a", tmp_path / "db", on_complete=record("a"))
    assert first_started.wait(timeout=10)
    session._start_analysis_thread(tmp_path / "b", tmp_path / "db", on_complete=record("b"))
    session._start_analysis_thread(tmp_path / "c", tmp_path / "db", on_complete=record("c"))
    release_first.set()
    assert done.wait(timeout=10)

    assert calls == [tmp_path / "a", tmp_path / "c"]
    assert sorted(results) == [("a", True, None), ("b", True, None), ("c", True, None)]


def test_a_malformed_pyproject_does_not_fail_a_published_build(tmp_path, monkeypatch) -> None:
    workspace = tmp_path / "Line1 Workspace"
    workspace.mkdir()
    (workspace / "pyproject.toml").write_text("[tool.pyrung\nbroken = ", encoding="utf-8")
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.pairing = WorkspacePairing(ProjectWorkspaceConfig("Example", workspace))
    session.analysis = MagicMock()
    session.analysis.build.return_value = True
    monkeypatch.setattr("clicknick.connection_session.threading.Thread", _InlineThread)
    callback = MagicMock()

    session._start_analysis_thread(tmp_path, tmp_path / "db", on_complete=callback)

    callback.assert_called_once_with(True, None)
    session.analysis.mark_failed.assert_not_called()


class _InlineThread:
    def __init__(self, *, target, daemon):
        self.target = target

    def start(self):
        self.target()


def test_superseded_build_reports_failure_and_skips_selection_sync(tmp_path, monkeypatch) -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.analysis = MagicMock()
    session.analysis.build.return_value = False
    selection = MagicMock()
    monkeypatch.setattr(
        "clicknick.services.program_check_selection.ProgramCheckSelection",
        lambda _workspace: selection,
    )

    class _InlineThread:
        def __init__(self, *, target, daemon):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr("clicknick.connection_session.threading.Thread", _InlineThread)
    callback = MagicMock()

    session._start_analysis_thread(tmp_path, tmp_path / "db", on_complete=callback)

    selection.sync.assert_not_called()
    ok, error = callback.call_args.args
    assert ok is False and "changed while ClickNick was building the workspace" in error


def test_a_build_warning_is_reported_once_and_again_when_it_comes_back() -> None:
    from clicknick.services.analysis_service import (
        AnalysisResult,
        AnalysisService,
        AnalysisStatus,
    )

    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.analysis = AnalysisService()
    assert session.build_warning_to_report() is None  # Nothing has been built

    def finish(warning):
        session.analysis._result = AnalysisResult(
            dataview=MagicMock(), program=MagicMock(), warning=warning
        )
        session.analysis._status = AnalysisStatus.READY

    finish("could not read")
    assert session.build_warning_to_report() == "could not read"
    assert session.build_warning_to_report() is None
    finish("could not read")  # A rebuild with the same warning
    assert session.build_warning_to_report() is None
    finish(None)  # The next build reads the file
    assert session.build_warning_to_report() is None
    finish("could not read")
    assert session.build_warning_to_report() == "could not read"


def test_a_build_keeps_the_check_names_it_removed_until_they_are_reported(
    tmp_path, monkeypatch
) -> None:
    from clicknick.services.program_check_selection import ProgramCheckSelection

    appdata = tmp_path / "settings"
    appdata.mkdir()
    defaults = appdata / "check-defaults.toml"
    defaults.write_text('[tool.pyrung.check]\nselect = ["CMP", "OLD_RULE"]\n', encoding="utf-8")
    monkeypatch.setattr(
        "clicknick.services.program_check_selection.ProgramCheckSelection",
        lambda workspace: ProgramCheckSelection(workspace, appdata=appdata),
    )
    monkeypatch.setattr("clicknick.connection_session.threading.Thread", _InlineThread)
    session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
    session.analysis = MagicMock()
    session.analysis.build.return_value = True

    session._start_analysis_thread(tmp_path, tmp_path / "db")
    # A second build replaces the selection before the app asks
    defaults.write_text('[tool.pyrung.check]\nselect = ["GONE"]\n', encoding="utf-8")
    session._start_analysis_thread(tmp_path, tmp_path / "db")

    assert [item.names for item in session.dropped_checks_to_report()] == [
        ("OLD_RULE",),
        ("GONE",),
    ]
    assert session.dropped_checks_to_report() == ()
