"""Import from CSV never imports a field that the file has no column for.

It also imports nothing after a file fails to load, even when another file loaded before.
"""

from __future__ import annotations

from pathlib import Path

import pytest

tk = pytest.importorskip("tkinter")

from clicknick.widgets.import_csv_dialog import (  # noqa: E402
    COL_COMMENT,
    COL_FIRST_SCAN,
    COL_NICKNAME,
    NOT_IN_FILE,
    ImportCsvDialog,
    options_not_in_file,
)


@pytest.fixture(scope="module")
def tk_root():
    """Share one Tk root across the whole module, because a root per test fails intermittently."""
    for attempt in range(3):
        try:
            root = tk.Tk()
            break
        except tk.TclError as exc:  # pragma: no cover - depends on the machine
            if attempt == 2:
                pytest.skip(f"no Tk display available: {exc}")
    root.withdraw()
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


def _dialog_on(tk_root, path: Path) -> ImportCsvDialog:
    dialog = ImportCsvDialog(tk_root)
    dialog.csv_path = path
    dialog._load_csv()
    return dialog


def test_options_not_in_file():
    assert options_not_in_file(frozenset({"nickname"})) == {"comment", "first_scan"}
    assert options_not_in_file(frozenset({"nickname", "comment", "initial_value"})) == {
        "first_scan"
    }
    assert not options_not_in_file(frozenset({"nickname", "comment", "initial_value", "retentive"}))


def test_a_file_without_comments_does_not_import_them(tk_root, tmp_path):
    path = tmp_path / "names.csv"
    path.write_text("Address,Nickname\r\nC1,Motor\r\nC2,Pump\r\n", encoding="utf-8")
    dialog = _dialog_on(tk_root, path)
    try:
        row = dialog.sheet.get_row_data(0)
        assert row[COL_NICKNAME] == "Overwrite"
        assert (row[COL_COMMENT], row[COL_FIRST_SCAN]) == (NOT_IN_FILE, NOT_IN_FILE)

        dialog._on_import()

        _path, blocks, options = dialog.result
        assert options[id(blocks[0])] == {
            "nickname": "Overwrite",
            "comment": "Skip",
            "first_scan": "Skip",
        }
    finally:
        if dialog.winfo_exists():
            dialog.destroy()


def test_a_file_of_comments_alone_imports_its_comments(tk_root, tmp_path):
    path = tmp_path / "notes.csv"
    path.write_text('Address,Address Comment\r\nC1,"Main motor"\r\n', encoding="utf-8")
    dialog = _dialog_on(tk_root, path)
    try:
        row = dialog.sheet.get_row_data(0)
        assert (row[COL_NICKNAME], row[COL_COMMENT]) == (NOT_IN_FILE, "Overwrite")

        dialog._on_import()

        _path, blocks, options = dialog.result
        assert [r.comment for r in blocks[0].rows] == ["Main motor"]
        assert options[id(blocks[0])] == {
            "nickname": "Skip",
            "comment": "Overwrite",
            "first_scan": "Skip",
        }
    finally:
        if dialog.winfo_exists():
            dialog.destroy()


def test_a_full_file_offers_every_option(tk_root, tmp_path):
    path = tmp_path / "full.csv"
    path.write_text(
        "Address,Data Type,Nickname,Initial Value,Retentive,Address Comment\r\n"
        'C1,BIT,"Motor",0,No,"Main motor"\r\n',
        encoding="utf-8",
    )
    dialog = _dialog_on(tk_root, path)
    try:
        dialog._on_import()

        _path, blocks, options = dialog.result
        assert options[id(blocks[0])] == {
            "nickname": "Overwrite",
            "comment": "Overwrite",
            "first_scan": "Merge",
        }
    finally:
        if dialog.winfo_exists():
            dialog.destroy()


def test_a_file_that_fails_to_load_leaves_no_file_loaded(tk_root, tmp_path, monkeypatch):
    good = tmp_path / "good.csv"
    good.write_text("Address,Nickname\r\nC1,Motor\r\n", encoding="utf-8")
    bad = tmp_path / "bad.csv"
    bad.write_text("Nickname\r\nMotor\r\n", encoding="utf-8")  # no Address column
    errors = []
    monkeypatch.setattr(
        "clicknick.widgets.import_csv_dialog.messagebox.showerror",
        lambda *args, **kwargs: errors.append(args),
    )
    dialog = ImportCsvDialog(tk_root)
    try:
        for path in (good, bad):
            monkeypatch.setattr(
                "clicknick.widgets.import_csv_dialog.filedialog.askopenfilename",
                lambda path=path, **kwargs: str(path),
            )
            dialog._on_browse()

        assert len(errors) == 1 and str(bad) in errors[0][1]
        assert dialog.csv_path is None
        assert dialog.all_blocks == []
        assert dialog.sheet.get_sheet_data() == []
        assert dialog.file_label.cget("text") == "No file selected"
        assert str(dialog.import_btn.cget("state")) == "disabled"

        dialog._on_import()
        assert dialog.result is None
    finally:
        if dialog.winfo_exists():
            dialog.destroy()
