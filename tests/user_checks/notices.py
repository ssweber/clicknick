"""Record the texts that the user checks see, and write them to one page for Sam to read.

A check sees message boxes, file dialogs, status lines, banners and notices. ``Notices``
records each text with the check's name and the step that showed it. The run keeps every
check's texts in one ``RunLog``, in the order the run showed them. When the run ends,
``RunLog.write_page`` writes them to one Markdown page.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

#: The step of a text that a check shows before its first ``step()`` call
SETUP_STEP = "Setup"


@dataclass(frozen=True)
class Notice:
    """One text that a check saw."""

    check: str
    #: The position of the step in ``CheckRun.steps``
    step_index: int
    #: Where the text showed, such as "Address Editor status line"
    where: str
    text: str
    #: For a box that asks a question, the answer that the check gave
    answer: str | None = None


@dataclass
class CheckRun:
    """A check in the run: its title, and whether it passed."""

    nodeid: str
    title: str
    outcome: str = "did not finish"
    #: The check's steps, in order
    steps: list[str] = field(default_factory=lambda: [SETUP_STEP])


@dataclass
class RunLog:
    """Every check in the run and every text that the checks saw, in run order."""

    checks: dict[str, CheckRun] = field(default_factory=dict)
    notices: list[Notice] = field(default_factory=list)

    def write_page(self, path: Path) -> None:
        """Write the page that lists each check and the texts that it saw, in run order."""
        lines = [
            "# Texts that the user checks showed",
            "",
            f"Run on {datetime.now():%Y-%m-%d %H:%M}. "
            f"{len(self.checks)} {'check' if len(self.checks) == 1 else 'checks'} ran. "
            "Each check lists its texts in the order that the run showed them.",
        ]
        for check in self.checks.values():
            lines += ["", f"## {check.title}", "", f"`{check.nodeid}` {check.outcome}."]
            seen = [notice for notice in self.notices if notice.check == check.nodeid]
            number = 0
            for index, step in enumerate(check.steps):
                shown = [notice for notice in seen if notice.step_index == index]
                if index == 0 and not shown:
                    continue
                lines += ["", f"### {step}"]
                if not shown:
                    lines += ["", "No text showed."]
                for notice in shown:
                    number += 1
                    lines += ["", f"{number}. {notice.where}:", ""]
                    lines += [
                        f"   > {line}" if line else "   >" for line in notice.text.splitlines()
                    ]
                    if notice.answer is not None:
                        lines += ["", f"   The check answered {notice.answer}."]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


#: The log of the current pytest run
RUN = RunLog()


class UnansweredError(AssertionError):
    """Raised at the end of a check when a box or dialog asked something that the check did not answer."""


@dataclass
class _Answer:
    match: str
    value: Any


class Notices:
    """Records the texts that one check sees, and answers the boxes and dialogs that ask.

    The ``notices`` fixture makes one for each check and routes every Tk message box, file
    dialog and simple dialog through it. A box that asks takes the next answer that the
    check gave to ``answer()`` with a matching title or text. If no answer matches, the box
    returns None, as if the user cancelled, and the check fails when it ends.
    """

    def __init__(self, log: RunLog, check: CheckRun) -> None:
        self._log = log
        self._run = check
        self._check = check.nodeid
        self._answers: list[_Answer] = []
        self._last: dict[int, str] = {}
        #: The boxes and dialogs that asked and got no answer
        self.unanswered: list[str] = []

    def step(self, name: str) -> None:
        """Start the step *name*. The texts shown from now on are recorded under it.

        The page lists each step in order, and says so when a step showed no text.
        """
        self._run.steps.append(name)

    def record(self, where: str, text: str, answer: str | None = None) -> None:
        """Record *text*, shown at *where* in the current step."""
        step_index = len(self._run.steps) - 1
        self._log.notices.append(Notice(self._check, step_index, where, text, answer))

    def texts(self, where: str | None = None) -> list[str]:
        """Return the texts that this check saw so far, only those at *where* if given."""
        return [
            notice.text
            for notice in self._log.notices
            if notice.check == self._check and (where is None or notice.where == where)
        ]

    def answer(self, match: str, value: Any) -> None:
        """Answer the next box or dialog whose title or text contains *match* with *value*.

        For a file dialog, *value* is the path that the dialog returns.
        """
        self._answers.append(_Answer(match, value))

    def take_answer(self, where: str, *texts: str) -> Any:
        """Return the first answer that matches one of *texts*, and drop it.

        If no answer matches, note the box as unanswered and return None.
        """
        for index, answer in enumerate(self._answers):
            if any(answer.match in text for text in texts if text):
                del self._answers[index]
                return answer.value
        self.unanswered.append(f"{where}: {' / '.join(text for text in texts if text)}")
        return None

    def watch(self, target: tk.Variable | tk.Misc, where: str) -> None:
        """Record each new text of *target* as shown at *where*.

        *target* is a Tk variable, such as a status line's ``StringVar``, or a widget whose
        ``text`` the code sets with ``configure`` or ``config``. The text that *target* holds
        now is recorded first. An empty text and a text that repeats the last one are not
        recorded.
        """
        if isinstance(target, tk.Variable):
            variable = target
            self._seen(id(variable), where, str(variable.get()))
            variable.trace_add(
                "write", lambda *_: self._seen(id(variable), where, str(variable.get()))
            )
            return
        widget = target
        self._seen(id(widget), where, str(widget.cget("text")))
        original: Callable[..., Any] = widget.configure

        def configure(cnf: Any = None, **kw: Any) -> Any:
            result = original(cnf, **kw)
            if "text" in kw or (isinstance(cnf, dict) and "text" in cnf):
                self._seen(id(widget), where, str(widget.cget("text")))
            return result

        widget.configure = widget.config = configure  # type: ignore[method-assign]

    def _seen(self, key: int, where: str, text: str) -> None:
        if not text or self._last.get(key) == text:
            self._last[key] = text
            return
        self._last[key] = text
        self.record(where, text)
