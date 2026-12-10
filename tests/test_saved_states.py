"""Cover the saved machine states: file names, the copy, the note and the Bug prompt."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest

from clicknick.services.saved_states import (
    BUG,
    KINDS,
    RECIPE,
    SAVED_STATES_DIR,
    STARTUP,
    MachineState,
    file_read_time,
    free_files,
    is_inside,
    note_text,
    parse_read_time,
    prompt_for,
    save_machine_state,
    slug,
)

READ = datetime(2026, 12, 9, 14, 32)


def _source(tmp_path: Path, text: str = "Address,Data\nX001,1\n") -> Path:
    stick = tmp_path / "stick"
    stick.mkdir(exist_ok=True)
    source = stick / "data.csv"
    source.write_text(text, encoding="utf-8")
    return source


def _bug(
    name: str = "Infeed stuck after jam reset", note: str = "Infeed stayed off."
) -> MachineState:
    return MachineState(BUG, name, READ, note)


def test_the_kinds_are_bug_startup_and_recipe_with_their_note_labels():
    assert [(k.word, k.label, k.note_label) for k in KINDS] == [
        ("bug", "Bug", "What did the operator see?"),
        ("startup", "Startup", "What state is the machine in?"),
        ("recipe", "Recipe", "What does this recipe run?"),
    ]
    assert [k.prompt is not None for k in KINDS] == [True, False, False]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Infeed stuck after jam reset", "infeed-stuck-after-jam-reset"),
        ("  24oz case!  ", "24oz-case"),
        ("Jam: reset / restart", "jam-reset-restart"),
        ("Crème brûlée", "creme-brulee"),
        ("温度", ""),
        ("!!!", ""),
    ],
)
def test_slug_joins_lowercase_words_with_hyphens(name, expected):
    assert slug(name) == expected


def test_a_long_slug_is_cut_at_a_hyphen():
    text = slug("word " * 30)
    assert len(text) <= 60
    assert text.endswith("word")


def test_the_stem_is_the_date_the_kind_and_the_name():
    assert _bug().stem == "2026-12-09-bug-infeed-stuck-after-jam-reset"
    assert MachineState(RECIPE, "24oz case", READ, "").stem == "2026-12-09-recipe-24oz-case"


def test_a_state_needs_a_name_and_a_bug_needs_a_note():
    assert _bug().problem() is None
    assert _bug(name="  ").problem() == "Enter a name that has a letter from A to Z or a digit."
    assert _bug(note=" \n ").problem() == "Answer 'What did the operator see?' before you save."
    assert MachineState(STARTUP, "Cold start", READ, "").problem() is None


def test_read_time_takes_a_date_with_or_without_the_time():
    assert parse_read_time(" 2026-12-09 14:32 ") == READ
    assert parse_read_time("2026-12-09") == datetime(2026, 12, 9)
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        parse_read_time("12/09/2026")


def test_the_read_time_defaults_to_the_files_modified_time(tmp_path):
    source = _source(tmp_path)
    stamp = datetime(2026, 12, 9, 14, 32, 45).timestamp()
    os.utime(source, (stamp, stamp))
    assert file_read_time(source) == READ


def test_save_copies_the_file_and_writes_the_note_beside_it(tmp_path):
    source = _source(tmp_path)
    workspace = tmp_path / "ws"
    workspace.mkdir()

    files = save_machine_state(workspace, source, _bug(), plc="CasePacker")

    folder = workspace / SAVED_STATES_DIR
    assert files.csv == folder / "2026-12-09-bug-infeed-stuck-after-jam-reset.csv"
    assert files.note == folder / "2026-12-09-bug-infeed-stuck-after-jam-reset.md"
    assert files.csv.read_bytes() == source.read_bytes()
    assert files.csv.stat().st_mtime == source.stat().st_mtime, "the copy keeps the read time"
    assert files.note.read_text(encoding="utf-8") == (
        "---\n"
        "kind: bug\n"
        "name: Infeed stuck after jam reset\n"
        "read: 2026-12-09 14:32\n"
        "plc: CasePacker\n"
        f"copied_from: {source}\n"
        "---\n"
        "\n"
        "Infeed stayed off.\n"
    )


def test_a_taken_name_gets_the_next_number_and_nothing_is_overwritten(tmp_path):
    workspace = tmp_path / "ws"
    first = save_machine_state(workspace, _source(tmp_path, "first"), _bug(), plc=None)
    folder = workspace / SAVED_STATES_DIR
    # Only the .md of the -2 name exists, as if someone copied it in by hand.
    (folder / "2026-12-09-bug-infeed-stuck-after-jam-reset-2.md").write_text("x", encoding="utf-8")

    assert free_files(workspace, _bug()).csv.name == (
        "2026-12-09-bug-infeed-stuck-after-jam-reset-3.csv"
    )
    third = save_machine_state(workspace, _source(tmp_path, "third"), _bug(), plc=None)

    assert third.csv.name == "2026-12-09-bug-infeed-stuck-after-jam-reset-3.csv"
    assert third.note.name == "2026-12-09-bug-infeed-stuck-after-jam-reset-3.md"
    assert first.csv.read_text(encoding="utf-8") == "first"
    assert third.csv.read_text(encoding="utf-8") == "third"
    assert (folder / "2026-12-09-bug-infeed-stuck-after-jam-reset-2.md").read_text(
        encoding="utf-8"
    ) == "x"
    assert not (folder / "2026-12-09-bug-infeed-stuck-after-jam-reset-2.csv").exists()


def test_save_refuses_a_state_with_a_problem_and_writes_nothing(tmp_path):
    workspace = tmp_path / "ws"
    with pytest.raises(ValueError, match="Answer"):
        save_machine_state(workspace, _source(tmp_path), _bug(note=""), plc=None)
    assert not (workspace / SAVED_STATES_DIR).exists()


def test_a_copy_that_fails_partway_leaves_no_file(tmp_path, monkeypatch):
    import clicknick.services.saved_states as module

    def copy_half(reader, writer):
        writer.write(reader.read(5))
        raise OSError("the USB stick was removed")

    monkeypatch.setattr(module.shutil, "copyfileobj", copy_half)
    workspace = tmp_path / "ws"
    with pytest.raises(OSError, match="USB stick"):
        save_machine_state(workspace, _source(tmp_path), _bug(), plc=None)
    assert list((workspace / SAVED_STATES_DIR).iterdir()) == []


def test_a_note_that_fails_partway_leaves_no_file(tmp_path, monkeypatch):
    import clicknick.services.saved_states as module

    def write_half(path, text, created):
        path.write_text(text[:5], encoding="utf-8")
        created.append(path)
        raise OSError("the disk is full")

    monkeypatch.setattr(module, "_write_new", write_half)
    workspace = tmp_path / "ws"
    with pytest.raises(OSError, match="disk is full"):
        save_machine_state(workspace, _source(tmp_path), _bug(), plc=None)
    assert list((workspace / SAVED_STATES_DIR).iterdir()) == []
    monkeypatch.undo()
    files = save_machine_state(workspace, _source(tmp_path), _bug(), plc=None)
    assert files.csv.name == "2026-12-09-bug-infeed-stuck-after-jam-reset.csv"


def test_a_failed_copy_leaves_no_file(tmp_path):
    workspace = tmp_path / "ws"
    with pytest.raises(OSError):
        save_machine_state(workspace, tmp_path / "missing.csv", _bug(), plc=None)
    assert list((workspace / SAVED_STATES_DIR).iterdir()) == []


@pytest.mark.parametrize(
    ("name", "written"),
    [
        ("Jam: reset", "'Jam: reset'"),
        ("It's #2 # again", "'It''s #2 # again'"),
        ("2026", "'2026'"),
        ("yes", "'yes'"),
        ("- dash first", "'- dash first'"),
        ("2026-12-09", "'2026-12-09'"),
        ("1:30", "'1:30'"),
        ("0x10", "'0x10'"),
        ("y", "'y'"),
        ("N", "'N'"),
        (".inf", "'.inf'"),
        ("24oz case", "'24oz case'"),
        ("Infeed stuck after jam reset", "Infeed stuck after jam reset"),
        ("Cold start, line 2", "Cold start, line 2"),
    ],
)
def test_the_note_quotes_a_name_that_yaml_would_read_as_something_else(name, written):
    text = note_text(MachineState(STARTUP, name, READ, ""), plc=None, copied_from=Path("a.csv"))
    assert f"\nname: {written}\n" in text
    assert "\nplc:" not in text, "a project with no PLC name writes no plc line"
    assert text.endswith("---\n"), "an empty note writes only the front matter"


def test_the_bug_prompt_names_the_note_and_is_the_specs_text(tmp_path):
    workspace = tmp_path / "ws"
    files = save_machine_state(workspace, _source(tmp_path), _bug(), plc=None)

    assert prompt_for(BUG, workspace, files) == (
        "An operator reported a bug. Their report is in\n"
        "tests/data/2026-12-09-bug-infeed-stuck-after-jam-reset.md, and the machine's\n"
        "state at the stop is the .csv beside it, loaded in the Simulator.\n"
        "\n"
        "1. Reproduce it in the simulation. Tell me which rungs cause it and why.\n"
        "2. Write a pytest in tests/ that fails because of this bug. Start it from the\n"
        "   data file. Run it and show me that it fails for that reason.\n"
        "3. Only then propose the smallest change to src/plc/ that makes the test pass,\n"
        "   without breaking the other tests. Run clicknick-cli check.\n"
        "4. Open Review Changes with clicknick-cli rung apply. Don't stage anything else.\n"
    )
    assert prompt_for(STARTUP, workspace, files) is None


def test_is_inside_tells_a_workspace_file_from_one_outside(tmp_path):
    workspace = tmp_path / "ws"
    (workspace / "tests" / "data").mkdir(parents=True)
    assert is_inside(workspace, workspace / "tests" / "data" / "a.csv")
    assert is_inside(workspace, workspace / "a.csv")
    assert not is_inside(workspace, tmp_path / "ws2" / "a.csv")
    assert not is_inside(workspace, tmp_path / "a.csv")
