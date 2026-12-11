"""Cover the saved machine states: file names, the copy, the note and the Bug prompt."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest

from clicknick.services.project_workspace import WorkspaceMissingError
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
    list_saved_states,
    note_text,
    parse_read_time,
    prompt_for,
    read_front_matter,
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


def _workspace(tmp_path: Path) -> Path:
    """Return a workspace folder, with the .clicknick.toml that makes it one."""
    workspace = tmp_path / "ws"
    workspace.mkdir(exist_ok=True)
    (workspace / ".clicknick.toml").write_text("", encoding="utf-8")
    return workspace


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
    workspace = _workspace(tmp_path)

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
    workspace = _workspace(tmp_path)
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


@pytest.mark.parametrize("sidecar", [False, True])
def test_a_save_never_makes_the_workspace_folder(tmp_path, sidecar):
    # The folder of the paired workspace is gone, or it lost its .clicknick.toml.
    workspace = tmp_path / "ws"
    if sidecar:
        workspace.mkdir()
    with pytest.raises(WorkspaceMissingError, match="Find Existing"):
        save_machine_state(workspace, _source(tmp_path), _bug(), plc=None)
    assert not (workspace / SAVED_STATES_DIR).exists()
    assert workspace.exists() is sidecar


def test_a_copy_that_fails_partway_leaves_no_file(tmp_path, monkeypatch):
    import clicknick.services.saved_states as module

    def copy_half(reader, writer):
        writer.write(reader.read(5))
        raise OSError("the USB stick was removed")

    monkeypatch.setattr(module.shutil, "copyfileobj", copy_half)
    workspace = _workspace(tmp_path)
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
    workspace = _workspace(tmp_path)
    with pytest.raises(OSError, match="disk is full"):
        save_machine_state(workspace, _source(tmp_path), _bug(), plc=None)
    assert list((workspace / SAVED_STATES_DIR).iterdir()) == []
    monkeypatch.undo()
    files = save_machine_state(workspace, _source(tmp_path), _bug(), plc=None)
    assert files.csv.name == "2026-12-09-bug-infeed-stuck-after-jam-reset.csv"


def test_a_failed_copy_leaves_no_file(tmp_path):
    workspace = _workspace(tmp_path)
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
    workspace = _workspace(tmp_path)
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


def _saved(workspace: Path, stem: str, note: str | None, *, mtime: datetime = READ) -> Path:
    """Write ``<stem>.csv`` in the saved states, and ``<stem>.md`` with *note* unless it is None."""
    folder = workspace / SAVED_STATES_DIR
    folder.mkdir(parents=True, exist_ok=True)
    csv = folder / f"{stem}.csv"
    csv.write_text("Address,Data\n", encoding="utf-8")
    os.utime(csv, (mtime.timestamp(), mtime.timestamp()))
    if note is not None:
        (folder / f"{stem}.md").write_text(note, encoding="utf-8")
    return csv


def _front(kind: str, name: str, read: str) -> str:
    return f"---\nkind: {kind}\nname: {name}\nread: {read}\n---\n\nA note.\n"


def _listing(workspace: Path | None) -> list[tuple[str, list[tuple[str, str]]]]:
    return [
        (group.label, [(state.name, f"{state.read:%Y-%m-%d %H:%M}") for state in group.states])
        for group in list_saved_states(workspace)
    ]


def test_the_list_groups_states_by_kind_newest_first_then_by_name(tmp_path):
    ws = tmp_path / "ws"
    _saved(ws, "2026-10-15-recipe-24oz-case", _front("recipe", "'24oz case'", "2026-10-15 08:00"))
    _saved(ws, "2026-11-02-startup-cold", _front("startup", "Cold start", "2026-11-02 06:00"))
    _saved(ws, "2026-12-01-bug-old", _front("bug", "Reject gate", "2026-12-01 09:00"))
    _saved(ws, "2026-12-09-bug-b", _front("bug", "Infeed stuck", "2026-12-09 14:32"))
    _saved(ws, "2026-12-09-bug-a", _front("bug", "conveyor stops", "2026-12-09 14:32"))

    assert _listing(ws) == [
        (
            "Bug",
            [
                ("conveyor stops", "2026-12-09 14:32"),
                ("Infeed stuck", "2026-12-09 14:32"),
                ("Reject gate", "2026-12-01 09:00"),
            ],
        ),
        ("Startup", [("Cold start", "2026-11-02 06:00")]),
        ("Recipe", [("24oz case", "2026-10-15 08:00")]),
    ]


def test_a_csv_without_a_note_is_listed_under_other_by_file_name(tmp_path):
    ws = tmp_path / "ws"
    _saved(ws, "by-hand", None, mtime=datetime(2026, 11, 1, 7, 0))
    _saved(ws, "later", None, mtime=datetime(2026, 12, 1, 7, 0))
    _saved(ws, "2026-12-09-startup-cold", _front("startup", "Cold start", "2026-12-09 06:00"))
    folder = ws / SAVED_STATES_DIR
    (folder / "notes.txt").write_text("x", encoding="utf-8")
    (folder / "lonely.md").write_text(_front("bug", "No csv", "2026-12-09"), encoding="utf-8")
    (folder / "folder.csv").mkdir()

    assert _listing(ws) == [
        ("Startup", [("Cold start", "2026-12-09 06:00")]),
        ("Other", [("later.csv", "2026-12-01 07:00"), ("by-hand.csv", "2026-11-01 07:00")]),
    ]
    other = list_saved_states(ws)[1].states[0]
    assert other.kind is None
    assert other.csv == folder / "later.csv"


@pytest.mark.parametrize(
    "note",
    [
        "Just a note, no front matter.\n",
        "---\nkind: bug\nname: Never closed\n",
        "---\nkind: explanation\nname: Why it fired\n---\n",
        "---\nkind: bug\n---\n",
        "---\nkind: bug\nname: '  '\n---\n",
        "",
    ],
    ids=["no-front-matter", "unclosed", "unknown-kind", "no-name", "blank-name", "empty"],
)
def test_a_broken_note_lists_the_csv_under_other(tmp_path, note):
    ws = tmp_path / "ws"
    _saved(ws, "2026-12-09-bug-x", note)
    assert _listing(ws) == [("Other", [("2026-12-09-bug-x.csv", "2026-12-09 14:32")])]


def test_a_note_that_is_not_utf8_lists_the_csv_under_other(tmp_path):
    ws = tmp_path / "ws"
    csv = _saved(ws, "2026-12-09-bug-x", None)
    csv.with_suffix(".md").write_bytes(b"---\nkind: bug\nname: \xff\xfe bad\n---\n")
    assert _listing(ws) == [("Other", [("2026-12-09-bug-x.csv", "2026-12-09 14:32")])]


def test_a_note_without_a_read_time_uses_the_files_date(tmp_path):
    ws = tmp_path / "ws"
    _saved(ws, "a", "---\nkind: startup\nname: Cold start\n---\n")
    _saved(ws, "b", "---\nkind: startup\nname: Warm start\nread: soon\n---\n")
    assert _listing(ws) == [
        ("Startup", [("Cold start", "2026-12-09 14:32"), ("Warm start", "2026-12-09 14:32")])
    ]


def _local(text: str) -> str:
    """Return the time in *text*, which names a zone, as local time without a zone."""
    return f"{datetime.fromisoformat(text).astimezone():%Y-%m-%d %H:%M}"


def test_a_read_time_with_a_zone_sorts_beside_the_others_in_local_time(tmp_path):
    ws = tmp_path / "ws"
    _saved(ws, "a", _front("bug", "Naive", "2026-12-09 14:32"))
    _saved(ws, "b", _front("bug", "Utc", "2026-12-10T14:32Z"))
    _saved(ws, "c", _front("bug", "Offset", "2026-12-08 14:32+02:00"))
    _saved(ws, "d", _front("bug", "Too early", "0001-01-01T00:00+02:00"))

    assert _listing(ws) == [
        (
            "Bug",
            [
                ("Utc", _local("2026-12-10T14:32Z")),
                ("Naive", "2026-12-09 14:32"),
                ("Too early", "2026-12-09 14:32"),
                ("Offset", _local("2026-12-08 14:32+02:00")),
            ],
        )
    ]


def test_a_csv_whose_modified_time_cannot_be_read_is_left_out(tmp_path, monkeypatch):
    import clicknick.services.saved_states as module

    ws = tmp_path / "ws"
    for stem in ("ok", "value", "overflow", "os"):
        _saved(ws, stem, None)
    real = module.file_read_time
    errors = {"value": ValueError, "overflow": OverflowError, "os": OSError}

    def read_time(path: Path) -> datetime:
        if path.stem in errors:
            raise errors[path.stem]("bad time")
        return real(path)

    monkeypatch.setattr(module, "file_read_time", read_time)
    assert _listing(ws) == [("Other", [("ok.csv", "2026-12-09 14:32")])]


def test_front_matter_is_read_only_from_the_top_of_a_note(tmp_path):
    ws = tmp_path / "ws"
    padding = "".join(f"line{i}: x\n" for i in range(60))
    _saved(ws, "long", f"---\nkind: bug\nname: Long\n{padding}---\n")
    _saved(ws, "wide", "---\nkind: bug\nname: Wide\n" + "w" * 100_000 + "\n---\n")
    _saved(ws, "short", _front("bug", "Short", "2026-12-09 14:32"))

    assert _listing(ws) == [
        ("Bug", [("Short", "2026-12-09 14:32")]),
        ("Other", [("long.csv", "2026-12-09 14:32"), ("wide.csv", "2026-12-09 14:32")]),
    ]


def test_no_workspace_or_no_folder_lists_nothing(tmp_path):
    assert list_saved_states(None) == []
    assert list_saved_states(tmp_path / "ws") == []


def test_the_list_reads_back_the_names_that_a_save_wrote(tmp_path):
    ws = _workspace(tmp_path)
    for name in ("It's #2 # again", "Jam: reset", "2026", "Cold start, line 2"):
        save_machine_state(ws, _source(tmp_path), MachineState(STARTUP, name, READ, ""), plc="P")
    files = save_machine_state(ws, _source(tmp_path), _bug(), plc="P")

    assert _listing(ws) == [
        ("Bug", [("Infeed stuck after jam reset", "2026-12-09 14:32")]),
        (
            "Startup",
            [
                ("2026", "2026-12-09 14:32"),
                ("Cold start, line 2", "2026-12-09 14:32"),
                ("It's #2 # again", "2026-12-09 14:32"),
                ("Jam: reset", "2026-12-09 14:32"),
            ],
        ),
    ]
    (bug,) = list_saved_states(ws)[0].states
    assert bug.kind is BUG
    assert bug.files == files
    assert read_front_matter(files.note)["copied_from"] == str(_source(tmp_path))
