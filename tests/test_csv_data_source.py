"""CsvDataSource reads and writes nickname CSVs in the form CLICK exports them."""

from __future__ import annotations

import ctypes
import os
import stat
from pathlib import Path

import pytest
from pyclickplc.addresses import get_addr_key, parse_address

from clicknick.data.address_store import AddressStore
from clicknick.data.data_source import CsvDataSource
from clicknick.models.address_row import AddressRow
from clicknick.models.validation import CARRIAGE_RETURN_ERROR, cp1252_error

CLICK_EXPORT = Path(__file__).parent / "NicknameExport.csv"
# CLICK's export of Text initial values: a letter, a comma, a quote, a space and none.
CLICK_TXT_EXPORT = Path(__file__).parent / "NicknameExportTxtSpecials.csv"
HEADER = "Address,Data Type,Nickname,Initial Value,Retentive,Address Comment"


def _write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_bytes(text.replace("\n", "\r\n").encode(encoding))
    return path


def _export_addresses() -> list[str]:
    lines = CLICK_EXPORT.read_text(encoding="utf-8").splitlines()[1:]
    return [line.split(",", 1)[0] for line in lines]


class TestClickExport:
    def test_every_address_loads_at_its_own_key(self):
        rows = CsvDataSource(str(CLICK_EXPORT)).load_all_addresses()

        addresses = _export_addresses()
        assert [rows[get_addr_key(*parse_address(a))].display_address for a in addresses] == (
            addresses
        )
        assert len(rows) == len(addresses)
        assert rows[get_addr_key("XD", 1)].nickname == "Second Slot XD"
        assert rows[get_addr_key("XD", 16)].nickname == "Last XD"
        assert rows[get_addr_key("YD", 1)].nickname == "Second Slot YD"

    def test_saving_what_was_read_writes_clicks_file_back(self, tmp_path):
        """Write the same rows, order and quoting as CLICK's export, with CRLF line ends."""
        rows = CsvDataSource(str(CLICK_EXPORT)).load_all_addresses()
        out = tmp_path / "out.csv"

        assert CsvDataSource(str(out)).write_rows(list(rows.values())) == len(rows)

        expected = CLICK_EXPORT.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        assert out.read_bytes() == expected

    def test_clicks_bare_comma_and_quote_text_values_load(self):
        """CLICK exports a Text initial value without quotes, even a comma or a double quote."""
        rows = CsvDataSource(str(CLICK_TXT_EXPORT)).load_all_addresses()

        txt = [rows[get_addr_key("TXT", number)] for number in range(1, 6)]
        assert [(r.nickname, r.initial_value, r.retentive, r.comment) for r in txt] == [
            ("Msg_Plain", "A", True, ""),
            ("Msg_Comma", ",", False, ""),
            ("Msg_Quote", '"', True, ""),
            ("Msg_Space", " ", True, ""),
            ("Msg_Empty", "", True, ""),
        ]
        assert len(rows) == len(CLICK_TXT_EXPORT.read_bytes().splitlines()) - 1

    def test_saving_clicks_text_values_writes_them_as_click_imports_them(self, tmp_path):
        """Write only the comma, quote and space differently: CLICK imports them only in quotes."""
        rows = CsvDataSource(str(CLICK_TXT_EXPORT)).load_all_addresses()
        out = tmp_path / "out.csv"

        CsvDataSource(str(out)).write_rows(list(rows.values()))

        expected = (
            CLICK_TXT_EXPORT.read_bytes()
            .replace(b'TXT2,TEXT,"Msg_Comma",,,No,""', b'TXT2,TEXT,"Msg_Comma",",",No,""')
            .replace(b'TXT3,TEXT,"Msg_Quote",",Yes,""', b'TXT3,TEXT,"Msg_Quote","""",Yes,""')
            .replace(b'TXT4,TEXT,"Msg_Space", ,Yes,""', b'TXT4,TEXT,"Msg_Space"," ",Yes,""')
        )
        assert expected != CLICK_TXT_EXPORT.read_bytes()
        assert out.read_bytes() == expected


class TestEncodingAndColumns:
    def test_a_file_saved_with_a_bom_loads(self, tmp_path):
        """Read a file that Excel saved as "CSV UTF-8", which has a BOM before the header."""
        path = _write(
            tmp_path / "bom.csv",
            f'{HEADER}\nX001,BIT,"Start",0,No,""\nDS1,INT,"Speed",100,Yes,"rpm"\n',
            encoding="utf-8-sig",
        )

        rows = CsvDataSource(str(path)).load_all_addresses()

        assert rows[get_addr_key("X", 1)].nickname == "Start"
        assert rows[get_addr_key("DS", 1)].comment == "rpm"

    @pytest.mark.parametrize(
        "text",
        [
            "Data Type,Nickname,Initial Value,Retentive,Address Comment\nBIT,Start,0,No,\n",
            "Address,Data Type,Initial Value\nX001,BIT,0\n",
            # This is how Excel writes the file in a locale that separates values with semicolons.
            "Address;Data Type;Nickname;Initial Value;Retentive;Address Comment\n"
            "X001;BIT;Start;0;No;\n",
            "",
        ],
        ids=["no Address", "no Nickname", "semicolons", "empty file"],
    )
    def test_a_file_without_address_and_nickname_columns_is_an_error(self, tmp_path, text):
        path = _write(tmp_path / "bad.csv", text)

        with pytest.raises(ValueError, match="bad.csv"):
            CsvDataSource(str(path)).load_all_addresses()

    def test_fields_name_the_columns_the_file_has(self, tmp_path):
        only_names = _write(tmp_path / "names.csv", "Address,Nickname\nX001,Start\n")
        source = CsvDataSource(str(only_names))
        source.load_all_addresses()
        assert source.fields == {"nickname"}

        full = CsvDataSource(str(CLICK_EXPORT))
        full.load_all_addresses()
        assert full.fields == {"nickname", "data_type", "initial_value", "retentive", "comment"}

    def test_clicks_address_csv_is_not_a_nickname_csv(self, tmp_path):
        """Reject the Address CSV from CLICK.

        Its Address column holds numbers, so a nickname CSV reader would load it empty.
        """
        path = _write(
            tmp_path / "Address.csv",
            "AddrKey,MemoryType,Address,DataType,Nickname,Use,InitialValue,Retentive,Comment\n"
            "1,X,1,0,Start,1,0,0,\n"
            "100663297,DS,1,1,Speed,1,100,1,\n",
            encoding="utf-8-sig",
        )

        with pytest.raises(ValueError, match=r"Address.csv line 2: Address '1'"):
            CsvDataSource(str(path)).load_all_addresses()

    def test_one_row_with_a_bad_address_fails_the_load(self, tmp_path):
        path = _write(
            tmp_path / "names.csv",
            f'{HEADER}\nX001,BIT,"Start",0,No,""\nX017,BIT,"Typo",0,No,""\nX002,BIT,"Stop",0,No,""\n',
        )

        with pytest.raises(ValueError, match=r"names.csv line 3: Address 'X017'"):
            CsvDataSource(str(path)).load_all_addresses()

    @pytest.mark.parametrize(
        ("row", "error"),
        [
            ('X002,INT,"Stop",0,No,""', r"line 3: Data Type 'INT' is not the type of X002 \(BIT\)"),
            ('TXT1,TXT,"Msg",A,No,""', r"line 3: Data Type 'TXT' is not a CLICK data type"),
            ('X002,BIT,"Stop",0,No,"",extra', r"line 3: more cells than the header"),
        ],
        ids=["wrong type", "TXT", "extra cell"],
    )
    def test_a_row_pyrung_would_refuse_fails_the_load(self, tmp_path, row, error):
        """pyrung reads nicknames.csv with the same reader, so both reject the same files."""
        path = _write(tmp_path / "names.csv", f'{HEADER}\nX001,BIT,"Start",0,No,""\n{row}\n')

        with pytest.raises(ValueError, match=rf"^names\.csv {error}"):
            CsvDataSource(str(path)).load_all_addresses()

    def test_blank_rows_are_skipped(self, tmp_path):
        path = _write(tmp_path / "names.csv", f'{HEADER}\nX001,BIT,"Start",0,No,""\n,,,,,\n\n')

        assert list(CsvDataSource(str(path)).load_all_addresses()) == [get_addr_key("X", 1)]

    def test_import_can_read_a_file_without_nicknames(self, tmp_path):
        path = _write(tmp_path / "notes.csv", 'Address,Address Comment\nC1,"Main motor"\n')
        source = CsvDataSource(str(path), required=("Address",))

        rows = source.load_all_addresses()

        assert rows[get_addr_key("C", 1)].comment == "Main motor"
        assert source.fields == {"comment"}
        with pytest.raises(ValueError, match="missing required column.*Nickname"):
            CsvDataSource(str(path)).load_all_addresses()

    @pytest.mark.parametrize(
        ("written", "retentive"),
        [("Yes", True), ("no", False), ("1", True), ("0", False), ("TRUE", True), ("False", False)],
    )
    def test_retentive_spellings(self, tmp_path, written, retentive):
        path = _write(tmp_path / "names.csv", f'{HEADER}\nDS3,INT,"Speed",100,{written},""\n')
        source = CsvDataSource(str(path))
        rows = source.load_all_addresses()

        assert rows[get_addr_key("DS", 3)].retentive is retentive
        source.write_rows(list(rows.values()))
        assert f",{'Yes' if retentive else 'No'}," in path.read_text(encoding="utf-8")


class TestCsvModeStore:
    def test_a_file_not_understood_never_loads_as_an_empty_project(self, tmp_path):
        path = _write(tmp_path / "names.csv", "Name,Value\nStart,1\n")
        before = path.read_bytes()

        with pytest.raises(ValueError):
            AddressStore(CsvDataSource(str(path))).load_initial_data()

        assert path.read_bytes() == before

    def test_save_refuses_to_overwrite_a_file_a_reload_could_not_read(self, tmp_path):
        path = _write(tmp_path / "names.csv", f'{HEADER}\nX001,BIT,"Start",0,No,""\n')
        store = AddressStore(CsvDataSource(str(path)))
        store.load_initial_data()
        with store.edit_session("Rename") as session:
            session.set_field(get_addr_key("X", 2), "nickname", "Stop")

        _write(path, "Address;Nickname\nX001;Start;\nX003;Jog\n")
        before = path.read_bytes()
        assert store._on_database_update() is False
        assert store.base_state[get_addr_key("X", 1)].nickname == "Start"

        with pytest.raises(ValueError, match="names.csv"):
            store.save_all_changes()
        assert path.read_bytes() == before
        assert store.is_dirty(get_addr_key("X", 2))

        # Once the file reads again, Save goes ahead.
        _write(path, f'{HEADER}\nX001,BIT,"Start",0,No,""\n')
        assert store._on_database_update() is True
        store.save_all_changes()
        assert '"Stop"' in path.read_text(encoding="utf-8")

    def test_save_reports_the_edited_rows_not_every_row_in_the_file(self, tmp_path):
        path = _write(
            tmp_path / "names.csv",
            f'{HEADER}\nX001,BIT,"Start",0,No,""\nX002,BIT,"Stop",0,No,""\nX003,BIT,"Jog",0,No,""\n',
        )
        store = AddressStore(CsvDataSource(str(path)))
        store.load_initial_data()
        key = get_addr_key("X", 2)
        with store.edit_session("Rename") as session:
            session.set_field(key, "nickname", "Halt")

        assert store.save_all_changes() == {key}
        assert '"Halt"' in path.read_text(encoding="utf-8")

    def test_a_save_that_cannot_write_the_file_fails_and_keeps_the_edits(self, tmp_path):
        """Save must not report success when Excel holds the file open."""
        path = _write(tmp_path / "names.csv", f'{HEADER}\nX001,BIT,"Start",0,No,""\n')
        store = AddressStore(CsvDataSource(str(path)))
        store.load_initial_data()
        key = get_addr_key("X", 2)
        with store.edit_session("Rename") as session:
            session.set_field(key, "nickname", "Stop")
        path.unlink()
        path.mkdir()  # Opening the path to write now fails.

        with pytest.raises(OSError):
            store.save_all_changes()

        assert store.is_dirty(key)
        assert store.visible_state[key].nickname == "Stop"
        assert store.base_state[key].nickname == ""

    def test_a_text_carriage_return_is_an_error_until_the_user_clears_it(self, tmp_path):
        """CLICK exports a Text initial value of a carriage return as a bare CR in the cell.

        ``format_csv`` refuses that value. The row shows an error, and Save refuses before
        ``format_csv`` runs. Once the user clears the value, Save writes the file. SC_.mdb mode
        does the same (``tests/test_address_store.py``).
        """
        path = tmp_path / "names.csv"
        path.write_bytes(
            f"{HEADER}\r\n".encode()
            + b'X001,BIT,"Start",0,No,""\r\n'
            + b'TXT1,TEXT,"Msg",\r,No,""\r\n'
        )
        store = AddressStore(CsvDataSource(str(path)))
        store.load_initial_data()
        txt1, x2 = get_addr_key("TXT", 1), get_addr_key("X", 2)

        row = store.visible_state[txt1]
        assert row.initial_value == "\r"
        assert not row.initial_value_valid
        assert row.initial_value_error == CARRIAGE_RETURN_ERROR
        assert row.has_reportable_error

        with store.edit_session("Rename") as session:
            session.set_field(x2, "nickname", "Stop")
        before = path.read_bytes()
        with pytest.raises(RuntimeError, match="validation errors"):
            store.save_all_changes()
        assert path.read_bytes() == before

        with store.edit_session("Clear") as session:
            session.set_field(txt1, "initial_value", "")
        assert not store.visible_state[txt1].has_reportable_error
        store.save_all_changes()

        assert (
            path.read_bytes()
            == (
                f"{HEADER}\r\n"
                'X001,BIT,"Start",0,No,""\r\n'
                'X002,BIT,"Stop",0,No,""\r\n'
                'TXT1,TEXT,"Msg",,No,""\r\n'
            ).encode()
        )

    def test_a_text_value_with_a_warning_is_saved(self, tmp_path):
        """A CLICK PLC starts a TXT whose initial value is ``€`` with the byte ACh.

        The row shows pyclickplc's warning for it. A warning is not an error, so Save writes
        the value in cp1252.
        """
        path = tmp_path / "names.csv"
        path.write_bytes(f"{HEADER}\r\n".encode() + b'X001,BIT,"Start",0,No,""\r\n')
        store = AddressStore(CsvDataSource(str(path)))
        store.load_initial_data()
        txt1 = get_addr_key("TXT", 1)

        with store.edit_session("Euro") as session:
            session.set_field(txt1, "retentive", False)
            session.set_field(txt1, "initial_value", "€")
        row = store.visible_state[txt1]
        assert "ACh" in row.initial_value_warning
        assert not row.has_reportable_error
        store.save_all_changes()

        assert path.read_bytes() == (
            f'{HEADER}\r\nX001,BIT,"Start",0,No,""\r\nTXT1,TEXT,"",€,No,""\r\n'.encode("cp1252")
        )
        assert not store.is_dirty(txt1)

    def test_a_save_writes_the_file_in_cp1252(self, tmp_path):
        path = tmp_path / "names.csv"
        rows = [AddressRow("C", 1, nickname="Café", comment="5°")]

        CsvDataSource(str(path)).write_rows(rows)

        assert path.read_bytes() == (f'{HEADER}\r\nC1,BIT,"Café",0,No,"5°"\r\n'.encode("cp1252"))

    def test_a_cp1252_file_is_loaded_and_saved_again_as_it_was(self, tmp_path):
        path = _write(
            tmp_path / "names.csv", f'{HEADER}\nC1,BIT,"Café",0,No,""\n', encoding="cp1252"
        )
        before = path.read_bytes()
        source = CsvDataSource(str(path))

        rows = source.load_all_addresses()
        source.write_rows(list(rows.values()))

        assert [row.nickname for row in rows.values()] == ["Café"]
        assert path.read_bytes() == before

    def test_a_byte_that_pythons_cp1252_lacks_is_loaded_and_saved_again(self, tmp_path):
        """CLICK 4.00 was observed to hold U+0081 in a nickname and to export it as 0x81.

        Python's cp1252 codec has no character for that byte. pyclickplc 0.11.2 refused the
        file, and ClickNick called the nickname one that CLICK cannot hold.
        """
        path = tmp_path / "names.csv"
        path.write_bytes(f'{HEADER}\r\nC1,BIT,"Pump\x81A",0,No,""\r\n'.encode("latin-1"))
        before = path.read_bytes()
        source = CsvDataSource(str(path))

        rows = source.load_all_addresses()
        source.write_rows(list(rows.values()))

        assert [row.nickname for row in rows.values()] == ["Pump\x81A"]
        assert cp1252_error("Pump\x81A") == ""
        assert path.read_bytes() == before

    @pytest.mark.parametrize("field", ["nickname", "comment", "initial_value"])
    def test_a_character_cp1252_lacks_is_refused_and_the_file_stays_as_it_was(
        self, tmp_path, field
    ):
        path = _write(tmp_path / "names.csv", f'{HEADER}\nX001,BIT,"Start",0,No,""\n')
        before = path.read_bytes()
        # cp1252 has no arrow.
        rows = [AddressRow("C", 1, nickname="Motor"), AddressRow("C", 2, **{field: "a→b"})]

        with pytest.raises(ValueError, match="C2"):
            CsvDataSource(str(path)).write_rows(rows)

        assert path.read_bytes() == before

    def test_a_character_cp1252_lacks_creates_no_file(self, tmp_path):
        path = tmp_path / "names.csv"

        with pytest.raises(ValueError, match="C1"):
            CsvDataSource(str(path)).write_rows([AddressRow("C", 1, nickname="→")])

        assert not path.exists()

    def test_a_save_writes_a_shorter_file_whole(self, tmp_path):
        path = _write(tmp_path / "names.csv", f"{HEADER}\n" + 'C1,BIT,"Long name",0,No,""\n' * 9)

        CsvDataSource(str(path)).write_rows([AddressRow("C", 1, nickname="M")])

        assert path.read_bytes() == f'{HEADER}\r\nC1,BIT,"M",0,No,""\r\n'.encode()

    def test_a_file_another_program_is_reading_is_saved(self, tmp_path):
        """Save must not fail when the Explorer preview pane or an antivirus holds the file open."""
        path = _write(tmp_path / "names.csv", f'{HEADER}\nX001,BIT,"Start",0,No,""\n')

        with open(path, "rb"):
            CsvDataSource(str(path)).write_rows([AddressRow("C", 1, nickname="Motor")])

        assert '"Motor"' in path.read_text(encoding="utf-8")
        assert [p.name for p in tmp_path.iterdir()] == ["names.csv"]

    @pytest.mark.skipif(os.name != "nt", reason="Windows file locks")
    def test_a_file_excel_locks_fails_naming_the_csv(self, tmp_path):
        path = _write(tmp_path / "names.csv", f'{HEADER}\nX001,BIT,"Start",0,No,""\n')
        before = path.read_bytes()
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = ctypes.c_void_p
        generic_read, no_sharing, open_existing = 0x80000000, 0, 3
        handle = kernel32.CreateFileW(
            str(path), generic_read, no_sharing, None, open_existing, 0, None
        )
        assert handle not in (None, ctypes.c_void_p(-1).value)
        try:
            with pytest.raises(PermissionError, match=r"^names\.csv is open in another program"):
                CsvDataSource(str(path)).write_rows([AddressRow("C", 1, nickname="Motor")])
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))

        assert path.read_bytes() == before
        assert [p.name for p in tmp_path.iterdir()] == ["names.csv"]

    def test_a_folder_at_the_path_says_so(self, tmp_path):
        folder = tmp_path / "names.csv"
        folder.mkdir()

        with pytest.raises(OSError, match=r"^Could not save names\.csv, because it is a folder\."):
            CsvDataSource(str(folder)).write_rows([AddressRow("C", 1, nickname="Motor")])

        assert folder.is_dir()
        assert list(folder.iterdir()) == []

    def test_a_read_only_file_says_so(self, tmp_path):
        path = _write(tmp_path / "names.csv", f'{HEADER}\nX001,BIT,"Start",0,No,""\n')
        before = path.read_bytes()
        path.chmod(stat.S_IREAD)
        try:
            with pytest.raises(
                PermissionError,
                match=(
                    r"^Could not save names\.csv, because the file is read-only\. Clear its "
                    r"Read-only attribute and save again\.$"
                ),
            ):
                CsvDataSource(str(path)).write_rows([AddressRow("C", 1, nickname="Motor")])
        finally:
            path.chmod(stat.S_IREAD | stat.S_IWRITE)

        assert path.read_bytes() == before

    @pytest.mark.skipif(os.name != "nt", reason="Windows file attributes")
    def test_a_new_file_is_neither_hidden_nor_system(self, tmp_path):
        path = tmp_path / "export.csv"

        CsvDataSource(str(path)).write_rows([AddressRow("C", 1, nickname="Motor")])

        hidden_or_system = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
        assert not os.stat(path).st_file_attributes & hidden_or_system

    @pytest.mark.skipif(os.name != "nt", reason="Windows file attributes")
    def test_a_hidden_file_saves_and_stays_hidden(self, tmp_path):
        path = _write(tmp_path / "names.csv", f'{HEADER}\nX001,BIT,"Start",0,No,""\n')
        ctypes.windll.kernel32.SetFileAttributesW(str(path), stat.FILE_ATTRIBUTE_HIDDEN)

        CsvDataSource(str(path)).write_rows([AddressRow("C", 1, nickname="Motor")])

        assert '"Motor"' in path.read_text(encoding="utf-8")
        assert os.stat(path).st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN


class TestFieldValues:
    @pytest.mark.parametrize(
        ("value", "written"), [(" ", '" "'), (",", '","'), ("A", "A"), ('"', '""""')]
    )
    def test_a_txt_initial_value_is_quoted_when_clicks_import_would_change_it(
        self, tmp_path, value, written
    ):
        """CLICK imports a space without quotes as empty.

        It splits the row at a comma or a quote that has no quotes around it.
        """
        path = tmp_path / "txt.csv"
        CsvDataSource(str(path)).write_rows(
            [AddressRow("TXT", 5, nickname="Sep", data_type=6, initial_value=value)]
        )

        assert path.read_text(encoding="utf-8").splitlines()[1] == (
            f'TXT5,TEXT,"Sep",{written},No,""'
        )

    @pytest.mark.parametrize("value", ["\t", " a", "a "])
    def test_a_txt_value_with_a_tab_or_edge_space_is_quoted(self, tmp_path, value):
        """CLICK's import drops a space or tab at either end of a Text value without quotes.

        A quoted value keeps it. pyclickplc's writer quotes these values from 0.8.0 on. The last
        two values are longer than the one character that a Text address holds.
        """
        path = tmp_path / "txt.csv"
        CsvDataSource(str(path)).write_rows(
            [AddressRow("TXT", 5, nickname="Sep", data_type=6, initial_value=value)]
        )

        line = path.read_bytes().decode("utf-8").split("\r\n")[1]
        assert line == f'TXT5,TEXT,"Sep","{value}",No,""'

    @pytest.mark.parametrize("value", ['"', ",", " ", " a", "\t", 'a"b,c'])
    def test_a_txt_initial_value_round_trips(self, tmp_path, value):
        path = tmp_path / "txt.csv"
        rows = [
            AddressRow("TXT", 5, nickname="Sep", data_type=6, initial_value=value),
            AddressRow("TXT", 6, nickname="Next", data_type=6, comment="No"),
        ]
        CsvDataSource(str(path)).write_rows(rows)

        loaded = CsvDataSource(str(path)).load_all_addresses()

        assert loaded[get_addr_key("TXT", 5)].initial_value == value
        assert loaded[get_addr_key("TXT", 5)].comment == ""
        assert loaded[get_addr_key("TXT", 6)].comment == "No"

    def test_nickname_and_comment_are_read_as_written(self, tmp_path):
        """Read the nickname and comment exactly as written.

        CLICK's database keeps them verbatim, and so does the CSV.
        """
        path = tmp_path / "space.csv"
        comment = "  lead and trail  \r\nsecond line"
        CsvDataSource(str(path)).write_rows(
            [AddressRow("C", 1, nickname=" Motor ", comment=comment)]
        )

        row = CsvDataSource(str(path)).load_all_addresses()[get_addr_key("C", 1)]

        assert row.comment == comment
        assert row.nickname == " Motor "

    def test_lines_end_with_crlf(self, tmp_path):
        path = tmp_path / "out.csv"
        CsvDataSource(str(path)).write_rows([AddressRow("C", 1, nickname="Motor")])

        assert path.read_bytes() == (f'{HEADER}\r\nC1,BIT,"Motor",0,No,""\r\n').encode()


# The first two lines of a nickname export from CLICK 4.00, in which X001's nickname is e-acute.
# The bytes are CLICK's: cp1252, no byte order mark, lines that end in CRLF.
CLICK_EXPORT_E_ACUTE = (
    b"Address,Data Type,Nickname,Initial Value,Retentive,Address Comment\r\n"
    b'X001,BIT,"\xe9",0,No,""\r\n'
)


class TestClickExportWithANonAsciiNickname:
    def test_the_export_loads_through_the_store(self, tmp_path):
        path = tmp_path / "NewProject7.csv"
        path.write_bytes(CLICK_EXPORT_E_ACUTE)
        store = AddressStore(CsvDataSource(str(path)))

        store.load_initial_data()

        assert store.visible_state[get_addr_key("X", 1)].nickname == "\u00e9"

    def test_export_to_csv_writes_the_same_bytes(self, tmp_path):
        path = tmp_path / "export.csv"

        CsvDataSource(str(path)).write_rows([AddressRow("X", 1, nickname="\u00e9")])

        assert path.read_bytes() == CLICK_EXPORT_E_ACUTE
