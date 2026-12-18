"""``tag export`` writes the tags that the Address Editor's filter text selects to a nickname CSV."""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pyclickplc.addresses import get_addr_key
from pyclickplc.banks import MEMORY_TYPE_TO_DATA_TYPE
from pyclickplc.nicknames import read_csv

from clicknick.data.address_store import AddressStore
from clicknick.live import cli
from clicknick.live.dispatch import DispatchContext, dispatch
from clicknick.models.address_row import AddressRow
from clicknick.utils import mdb_operations
from clicknick.views.address_editor.panel import AddressPanel


class MockDataSource:
    supports_used_field = True
    stored_row = staticmethod(mdb_operations.stored_row)
    file_path = "test.mdb"
    is_read_only = False
    is_database = True

    def __init__(self, rows):
        self.rows = rows

    def load_all_addresses(self):
        return self.rows

    def save_changes(self, rows, changed_fields):
        return len(rows)


def _row(memory_type: str, address: int, nickname: str = "", comment: str = "", **kw) -> AddressRow:
    return AddressRow(
        memory_type=memory_type,
        address=address,
        nickname=nickname,
        comment=comment,
        data_type=int(MEMORY_TYPE_TO_DATA_TYPE[memory_type]),
        **kw,
    )


ROWS = [
    _row("DS", 1, "Tank_Pump1", "[public] Fill pump", initial_value="5"),
    _row("DS", 2, "Tank_Pump1_Run", "[public, readonly] Run state"),
    _row("DS", 3, "Tank_Pump10", "[external] Spare pump"),
    _row("DS", 4, "Valve_Open", "Inlet valve"),
    _row("C", 1, "Pump_Alarm", "[final] Alarm"),
    _row("C", 2, "", "no nickname, only a comment"),
    _row("DF", 1, "Temp_PV", "Oven, pump side"),
]


@pytest.fixture
def store() -> AddressStore:
    s = AddressStore(MockDataSource({row.addr_key: row for row in ROWS}))
    s.load_initial_data()
    return s


def _export(store, path, *words: str, analysis=None) -> str:
    ctx = DispatchContext(store=store, analysis=analysis)
    return dispatch(ctx, "tag export --file " + _q(path) + " " + " ".join(words))


def _q(path) -> str:
    return "'" + str(path) + "'"


def _nicknames(path) -> list[str]:
    records = read_csv(str(path))
    return sorted(record.nickname for record in records.values())


def test_the_file_reads_back_through_read_csv_to_the_same_rows(store, tmp_path):
    path = tmp_path / "hmi.csv"

    reply = _export(store, path)

    assert reply.splitlines()[0] == f"Wrote 6 tags to {path}. None of them have unsaved edits."
    records = read_csv(str(path))
    expected = {row.addr_key: row for row in ROWS if row.nickname}
    assert set(records) == set(expected)
    for key, record in records.items():
        row = expected[key]
        assert (record.nickname, record.comment, record.retentive) == (
            row.nickname,
            row.comment,
            row.retentive,
        )
    assert records[get_addr_key("DS", 1)].initial_value == "5"


def test_the_file_is_the_one_that_file_export_to_csv_writes(store, tmp_path):
    from clicknick.data.data_source import CsvDataSource

    path, other = tmp_path / "hmi.csv", tmp_path / "menu.csv"
    _export(store, path)

    CsvDataSource(str(other)).write_rows([row for row in ROWS if row.nickname])

    assert path.read_bytes() == other.read_bytes()


def test_an_existing_file_is_replaced(store, tmp_path):
    path = tmp_path / "hmi.csv"
    path.write_text("old", encoding="cp1252")

    _export(store, path, "^valve")

    assert _nicknames(path) == ["Valve_Open"]


def test_a_row_without_a_nickname_is_not_written(store, tmp_path):
    path = tmp_path / "hmi.csv"

    _export(store, path, "^c")

    assert list(read_csv(str(path))) == [get_addr_key("C", 1)]


@pytest.mark.parametrize(
    "text",
    ["^tank", "pump", "PUMP", "run$", "^tank_pump1$", "ds1", "^c", "alarm", "^ds2$", "oven", "zzz"],
)
def test_the_filter_text_picks_the_rows_that_the_window_shows(store, tmp_path, text):
    path = tmp_path / "hmi.csv"
    shown = _window_rows(store, text)

    try:
        _export(store, path, text)
    except ValueError:
        assert shown == []
        assert not path.exists()
        return

    assert _nicknames(path) == shown


@pytest.mark.parametrize("text", ["tree:Tank_Pump1", "tree:Tank_Pump1 run"])
def test_a_tree_prefix_picks_the_rows_that_the_window_shows(store, tmp_path, text):
    path = tmp_path / "hmi.csv"

    _export(store, path, text)

    assert _nicknames(path) == _window_rows(store, text)


def _window_rows(store, text: str) -> list[str]:
    """Return the nicknames of the rows that the Address Editor's filter shows for *text*."""
    rows = [r for r in store.visible_state.values()]
    vars_ = {
        "filter_var": SimpleNamespace(get=lambda: text),
        "filter_enabled_var": SimpleNamespace(get=lambda: True),
        "row_filter_var": SimpleNamespace(get=lambda: "all"),
    }
    shown: list[list[int]] = []
    panel = SimpleNamespace(
        rows=rows,
        _displayed_rows=[],
        sheet=SimpleNamespace(display_rows=lambda rows, **_kw: shown.append(list(rows))),
        _save_selection=Mock(),
        _restore_selection=Mock(),
        _get_analysis=lambda: None,
        _show_program_notice=Mock(),
        _store=store,
        **vars_,
    )
    AddressPanel._apply_filters(panel)
    if not shown:  # the filter kept every row
        return sorted(r.nickname for r in rows if r.nickname)
    return sorted(rows[i].nickname for i in shown[-1] if rows[i].nickname)


def test_a_flag_keeps_the_tags_that_have_it(store, tmp_path):
    path = tmp_path / "hmi.csv"

    reply = _export(store, path, "--flag", "public")

    assert reply.startswith(f"Wrote 2 tags to {path}.")
    assert _nicknames(path) == ["Tank_Pump1", "Tank_Pump1_Run"]


def test_a_tag_must_have_every_flag_given(store, tmp_path):
    path = tmp_path / "hmi.csv"

    _export(store, path, "--flag", "public", "--flag", "READONLY")

    assert _nicknames(path) == ["Tank_Pump1_Run"]


def test_an_unknown_flag_names_the_flags_that_exist(store, tmp_path):
    with pytest.raises(ValueError, match=r"unknown flag 'lock'.*readonly, external, final, public"):
        _export(store, tmp_path / "hmi.csv", "--flag", "lock")


def test_a_regex_is_a_case_insensitive_search_of_address_nickname_and_comment(store, tmp_path):
    path = tmp_path / "hmi.csv"

    _export(store, path, "--regex", "^(ds1|valve)")

    assert _nicknames(path) == ["Tank_Pump1", "Valve_Open"]
    _export(store, path, "--regex", "OVEN")
    assert _nicknames(path) == ["Temp_PV"]


def test_options_combine(store, tmp_path):
    path = tmp_path / "hmi.csv"

    _export(store, path, "^tank", "--flag", "public", "--regex", "run")

    assert _nicknames(path) == ["Tank_Pump1_Run"]


def test_a_bad_regex_names_the_pattern(store, tmp_path):
    with pytest.raises(ValueError, match=r"--regex '\(pump' is not a regular expression"):
        _export(store, tmp_path / "hmi.csv", "--regex", "'(pump'")


def test_no_match_writes_no_file_and_says_so(store, tmp_path):
    path = tmp_path / "hmi.csv"

    with pytest.raises(ValueError, match="wrote no file"):
        _export(store, path, "nothing_like_this")

    assert not path.exists()


def test_the_reply_counts_the_unsaved_edits_among_the_written_tags(store, tmp_path):
    path = tmp_path / "hmi.csv"
    dispatch(DispatchContext(store=store), "set DS4 nickname Valve_Shut")
    dispatch(DispatchContext(store=store), "set C1 comment Edited")
    dispatch(DispatchContext(store=store), "set DF1 comment Edited")

    reply = _export(store, path, "^valve", "--regex", ".").splitlines()[0]
    assert reply == f"Wrote 1 tag to {path}. It has unsaved edits."

    reply = _export(store, path).splitlines()[0]
    assert reply == f"Wrote 6 tags to {path}. 3 of them have unsaved edits."
    records = read_csv(str(path))
    assert records[get_addr_key("DS", 4)].nickname == "Valve_Shut"


def test_file_is_required(store):
    with pytest.raises(ValueError, match=r"--file is required.*\nusage: tag export --file PATH"):
        dispatch(DispatchContext(store=store), "tag export ^tank")


def test_a_relative_path_that_reaches_the_app_is_refused(store):
    with pytest.raises(ValueError, match="relative path"):
        dispatch(DispatchContext(store=store), "tag export --file hmi.csv")


def test_a_missing_folder_is_named(store, tmp_path):
    missing = tmp_path / "nope"

    with pytest.raises(ValueError, match="does not exist"):
        _export(store, missing / "hmi.csv")


def test_a_filter_that_reads_the_program_needs_the_analysis(store, tmp_path):
    path = tmp_path / "hmi.csv"

    with pytest.raises(ValueError, match=r"input: reads the program.*not ready"):
        _export(store, path, "input:")

    assert not path.exists()


def test_a_filter_that_reads_the_program_uses_the_analysis(store, tmp_path):
    path = tmp_path / "hmi.csv"
    keys = {get_addr_key("DS", 4), get_addr_key("C", 1)}
    analysis = Mock(is_available=True, program_stops=(), **{"get_role_keys.return_value": keys})

    _export(store, path, "input:", analysis=analysis)

    assert _nicknames(path) == ["Pump_Alarm", "Valve_Open"]


def test_the_cli_makes_a_relative_file_path_absolute_from_where_it_runs(
    store, tmp_path, monkeypatch
):
    sent: list[str] = []

    def _send(_label, command):
        sent.append(command)
        return True, dispatch(DispatchContext(store=store), command)

    monkeypatch.setattr(cli, "send_command", _send)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        sys, "argv", ["clicknick-cli", "tag", "export", "--file", "hmi.csv", "^valve"]
    )
    with pytest.raises(SystemExit) as exited:
        cli.main()

    assert exited.value.code == 0
    assert (tmp_path / "hmi.csv").is_file()
    assert _nicknames(tmp_path / "hmi.csv") == ["Valve_Open"]
    assert str(tmp_path / "hmi.csv") in sent[0]


def test_the_cli_leaves_other_commands_as_they_are():
    words = ["set", "DS1", "comment", "--file", "x"]

    assert cli._absolute_export_file(words) == words


def test_the_reply_carries_the_notice_when_the_analysis_stopped_at_a_rung(
    store, tmp_path, monkeypatch
):
    from clicknick.services import row_filter

    monkeypatch.setattr(row_filter, "filter_stop_notice", lambda _stops: "Stopped at rung 4.")
    path = tmp_path / "hmi.csv"
    keys = {get_addr_key("DS", 4), get_addr_key("C", 1)}
    analysis = Mock(is_available=True, program_stops=(), **{"get_role_keys.return_value": keys})

    reply = _export(store, path, "input:", analysis=analysis)

    assert "\nNOTE: Stopped at rung 4." in reply


@pytest.mark.parametrize("option", ["--file=hmi.csv", "--flag=public", "--regex=pump"])
def test_an_option_written_with_an_equals_sign_says_to_use_two_words(store, option):
    with pytest.raises(ValueError, match="as two words"):
        dispatch(DispatchContext(store=store), f"tag export {option}")


def test_the_cli_leaves_a_regex_value_that_reads_file_alone():
    words = ["tag", "export", "--regex", "--file", "--file", "hmi.csv"]

    assert cli._absolute_export_file(words) == [
        "tag",
        "export",
        "--regex",
        "--file",
        "--file",
        os.path.abspath("hmi.csv"),
    ]
