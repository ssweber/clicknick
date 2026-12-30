"""Walk user checks that need both ClickNick's windows and a real CLICK.

    uv run python devtools/click_user_checks.py [--out DIR] [--only NAME ...] [--timeout S]

Each check gets a CLICK and a new project of its own. The runner (click_runner.py) starts the
CLICK in its ``new`` mode and calls ``on_new_project``. The check fills the project there, opens
ClickNick's app (``ClickNickApp``) and connects it to that CLICK. Then it drives both. ``CHECKS``
lists the checks in the order in which they run. The first line of each check's function says what
the check does and what must hold.

The checks prove the outcome from CLICK's files: the rows of SC_.mdb, the bytes of the ``.cdv``
file, and the main program that laddercodec decodes from the saved Scr*.tmp files.

ClickNick runs on the main thread, in Tk's main loop. Each act in CLICK runs on a thread of its
own (``Stage.act``), so ClickNick follows CLICK's window and clipboard during the act, as it does
for a user. No act starts while ClickNick redraws CLICK's ladder after a Sync or a Data View save.

A check answers a box of ClickNick's only by its kind, title and text (``Boxes``). Any other box
gets no answer. It fails the check, and the result holds its text.

``DIR/<check>/`` holds the check's files:

- ``runner/``: the runner's ``--out`` folder, with its result.json and run.log;
- ``projects/``: the projects that CLICK saved, and the folder that Review Changes compares with;
- ``mdb/``: the copies of SC_.mdb that the check read;
- ``copied-N.bin``: what CLICK put on the clipboard at each Ctrl+C that ClickNick checked;
- ``result.json``: the check's status, text and details, each box that ClickNick showed, and how
  the runner ended.

``DIR/summary.json`` lists the checks, and stdout shows the same list. The exit code is 0 when
every check passed, 1 when one failed and 2 when the script refused to start or stopped early. A
check that fails does not stop the checks after it. A runner that does not end ``ok`` does.

These rules keep the script away from your own work:

- The runner refuses to start while any CLICK runs. ClickNick sees only the window that the runner
  started (``Stage.open_clicknick``).
- ``LOCALAPPDATA`` points at ``DIR/localappdata`` before ClickNick is imported, and the folder that
  ClickNick offers for new workspaces is ``DIR/workspaces``.
- The script never connects to a PLC. It uses the runner's ``new`` mode, which has no such step.

ClickNick's windows show on the desktop, and the checks use the clipboard. Leave the mouse, the
keyboard and the clipboard alone while the script runs. What you had on the clipboard is lost, and
it holds CLICK rungs afterwards. The runner ends CLICK's process, so a check can leave a
``CLICK (...)`` folder in %TEMP%. The script is never part of ``make test`` or CI.
"""

from __future__ import annotations

import argparse
import csv
import gc
import io
import os
import shutil
import sys
import threading
import time
import tkinter as tk
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog
from typing import TYPE_CHECKING, Any

from pyclickplc import (
    make_address_record,
    make_dataview_record,
    read_cdv,
    write_cdv,
    write_csv,
)
from pyclickplc.addresses import get_addr_key

sys.path.insert(0, str(Path(__file__).resolve().parent))
# At the end, so that no module of the tests hides one of the same name
sys.path.append(str(Path(__file__).resolve().parents[1] / "tests"))

import click_desktop as cd  # noqa: E402
import click_runner as cr  # noqa: E402
import click_smoke as cs  # noqa: E402
from click_smoke import CheckFailed  # noqa: E402
from user_checks import drive  # noqa: E402

if TYPE_CHECKING:
    from laddercodec import Rung

    from clicknick.app import ClickNickApp
    from clicknick.views.review_changes_window import ReviewChangesWindow

CPU = "C0-11DD1E-D"

# How long a check waits for ClickNick, such as for the workspace build, in seconds
DEFAULT_TIMEOUT = 180.0
# How long a check waits for one act in CLICK, in seconds. Each wait of the runner's is shorter,
# so the runner gives up first and says why
ACT_TIMEOUT = 900.0
# How long a check waits for ClickNick to redraw CLICK's ladder. ClickNick gives up after about 20 s
REDRAW_TIMEOUT = 40.0
# How long ClickNick runs on after a No, so that a late write would show, in seconds
LATE_WRITE = 3.0
# How long a pasted ladder may still settle after CLICK answers again, in seconds
PASTE_SETTLE = 1.0

# The nickname of C1 in the project that the user edits, in the other project, and after the edit
MINE, OTHER, EDITED = "Motor", "Smoke_Init", "Motor_Run"
# The Data View has one name in both projects, so ClickNick could write the wrong one
DATA_VIEW = "Motor"
MINE_VIEW, OTHER_VIEW, ADDED_ROW = ["C1", "C2"], ["X001", "Y001", "DS1"], "C5"

# CLICK's Data View window, and the Open dialog of Import Data View, as live runs on 2026-11-29
# dumped them
IMPORT_DATA_VIEW = cr.Expect("import_data_view", "#32770", "Import Data View", cr.MAIN)
DATA_VIEW_WINDOW = cr.Expect("data_view", "TfrmDataView", None, cr.MAIN)

# A click at this x selects the rung that is drawn at the click's y. The view's y runs from
# NUMBER_Y, and the step is less than the height of a rung
NUMBER_X = 25
NUMBER_Y = range(30, 700, 15)

# The boxes that ask nothing, by the title and how the text starts. ClickNick may show them in
# any check
INFORMATION = (
    ("First-Time Tips", "Address Editor\n"),
    ("First-Time Tips", "Data View Editor\n"),
    ("First-Time Tips", "Review Changes\n"),
    ("Redraw Ladder in CLICK", "CLICK doesn't redraw its ladder"),
)

_BOXES = (
    "showinfo",
    "showwarning",
    "showerror",
    "askquestion",
    "askokcancel",
    "askyesno",
    "askyesnocancel",
    "askretrycancel",
)
_FILE_DIALOGS = ("askopenfilename", "askopenfilenames", "asksaveasfilename", "askdirectory")
_SIMPLE_DIALOGS = ("askstring", "askinteger", "askfloat")


class Boxes:
    """Stands in for Tk's message boxes and file dialogs, and answers only what a check expects."""

    def __init__(self) -> None:
        self.shown: list[dict[str, Any]] = []
        self.unexpected: list[str] = []
        self._expected: list[tuple[str, str, tuple[str, ...], Any]] = []
        self._originals: list[tuple[Any, str, Any]] = []

    def expect(self, kind: str, title: str, *texts: str, answer: Any = "ok") -> None:
        """Answer one box of *kind* titled *title* with *answer*, if its text holds all *texts*."""
        self._expected.append((kind, title, texts, answer))

    def count(self, kind: str, title: str) -> int:
        """Return how many boxes of *kind* titled *title* showed."""
        return sum((box["kind"], box["title"]) == (kind, title) for box in self.shown)

    def show(self, kind: str, title: str, text: str) -> Any:
        """Return the answer to the box.

        Raises:
            CheckFailed: The check does not expect the box.
        """
        box: dict[str, Any] = {"kind": kind, "title": title, "text": text}
        self.shown.append(box)
        for expected in self._expected:
            wanted_kind, wanted_title, texts, answer = expected
            if (kind, title) == (wanted_kind, wanted_title) and all(t in text for t in texts):
                self._expected.remove(expected)
                box["answer"] = answer
                return answer
        if kind == "showinfo" and any(
            title == known and text.startswith(start) for known, start in INFORMATION
        ):
            box["answer"] = "ok"
            return "ok"
        self.unexpected.append(
            f"ClickNick showed a box that no step expects: {kind} {title!r}: {text}"
        )
        raise CheckFailed(self.unexpected[-1])

    def install(self) -> None:
        """Put this object in place of every function that shows a box or a dialog."""

        def box(name: str) -> Callable[..., Any]:
            return lambda title=None, message=None, **_options: self.show(
                name, title or "", message or ""
            )

        def file_dialog(name: str) -> Callable[..., Any]:
            return lambda **options: self.show(name, options.get("title") or "", "")

        def simple_dialog(name: str) -> Callable[..., Any]:
            return lambda title, prompt, **_options: self.show(name, title or "", prompt or "")

        for module, names, make in (
            (messagebox, _BOXES, box),
            (filedialog, _FILE_DIALOGS, file_dialog),
            (simpledialog, _SIMPLE_DIALOGS, simple_dialog),
        ):
            for name in names:
                self.put(module, name, make(name))

    def put(self, module: Any, name: str, value: Any) -> None:
        """Put *value* in place of *name* in *module* until ``remove``."""
        self._originals.append((module, name, getattr(module, name)))
        setattr(module, name, value)

    def remove(self) -> None:
        """Put back everything that ``put`` replaced."""
        while self._originals:
            module, name, original = self._originals.pop()
            setattr(module, name, original)


class Stage:
    """The runner's CLICK and ClickNick's app, for one check."""

    def __init__(
        self,
        run: cr.Run,
        new: cr.NewProject,
        folder: Path,
        details: dict[str, Any],
        *,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.run = run
        self.new = new
        self.temp = new.temp
        self.folder = folder
        self.projects = folder / "projects"
        self.projects.mkdir(parents=True)
        self.details = details
        self.timeout = timeout
        self.boxes = Boxes()
        self.callback_errors: list[str] = []
        self.interrupted = False
        self.app: Any = None
        self._collector: Any = None

    # -- ClickNick -----------------------------------------------------------

    def open_clicknick(self) -> ClickNickApp:
        """Open ClickNick and connect it to the runner's CLICK, as its start does for a user.

        ClickNick connects to the first CLICK window that its detector lists. Here the detector
        lists only the window that the runner started.

        Raises:
            CheckFailed: The window is not the runner's, or ClickNick connected to another one.
        """
        from clicknick.app import ClickNickApp
        from clicknick.utils.scheduling import TkGarbageCollector

        new = self.new
        windows, _others = cr.classify(self.run.desktop.windows(new.pid), [])
        main = windows.get(cr.MAIN)
        if (self.run.pid, self.run.main) != (new.pid, new.main) or (
            main is None or main.hwnd != new.main
        ):
            raise CheckFailed(
                f"Window {new.main} of process {new.pid} is not the CLICK that the runner started. "
                "ClickNick was not opened."
            )
        self.boxes.install()
        app = self.app = ClickNickApp()
        app.root.report_callback_exception = self._callback_raised
        self._collector = TkGarbageCollector(app.root)
        every_window = app.detector.get_click_instances

        def own_window() -> list[Any]:
            return [
                instance
                for instance in every_window()
                if (instance.pid, instance.hwnd) == (str(new.pid), new.main)
            ]

        app.detector.get_click_instances = own_window
        listed = own_window()
        if len(listed) != 1:
            raise CheckFailed(f"ClickNick lists the runner's CLICK {len(listed)} times, not once.")
        app._connection.refresh_click_instances()
        app._show_main_window()
        self.until(lambda: app._data is not None, "ClickNick to load CLICK's nicknames")
        click = app._click
        if click is None or (click.pid, click.hwnd) != (str(new.pid), new.main):
            raise CheckFailed(f"ClickNick connected to {click}, not to the runner's CLICK.")
        if not app.using_database:
            raise CheckFailed("ClickNick did not open SC_.mdb.")
        return app

    def _callback_raised(self, kind: Any, error: Any, trace: Any) -> None:
        if isinstance(error, KeyboardInterrupt):
            self.interrupted = True
            self.app.root.quit()
        else:
            self.callback_errors.append("".join(traceback.format_exception(kind, error, trace)))

    def _dialog(self) -> tk.Misc | None:
        """Return the ClickNick dialog that holds the grab, or None.

        Tk lists the grabs of every Tk app in the process, and ``nametowidget`` does not know the
        list of an open combobox.
        """
        root = self.app.root
        for name in root.tk.splitlist(root.tk.call("grab", "current")):
            try:
                window = root.nametowidget(name)
            except KeyError:
                continue
            if window.grab_status() is not None:
                return window.winfo_toplevel()
        return None

    def look(self) -> None:
        """Fail the check if ClickNick showed a box that no step expects, or a callback raised."""
        if self.interrupted:
            raise KeyboardInterrupt
        if self.boxes.unexpected:
            raise CheckFailed(self.boxes.unexpected[0])
        window = self._dialog()
        if window is not None:
            text = f"ClickNick opened a dialog that no step expects: {window.title()!r}: "
            text += " | ".join(_texts(window))
            self.boxes.unexpected.append(text)
            window.destroy()
            raise CheckFailed(text)
        if self.callback_errors:
            raise CheckFailed(f"A callback of ClickNick's raised:\n{self.callback_errors[0]}")

    def until(self, condition: Callable[[], Any], what: str, timeout: float | None = None) -> None:
        """Let ClickNick run until *condition* holds.

        Raises:
            CheckFailed: The time ran out, or ``look`` found something.
        """
        seconds = self.timeout if timeout is None else timeout

        def looked() -> Any:
            self.look()
            return condition()

        try:
            drive.wait_until(self.app.root, looked, what, seconds)
        except AssertionError as exc:
            raise CheckFailed(str(exc)) from exc

    def let_run(self, seconds: float) -> None:
        """Let ClickNick run for *seconds*."""
        end = time.monotonic() + seconds
        self.until(lambda: time.monotonic() >= end, f"{seconds:g} s", seconds + 5)

    def until_redrawn(self) -> None:
        """Wait until ClickNick no longer redraws CLICK's ladder. It opens a box of CLICK's then."""
        self.until(
            lambda: not self.app._connection._redraw_running,
            "ClickNick to finish the redraw of CLICK's ladder",
            REDRAW_TIMEOUT,
        )

    def act[T](self, call: Callable[[], T]) -> T:
        """Call *call*, which acts in CLICK through the runner, while ClickNick runs.

        What *call* raises, such as ``cr.Aborted``, is raised here. A box of ClickNick's fails the
        check only once *call* has ended, so the runner is never cut off in the middle of an act.
        """
        if self.app is None:
            return call()
        self.until_redrawn()
        returned: list[T] = []
        raised: list[BaseException] = []

        def work() -> None:
            try:
                returned.append(call())
            except BaseException as exc:
                raised.append(exc)

        thread = threading.Thread(target=work, name="act-in-click", daemon=True)
        thread.start()
        drive.wait_until(
            self.app.root,
            lambda: self.interrupted or not thread.is_alive(),
            "the act in CLICK to end",
            ACT_TIMEOUT,
        )
        if raised:
            raise raised[0]
        self.look()
        return returned[0]

    def close_clicknick(self) -> None:
        """Close ClickNick without a save, and wait for a redraw that still runs."""
        app, self.app = self.app, None
        try:
            if app is None:
                return
            deadline = time.monotonic() + REDRAW_TIMEOUT
            while app._connection._redraw_running and time.monotonic() < deadline:
                drive.settle(app.root, 0.1)
            app._close_data(prompt_save=False)
            app.on_closing()
        except tk.TclError:
            pass  # The window is gone already
        finally:
            self.boxes.remove()
            # Delete the windows here, not on a thread of the next check
            gc.collect()
            if self._collector is not None:
                self._collector.close()
                self._collector = None

    # -- CLICK's files -------------------------------------------------------

    def nicknames(self, label: str) -> dict[str, dict[str, Any]]:
        """Copy SC_.mdb to ``mdb/<label>.mdb`` and return the copy's rows by address."""
        folder = self.folder / "mdb"
        folder.mkdir(exist_ok=True)
        rows = self.run.read_rows(
            Path(shutil.copy2(self.temp / "SC_.mdb", folder / f"{label}.mdb"))
        )
        self.details[f"nicknames_{label}"] = {
            address: row["Nickname"] for address, row in rows.items() if row["Nickname"]
        }
        return rows

    @property
    def cdv(self) -> Path:
        """The Data View's file in CLICK's temp folder."""
        return self.temp / "DataView" / f"{DATA_VIEW}.cdv"

    def view_rows(self, label: str) -> list[str]:
        """Return the addresses in the Data View's file, and record them under *label*."""
        rows = [row.address for row in read_cdv(self.cdv).rows if row.address]
        self.details[f"data_view_{label}"] = rows
        return rows

    def save_as(self, name: str) -> Path:
        """Save the project in CLICK as ``projects/<name>.ckp``."""
        ckp = (self.projects / f"{name}.ckp").resolve()
        self.act(lambda: self.run.save_as(ckp, self.temp, prefix=f"{name}_"))
        return ckp

    def saved_rows(self, name: str) -> list[list[str]]:
        """Save the project as *name*, and return the rows of the main program in CLICK's save."""
        self.save_as(name)
        folder = self.folder / "click" / name
        self.run.copy_temp(self.temp, folder)
        rungs, notes = cs.saved_main_program(folder)
        rows = cs.rung_rows(rungs)
        self.details[f"program_{name}"] = {"rows": rows, "warnings": notes}
        return rows


def _texts(widget: tk.Misc) -> list[str]:
    """Return the text of each widget inside *widget* that has one."""
    found = []
    for child in widget.winfo_children():
        if "text" in child.keys():  # noqa: SIM118 - a widget is not a dict
            found.append(str(child.cget("text")))
        found.extend(_texts(child))
    return [text for text in found if text]


def expect(condition: object, text: str) -> None:
    """Fail the check with *text* if *condition* is false."""
    if not condition:
        raise CheckFailed(text)


# ---------------------------------------------------------------------------
# Acts in CLICK
# ---------------------------------------------------------------------------


def import_nicknames(stage: Stage, number: int, name: str, nicknames: dict[str, str]) -> None:
    """Replace the nicknames in CLICK with *nicknames*, by address."""
    path = stage.folder / "import" / f"{name}.csv"
    path.parent.mkdir(exist_ok=True)
    write_csv(path, [make_address_record(a, nickname=n) for a, n in nicknames.items()])
    entry = stage.run.import_one(number, name, path.resolve(), None, None)
    expect(entry["answer"] == "completed", f"CLICK refused {path.name}: {entry['message']}")


def write_view(path: Path, addresses: Sequence[str]) -> None:
    write_cdv(path, [make_dataview_record(address) for address in addresses])


def import_data_view(run: cr.Run, source: Path) -> None:
    """Import the Data View *source* into the open project, and close the window that shows it.

    CLICK copies the file into its DataView folder. CLICK writes its own copy over that file at a
    save while the Data View's window is open, so the window must close first.
    """
    run.wait("the main window alone", [], run.only_main)
    run.command(cd.IMPORT_DATA_VIEW)

    def enabled(found: dict[str, cr.Window]) -> cr.Window | None:
        dialog = found.get(IMPORT_DATA_VIEW.name)
        return dialog if dialog is not None and dialog.enabled else None

    dialog = run.wait("Import Data View", [IMPORT_DATA_VIEW], enabled)
    controls = run.controls(dialog)
    button = cr._require(cr._child(controls, cls="Button", id=1), "Import Data View's Open (1)")
    run.fill_path(run._file_name_edit(controls), source, [IMPORT_DATA_VIEW])
    run.press(dialog, button)
    view = run.wait(
        f"CLICK to show the Data View {source.stem}",
        [IMPORT_DATA_VIEW, DATA_VIEW_WINDOW],
        lambda f: None if IMPORT_DATA_VIEW.name in f else f.get(DATA_VIEW_WINDOW.name),
    )
    close = next((c for c in run.controls(view) if (c.cls, c.text) == ("TButton", "C&lose")), None)
    run.press(view, cr._require(close, "the Data View window's Close"))
    run.wait("the Data View window to close", [DATA_VIEW_WINDOW], run.only_main)


def save_in_click(run: cr.Run, ckp: Path) -> None:
    """Save the project by File > Save, and wait until CLICK has written *ckp*."""
    run.wait("the main window alone", [], run.only_main)
    before = cr._file_state(ckp)
    run.command(cd.SAVE_PROJECT)
    held: list[Any] = [None, 0.0]  # The file's last state, and since when it reads so

    def saved(found: dict[str, cr.Window]) -> bool:
        state, now = cr._file_state(ckp), time.monotonic()
        if not run.only_main(found) or state is None or state == before or state != held[0]:
            held[:] = [state, now]
            return False
        return now - held[1] >= cr.IMPORT_SETTLE

    run.wait(f"File > Save to write {ckp.name}", [], saved, timeout=run.s.paste_timeout)


def select_rungs(run: cr.Run, first: int, last: int) -> None:
    """Select rungs *first* to *last*: click the number of *first*, then press Shift+Down."""
    assert run.main is not None
    run.wait("the main window alone", [], run.only_main)
    for y in NUMBER_Y:
        run.desktop.click_ladder(run.main, NUMBER_X, y)
        if run.settled_cursor().rung == first:
            break
    else:
        raise CheckFailed(f"No click in the column of rung numbers reached rung {first}.")
    keys: list[str] = []
    for rung in range(first + 1, last + 1):
        cell = run.ladder_key("DOWN", keys, shift=True)
        expect(cell.rung == rung, f"Shift+Down moved the cursor to {cell}, not to rung {rung}.")


def wait_until_idle(run: cr.Run, what: str, timeout: float | None = None) -> None:
    """Wait until CLICK shows its main window alone for ``RESPONSIVE_POLLS`` polls in a row."""
    alone = 0

    def answers(found: dict[str, cr.Window]) -> bool:
        nonlocal alone
        alone = alone + 1 if run.only_main(found) else 0
        return alone >= cr.RESPONSIVE_POLLS

    run.wait(what, [], answers, timeout=timeout)


def copy_rungs(run: cr.Run, first: int, last: int) -> None:
    """Select rungs *first* to *last* and copy them, by the command that Ctrl+C gives CLICK."""
    select_rungs(run, first, last)
    run.command(cd.EDIT_COPY)
    wait_until_idle(run, "CLICK to copy the rungs")


def paste_held(run: cr.Run) -> None:
    """Paste what the clipboard holds, by the command that Ctrl+V gives CLICK.

    ``Run.paste_payload`` puts its own payload on the clipboard first, so it would not show what
    ClickNick left there. The program in CLICK's next save shows what CLICK pasted.
    """
    run.wait("the main window alone", [], run.only_main)
    run.command(cd.PASTE)
    wait_until_idle(run, "CLICK to finish the paste", run.s.paste_timeout)
    time.sleep(PASTE_SETTLE)
    run.settled_cursor()


# ---------------------------------------------------------------------------
# Another project or Save As, with unsaved edits
# ---------------------------------------------------------------------------


@dataclass
class OtherProject:
    """A project that the check must leave as it is, with a copy of what it held."""

    ckp: Path
    ckp_bytes: bytes
    rows: dict[str, dict[str, Any]]
    view: bytes | None


def make_projects(stage: Stage, *, view: bool) -> tuple[Path, OtherProject]:
    """Save two projects with different contents in CLICK, and leave ``mine.ckp`` open.

    With *view*, both hold a Data View of the same name. CLICK opens ``other.ckp`` once before the
    copy is made, so the copy shows what an open alone gives.
    """
    run, temp = stage.run, stage.temp
    import_nicknames(stage, 1, "other", {"C1": OTHER, "C2": "Fan"})
    if view:
        source = (stage.folder / "import" / f"{DATA_VIEW}.cdv").resolve()
        write_view(source, OTHER_VIEW)
        import_data_view(run, source)
    ckp = stage.save_as("other")
    run.open_project(ckp, temp)
    other = OtherProject(
        ckp, ckp.read_bytes(), stage.nicknames("other"), stage.cdv.read_bytes() if view else None
    )
    expect(other.rows["C1"]["Nickname"] == OTHER, "CLICK did not keep the nickname of C1.")
    import_nicknames(stage, 2, "mine", {"C1": MINE, "C2": "Pump"})
    if view:
        expect(stage.view_rows("other") == OTHER_VIEW, "CLICK did not keep the imported Data View.")
        write_view(stage.cdv, MINE_VIEW)
    return stage.save_as("mine"), other


def open_address_editor(stage: Stage) -> Any:
    """Open the Address Editor from the menu, and change the nickname of C1 to ``EDITED``."""
    app = stage.app
    drive.choose_menu(app.root, "Tools", "Address Editor...")
    (editor,) = app._data.editors
    stage.until(lambda: editor._nav_window is not None, "the Tag Browser to open")
    panel = editor._get_current_panel()
    drive.type_into_cell(panel, "C1", panel.COL_NICKNAME, EDITED)
    stage.until(editor._has_unsaved_changes, "the Address Editor to take the edit", 10)
    return editor


def open_data_view(stage: Stage) -> tuple[Any, Any]:
    """Open the Data View in the Data View Editor, and add ``ADDED_ROW``.

    Return the window and the panel.
    """
    from clicknick.views.dataview_editor.panel import COL_ADDRESS

    app = stage.app
    drive.choose_menu(app.root, "Tools", "Data View Editor...")
    window = app._data.dataview_window
    expect(window is not None, f"The Data View Editor did not open: {app.status_var.get()}")
    names = [path.stem for path in window._file_paths]
    expect(names == [DATA_VIEW], f"The Data View Editor lists {names}, not {[DATA_VIEW]}.")
    window.file_listbox.selection_set(0)
    window._open_selected()
    panel = window._get_current_panel()
    table = drive.open_cell_with_text(panel, len(MINE_VIEW), COL_ADDRESS, ADDED_ROW)
    drive.press_in_cell(table, "Return")
    stage.until(lambda: panel.is_dirty, "the Data View Editor to take the edit", 10)
    return window, panel


def change_project(stage: Stage, ckp: Path, what: str, *, keep: bool) -> None:
    """Make CLICK show *ckp*, and answer ClickNick's question about the unsaved edits.

    *what* is how the question names the edits. With *keep*, CLICK saves the project as *ckp* and
    the answer is Yes. Without it, CLICK opens *ckp* and the answer is No.
    """
    boxes, title = stage.boxes, "Project Changed"
    boxes.expect(
        "askyesno",
        title,
        f"The CLICK window now shows {ckp.name}. You have unsaved {what} made in mine.ckp.",
        answer=keep,
    )
    if keep:
        stage.save_as(ckp.stem)
    else:
        boxes.expect("showinfo", title, ckp.name, "Editor windows will now close.")
        stage.act(lambda: stage.run.open_project(ckp, stage.temp))
    stage.until(lambda: boxes.count("askyesno", title), "ClickNick to ask about the edits", 30)
    app = stage.app
    stage.until(
        lambda: app._click and app._click.filename == ckp.name and app._data is not None,
        f"ClickNick to follow CLICK to {ckp.name}",
    )
    # A second question, or a write that must not happen, would show in this time
    stage.let_run(LATE_WRITE)


def check_untouched(stage: Stage, other: OtherProject) -> None:
    """Fail the check if the open project is not what *other* recorded."""
    app = stage.app
    expect(not app._data.store.has_unsaved_changes(), "ClickNick still holds unsaved edits.")
    row = app._data.store.visible_state[get_addr_key("C", 1)]
    expect(row.nickname == OTHER, f"ClickNick shows {row.nickname!r} on C1, not {OTHER!r}.")
    rows = stage.nicknames("after")
    changed = [a for a in {*rows, *other.rows} if rows.get(a) != other.rows.get(a)]
    expect(not changed, f"SC_.mdb of {other.ckp.name} changed at {sorted(changed)}.")
    if other.view is not None:
        same = stage.cdv.read_bytes() == other.view
        expect(same, f"{stage.cdv.name} of {other.ckp.name} changed: {stage.view_rows('after')}.")
    expect(other.ckp.read_bytes() == other.ckp_bytes, f"{other.ckp.name} itself changed.")


def check_redrawn(stage: Stage) -> None:
    """Wait for the redraw after a Sync or a Data View save. CLICK then counts a change to save."""
    stage.until_redrawn()
    status = stage.details["status"] = stage.app.status_var.get()
    expect(status.startswith("✓"), f"ClickNick did not redraw CLICK's ladder: {status}")


def open_nicknames(stage: Stage) -> str:
    """Address Editor edits, File > Open, No: the other project's nicknames stay as they were."""
    _mine, other = make_projects(stage, view=False)
    stage.open_clicknick()
    open_address_editor(stage)
    change_project(stage, other.ckp, "address changes", keep=False)
    check_untouched(stage, other)
    return "ClickNick asked once. SC_.mdb and other.ckp hold what they held before."


def save_as_nicknames(stage: Stage) -> str:
    """Address Editor edits, Save As, Yes, Sync: the renamed project holds the edits."""
    import_nicknames(stage, 1, "mine", {"C1": MINE, "C2": "Pump"})
    mine = stage.save_as("mine")
    app = stage.open_clicknick()
    editor = open_address_editor(stage)
    renamed = stage.projects.resolve() / "renamed.ckp"
    change_project(stage, renamed, "address changes", keep=True)
    expect(app._data.editors == (editor,), "The Address Editor did not stay open.")
    title = stage.details["title"] = editor.title()
    expect(renamed.name in title, f"The Address Editor's title is {title!r}.")
    expect(editor._has_unsaved_changes(), "ClickNick dropped the edit after Yes.")
    editor.save_btn.invoke()
    stage.until(lambda: not editor._has_unsaved_changes(), "the Sync to end", 30)
    check_redrawn(stage)
    found = stage.nicknames("synced")["C1"]["Nickname"]
    expect(found == EDITED, f"SC_.mdb holds {found!r} on C1 after the Sync, not {EDITED!r}.")
    stage.close_clicknick()
    save_in_click(stage.run, renamed)
    for ckp, wanted in ((renamed, EDITED), (mine, MINE)):
        stage.run.open_project(ckp, stage.temp)
        found = stage.nicknames(f"reopened_{ckp.stem}")["C1"]["Nickname"]
        expect(found == wanted, f"{ckp.name} holds {found!r} on C1, not {wanted!r}.")
    return f"ClickNick asked once. renamed.ckp holds {EDITED}, and mine.ckp still holds {MINE}."


def open_dataview(stage: Stage) -> str:
    """Data View edit, File > Open, No: the other project's .cdv stays as it was."""
    _mine, other = make_projects(stage, view=True)
    stage.open_clicknick()
    open_data_view(stage)
    change_project(stage, other.ckp, "Data View changes", keep=False)
    check_untouched(stage, other)
    return f"ClickNick asked once. {DATA_VIEW}.cdv and other.ckp hold the same bytes as before."


def save_as_dataview(stage: Stage) -> str:
    """Data View edit, Save As, Yes, Save: the renamed project's .cdv holds the edit."""
    source = (stage.folder / "import" / f"{DATA_VIEW}.cdv").resolve()
    source.parent.mkdir()
    write_view(source, MINE_VIEW)
    import_data_view(stage.run, source)
    mine = stage.save_as("mine")
    app = stage.open_clicknick()
    window, panel = open_data_view(stage)
    renamed = stage.projects.resolve() / "renamed.ckp"
    change_project(stage, renamed, "Data View changes", keep=True)
    expect(app._data.dataview_window is window, "The Data View Editor did not stay open.")
    title = stage.details["title"] = window.title()
    expect(renamed.name in title, f"The Data View Editor's title is {title!r}.")
    expect(panel.is_dirty, "ClickNick dropped the edit after Yes.")
    drive.choose_menu(window, "File", "Save")
    stage.until(lambda: not panel.is_dirty, "the save of the Data View to end", 30)
    check_redrawn(stage)
    edited = [*MINE_VIEW, ADDED_ROW]
    found = stage.view_rows("saved")
    expect(found == edited, f"{DATA_VIEW}.cdv holds {found} after the save, not {edited}.")
    stage.close_clicknick()
    save_in_click(stage.run, renamed)
    for ckp, wanted in ((renamed, edited), (mine, MINE_VIEW)):
        stage.run.open_project(ckp, stage.temp)
        found = stage.view_rows(f"reopened_{ckp.stem}")
        expect(found == wanted, f"{DATA_VIEW}.cdv in {ckp.name} holds {found}, not {wanted}.")
    return f"ClickNick asked once. renamed.ckp holds the row {ADDED_ROW}, and mine.ckp does not."


# ---------------------------------------------------------------------------
# The Ctrl+C check in Review Changes
# ---------------------------------------------------------------------------


def coil(contact: str, instruction: str) -> list[str]:
    """Return the row of a rung: *contact* in column A, a wire to AE, and *instruction* in AF."""
    return ["R", contact, *["-"] * 30, instruction]


def rungs_of(rows: Sequence[Sequence[str]], path: Path) -> list[Rung]:
    """Write *rows* to *path* as a ladder CSV, and return its rungs as ClickNick reads them."""
    from laddercodec import CSV_HEADER

    from clicknick.ladder.program import read_csv

    path.parent.mkdir(parents=True, exist_ok=True)
    text = io.StringIO(newline="")
    csv.writer(text, lineterminator="\n").writerows([CSV_HEADER, *rows])
    path.write_text(text.getvalue(), encoding="utf-8", newline="")
    return list(read_csv(path))


END_ROW = coil("-", "end()")
# The main program that the checks put into CLICK: C1 drives C101, and so on, then End
PROGRAM = [*(coil(f"C{n}", f"out(C{100 + n})") for n in range(1, 6)), END_ROW]
# The same program with other rungs in place of rungs 2 to 4
REPLACED = [PROGRAM[0], *(coil(f"C{n}", f"out(C{100 + n})") for n in (12, 13, 14)), *PROGRAM[4:]]
# The same program with a rung added after rung 2
ADDED = [*PROGRAM[:2], coil("C20", "out(C120)"), *PROGRAM[2:]]
# A program with a Math in rung 2, and the same program with another Math there
MATH_NICKNAME = "Motor_Speed"
MATH = [PROGRAM[0], coil("C2", "math(DS1 * 10 + DS2,DS3,mode=decimal)"), PROGRAM[2], END_ROW]
NEW_MATH = [PROGRAM[0], coil("C2", "math(DS1 * 20 + DS2,DS3,mode=decimal)"), PROGRAM[2], END_ROW]


def open_review(
    stage: Stage, rows: list[list[str]], new_rows: list[list[str]], over: tuple[int, ...]
) -> ReviewChangesWindow:
    """Put the program *rows* into CLICK, and compare it with *new_rows* in Review Changes.

    The new rungs must be on the clipboard, and the first step must replace the rungs *over*, or
    add a rung if *over* is empty.
    """
    from clicknick.ladder.clipboard import is_click_v4
    from clicknick.ladder.program import prepare_rungs_load
    from clicknick.views import review_changes_window

    rungs = rungs_of(rows, stage.folder / "import" / "program" / "main.csv")
    # As Review Changes loads rungs. The Math then shows nicknames in its formula
    prepared = prepare_rungs_load(
        rungs,
        click_v4=is_click_v4(stage.new.main),
        mdb_path=stage.temp / "SC_.mdb",
        show_nicknames=True,
    )
    expect(not prepared.mdb_error, f"SC_.mdb did not take the addresses: {prepared.mdb_error}")
    stage.run.paste_payload(prepared.payload, prepared.rung_count)
    stage.saved_rows("mine")

    folder = stage.projects / "compare"
    rungs_of(new_rows, folder / "main.csv")
    app = stage.open_clicknick()
    read = review_changes_window.read_from_clipboard
    copied = stage.details["copied"] = []

    def recorded() -> bytes:
        data = read()
        path = stage.folder / f"copied-{len(copied) + 1}.bin"
        path.write_bytes(data)
        copied.append(path)
        return data

    stage.boxes.put(review_changes_window, "read_from_clipboard", recorded)
    stage.boxes.expect(
        "askdirectory", "Compare with — choose a folder of ladder CSVs", answer=str(folder)
    )
    drive.choose_menu(app.root, "Ladder", "Compare with", "Folder...")
    (window,) = app._review_changes_windows.values()
    stage.until(
        lambda: window._check_step() is not None and window._holds_step_copy(),
        "Review Changes to open the first step and load its rungs",
    )
    _name, step = window._check_step()
    stage.details["step"] = str(step)
    expect(step.over == over, f"The first step replaces rungs {step.over}, not {over}: {step}")
    return window


def copy_and_read(stage: Stage, window: ReviewChangesWindow, first: int, last: int) -> str:
    """Copy rungs *first* to *last* in CLICK, and return what the card says about them.

    The text shows each number and each key that the card draws in a box as ``[5]``.
    """
    from clicknick.views.review_step_card import plain

    before = window._checked
    stage.act(lambda: copy_rungs(stage.run, first, last))
    stage.until(lambda: window._checked is not before, "Review Changes to check the copy", 15)
    text = plain(window._card().message)
    stage.details.setdefault("card", []).append({"rungs": [first, last], "text": text})
    return text


def check_pasted(stage: Stage, rows: list[list[str]]) -> None:
    """Paste in CLICK, close ClickNick and save. The main program in the save must be *rows*."""
    stage.act(lambda: paste_held(stage.run))
    stage.close_clicknick()
    wanted = cs.rung_rows(rungs_of(rows, stage.folder / "import" / "wanted" / "main.csv"))
    found = stage.saved_rows("pasted")
    stage.details["wanted"] = wanted
    expect(found == wanted, "CLICK's save does not hold the program that the paste should give.")


def copy_match(stage: Stage) -> str:
    """Rungs 2 to 4 and Ctrl+C: the card says that they match, and Ctrl+V pastes the new rungs."""
    window = open_review(stage, PROGRAM, REPLACED, (2, 3, 4))
    text = copy_and_read(stage, window, 2, 4)
    expect(text.startswith("Selection matches rungs [2] to [4]."), f"The card says: {text}")
    expect(window._holds_step_copy(), "The new rungs are not on the clipboard after the match.")
    check_pasted(stage, REPLACED)
    return f"The card says: {text} The paste put the new rungs in place of rungs 2 to 4."


def copy_too_many(stage: Stage) -> str:
    """Rungs 2 to 5 and Ctrl+C: the card names rung 5, and Ctrl+V pastes the copied rungs."""
    window = open_review(stage, PROGRAM, REPLACED, (2, 3, 4))
    text = copy_and_read(stage, window, 2, 5)
    said = "That is one rung too many. Rung [5] is not part of this step."
    expect(said in text, f"The card says: {text}")
    # Over rung 1, the paste shows that CLICK pasted, and what
    stage.act(lambda: select_rungs(stage.run, 1, 1))
    check_pasted(stage, [*PROGRAM[1:5], *PROGRAM[1:]])
    return f"The card says: {text} A paste over rung 1 put the copied rungs there."


def copy_empty_and_end(stage: Stage) -> str:
    """The End rung, then a new empty rung, and Ctrl+C: the card names each one."""
    window = open_review(stage, PROGRAM, ADDED, ())
    end = copy_and_read(stage, window, 5, 6)
    expect("Rung [6] holds an End instruction." in end, f"With rungs 5 and 6, the card says: {end}")

    def insert() -> None:
        select_rungs(stage.run, 2, 2)
        stage.run.command(cd.INSERT_RUNG_AFTER)
        stage.run.settled_cursor()

    stage.act(insert)
    text = copy_and_read(stage, window, 3, 3)
    said = "Selection is an empty rung. Check that it is rung [3]."
    expect(text.startswith(said), f"With the new empty rung, the card says: {text}")
    check_pasted(stage, ADDED)
    return f"With End, the card says: {end} With the empty rung: {text}"


def copy_math(stage: Stage) -> str:
    """A Math that shows nicknames, and Ctrl+C: the card never says "does not match"."""
    names = {"DS1": MATH_NICKNAME, "DS2": "Motor_Offset", "DS3": "Motor_Total"}
    import_nicknames(stage, 1, "math", names)
    window = open_review(stage, MATH, NEW_MATH, (2,))
    text = copy_and_read(stage, window, 2, 2)
    expect("does not match" not in text, f"The card says: {text}")
    known = text.startswith("Selection matches rung [2].") or "by eye" in text
    expect(known, f"The card neither matches the rung nor asks for a check by eye: {text}")
    copied = Path(stage.details["copied"][-1]).read_bytes()
    expect(
        f"<{MATH_NICKNAME}>".encode("utf-16-le") in copied,
        f"CLICK's copy of the Math does not show {MATH_NICKNAME}, so the check did not reach a "
        f"Math with nicknames. The card says: {text}",
    )
    return f"CLICK's copy shows {MATH_NICKNAME}. The card says: {text}"


@dataclass(frozen=True)
class CheckSpec:
    name: str
    run: Callable[[Stage], str]

    @property
    def title(self) -> str:
        return (self.run.__doc__ or self.name).strip().split("\n")[0]


CHECKS = (
    CheckSpec("copy-match", copy_match),
    CheckSpec("copy-too-many", copy_too_many),
    CheckSpec("copy-empty-and-end", copy_empty_and_end),
    CheckSpec("copy-math", copy_math),
    CheckSpec("open-nicknames", open_nicknames),
    CheckSpec("save-as-nicknames", save_as_nicknames),
    CheckSpec("open-dataview", open_dataview),
    CheckSpec("save-as-dataview", save_as_dataview),
)


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------


def run_check(
    spec: CheckSpec,
    folder: Path,
    *,
    runner: cs.RunNew = cs.run_new,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Run *spec* in a CLICK of its own. Write the result to ``folder/result.json`` and return it."""
    folder.mkdir(parents=True)
    began = time.monotonic()
    result: dict[str, Any] = {
        "check": spec.name,
        "title": spec.title,
        "status": "fail",
        "text": "The check did not finish.",
        "elapsed": None,
        "details": {},
        "boxes": [],
        "runner": None,
    }

    def on_new_project(run: cr.Run, new: cr.NewProject) -> None:
        stage = Stage(run, new, folder, result["details"], timeout=timeout)
        result["boxes"] = stage.boxes.shown
        run.log(f"user check {spec.name}")
        try:
            result["text"] = spec.run(stage)
            result["status"] = "pass"
        except cr.Aborted as exc:
            # The runner must end the run itself, with its dump of CLICK's windows
            result["text"] = f"The runner stopped: {type(exc).__name__}: {exc}"
            result["details"]["traceback"] = traceback.format_exc()
            raise
        except CheckFailed as exc:
            result["text"] = str(exc)
        except Exception as exc:
            result["text"] = f"{type(exc).__name__}: {exc}"
            result["details"]["traceback"] = traceback.format_exc()
        finally:
            stage.close_clicknick()
            run.log(f"user check {spec.name}: {result['status']}: {result['text']}")

    ended = runner(cr.Settings("new", folder / "runner", cpu=CPU), on_new_project)
    result["runner"] = {name: ended.get(name) for name in ("status", "reason", "step", "timings")}
    if ended.get("status") != "ok":
        result["status"] = "fail"
    result["elapsed"] = round(time.monotonic() - began, 3)
    (folder / "result.json").write_text(cs._json(result), encoding="utf-8")
    return result


def summary_lines(summary: dict[str, Any]) -> list[str]:
    """Return the summary as lines of text, one or more for each check."""
    lines = [
        f"{check['check']}: {check['status']} ({check['elapsed']:g} s) {check['text']}"
        for check in summary["checks"]
    ]
    if summary["stopped"]:
        lines.append(summary["stopped"])
    return [*lines, f"Status: {summary['status']}"]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Walk user checks that need both ClickNick's windows and a real CLICK."
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="a new or empty folder for the results (default: tmp/user-checks/<date and time>)",
    )
    parser.add_argument(
        "--only",
        action="append",
        choices=[spec.name for spec in CHECKS],
        metavar="NAME",
        help="run this check only. Repeat it for more checks. The checks are "
        + ", ".join(spec.name for spec in CHECKS),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"seconds to wait for ClickNick, such as for a build (default {DEFAULT_TIMEOUT:g})",
    )
    return parser


def main(
    argv: list[str] | None = None,
    *,
    checks: Sequence[CheckSpec] = CHECKS,
    runner: cs.RunNew = cs.run_new,
) -> int:
    args = _parser().parse_args(argv)
    out: Path = args.out or Path("tmp") / "user-checks" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out = out.resolve()
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        print(f"{out} is a file or a folder that is not empty. Give --out a new or empty folder.")
        return cs.EXIT_REFUSED
    out.mkdir(parents=True, exist_ok=True)
    # live/session.py reads LOCALAPPDATA once, on import, so set it before ClickNick is imported
    os.environ["LOCALAPPDATA"] = str(out / "localappdata")
    from clicknick.services import workspace_mirror

    workspace_mirror.default_workspace_home = lambda: out / "workspaces"
    summary: dict[str, Any] = {"status": None, "stopped": None, "out": out, "checks": []}
    # stdout holds only the summary. ClickNick prints to stdout too
    with cr._stdout_to_stderr():
        for spec in [s for s in checks if args.only is None or s.name in args.only]:
            result = run_check(spec, out / spec.name, runner=runner, timeout=args.timeout)
            summary["checks"].append(
                {name: result[name] for name in ("check", "title", "status", "elapsed", "text")}
            )
            ended = result["runner"]
            if ended["status"] != "ok":
                summary["stopped"] = (
                    f"The script stopped at {spec.name}, because the runner ended "
                    f"{ended['status']} at step {ended['step']}: {ended['reason']}"
                )
                break
    if summary["stopped"]:
        summary["status"], code = "stopped", cs.EXIT_REFUSED
    elif all(check["status"] == "pass" for check in summary["checks"]):
        summary["status"], code = "pass", cs.EXIT_PASS
    else:
        summary["status"], code = "fail", cs.EXIT_FAIL
    (out / "summary.json").write_text(cs._json(summary), encoding="utf-8")
    # The console's encoding may lack a character of ClickNick's texts
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")
    print("\n".join(summary_lines(summary)), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
