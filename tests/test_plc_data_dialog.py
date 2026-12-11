"""Cover the Save machine state dialog that PLC Data... opens for a file outside the workspace."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest

from clicknick.views.plc_data_dialog import SaveStateDialog


@pytest.fixture()
def picked(tmp_path) -> Path:
    source = tmp_path / "stick" / "data.csv"
    source.parent.mkdir()
    source.write_text("Address,Data\nX001,1\n", encoding="utf-8")
    stamp = datetime(2026, 12, 9, 14, 32).timestamp()
    os.utime(source, (stamp, stamp))
    return source


@pytest.fixture()
def dialog(tk_root, tmp_path, picked):
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / ".clicknick.toml").write_text("", encoding="utf-8")
    loaded: list[Path] = []
    copied: list[str] = []
    made = SaveStateDialog(
        tk_root,
        source=picked,
        workspace=tmp_path / "ws",
        plc="CasePacker",
        on_load=loaded.append,
        on_copy=copied.append,
    )
    made.loaded, made.copied = loaded, copied
    yield made
    if made.winfo_exists():
        made.destroy()


def _fill(
    dialog, *, kind: str = "bug", name: str = "Infeed stuck", note: str = "Stayed off."
) -> None:
    dialog._kind_var.set(kind)
    dialog._on_kind_changed()
    dialog._name_var.set(name)
    dialog._note.delete("1.0", "end")
    dialog._note.insert("1.0", note)


def test_the_dialog_starts_on_bug_with_the_files_date(dialog):
    assert dialog.title() == "Save machine state"
    assert dialog._kind_var.get() == "bug"
    assert dialog._read_var.get() == "2026-12-09 14:32"
    assert dialog._note_label.cget("text") == "What did the operator see?"
    assert dialog.offers_prompt


def test_only_bug_offers_the_prompt_and_each_kind_shows_its_note_label(dialog):
    _fill(dialog, kind="startup")
    assert dialog._note_label.cget("text") == "What state is the machine in?"
    assert not dialog.offers_prompt
    _fill(dialog, kind="recipe")
    assert dialog._note_label.cget("text") == "What does this recipe run?"
    assert not dialog.offers_prompt
    _fill(dialog, kind="bug")
    assert dialog.offers_prompt


def test_the_dialog_shows_where_the_file_goes_with_the_next_free_number(dialog, tmp_path):
    _fill(dialog, name="Infeed stuck")
    assert dialog._status_var.get() == "Saves to tests/data/2026-12-09-bug-infeed-stuck.csv"
    taken = tmp_path / "ws" / "tests" / "data" / "2026-12-09-bug-infeed-stuck.csv"
    taken.parent.mkdir(parents=True)
    taken.write_text("x", encoding="utf-8")
    dialog._name_var.set("Infeed stuck ")
    assert dialog._status_var.get() == "Saves to tests/data/2026-12-09-bug-infeed-stuck-2.csv"
    dialog._read_var.set("yesterday")
    assert "YYYY-MM-DD" in dialog._status_var.get()


def test_save_copies_the_file_and_loads_the_copy(dialog, tmp_path):
    _fill(dialog, kind="recipe", name="24oz case", note="")
    dialog._read_var.set("2026-10-15 08:00")

    dialog.save()

    copy = tmp_path / "ws" / "tests" / "data" / "2026-10-15-recipe-24oz-case.csv"
    assert dialog.loaded == [copy]
    assert dialog.copied == []
    assert copy.is_file()
    note = copy.with_suffix(".md").read_text(encoding="utf-8")
    assert "kind: recipe\nname: '24oz case'\nread: 2026-10-15 08:00\nplc: CasePacker\n" in note
    assert not dialog.winfo_exists()


def test_save_and_copy_prompt_puts_the_bug_prompt_on_the_clipboard(dialog, tmp_path):
    _fill(dialog, name="Infeed stuck")

    dialog.save(copy=True)

    copy = tmp_path / "ws" / "tests" / "data" / "2026-12-09-bug-infeed-stuck.csv"
    assert dialog.loaded == [copy]
    (prompt,) = dialog.copied
    assert prompt.startswith(
        "An operator reported a bug. Their report is in\n"
        "tests/data/2026-12-09-bug-infeed-stuck.md, and the machine's\n"
    )


def test_a_bug_without_a_note_or_a_state_without_a_name_keeps_the_dialog_open(dialog, tmp_path):
    _fill(dialog, name="Infeed stuck", note="  ")
    dialog.save(copy=True)
    assert dialog._status_var.get() == "Answer 'What did the operator see?' before you save."
    _fill(dialog, kind="startup", name="", note="")
    dialog.save()
    assert dialog._status_var.get() == "Enter a name that has a letter from A to Z or a digit."

    assert dialog.winfo_exists()
    assert dialog.loaded == [] and dialog.copied == []
    assert not (tmp_path / "ws" / "tests").exists()


def test_escape_loads_the_picked_file_without_saving(dialog, tmp_path, picked):
    _fill(dialog, name="Infeed stuck")
    assert dialog.bind("<Escape>")
    assert dialog.protocol("WM_DELETE_WINDOW")

    dialog.load_without_saving()
    dialog.load_without_saving()  # Esc after Cancel loads nothing more.

    assert dialog.loaded == [picked]
    assert not (tmp_path / "ws" / "tests").exists()
    assert not dialog.winfo_exists()
