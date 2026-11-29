"""Tests for DataSession: the loaded data and the windows bound to it."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from clicknick.data_session import DataSession


class FakeStore:
    def __init__(self, *, unsaved: bool = False, save_error: Exception | None = None) -> None:
        self._unsaved = unsaved
        self.stop_file_monitoring = MagicMock()
        self.save_all_changes = MagicMock(side_effect=save_error)

    def has_unsaved_changes(self) -> bool:
        return self._unsaved


class FakeWindow:
    def __init__(
        self, session: DataSession | None = None, *, unsaved: bool = False, saves: bool = True
    ) -> None:
        self.session = session
        self.unsaved = unsaved
        self.saves = saves
        self.closed = False
        self.saved = False
        self.commits = True
        self.commit_calls = 0

    def commit_open_cell_editor(self) -> bool:
        self.commit_calls += 1
        return self.commits

    def close_without_prompt(self) -> None:
        self.closed = True
        # Real windows unregister themselves while the session closes them.
        if self.session is not None:
            self.session.unregister_editor(self)
            self.session.unregister_dataview_window(self)

    def has_unsaved_changes(self) -> bool:
        return self.unsaved

    def save_all(self) -> bool:
        self.saved = self.saves
        return self.saves


@pytest.fixture
def answers(monkeypatch):
    """Queue answers for askyesnocancel and record each prompt."""
    queue: list[bool | None] = []
    prompts: list[str] = []

    def ask(title, message, **kwargs):
        prompts.append(message)
        return queue.pop(0)

    monkeypatch.setattr("tkinter.messagebox.askyesnocancel", ask)
    monkeypatch.setattr("tkinter.messagebox.showerror", MagicMock())
    return queue, prompts


def test_force_close_closes_every_window_and_stops_monitoring() -> None:
    session = DataSession(FakeStore())
    editors = [FakeWindow(session), FakeWindow(session)]
    dataview = FakeWindow(session)
    for editor in editors:
        session.register_editor(editor)
    session.register_dataview_window(dataview)
    assert session.has_open_windows

    session.force_close()

    assert all(editor.closed for editor in editors)
    assert dataview.closed
    assert not session.has_open_windows
    session.store.stop_file_monitoring.assert_called_once()


def test_close_without_unsaved_changes_does_not_prompt(answers) -> None:
    _queue, prompts = answers
    session = DataSession(FakeStore())
    editor = FakeWindow(session)
    session.register_editor(editor)

    assert session.close(prompt_save=True)

    assert prompts == []
    assert editor.closed


def test_cancel_at_address_prompt_closes_nothing(answers) -> None:
    queue, _prompts = answers
    queue.append(None)
    session = DataSession(FakeStore(unsaved=True))
    editor = FakeWindow(session)
    session.register_editor(editor)

    assert not session.close(prompt_save=True)

    assert not editor.closed
    session.store.save_all_changes.assert_not_called()
    session.store.stop_file_monitoring.assert_not_called()


def test_dataview_prompt_comes_first_and_cancel_stops_there(answers) -> None:
    queue, prompts = answers
    queue.append(None)
    session = DataSession(FakeStore(unsaved=True))
    dataview = FakeWindow(session, unsaved=True)
    session.register_dataview_window(dataview)

    assert not session.close(prompt_save=True)

    assert len(prompts) == 1 and "Data View Editor" in prompts[0]
    assert not dataview.closed


def test_yes_saves_both_then_closes(answers) -> None:
    queue, prompts = answers
    queue.extend([True, True])
    session = DataSession(FakeStore(unsaved=True))
    dataview = FakeWindow(session, unsaved=True)
    session.register_dataview_window(dataview)

    assert session.close(prompt_save=True)

    assert len(prompts) == 2
    assert dataview.saved and dataview.closed
    session.store.save_all_changes.assert_called_once()


def test_failed_save_keeps_everything_open(answers) -> None:
    queue, _prompts = answers
    queue.append(True)
    session = DataSession(FakeStore(unsaved=True, save_error=RuntimeError("locked")))
    editor = FakeWindow(session)
    session.register_editor(editor)

    assert not session.close(prompt_save=True)

    assert not editor.closed
    session.store.stop_file_monitoring.assert_not_called()


def test_failed_or_cancelled_dataview_save_closes_nothing(answers) -> None:
    queue, prompts = answers
    queue.append(True)
    session = DataSession(FakeStore(unsaved=True))
    dataview = FakeWindow(session, unsaved=True, saves=False)
    session.register_dataview_window(dataview)

    assert not session.close(prompt_save=True)

    assert len(prompts) == 1, "the address prompt is not reached"
    assert not dataview.closed
    session.store.save_all_changes.assert_not_called()
    session.store.stop_file_monitoring.assert_not_called()


def test_open_cell_editors_commit_before_unsaved_changes_are_checked(answers) -> None:
    store = FakeStore()
    session = DataSession(store)
    editor = FakeWindow(session)

    def typed_text_becomes_an_edit() -> bool:
        store._unsaved = True
        return True

    editor.commit_open_cell_editor = typed_text_becomes_an_edit  # type: ignore[method-assign]
    session.register_editor(editor)
    queue, prompts = answers
    queue.append(False)

    assert session.close(None)

    assert prompts == ["You have unsaved address changes. Save before closing?"]


def test_a_cell_editor_that_will_not_commit_stops_the_close(answers) -> None:
    session = DataSession(FakeStore())
    editor = FakeWindow(session)
    editor.commits = False
    session.register_editor(editor)

    assert not session.close(None)

    assert not editor.closed


def test_a_dataview_cell_that_will_not_commit_stops_the_close(answers) -> None:
    session = DataSession(FakeStore())
    dataview = FakeWindow(session)
    dataview.commits = False
    session.register_dataview_window(dataview)

    assert not session.close(None)

    assert dataview.commit_calls == 1
    assert not dataview.closed


def test_every_open_cell_editor_is_committed_even_after_one_fails() -> None:
    session = DataSession(FakeStore())
    first, second = FakeWindow(session), FakeWindow(session)
    first.commits = False
    session.register_editor(first)
    session.register_editor(second)

    assert not session.commit_open_cell_editors()

    assert (first.commit_calls, second.commit_calls) == (1, 1)


# -- Data View saves ------------------------------------------------------------------


def test_a_data_view_save_is_passed_on_in_one_call(tmp_path) -> None:
    reports: list = []
    session = DataSession(FakeStore(), on_dataview_saved=reports.append)
    paths = [tmp_path / "One.cdv", tmp_path / "Two.cdv"]

    session.dataview_saved(paths)

    assert reports == [paths]


def test_a_save_into_the_closed_click_windows_folder_is_not_passed_on(tmp_path) -> None:
    reports: list = []
    session = DataSession(FakeStore(), on_dataview_saved=reports.append)
    gone = tmp_path / "CLICK (000000DE)"
    session.click_window_closed(gone)
    kept = tmp_path / "elsewhere" / "Two.cdv"

    session.dataview_saved([gone / "DataView" / "One.cdv"])
    session.dataview_saved([tmp_path / "click (000000de)" / "DataView" / "One.cdv", kept])

    assert reports == [[kept]]  # Windows paths ignore case.
