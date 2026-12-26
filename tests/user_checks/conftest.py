"""Fixtures for the user checks: opt-in tests that walk items of the roadmap's "Open user checks".

Every test in this folder gets the ``usercheck`` marker. ``make test`` leaves them out, and
``make user-checks`` runs them. The page of texts that the checks saw goes to ``PAGE``.
"""

from __future__ import annotations

import gc
import time
import tkinter as tk
from collections.abc import Callable, Iterator
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog
from typing import Any

import pytest
from mock_project import MockProject

from clicknick.utils.scheduling import TkGarbageCollector

from .notices import RUN, CheckRun, Notices, UnansweredError

HERE = Path(__file__).resolve().parent
#: The page that a run writes, under the repo's dist folder
PAGE = HERE.parents[1] / "dist" / "user-checks" / "notices.md"

_BOX_KINDS = {
    "showinfo": "Information box",
    "showwarning": "Warning box",
    "showerror": "Error box",
    "askquestion": "Question box",
    "askokcancel": "OK/Cancel box",
    "askyesno": "Yes/No box",
    "askyesnocancel": "Yes/No/Cancel box",
    "askretrycancel": "Retry/Cancel box",
}
_FILE_DIALOGS = ("askopenfilename", "askopenfilenames", "asksaveasfilename", "askdirectory")
_SIMPLE_DIALOGS = ("askstring", "askinteger", "askfloat")


def _in_this_folder(item: pytest.Item) -> bool:
    return HERE in Path(item.path).resolve().parents


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark every test in this folder, before ``-m`` picks the tests to run."""
    for item in items:
        if _in_this_folder(item):
            item.add_marker(pytest.mark.usercheck)


def _title(item: pytest.Item) -> str:
    """Return the first line of the check's docstring, or its name."""
    doc = getattr(getattr(item, "function", None), "__doc__", None) or ""
    return doc.strip().split("\n")[0] or item.name


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item) -> Iterator[Any]:
    """Note on the page whether each check passed, and the first phase that failed."""
    report = yield
    check = RUN.checks.get(item.nodeid)
    if check is None or check.outcome.startswith("failed"):
        return report
    if report.failed:
        check.outcome = f"failed in {report.when}"
    elif report.skipped:
        check.outcome = "skipped"
    elif report.when == "call":
        check.outcome = "passed"
    return report


def pytest_sessionfinish(session: pytest.Session) -> None:
    if RUN.checks:
        RUN.write_page(PAGE)


def pytest_terminal_summary(terminalreporter: Any) -> None:
    if RUN.checks:
        terminalreporter.write_line(f"The texts that the checks saw: {PAGE}")


#: The button that each answer stands for, by the kind of box
_BUTTONS: dict[str, dict[Any, str]] = {
    "askquestion": {"yes": "Yes", "no": "No"},
    "askokcancel": {True: "OK", False: "Cancel"},
    "askyesno": {True: "Yes", False: "No"},
    "askyesnocancel": {True: "Yes", False: "No", None: "Cancel"},
    "askretrycancel": {True: "Retry", False: "Cancel"},
}
_NO_ANSWER = "Cancel, because it had no answer for this box"


@pytest.fixture(autouse=True)
def notices(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[Notices]:
    """Record what the check sees, and route every box and dialog to the check's answers."""
    nodeid = request.node.nodeid
    check = RUN.checks[nodeid] = CheckRun(nodeid, _title(request.node))
    seen = Notices(RUN, check)

    def box(name: str) -> Callable[..., Any]:
        kind = _BOX_KINDS[name]

        def show(title: str | None = None, message: str | None = None, **_options: Any) -> Any:
            where = f'{kind} "{title}"'
            if name.startswith("show"):
                seen.record(where, message or "")
                return "ok"
            unanswered = len(seen.unanswered)
            answer = seen.take_answer(where, title or "", message or "")
            said = _NO_ANSWER if len(seen.unanswered) > unanswered else None
            said = said or _BUTTONS[name].get(answer, repr(answer))
            seen.record(where, message or "", answer=said)
            return answer

        return show

    def file_dialog(name: str) -> Callable[..., Any]:
        def ask(**options: Any) -> Any:
            title = options.get("title") or ""
            answer = seen.take_answer("File dialog", title)
            said = _NO_ANSWER if answer is None else Path(str(answer)).name
            seen.record("File dialog", title, answer=said)
            # A file dialog returns "" when the user cancels.
            return "" if answer is None else answer

        return ask

    def simple_dialog(name: str) -> Callable[..., Any]:
        def ask(title: str, prompt: str, **_options: Any) -> Any:
            where = f'Dialog "{title}"'
            unanswered = len(seen.unanswered)
            answer = seen.take_answer(where, title, prompt)
            said = _NO_ANSWER if len(seen.unanswered) > unanswered else repr(answer)
            seen.record(where, prompt, answer=said)
            return answer

        return ask

    for name in _BOX_KINDS:
        monkeypatch.setattr(messagebox, name, box(name))
    for name in _FILE_DIALOGS:
        monkeypatch.setattr(filedialog, name, file_dialog(name))
    for name in _SIMPLE_DIALOGS:
        monkeypatch.setattr(simpledialog, name, simple_dialog(name))

    yield seen

    if seen.unanswered:
        raise UnansweredError(
            "A box or dialog asked something that the check did not answer: "
            + "; ".join(seen.unanswered)
        )


class NoClick:
    """A window detector that finds no CLICK window, so a check never reaches a real one."""

    def get_click_instances(self) -> list[Any]:
        return []

    def check_window_exists(self, window_pid: str) -> bool:
        return False

    def get_window_title(self, window_id: int) -> str | None:
        return None

    def get_window_handle(self, pid: Any) -> int | None:
        return None

    def detect_child_window(self, click_pid: str) -> None:
        return None


def _watched() -> list[tuple[type, str, str]]:
    """Return the windows whose texts every check records.

    Each entry names the class, the attribute that holds the text, and where the page says
    the text showed. Add an entry when a check needs the texts of another window.
    """
    from clicknick.views.address_editor.panel import AddressPanel
    from clicknick.views.address_editor.window import AddressEditorWindow
    from clicknick.views.dataview_editor.panel import DataviewPanel

    return [
        (AddressEditorWindow, "status_var", "Address Editor status line"),
        (AddressPanel, "program_notice", "Address Editor notice above the table"),
        (DataviewPanel, "status_label", "Data View status line"),
    ]


def _record_on_open(
    monkeypatch: pytest.MonkeyPatch, notices: Notices, cls: type, attribute: str, where: str
) -> None:
    """Make each *cls* that opens record the texts of its *attribute* as shown at *where*."""
    original = cls.__init__

    def init(self: Any, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **kwargs)
        notices.watch(getattr(self, attribute), where)

    monkeypatch.setattr(cls, "__init__", init)


def _new_app(cls: Callable[[], Any]) -> Any:
    """Create the app. Try again if Tk fails to read init.tcl while other test processes start.

    The app creates its Tk root first, so a failure there leaves nothing behind.
    """
    for attempt in range(5):
        try:
            return cls()
        except tk.TclError:
            if attempt == 4:
                raise
            time.sleep(1)
    raise AssertionError("unreachable")


@pytest.fixture
def app(notices: Notices, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """A ClickNickApp with its main window hidden and no CLICK window to find.

    Each window that ``_watched`` lists records its texts in *notices* from the moment it
    opens. So does the main window's status line.
    """
    from clicknick.app import ClickNickApp

    for cls, attribute, where in _watched():
        _record_on_open(monkeypatch, notices, cls, attribute, where)

    clicknick = _new_app(ClickNickApp)
    clicknick.detector = NoClick()
    # ClickNickApp.run does this, and no check calls run.
    collector = TkGarbageCollector(clicknick.root)
    notices.watch(clicknick.status_var, "Main window status line")
    yield clicknick
    try:
        clicknick._close_data(prompt_save=False)
        clicknick.on_closing()
    except tk.TclError:
        pass
    # Delete this check's windows here, and not on a thread of the next check.
    gc.collect()
    collector.close()


@pytest.fixture
def mock_project(tmp_path: Path) -> MockProject:
    """The conveyor project of devtools/mock_project.py, saved under the check's temp folder."""
    return MockProject(tmp_path / "project")
