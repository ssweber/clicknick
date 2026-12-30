"""Test devtools/click_user_checks.py against the runner's fake CLICK, with ClickNick's real app.

``UserClick`` is the fake of test_click_runner.py with a ladder of rungs, Data Views and a File >
Save. ClickNick's app and windows are the real ones. They stay hidden. No CLICK starts, and no
test uses the clipboard.
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from laddercodec import Program, Rung, encode
from laddercodec.decode import decode
from pyclickplc import DataType
from pyclickplc.addresses import get_addr_key, parse_address
from test_click_runner import FakeClick, FakeControl, FakeWindow

DEVTOOLS = Path(__file__).resolve().parents[1] / "devtools"

import click_desktop as cd  # noqa: E402
import click_runner as cr  # noqa: E402
import click_smoke as cs  # noqa: E402
import click_user_checks as cu  # noqa: E402

from clicknick.detection.window_detector import ClickInstance  # noqa: E402
from clicknick.models.address_row import AddressRow  # noqa: E402

# The height of a rung in the fake's ladder view, and the rows of clicks above rung 1's end
RUNG_HEIGHT = 45
EMPTY = Rung(conditions=[[""] * 31], instructions=[""], comment=None)


class Clipboard:
    """Stands in for the Windows clipboard, for the fake CLICK and for ClickNick."""

    def __init__(self) -> None:
        self.data: bytes | None = None
        self.sequence = 1
        self.own: int | None = None

    def put(self, data: bytes | None) -> None:
        self.data = data
        self.sequence += 1

    def copy(self, data: bytes, owner_hwnd: int | None = None) -> None:
        self.put(data)
        self.own = self.sequence

    def read(self) -> bytes:
        assert self.data is not None
        return self.data


class UserClick(FakeClick):
    """A fake CLICK that the user checks can drive.

    ``rungs`` is the main program. A click in the column of rung numbers selects a rung, and
    Shift+Down adds the next one. A paste goes over the selected rungs, or above the cursor's
    rung. Scr1.tmp holds the rungs as clipboard data. ``click_dir`` patches laddercodec to read
    that.

    With *nicknames_in_math* off, a copy of a Math shows addresses in its formula. With
    *skips_shift*, Shift+Down moves the cursor and selects nothing more. With *keeps_selection*,
    a paste goes above the selected rungs. The second time that a project opens, *spoiled* gives
    the files that then hold something else, by name.
    """

    def __init__(
        self,
        tmp_path: Path,
        clipboard: Clipboard,
        *,
        nicknames_in_math: bool = True,
        skips_shift: bool = False,
        keeps_selection: bool = False,
        spoiled: dict[str, bytes] | None = None,
        **kwargs: Any,
    ) -> None:
        self.board = clipboard
        super().__init__(tmp_path, **kwargs)
        self.rungs: list[Rung] = []
        self.selected: tuple[int, int] | None = None
        self.nicknames_in_math = nicknames_in_math
        self.skips_shift = skips_shift
        self.keeps_selection = keeps_selection
        self.spoiled = spoiled or {}
        self.opens = 0
        self.modified = False
        # How many polls the title names no project while CLICK opens one. ClickNick looks
        # every 100 ms, and a poll takes 2 ms or more
        self.unloaded_polls = 100

    @property
    def clipboard(self) -> bytes | None:
        return self.board.data

    @clipboard.setter
    def clipboard(self, data: bytes | None) -> None:
        self.board.put(data)

    @property
    def temp(self) -> Path:
        assert self.main is not None
        return self.temp_dir(self.main.hwnd)

    def _show_main(self) -> None:
        super()._show_main()
        (self.temp / "DataView").mkdir(parents=True, exist_ok=True)

    # -- the ladder ------------------------------------------------------------

    def _program(self) -> bytes:
        return encode(self.rungs) if self.rungs else b"empty"

    def _post_click(self, hwnd: int, x: int, y: int) -> None:
        assert x == cu.NUMBER_X

        def select() -> None:
            rung = min(1 + (y - 30) // RUNG_HEIGHT, len(self.rungs) + 1)
            self.cursor_rung = rung
            self.selected = (rung, rung) if rung <= len(self.rungs) else None

        self._later("rung_click", select)

    def send_shift_key(self, hwnd: int, vk: int) -> bool:
        assert vk == cr._VIRTUAL_KEYS["DOWN"] and self.selected is not None
        self.cursor_rung += 1
        if not self.skips_shift:
            self.selected = (self.selected[0], self.selected[1] + 1)
        return True

    def _paste(self) -> None:
        assert self.clipboard is not None
        pasted = list(decode(self.clipboard))
        first, last = self.selected or (self.cursor_rung, self.cursor_rung - 1)
        if self.keeps_selection:
            last = first - 1
        self.rungs[first - 1 : last] = pasted
        self.cursor_rung = first + len(pasted)
        self.selected = None
        self.modified = True

    def _copy(self) -> None:
        assert self.selected is not None
        first, last = self.selected
        rungs = self.rungs[first - 1 : last]
        data = encode(rungs if len(rungs) > 1 else rungs[0], show_nicknames=True)
        if self.nicknames_in_math:
            table = json.loads((self.temp / "SC_.mdb").read_text("utf-8"))
            for address, row in table.items():
                # Of one length, because each field ends at its NUL
                shown = f"<?{address}>".encode("utf-16-le")
                data = data.replace(shown, f"<{row['Nickname']}>".encode("utf-16-le"))
        self.clipboard = data

    def _insert(self) -> None:
        self.rungs.insert(self.cursor_rung, EMPTY)
        self.cursor_rung += 1
        self.selected = None

    # -- the project -------------------------------------------------------------

    def _post_command(self, hwnd: int, command_id: int) -> None:
        acts: dict[int, tuple[str, Callable[[], None]]] = {
            cd.PASTE: ("paste", self._paste),
            cd.EDIT_COPY: ("copy", self._copy),
            cd.INSERT_RUNG_AFTER: ("insert", self._insert),
            cd.SAVE_PROJECT: ("save_project", self._save),
            cd.IMPORT_DATA_VIEW: ("import_view", self._show_import_view),
        }
        if command_id not in acts:
            super()._post_command(hwnd, command_id)
            return
        self.commands.append(cd.ALLOWED_COMMANDS[command_id])
        self._later(*acts[command_id])

    def _files(self) -> dict[str, bytes]:
        # Not the workspace that ClickNick builds here, whose files come and go during a save
        found = [
            p for p in (*self.temp.glob("[!.]*"), *self.temp.glob("DataView/*")) if p.is_file()
        ]
        return {str(p.relative_to(self.temp)): p.read_bytes() for p in found}

    def _write(self, ckp: Path) -> None:
        self.pasted = self._program()
        (self.temp / "Scr1.tmp").write_bytes(self.pasted)
        self.ckps[ckp] = self._files()
        held = {name: data.hex() for name, data in self.ckps[ckp].items()}
        ckp.write_text(json.dumps(held), encoding="utf-8")
        self._name(ckp.name)
        self.modified = False

    def _name(self, project: str) -> None:
        assert self.main is not None
        name = f" - {project} - [Main Program]" if project else ""
        self.main.title = f"CLICK Programming Software (Version4.00){name}"

    def _show_save_as(self) -> None:
        dialog, name = self._show_save_dialog()

        def save() -> None:
            assert self.main is not None
            self._write(Path(name.value))
            self._drop(dialog)
            self.main.enabled = True

        self._control(dialog, "Button", "&Save", 1, on_press=lambda: self._later("save", save))

    def _save(self) -> None:
        if self.modified:
            assert self.main is not None
            title = cr._project_file(self.main.title)
            self._write(next(path for path in self.ckps if path.name == title))

    def _show_file_dialog(self, title: str) -> tuple[FakeWindow, FakeControl]:
        assert self.main is not None
        self.main.enabled = False
        dialog = self._window("#32770", title, self.main.hwnd)
        box = self._control(dialog, "ComboBox", "", 1148)
        return dialog, self._control(dialog, "Edit", "", 1148, parent=box.hwnd)

    def _show_open_project(self) -> None:
        assert self.main is not None and not self.modified, "CLICK would ask whether to save"
        main = self.main
        dialog, name = self._show_file_dialog("Open")

        def close() -> None:
            self._drop(dialog)
            self._name("")
            self._later("open_project_read", read, polls=self.unloaded_polls)

        def read() -> None:
            files = self.ckps[Path(name.value)]
            for old in [*self.temp.glob("DataView/*"), *self.temp.glob("Scr*.tmp")]:
                old.unlink()
            self.opens += 1
            for file, data in {**files, **(self.spoiled if self.opens == 2 else {})}.items():
                (self.temp / file).write_bytes(data)
            data = files["Scr1.tmp"]
            self.rungs = [] if data == b"empty" else list(decode(data))
            self._name(Path(name.value).name)
            main.enabled = True

        self._control(dialog, "Button", "&Open", 1, on_press=lambda: self._later("open", close))

    # -- Data Views --------------------------------------------------------------

    def _show_import_view(self) -> None:
        assert self.main is not None
        main = self.main
        dialog, name = self._show_file_dialog("Import Data View")

        def read() -> None:
            source = Path(name.value)
            (self.temp / "DataView" / source.name).write_bytes(source.read_bytes())
            self._drop(dialog)
            main.enabled = True
            self._show_view(source.stem)

        self._control(dialog, "Button", "&Open", 1, on_press=lambda: self._later("view", read))

    def _show_view(self, stem: str) -> FakeWindow:
        assert self.main is not None
        view = self._window("TfrmDataView", f"Data View -[{stem}]", self.main.hwnd)
        self._control(
            view,
            "TButton",
            "C&lose",
            0,
            on_press=lambda: self._later("view_closed", lambda: self._drop(view)),
        )
        return view


class Database:
    """Stands in for ``MdbConnection`` on the fake's SC_.mdb, which holds its rows as JSON."""

    def __init__(self, path: str) -> None:
        self.path = Path(path)

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *_exc: object) -> None: ...

    def table(self) -> dict[str, dict[str, Any]]:
        text = self.path.read_text("utf-8")
        return {} if text == "mdb" else json.loads(text)

    def rows(self) -> dict[int, AddressRow]:
        found = {}
        for address, row in self.table().items():
            memory_type, number = parse_address(address)
            found[get_addr_key(memory_type, number)] = AddressRow(
                memory_type,
                number,
                nickname=row["Nickname"],
                data_type=DataType.INT if memory_type == "DS" else DataType.BIT,
            )
        return found

    def save(self, rows: Any, _changed_fields: Any) -> int:
        table = self.table()
        for row in rows:
            table[row.display_address] = {"Nickname": row.nickname}
        self.path.write_text(json.dumps(table), encoding="utf-8")
        return len(rows)


class Bench:
    """The fake CLICK, its clipboard, and a runner that uses them in place of a real CLICK."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.exe = tmp_path / "CLICK.exe"
        self.exe.write_bytes(b"")
        self.out = tmp_path / "out"
        self.clipboard = Clipboard()
        self.options: dict[str, Any] = {}
        self.clicks: list[UserClick] = []
        self.on_new: Callable[[UserClick], None] = lambda click: None

    @property
    def click(self) -> UserClick:
        return self.clicks[-1]

    def runner(self, settings: cr.Settings, on_new_project: Any) -> dict[str, Any]:
        folder = self.tmp_path / f"click{len(self.clicks)}"
        folder.mkdir()
        click = UserClick(folder, self.clipboard, **self.options)
        self.clicks.append(click)

        def begin(run: cr.Run, new: cr.NewProject) -> None:
            (new.temp / "SC_.mdb").write_text("{}", encoding="utf-8")
            (new.temp / "DataView").mkdir(exist_ok=True)
            self.on_new(click)
            on_new_project(run, new)

        settings = dataclasses.replace(
            settings, exe=self.exe, poll=0.002, timeout=10.0, paste_timeout=10.0
        )
        return cr.Run(
            click,
            settings,
            on_new_project=begin,
            read_rows=lambda mdb: Database(str(mdb)).table(),
            stderr=io.StringIO(),
        ).execute()

    def main(self, *names: str, **kwargs: Any) -> int:
        only = [part for name in names for part in ("--only", name)]
        return cu.main(
            ["--out", str(self.out), "--timeout", "60", *only], runner=self.runner, **kwargs
        )

    def result(self, name: str) -> dict[str, Any]:
        return json.loads((self.out / name / "result.json").read_text(encoding="utf-8"))

    def passes(self, name: str) -> dict[str, Any]:
        code = self.main(name)
        result = self.result(name)
        assert (code, result["status"]) == (cs.EXIT_PASS, "pass"), result
        return result

    def fails(self, name: str) -> dict[str, Any]:
        code = self.main(name)
        result = self.result(name)
        assert (code, result["status"]) == (cs.EXIT_FAIL, "fail"), result
        assert result["runner"]["status"] == "ok"
        return result


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    """A bench whose fake CLICK ClickNick sees as a real one. ClickNick's windows stay hidden."""
    from clicknick.connection_controller import ConnectionController
    from clicknick.data import data_source
    from clicknick.detection.window_detector import ClickWindowDetector
    from clicknick.ladder import clipboard, program
    from clicknick.services import click_redraw, workspace_mirror
    from clicknick.utils import click_temp, mdb_operations, mdb_shared
    from clicknick.views import review_changes_window, review_copy_check

    bench = Bench(tmp_path)

    def patch(target: Any, name: str, value: Any) -> None:
        monkeypatch.setattr(target, name, value)

    # What main changes for the whole process
    monkeypatch.setenv("LOCALAPPDATA", os.environ["LOCALAPPDATA"])
    patch(workspace_mirror, "default_workspace_home", workspace_mirror.default_workspace_home)

    patch(cr, "NEW_SETTLE", 0.1)
    patch(cr, "IMPORT_SETTLE", 0.1)
    patch(cr, "FILL_SETTLE", 0.02)
    patch(cr, "KEY_SETTLE", 0.02)
    patch(cu, "LATE_WRITE", 0.3)
    patch(cu, "PASTE_SETTLE", 0.0)

    def title() -> str:
        main = bench.click.main
        return main.title if main is not None else ""

    def instances(_detector: Any) -> list[ClickInstance]:
        name = ClickWindowDetector.parse_click_filename(title())
        main = bench.click.main
        # Another CLICK, such as the user's own, is listed first
        other = ClickInstance("7", "CLICK - Yours.ckp", "Yours.ckp", 7)
        if name is None or main is None:
            return [other]
        return [other, ClickInstance(str(bench.click.pid), title(), name, main.hwnd)]

    patch(ClickWindowDetector, "get_click_instances", instances)
    patch(ClickWindowDetector, "check_window_exists", lambda _self, _pid: bench.click.is_running)
    patch(ClickWindowDetector, "get_window_title", lambda _self, _hwnd: title())
    patch(ClickWindowDetector, "detect_child_window", lambda _self, _pid: None)
    patch(click_temp, "temp_root", lambda: bench.click.temp_root)

    patch(mdb_shared, "get_database_backend", lambda: "odbc")
    patch(mdb_shared, "has_access_driver", lambda: True)
    for module in (mdb_operations, data_source):
        patch(module, "MdbConnection", Database)
        patch(module, "load_all_addresses", Database.rows)
        patch(module, "save_changes", Database.save)
    patch(program, "_provision_mdb_addresses", lambda _addresses, mdb_path: (0, mdb_path, None))

    def decoded(data: bytes) -> Program:
        return Program("Main Program", 1, [] if data == b"empty" else list(decode(data)))

    monkeypatch.setattr("laddercodec.decode_program", decoded)
    patch(program, "decode_program", decoded)

    def redraw(_desktop: Any, _pid: int, _hwnd: int) -> click_redraw.RedrawResult:
        bench.click.modified = True
        return click_redraw.RedrawResult(click_redraw.RedrawOutcome.REFRESHED)

    patch(click_redraw, "redraw_nicknames", redraw)
    patch(ConnectionController, "_show_splash", lambda _self, _hwnd: None)

    board = bench.clipboard
    for module in (clipboard, review_changes_window, review_copy_check):
        for name, value in {
            "clipboard_sequence": lambda: board.sequence,
            "copy_to_clipboard": board.copy,
            "read_from_clipboard": board.read,
            "holds_click_rungs": lambda: board.data is not None,
            "holds_own_copy": lambda: board.own == board.sequence,
            "is_click_v4": lambda _hwnd=None: True,
        }.items():
            if hasattr(module, name):
                patch(module, name, value)

    start_tk_again(monkeypatch)
    hide_windows(monkeypatch)
    return bench


def start_tk_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """Create a root hidden, and again if Tk cannot read its files while other tests start."""
    init = tk.Tk.__init__

    def again(self: tk.Tk, *args: Any, **kwargs: Any) -> None:
        for attempt in range(5):
            try:
                init(self, *args, **kwargs)
                break
            except tk.TclError:
                if attempt == 4:
                    raise
                time.sleep(1)
        self.withdraw()

    monkeypatch.setattr(tk.Tk, "__init__", again)


def hide_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep every window that ClickNick opens off the screen, and off the user's focus."""
    init = tk.Toplevel.__init__

    def hidden(self: tk.Toplevel, *args: Any, **kwargs: Any) -> None:
        init(self, *args, **kwargs)
        self.withdraw()

    monkeypatch.setattr(tk.Toplevel, "__init__", hidden)
    for name in ("deiconify", "wm_deiconify"):
        monkeypatch.setattr(tk.Wm, name, lambda _self: None)
    for name in ("focus_force", "lift", "tkraise"):
        monkeypatch.setattr(tk.Misc, name, lambda _self, *_args: None)


# ---------------------------------------------------------------------------
# The checks, end to end against the fake
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", [spec.name for spec in cu.CHECKS])
def test_the_check_passes_against_a_click_that_behaves(bench, name):
    result = bench.passes(name)

    assert bench.click.terminated  # The runner ended its CLICK
    assert not bench.click.connected  # No PLC
    questions = [box for box in result["boxes"] if box["kind"].startswith("ask")]
    assert len(questions) == 1
    assert "Yours.ckp" not in json.dumps(result)


# ---------------------------------------------------------------------------
# A check fails when what it looks for goes wrong
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "options", "said"),
    [
        ("copy-match", {"skips_shift": True}, "The card says: The selection does not match."),
        (
            "copy-match",
            {"keeps_selection": True},
            "CLICK's save does not hold the program that the paste should give.",
        ),
        (
            "copy-math",
            {"nicknames_in_math": False},
            "CLICK's copy of the Math does not show Motor_Speed, so the check did not reach a "
            "Math with nicknames.",
        ),
        (
            "open-nicknames",
            {"spoiled": {"SC_.mdb": b'{"C1": {"Nickname": "Motor_Run"}}'}},
            "ClickNick shows 'Motor_Run' on C1, not 'Smoke_Init'.",
        ),
        (
            "open-dataview",
            {"spoiled": {"DataView/Motor.cdv": b""}},
            "Motor.cdv of other.ckp changed",
        ),
    ],
)
def test_the_check_fails_on_a_wrong_outcome(bench, name, options, said):
    if "DataView/Motor.cdv" in options.get("spoiled", {}):
        view = bench.tmp_path / "spoiled.cdv"
        cu.write_view(view, [*cu.OTHER_VIEW, cu.ADDED_ROW])
        options = {"spoiled": {"DataView/Motor.cdv": view.read_bytes()}}
    bench.options = options

    assert said in bench.fails(name)["text"]


def test_a_failed_redraw_fails_the_check(bench, monkeypatch):
    from clicknick.services import click_redraw

    failed = click_redraw.RedrawResult(click_redraw.RedrawOutcome.FAILED, "CLICK did not answer")
    monkeypatch.setattr(click_redraw, "redraw_nicknames", lambda *_args: failed)

    assert "ClickNick did not redraw CLICK's ladder" in bench.fails("save-as-nicknames")["text"]


# ---------------------------------------------------------------------------
# The app, its boxes and its CLICK
# ---------------------------------------------------------------------------


def passing(_stage: cu.Stage) -> str:
    """Do nothing."""
    return "done"


def test_an_unexpected_question_fails_its_check_and_the_next_check_runs(bench, capsys):
    from tkinter import messagebox

    answers = []

    def asks(stage: cu.Stage) -> str:
        """ClickNick asks something."""
        app = stage.open_clicknick()
        app.root.after(
            1, lambda: answers.append(messagebox.askyesno("Delete", "Delete every nickname?"))
        )
        stage.let_run(5)
        return "not reached"

    code = bench.main(checks=[cu.CheckSpec("asks", asks), cu.CheckSpec("next", passing)])

    text = "ClickNick showed a box that no step expects: askyesno 'Delete': Delete every nickname?"
    assert code == cs.EXIT_FAIL
    assert bench.result("asks")["text"] == text
    assert answers == []
    assert bench.result("next")["status"] == "pass"
    assert messagebox.askyesno.__module__ == "tkinter.messagebox"
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("asks: fail (") and lines[0].endswith(text)
    assert lines[-1] == "Status: fail"


def _grabbed_dialog(root, title: str) -> tk.Toplevel:
    dialog = tk.Toplevel(root)
    dialog.title(title)
    tk.Label(dialog, text="Pick a folder").pack()
    dialog.grab_set()
    return dialog


def test_a_dialog_of_clicknick_fails_its_check_and_is_closed(bench):
    dialogs = []

    def opens(stage: cu.Stage) -> str:
        """ClickNick opens a dialog of its own."""
        app = stage.open_clicknick()
        app.root.after(1, lambda: dialogs.append(_grabbed_dialog(app.root, "Workspace setup")))
        stage.let_run(5)
        return "not reached"

    assert bench.main(checks=[cu.CheckSpec("opens", opens)]) == cs.EXIT_FAIL
    text = "ClickNick opened a dialog that no step expects: 'Workspace setup': Pick a folder"
    assert bench.result("opens")["text"] == text
    assert len(dialogs) == 1


def test_a_dialog_of_another_tk_app_does_not_fail_a_check(bench, tk_root):
    """Tk names it too, because it lists the grabs of every Tk app in the process."""
    other = _grabbed_dialog(tk_root, "Not ClickNick's")

    def opens(stage: cu.Stage) -> str:
        """Open ClickNick."""
        app = stage.open_clicknick()
        assert app.root.tk.call("grab", "current")
        stage.let_run(0.1)
        return "opened"

    try:
        assert bench.main(checks=[cu.CheckSpec("opens", opens)]) == cs.EXIT_PASS
    finally:
        other.destroy()


def test_clicknick_keeps_its_files_under_out(bench):
    from clicknick.services import workspace_mirror

    def opens(stage: cu.Stage) -> str:
        """Open ClickNick."""
        app = stage.open_clicknick()
        assert app._click is not None and app._click.hwnd == stage.new.main
        return "opened"

    assert bench.main(checks=[cu.CheckSpec("opens", opens)]) == cs.EXIT_PASS
    assert os.environ["LOCALAPPDATA"] == str(bench.out.resolve() / "localappdata")
    assert workspace_mirror.default_workspace_home() == bench.out.resolve() / "workspaces"


@pytest.mark.parametrize("wrong", ["window", "listed"])
def test_clicknick_is_not_connected_to_another_click(bench, monkeypatch, wrong):
    from clicknick.detection.window_detector import ClickWindowDetector

    connected = []

    def opens(stage: cu.Stage) -> str:
        """Open ClickNick with a CLICK that is not the runner's."""
        if wrong == "window":
            stage.new = dataclasses.replace(stage.new, main=7)
        else:
            other = ClickInstance("7", "CLICK - Yours.ckp", "Yours.ckp", 7)
            monkeypatch.setattr(ClickWindowDetector, "get_click_instances", lambda _self: [other])
        try:
            stage.open_clicknick()
        finally:
            connected.append(stage.app._click if stage.app else None)
        return "opened"

    assert bench.main(checks=[cu.CheckSpec("opens", opens)]) == cs.EXIT_FAIL
    assert connected == [None]
    said = {
        "window": "is not the CLICK that the runner started. ClickNick was not opened.",
        "listed": "ClickNick lists the runner's CLICK 0 times, not once.",
    }
    assert said[wrong] in bench.result("opens")["text"]


def test_an_act_in_click_runs_beside_clicknick_and_raises_here(tk_root, tmp_path):
    ticks: list[int] = []

    def tick() -> None:
        ticks.append(threading.get_ident())
        if len(ticks) < 10:
            tk_root.after(5, tick)

    def abort() -> None:
        assert threading.current_thread() is not threading.main_thread()
        time.sleep(0.1)
        raise cr.ClickExited("CLICK exited")

    new = cr.NewProject("", tmp_path / "x.ckp", 1, 2, tmp_path)
    stage = cu.Stage(None, new, tmp_path / "check", {})  # pyright: ignore[reportArgumentType]
    connection = type("Connection", (), {"_redraw_running": False})
    stage.app = type("App", (), {"root": tk_root, "_connection": connection})
    stage.look = lambda: None
    tk_root.after(0, tick)

    with pytest.raises(cr.ClickExited, match="CLICK exited"):
        stage.act(abort)
    assert len(ticks) > 1 and set(ticks) == {threading.get_ident()}


# ---------------------------------------------------------------------------
# The command line
# ---------------------------------------------------------------------------


def test_the_script_stops_when_the_runner_aborts(bench, capsys):
    def aborts(stage: cu.Stage) -> str:
        """Reach the runner's own stop."""
        stage.run.wait("a window that never comes", [], lambda _found: False, timeout=0.05)
        return "not reached"

    code = bench.main(checks=[cu.CheckSpec("aborts", aborts), cu.CheckSpec("next", passing)])

    assert code == cs.EXIT_REFUSED
    assert len(bench.clicks) == 1 and not (bench.out / "next").exists()
    assert bench.result("aborts")["status"] == "fail"
    assert "The script stopped at aborts, because the runner ended aborted" in (
        capsys.readouterr().out
    )


def test_only_runs_the_named_checks_in_the_order_of_the_table(bench):
    named = [cu.CheckSpec(spec.name, passing) for spec in cu.CHECKS]

    assert bench.main("open-dataview", "copy-match", checks=named) == cs.EXIT_PASS

    summary = json.loads((bench.out / "summary.json").read_text(encoding="utf-8"))
    assert [check["check"] for check in summary["checks"]] == ["copy-match", "open-dataview"]
    assert (summary["status"], len(bench.clicks)) == ("pass", 2)


def test_a_folder_with_files_is_refused(bench, capsys):
    bench.out.mkdir()
    (bench.out / "summary.json").write_text("{}", encoding="utf-8")

    assert bench.main("copy-match") == cs.EXIT_REFUSED
    assert "is not empty" in capsys.readouterr().out
    assert bench.clicks == []


def test_importing_the_script_imports_no_clicknick_module():
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import click_user_checks; "
        "print([name for name in sys.modules if name.split('.')[0] == 'clicknick'])"
    )
    ran = subprocess.run(
        [sys.executable, "-c", code, str(DEVTOOLS)], capture_output=True, text=True, timeout=60
    )
    assert (ran.returncode, ran.stdout.strip()) == (0, "[]"), ran.stderr
