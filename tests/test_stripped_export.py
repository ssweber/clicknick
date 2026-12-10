"""Test Help > Export Stripped Project: the copy holds no name and no comment."""

from __future__ import annotations

import tkinter as tk
import tkinter.font
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pyrung.click
import pytest
from laddercodec import (
    Call,
    Coil,
    CompareContact,
    Contact,
    Copy,
    Email,
    End,
    Fill,
    ForLoop,
    Home,
    LegacyEncodingWarning,
    ModbusAddress,
    ModbusTcpTarget,
    Next,
    PositionMove,
    Program,
    RawInstruction,
    Return,
    Rung,
    Search,
    Send,
    Undecoded,
    UndecodedCommentWarning,
    UndecodedRungWarning,
    UnknownCondition,
    UnknownInstruction,
    VelocityMove,
    marker_rung,
    read_bundle,
)
from laddercodec.operands.unchecked import unchecked
from pyclickplc import read_csv as read_nicknames
from pyclickplc.addresses import get_addr_key
from pyclickplc.banks import DataType

from clicknick.app import ClickNickApp
from clicknick.connection_session import ClickConnection, ConnectionSession
from clicknick.ladder import program
from clicknick.ladder.program import MissingRung
from clicknick.models.address_row import AddressRow
from clicknick.services import analysis_service, stripped_export
from clicknick.services.stripped_export import StrippedExport, export_stripped_project
from clicknick.widgets.long_message import LongMessageWindow, fits_message_box

REMOVED = "The rung could not be decoded."
# One unique word for each private place
NICKNAME = "Zqnickname"
COMMENT = "Zqaddresscomment"
BLOCK = "Zqblocktag"
RUNG_COMMENT = "Zqrungcomment"
PLC_NAME = "Zqplcname"
PROJECT_NAME = "Zqprojectname"
SUB_A = "Zqsubalpha"
SUB_B = "Zqsubbeta"
BAD_COMMENT = "Zqbadcomment"
REASON = "Zqreason"
LOOP_COMMENT = "Zqloopcomment"
PARTLY = "Zqpartly"
ODD_CLASS = "Zqclassname"
TXT_VALUE = "Zqtxtvalue"
COPIED = "Zqcopytext"
# A Fill holds one character, so its word is a rare one
FILLED = "\u00fe"
SEARCHED = "Zqsearchtext"
COMPARED = "Zqcomparetext"
SUBJECT = "Zqsubject"
BODY = "Zqbody"
IP = "203.0.113.77"
TARGET = "Zqtarget"
PRIVATE = [
    NICKNAME,
    COMMENT,
    BLOCK,
    RUNG_COMMENT,
    PLC_NAME,
    PROJECT_NAME,
    SUB_A,
    SUB_B,
    BAD_COMMENT,
    REASON,
    LOOP_COMMENT,
    PARTLY,
    ODD_CLASS,
    TXT_VALUE,
    COPIED,
    FILLED,
    SEARCHED,
    COMPARED,
    SUBJECT,
    BODY,
    IP,
    TARGET,
]


def _rung(af, first=None, comment: str | None = None) -> Rung:
    conditions: list = ["-"] * 31
    if first is not None:
        conditions[0] = first
    return Rung(conditions=[conditions], instructions=[af], comment=comment)


def _marker(index: int, stop, *, to_the_end: bool = False) -> Rung:
    marker = Undecoded(f"bad text {REASON}", rung=index, stop=stop, to_the_end=to_the_end)
    return marker_rung(marker, BAD_COMMENT)


def _unknown() -> UnknownCondition:
    return UnknownCondition(raw=ODD_CLASS.encode())


def _target(ip: str) -> ModbusTcpTarget:
    return ModbusTcpTarget(name=TARGET, ip=ip, port=502, device_id=7)


def _programs() -> dict[int, Program]:
    main = [
        _rung(Coil("C1"), Contact("X001"), RUNG_COMMENT),
        _rung(Call(SUB_A), comment=f"Runs {SUB_A}"),
        # CLICK ignores the case of A-Z in a subroutine name
        _rung(Call(SUB_B.upper())),
        _rung(ForLoop("3")),
        _rung(Coil("C2"), _unknown(), LOOP_COMMENT),
        _rung(Next()),
        _rung(Copy(f'"{COPIED}"', "TXT1")),
        # No CSV cell holds this compare, and laddercodec's reason is about it
        _rung(Coil("C3"), CompareContact("==", f'"{REASON}"=="B"', '"C"'), BAD_COMMENT),
        _rung(Coil("C4")),
        _rung(Coil("C5"), _unknown(), BAD_COMMENT),
        _rung(Coil("C6"), comment=f"UNDECODED comment: {PARTLY}"),
        _rung(Fill(f'"{FILLED}"', "TXT1", "TXT9")),
        _rung(Search("TXT1", "TXT99", f'"{SEARCHED}"', "DS1", "C1", "==")),
        _rung(Coil("C9"), CompareContact("==", "TXT1", f'"{COMPARED}"')),
        _rung(Coil("C9"), CompareContact("==", f'"{COMPARED}"', "TXT1")),
        _rung(
            Email(
                tag_6235=f'"{SUBJECT}"',
                tag_6236=f'"{SUBJECT}"',
                tag_6217=f'"{BODY}"',
                tag_622a=f'"{BODY}"',
            )
        ),
        _rung(Send(_target(IP), ModbusAddress("400001"), "DS1", 1, "C1", "C2", "C3", "DS9")),
    ]
    return {
        1: Program("Main Program", 1, main),
        2: Program(SUB_A, 2, [_rung(Call(SUB_B)), _marker(1, "return"), _rung(Coil("C7"))]),
        3: Program(SUB_B, 3, [_rung(Coil("C8"), comment=RUNG_COMMENT)]),
    }


def _rows() -> dict[int, AddressRow]:
    rows = [
        AddressRow("C", 1, NICKNAME, COMMENT, used=True),
        AddressRow("DS", 1, f"{NICKNAME}2", f"<{BLOCK}>", "42", False, True, DataType.INT),
        AddressRow("DS", 2, "", f"</{BLOCK}>", "7", True, True, DataType.INT),
        AddressRow("C", 2, "", "", "1", True),
        AddressRow("TXT", 1, f"{NICKNAME}3", "", "Q", False, True, DataType.TXT),
        AddressRow("TXT", 2, f"{NICKNAME}5", "", "", False, True, DataType.TXT),
        AddressRow("TXT", 3, "", "", TXT_VALUE, True, True, DataType.TXT),
        AddressRow("SC", 1, f"_{NICKNAME}4"),
    ]
    return {row.addr_key: row for row in rows}


class _Source(SimpleNamespace):
    """A made-up CLICK temp folder, with its programs and nickname rows."""

    folder: Path
    programs: dict[int, Program]
    rows: dict[int, AddressRow]
    warned: list[Warning]

    def export(self, destination: Path) -> StrippedExport:
        return export_stripped_project(
            self.folder, self.folder / "SC_.mdb", destination, keep_out=[self.folder]
        )

    def use_main(self, *rungs: Rung) -> None:
        self.programs[1] = Program("Main Program", 1, list(rungs))


@pytest.fixture
def source(tmp_path: Path, monkeypatch) -> _Source:
    folder = tmp_path / f"CLICK {PROJECT_NAME}"
    folder.mkdir()
    programs = _programs()
    for number in programs:
        (folder / f"Scr{number}.tmp").write_bytes(str(number).encode())
    (folder / "SC_.mdb").write_bytes(b"")
    (folder / "Project.ini").write_text(
        f"[SystemConfig]\nItem1=192\nPLCName={PLC_NAME}\n[CPUBuild]\nAD1=DF1,10,0\n",
        encoding="utf-8",
    )
    found = _Source(folder=folder, programs=programs, rows=_rows(), warned=[])

    def decode(data: bytes) -> Program:
        for warning in found.warned:
            if getattr(warning, "program", None) == found.programs[int(data)].name:
                warnings.warn(warning, stacklevel=1)
        return found.programs[int(data)]

    monkeypatch.setattr("clicknick.ladder.program.decode_program", decode)
    monkeypatch.setattr(analysis_service, "_read_nickname_rows", lambda _db: found.rows)
    return found


def _notice(result: StrippedExport) -> str:
    return f"{result.headline()}\n{result.details()}"


def _leaks(folder: Path, words: list[str]) -> list[str]:
    """Return each (word, path) of *words* found in a path or in a file's bytes, in any case."""
    found = []
    for path in [folder, *folder.rglob("*")]:
        name = str(path.relative_to(folder.parent)).casefold()
        raw = path.read_bytes().lower() if path.is_file() else b""
        for word in words:
            low = word.lower()
            codes = [low.encode(code) for code in ("utf-8", "utf-16-le", "cp1252")]
            # A raw(...) token holds bytes as hexadecimal digits. The two digits of one
            # character are in many files.
            digits = [word.encode(code).hex().encode() for code in ("cp1252", "utf-16-le")]
            if len(word) == 1:
                digits = []
            if low in name or any(code in raw for code in codes + digits):
                found.append(f"{word}: {path}")
    return found


def _tree(folder: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(folder)): path.read_bytes() if path.is_file() else b""
        for path in folder.rglob("*")
    }


def test_no_private_word_is_in_any_path_or_file(source: _Source, tmp_path: Path) -> None:
    source.warned = [
        UndecodedRungWarning(_programs()[2].rungs[1].instructions[0], SUB_A),
        UndecodedCommentWarning(10, PARTLY, "Main Program"),
    ]
    before = _tree(source.folder)
    # The parent folder of the copy may be named after the project
    parent = tmp_path / f"{PROJECT_NAME} share"
    parent.mkdir()

    result = source.export(parent / "stripped_project")

    copy = parent / "stripped_project"
    assert _leaks(copy, PRIVATE) == []
    assert _tree(source.folder) == before
    assert [path.name for path in parent.iterdir()] == ["stripped_project"]
    assert not (copy / "csv" / "unread_comments.json").exists()
    assert not (copy / "csv" / "legacy_encodings.json").exists()
    assert result.file_count == sum(path.is_file() for path in copy.rglob("*"))
    assert [(item.program, item.rung, item.private) for item in result.missing] == [
        ("Main Program", 5, False),
        ("Main Program", 8, False),
        ("Main Program", 10, False),
        (SUB_A, 2, False),
    ]


def test_the_search_for_private_words_finds_a_word(tmp_path: Path) -> None:
    (tmp_path / "Zqname.txt").write_text("a ZQWORD", encoding="utf-16-le")

    assert len(_leaks(tmp_path, ["zqname", "zqword", "zqnone"])) == 2


def test_the_copy_keeps_the_calls_the_rungs_and_the_numbers(
    source: _Source, tmp_path: Path
) -> None:
    source.export(tmp_path / "copy")

    project = read_bundle(tmp_path / "copy" / "csv")
    main = project.main.rungs
    assert len(main) == 17
    assert main[1].instructions == (Call("Sub1"),)
    assert main[2].instructions == (Call("Sub2"),)
    assert [sub.name for sub in project.subroutines] == ["Sub1", "Sub2"]
    assert project.subroutines[0].rungs[0].instructions == (Call("Sub2"),)
    assert project.subroutines[0].rungs[1].instructions == (Undecoded(REMOVED, 1, stop="return"),)
    assert main[7].instructions == (Undecoded(REMOVED, 7),)
    assert main[9].instructions == (Undecoded(REMOVED, 9),)
    # Numbers, addresses and ports stay
    text = (tmp_path / "copy" / "csv" / "main.csv").read_text(encoding="utf-8")
    assert main[6].instructions[0] == Copy('"' + "x" * len(COPIED) + '"', "TXT1")
    assert "port=502" in text
    assert "400001" in text
    assert "0.0.0.0" in text
    assert main[16].instructions[0].target.name == "x"


def test_a_character_code_stays(source: _Source, tmp_path: Path) -> None:
    source.use_main(_rung(Copy("$41", "TXT1")))

    result = source.export(tmp_path / "copy")

    assert read_bundle(tmp_path / "copy" / "csv").main.rungs[0].instructions[0] == Copy(
        "$41", "TXT1"
    )
    assert "$hh character codes are unchanged" in _notice(result)


def test_every_marker_in_the_files_is_counted(source: _Source, tmp_path: Path) -> None:
    mixed = Rung(
        conditions=[[_unknown(), *["-"] * 30]],
        instructions=[RawInstruction("Call", Call(SUB_A).build_blob())],
        comment=None,
    )
    source.programs[1].rungs.extend([mixed, _rung(UnknownInstruction(raw=b"Zqraw"))])
    source.programs[3].rungs.extend([_rung(Home(), _unknown()), _marker(2, "return")])

    result = source.export(tmp_path / "copy")

    project = read_bundle(tmp_path / "copy" / "csv")
    names = {"Sub1": SUB_A, "Sub2": SUB_B}
    written = [
        (names.get(prog.name, "Main Program"), number)
        for prog in (project.main, *project.subroutines)
        for number, rung in enumerate(prog.rungs, start=1)
        if program.is_marker(rung)
    ]
    counted = [(item.program, item.rung) for item in result.missing]
    # Rung 5 of the main program is inside a For loop, where an empty rung stands
    assert sorted(counted) == sorted([*written, ("Main Program", 5)])
    assert len(written) == 7
    assert _leaks(tmp_path / "copy", [*PRIVATE, "Zqraw"]) == []


def test_rungs_in_an_older_form_are_listed(source: _Source, tmp_path: Path) -> None:
    source.warned = [
        LegacyEncodingWarning("Math", "H70000", "CLICK runs it as 4464.", 0, SUB_B),
        # This rung is missing from the copy
        LegacyEncodingWarning("Math", "H70000", "CLICK runs it as 4464.", 1, SUB_A),
    ]

    result = source.export(tmp_path / "copy")

    assert (
        "CLICK may run these rungs differently from how the copy reads:\n"
        f"  {SUB_B} rung 1, Math H70000: CLICK runs it as 4464.\n\n"
    ) in _notice(result)
    assert not StrippedExport(1, older=result.older).exact
    assert _leaks(tmp_path / "copy", PRIVATE) == []


def test_the_copy_keeps_startup_values_and_retentive(source: _Source, tmp_path: Path) -> None:
    source.export(tmp_path / "copy")

    for path in (
        tmp_path / "copy" / "nicknames.csv",
        tmp_path / "copy" / "csv" / "nicknames.csv",
    ):
        records = read_nicknames(path)
        assert {(record.nickname, record.comment) for record in records.values()} == {("", "")}
        kept = {key: (rec.initial_value, rec.retentive) for key, rec in records.items()}
        assert kept[get_addr_key("DS", 1)] == ("42", False)
        assert kept[get_addr_key("DS", 2)] == ("7", True)
        assert kept[get_addr_key("C", 2)][1] is True
        assert kept[get_addr_key("TXT", 1)][0] == "x"
        assert kept[get_addr_key("TXT", 2)][0] == ""
        assert kept[get_addr_key("TXT", 3)] == ("x" * len(TXT_VALUE), True)
        # An address with only a nickname has nothing left to write
        assert get_addr_key("SC", 1) not in records


@pytest.mark.parametrize(
    ("value", "data_type"),
    [
        ("", DataType.INT),
        ("-32768", DataType.INT),
        ("1.5", DataType.FLOAT),
        ("-1.17E-38", DataType.FLOAT),
        ("3.4e+38", DataType.FLOAT),
        ("FFFF", DataType.HEX),
    ],
)
def test_a_numeric_startup_value_stays(value: str, data_type: DataType) -> None:
    row = AddressRow("DF", 1, NICKNAME, initial_value=value, data_type=data_type)

    assert stripped_export._stripped_row(row).initial_value == value


def test_a_word_of_hexadecimal_digits_is_not_a_decimal_number() -> None:
    with pytest.raises(ValueError, match="DS1 is not a number"):
        stripped_export._stripped_row(
            AddressRow("DS", 1, initial_value="Face", data_type=DataType.INT)
        )


def test_text_in_the_startup_value_of_a_number_stops_the_export(
    source: _Source, tmp_path: Path
) -> None:
    row = AddressRow("DS", 9, initial_value=TXT_VALUE, data_type=DataType.INT)
    source.rows[row.addr_key] = row

    with pytest.raises(ValueError, match="initial value of DS9 is not a number"):
        source.export(tmp_path / "copy")

    assert not (tmp_path / "copy").exists()


def test_the_copy_runs(source: _Source, tmp_path: Path) -> None:
    from pyrung.click import ladder_to_pyrung

    copy = tmp_path / "copy"
    source.export(copy)

    assert len(list((copy / "src" / "plc" / "subroutines").glob("*.py"))) == 3
    namespace: dict = {}
    code = ladder_to_pyrung(copy / "csv", nickname_csv=copy / "nicknames.csv")
    exec(compile(code, "<copy>", "exec"), namespace)  # noqa: S102
    assert namespace["logic"].rungs
    for path in (copy / "src").rglob("*.py"):
        compile(path.read_text(encoding="utf-8"), str(path), "exec")


def test_a_marker_to_the_end_says_that_later_rungs_are_missing(
    source: _Source, tmp_path: Path
) -> None:
    source.use_main(_rung(Coil("C1")), _marker(1, "end", to_the_end=True))
    for number in (2, 3):
        (source.folder / f"Scr{number}.tmp").unlink()

    result = source.export(tmp_path / "copy")

    assert _leaks(tmp_path / "copy", PRIVATE) == []
    marker = read_bundle(tmp_path / "copy" / "csv").main.rungs[1].instructions[0]
    assert marker.to_the_end
    assert _notice(result).startswith(
        "At least 1 rung is missing from the copy.\nClickNick could not read or copy:\n"
        "  Main Program, rung: 2 and every rung after it\n"
    )


def test_a_rung_that_laddercodec_marks_as_it_writes_stops_the_export(
    source: _Source, tmp_path: Path, monkeypatch
) -> None:
    """laddercodec's own reason in such a marker can quote the project."""

    def write(_folder, _project, **_kwargs):
        warnings.warn(UndecodedRungWarning(Undecoded(REASON, 0)), stacklevel=1)

    monkeypatch.setattr("clicknick.ladder.program.write_bundle", write)

    with pytest.raises(ValueError, match="could not write one of the rungs"):
        source.export(tmp_path / "copy")


def test_a_marker_to_the_end_in_a_loop_says_that_later_rungs_are_missing(
    source: _Source, tmp_path: Path
) -> None:
    source.programs[2] = Program(
        SUB_A, 2, [_rung(ForLoop("3")), _rung(Coil("C1")), _marker(2, "return", to_the_end=True)]
    )

    notice = _notice(source.export(tmp_path / "copy"))

    assert notice.startswith("At least 4 rungs are missing")
    assert f"  {SUB_A}, rung: 3 and every rung after it\n" in notice


def test_a_warning_about_a_rung_that_is_not_there_counts_as_missing(
    source: _Source, tmp_path: Path
) -> None:
    source.use_main(_rung(Coil("C1")))
    source.programs[2] = Program(SUB_A, 2, [_rung(Coil("C2"))])
    source.warned = [
        UndecodedRungWarning(Undecoded(REASON, 8, to_the_end=True), "Main Program"),
        UndecodedRungWarning(Undecoded(REASON, 4), SUB_A),
    ]

    result = source.export(tmp_path / "copy")

    assert _notice(result).startswith(
        "At least 2 rungs are missing from the copy.\nClickNick could not read or copy:\n"
        "  Main Program, rung: 9 (nothing is in its place) and every rung after it\n"
        f"  {SUB_A}, rung: 5 (nothing is in its place)\n\n"
    )
    assert not result.exact
    assert _leaks(tmp_path / "copy", PRIVATE) == []


def test_a_warning_about_a_whole_program_says_that_the_copy_may_be_incomplete(
    source: _Source, tmp_path: Path, monkeypatch
) -> None:
    class OddWarning(UserWarning):
        program = SUB_B

    OddWarning.__module__ = "laddercodec.odd"
    source.warned = [OddWarning("lost something")]
    write_bundle = program.write_bundle

    def write(*args, **kwargs):
        write_bundle(*args, **kwargs)
        warnings.warn(OddWarning("lost more"), stacklevel=1)

    monkeypatch.setattr(program, "write_bundle", write)

    result = source.export(tmp_path / "copy")

    assert (
        "The copy may be incomplete:\n"
        f"  {SUB_B}: laddercodec warned about this rung: lost something.\n"
        "  laddercodec warned about this rung: lost more.\n\n"
    ) in _notice(result)


def test_a_hardware_problem_reaches_the_user(source: _Source, tmp_path: Path) -> None:
    (source.folder / "Project.ini").write_text("not an ini file", encoding="utf-8")

    result = source.export(tmp_path / "copy")

    assert "could not read the hardware configuration" in _notice(result)
    assert not result.exact


def test_a_changed_project_ini_stops_the_export(
    source: _Source, tmp_path: Path, monkeypatch
) -> None:
    generate = stripped_export._generate

    def change_meanwhile(*args):
        found = generate(*args)
        (source.folder / "Project.ini").write_text("[SystemConfig]\n", encoding="utf-8")
        return found

    monkeypatch.setattr(stripped_export, "_generate", change_meanwhile)

    with pytest.raises(RuntimeError, match="CLICK saved the project during the export"):
        source.export(tmp_path / "copy")


def test_no_warning_about_the_program_leaves_the_export(
    source: _Source, tmp_path: Path, monkeypatch
) -> None:
    source.warned = [LegacyEncodingWarning("Copy", "copy()", "odd", 0, SUB_A)]
    real = pyrung.click.ladder_to_pyrung_project

    def noisy(*args, **kwargs):
        warnings.warn(f"pyrung on {SUB_A}", stacklevel=1)
        return real(*args, **kwargs)

    monkeypatch.setattr(pyrung.click, "ladder_to_pyrung_project", noisy)
    with warnings.catch_warnings(record=True) as shown:
        warnings.simplefilter("always")
        source.export(tmp_path / "copy")

    assert shown == []


def test_a_call_to_a_missing_subroutine_names_it_as_click_does(
    source: _Source, tmp_path: Path
) -> None:
    source.use_main(_rung(Coil("C1")), _rung(Call("Zqgone")))

    with pytest.raises(ValueError) as caught:
        source.export(tmp_path / "copy")

    assert str(caught.value) == (
        "Rung 2 of Main Program calls the subroutine Zqgone, which is not in the project. In "
        "CLICK, add that subroutine or delete the Call, then save. Then export again."
    )


@pytest.mark.parametrize("called", [True, False])
def test_a_subroutine_may_call_a_missing_subroutine(
    source: _Source, tmp_path: Path, called: bool
) -> None:
    source.use_main(_rung(Call(SUB_A if called else SUB_B)))
    source.programs[2] = Program(SUB_A, 2, [_rung(Call("Zqgone"))])

    result = source.export(tmp_path / "copy")

    assert result.exact
    assert _leaks(tmp_path / "copy", [*PRIVATE, "Zqgone"]) == []
    sub = read_bundle(tmp_path / "copy" / "csv").subroutines[0]
    assert sub.rungs[0].instructions == (Call("Sub3"),)


def test_an_error_from_pyrung_names_no_temporary_folder(
    source: _Source, tmp_path: Path, monkeypatch
) -> None:
    def fail(csv_dir, **_kwargs):
        raise ValueError(f"no file in {csv_dir}")

    monkeypatch.setattr(pyrung.click, "ladder_to_pyrung_project", fail)

    with pytest.raises(ValueError) as caught:
        source.export(tmp_path / "copy")

    assert "-export-" not in str(caught.value)


def _refused() -> list[Rung]:
    with unchecked():
        target = Send(_target("Zqhost"), ModbusAddress("400001"), "DS1", 1, "C1", "C2", "C3", "DS9")
        return [
            _rung(Copy("DS1", "XYZ9")),
            _rung(Coil("C1"), CompareContact("==", "DS1", "QQ")),
            _rung(target),
        ]


@pytest.mark.parametrize(
    "rung",
    [
        _rung(RawInstruction("Call", Call(SUB_A).build_blob())),
        _rung(RawInstruction("Math", bytes(range(1, 12)))),
        _rung(Home()),
        _rung(PositionMove()),
        _rung(VelocityMove()),
        *_refused(),
        # The subject comes from an address, so laddercodec cannot tell what is text
        _rung(Email(tag_2237="1", tag_6235=SUBJECT)),
    ],
    ids=["raw call", "raw", "home", "position", "velocity", "copy", "compare", "send", "email"],
)
def test_a_rung_that_cannot_be_stripped_is_left_out(
    source: _Source, tmp_path: Path, capfd, rung: Rung
) -> None:
    source.use_main(_rung(Coil("C1")))
    source.programs[2] = Program(SUB_A, 2, [_rung(Coil("C1")), _marker(1, "return"), rung])

    result = source.export(tmp_path / "copy")

    assert _notice(result).startswith(
        "2 rungs are missing from the copy.\n"
        f"ClickNick could not read or copy:\n  {SUB_A}, rung: 2\n"
        f"May hold private text that ClickNick cannot find:\n  {SUB_A}, rung: 3\n"
        "An undecoded() marker stands in place of each one. If you run the copy, the rungs after "
        "a marker in the same program do not run.\n\n"
    )
    assert not result.exact
    sub = read_bundle(tmp_path / "copy" / "csv").subroutines[0]
    assert sub.rungs[0].instructions == (Coil("C1"),)
    marker = sub.rungs[2].instructions[0]
    assert (marker.rung, marker.stop) == (2, "return")
    assert marker.error.endswith("may hold project text.")
    assert _leaks(tmp_path / "copy", [*PRIVATE, "Zqhost", "XYZ9"]) == []
    assert sorted(path.name for path in (tmp_path / "copy" / "csv").iterdir()) == [
        "analog_inputs.json",
        "main.csv",
        "nicknames.csv",
        "subroutines",
    ]
    captured = capfd.readouterr()
    assert SUB_A not in captured.out + captured.err


def _raw(af, class_name: str) -> RawInstruction:
    """Return *af* as a RawInstruction. *class_name* is the class name in the blob of *af*."""
    return RawInstruction(class_name, af.build_blob())


def _if_odd(af) -> Rung:
    """Return a rung with *af* and a condition that cannot be stripped."""
    with unchecked():
        return _rung(af, CompareContact("==", "DS1", REASON))


LOOP = [_rung(Coil("C1")), _rung(ForLoop("3")), _rung(Coil("C2")), _rung(Next())]
END = [_rung(Coil("C9"))]


@pytest.mark.parametrize("kind", ["main", "subroutine"])
@pytest.mark.parametrize(
    ("rungs", "missing", "empty"),
    [
        ([LOOP[0], LOOP[1], _rung(Home()), LOOP[3], *END], [3], [3]),
        ([LOOP[0], _if_odd(ForLoop("3")), LOOP[2], LOOP[3], *END], [2], []),
        ([LOOP[0], _rung(_raw(ForLoop("3"), "For")), LOOP[2], LOOP[3], *END], [2], []),
        ([*LOOP[:3], _rung(_raw(Next(), "Next")), *END], [4], [4]),
        # The loop goes on past the lost next(), so the later rung is in it too
        ([*LOOP[:3], _rung(_raw(Next(), "Next")), _rung(Home()), *END], [4, 5], [4, 5]),
        (
            [*LOOP[:3], _rung(_raw(Next(), "Next")), _rung(Coil("C5"), _unknown()), *END],
            [4, 5],
            [4, 5],
        ),
        (
            [LOOP[0], _if_odd(ForLoop("3")), _rung(Home()), _rung(_raw(Next(), "Next")), *END],
            [2, 3, 4],
            [],
        ),
        ([LOOP[0], _if_odd(Call(SUB_B)), *END], [2], []),
        ([LOOP[0], _if_odd(End()), *END], [2], []),
        ([LOOP[0], _if_odd(Return()), *END], [2], []),
        ([LOOP[0], *END, _rung(Home())], [3], []),
        ([_rung(Home())], [1], []),
    ],
    ids=[
        "in a loop",
        "for",
        "raw for",
        "next",
        "next, then refused",
        "next, then unreadable",
        "whole loop",
        "call",
        "end",
        "return",
        "last",
        "only",
    ],
)
def test_a_rung_is_left_out_wherever_it_is(
    source: _Source, tmp_path: Path, kind: str, rungs: list[Rung], missing, empty
) -> None:
    """The copy imports, and an empty rung stands where pyrung takes no marker."""
    from pyrung.click import ladder_to_pyrung

    name = "Main Program" if kind == "main" else SUB_A
    if kind == "main":
        source.use_main(*rungs)
        source.programs[2] = Program(SUB_A, 2, [_rung(Coil("C1"))])
    else:
        source.use_main(_rung(Call(SUB_A)))
        source.programs[2] = Program(SUB_A, 2, rungs)

    result = source.export(tmp_path / "copy")

    assert [(item.program, item.rung) for item in result.missing] == [(name, n) for n in missing]
    csv = tmp_path / "copy" / "csv"
    project = read_bundle(csv)
    copied = project.main if kind == "main" else project.subroutines[0]
    assert len(copied.rungs) == len(rungs)
    markers = [n for n, rung in enumerate(copied.rungs, 1) if program.is_marker(rung)]
    assert markers == [n for n in missing if n not in empty]
    for number in empty:
        assert program.is_empty_rung(copied.rungs[number - 1])
    assert _leaks(tmp_path / "copy", PRIVATE) == []
    code = ladder_to_pyrung(csv, nickname_csv=tmp_path / "copy" / "nicknames.csv")
    namespace: dict = {}
    exec(compile(code, "<copy>", "exec"), namespace)  # noqa: S102
    assert namespace["logic"].rungs


def test_a_lost_for_inside_a_loop_stops_the_export_and_is_named(
    source: _Source, tmp_path: Path
) -> None:
    """The Next of the lost For closes the outer loop, so pyrung refuses the last Next."""
    source.use_main(LOOP[1], _if_odd(ForLoop("2")), LOOP[2], LOOP[3], LOOP[3], *END)
    source.programs[2] = Program(SUB_A, 2, [_rung(Coil("C1"))])

    with pytest.raises(ValueError) as caught:
        source.export(tmp_path / "copy")

    message = str(caught.value)
    assert "rung 5: this next() has no for() above it" in message
    assert "left out of the copy:\n  Main Program, rung: 2\nIn CLICK, save" in message
    assert [path.name for path in tmp_path.iterdir()] == [source.folder.name]


@pytest.mark.parametrize("sub", [False, True])
def test_a_rung_that_the_csv_cannot_hold_stops_the_export(
    source: _Source, tmp_path: Path, monkeypatch, sub: bool
) -> None:
    """The message names the program, also when the trial write finds the rung."""
    source.use_main(_rung(Coil("C1")))
    source.programs[2] = Program(SUB_A, 2, [_rung(Coil("C1"))])
    bad = Rung(conditions=[["-"] * 30], instructions=[Coil("C1")], comment=None)
    # _rung_problems would make the rung a marker
    monkeypatch.setattr(program, "_rung_problems", lambda _rung, **_kwargs: [])
    if sub:
        source.programs[3] = Program(SUB_B, 3, [bad])
    else:
        source.use_main(bad)

    with pytest.raises(ValueError) as caught:
        source.export(tmp_path / "copy")

    message = str(caught.value)
    assert message.startswith(f"Subroutine '{SUB_B}'" if sub else "Main program")
    assert "delete the rung that it gives" in message
    assert [path.name for path in tmp_path.iterdir()] == [source.folder.name]


def test_a_rung_that_is_left_out_may_call_a_missing_subroutine(
    source: _Source, tmp_path: Path
) -> None:
    source.use_main(_if_odd(Call("Zqgone")))
    source.programs[2] = Program(SUB_A, 2, [_rung(Coil("C1"))])

    result = source.export(tmp_path / "copy")

    assert [(item.rung, item.private) for item in result.missing] == [(1, True)]
    assert _leaks(tmp_path / "copy", ["Zqgone"]) == []


def test_the_rungs_that_are_left_out_are_all_named_once(source: _Source, tmp_path: Path) -> None:
    source.use_main(
        *[rung for _ in range(12) for rung in (_rung(Home()), _rung(Coil("C1")))],
        *[_rung(Home())] * 3,
    )
    source.programs[2] = Program(SUB_A, 2, [_rung(Home())])
    source.programs[3] = Program(SUB_B, 3, [_rung(Home(), _unknown()), _rung(Home())])

    notice = _notice(source.export(tmp_path / "copy"))

    assert notice.startswith(
        "18 rungs are missing from the copy.\n"
        "ClickNick could not read or copy:\n"
        f"  {SUB_B}, rung: 1\n"
        "May hold private text that ClickNick cannot find:\n"
        "  Main Program, rungs: 1, 3, 5, 7, 9, 11, 13, 15, 17, 19, 21, 23, 25-27\n"
        f"  {SUB_A}, rung: 1\n"
        f"  {SUB_B}, rung: 2\n"
    )


def test_a_bad_subroutine_name_stops_the_export(source: _Source, tmp_path: Path) -> None:
    source.programs[2] = Program("Zq\x01name", 2, [_rung(Coil("C1"))])
    source.use_main(_rung(Coil("C1")))

    with pytest.raises(ValueError) as caught:
        source.export(tmp_path / "copy")

    message = str(caught.value)
    assert "name" in message.splitlines()[0]
    assert "change the subroutine name that the message gives" in message
    assert message.endswith("Then save in CLICK and export again.")
    assert [path.name for path in tmp_path.iterdir()] == [source.folder.name]


@pytest.mark.parametrize("existing", [False, True])
def test_a_failed_export_leaves_nothing_behind(
    source: _Source, tmp_path: Path, monkeypatch, existing: bool
) -> None:
    def fail(*_args, output_dir, **_kwargs):
        (output_dir / "run.py").write_text("half", encoding="utf-8")
        raise ValueError('Subroutine "Sub2", rung 1: no')

    monkeypatch.setattr("pyrung.click.ladder_to_pyrung_project", fail)
    copy = tmp_path / "copy"
    if existing:
        copy.mkdir()

    with pytest.raises(ValueError) as caught:
        source.export(copy)

    # The user knows the subroutine by its name in CLICK
    first = str(caught.value).split("\n\n")[0]
    assert first == f'Subroutine "Sub2", rung 1: no In the copy, Sub2 is {SUB_B}.'
    assert not copy.exists() or list(copy.iterdir()) == []
    assert copy.exists() is existing
    assert len(list(tmp_path.iterdir())) == 1 + existing


def test_an_empty_folder_comes_back_when_the_move_fails(
    source: _Source, tmp_path: Path, monkeypatch
) -> None:
    copy = tmp_path / "copy"
    copy.mkdir()

    def refuse(_path, _target):
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "replace", refuse)

    with pytest.raises(PermissionError):
        source.export(copy)

    assert list(copy.iterdir()) == []
    assert len(list(tmp_path.iterdir())) == 2


def test_the_export_refuses_a_folder_that_is_not_empty(source: _Source, tmp_path: Path) -> None:
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "keep.txt").write_text("keep", encoding="utf-8")

    with pytest.raises(FileExistsError, match="not empty"):
        source.export(copy)

    assert _tree(copy) == {"keep.txt": b"keep"}


def test_the_export_refuses_a_folder_of_the_open_project(source: _Source) -> None:
    before = _tree(source.folder)

    with pytest.raises(ValueError, match="belongs to the open project"):
        source.export(source.folder / "stripped_project")

    assert _tree(source.folder) == before


def test_a_save_in_click_during_the_export_stops_it(
    source: _Source, tmp_path: Path, monkeypatch
) -> None:
    generate = stripped_export._generate

    def save_meanwhile(*args):
        found = generate(*args)
        (source.folder / "Scr2.tmp").write_bytes(b"22")
        return found

    monkeypatch.setattr(stripped_export, "_generate", save_meanwhile)

    with pytest.raises(RuntimeError, match="CLICK saved the project during the export"):
        source.export(tmp_path / "copy")

    assert not (tmp_path / "copy").exists()


# -- The menu command ---------------------------------------------------------------------------


@pytest.fixture
def boxes(monkeypatch) -> SimpleNamespace:
    found = SimpleNamespace(
        showerror=MagicMock(),
        showinfo=MagicMock(),
        showwarning=MagicMock(),
        askdirectory=MagicMock(return_value="C:/tmp/out"),
    )
    for name in ("showerror", "showinfo", "showwarning"):
        monkeypatch.setattr(f"clicknick.app.messagebox.{name}", getattr(found, name))
    monkeypatch.setattr("clicknick.app.filedialog.askdirectory", found.askdirectory)
    return found


def _app(session) -> ClickNickApp:
    app = ClickNickApp.__new__(ClickNickApp)
    app._request_ui_refresh = MagicMock()
    app.root = MagicMock()
    app._update_status = MagicMock()
    app._session = session
    return app


def _session(result) -> SimpleNamespace:
    return SimpleNamespace(
        has_database=True, export_stripped_project=MagicMock(side_effect=[result])
    )


def test_the_command_exports_to_a_folder_with_a_neutral_name(boxes) -> None:
    session = _session(StrippedExport(5))

    _app(session)._export_stripped_project()

    session.export_stripped_project.assert_called_once_with(Path("C:/tmp/out/stripped_project"))
    (call,) = boxes.showinfo.call_args_list
    assert "Each IP address is 0.0.0.0." in call.args[1]
    boxes.showwarning.assert_not_called()


def test_the_command_warns_about_missing_rungs(boxes) -> None:
    missing = tuple(
        MissingRung("Main Program", 1, number, place="marker") for number in range(1, 13)
    )

    _app(_session(StrippedExport(5, missing)))._export_stripped_project()

    (call,) = boxes.showwarning.call_args_list
    assert "12 rungs are missing from the copy" in call.args[1]
    assert "  Main Program, rungs: 1-12\n" in call.args[1]


def _many(count: int) -> StrippedExport:
    return StrippedExport(
        5,
        tuple(
            MissingRung(f"Sub {idx}", idx, 1, place="marker", private=private)
            for private in (False, True)
            for idx in range(2, count + 2)
        ),
        ("Zq doubt",) * 20,
        ("Zq older",) * 20,
    )


@pytest.mark.parametrize("failed", [False, True])
def test_the_command_scrolls_a_long_result(boxes, monkeypatch, failed: bool) -> None:
    window = MagicMock()
    monkeypatch.setattr("clicknick.widgets.long_message.LongMessageWindow", window)
    result = ValueError("no\n" * 100) if failed else _many(100)

    _app(_session(result))._export_stripped_project()

    (call,) = window.call_args_list
    summary, details = call.args[2:]
    assert "stripped_project" in summary
    if failed:
        assert details == "no\n" * 100
    else:
        assert summary.endswith("200 rungs are missing from the copy.")
        assert details.count("Sub 101, rung: 1\n") == 2
    window.return_value.wait.assert_called_once_with()
    for box in (boxes.showerror, boxes.showinfo, boxes.showwarning):
        box.assert_not_called()


@pytest.mark.parametrize("font_pixels", [12, 24, 36])
@pytest.mark.parametrize("area", [(0, 0, 1024, 728), (0, 0, 1366, 728), (0, 0, 1920, 1040)])
def test_a_long_result_keeps_its_summary_and_button_on_the_screen(
    tk_root, area, font_pixels: int
) -> None:
    # Windows makes the fonts larger at a higher scaling: 24 pixels is 200%
    font = tkinter.font.nametofont("TkDefaultFont", tk_root)
    before = font.actual("size")
    font.configure(size=-font_pixels)
    result = _many(100)
    # A path with no spaces, as long as Windows allows
    summary = f"Exported to C:/{'p' * 250}.\n\n{result.headline()}"
    try:
        shown = LongMessageWindow(tk_root, "Export", summary, result.details(), area)
        window = shown.window
        window.update()
        assert window.winfo_width() <= area[2]
        assert window.winfo_height() <= area[3] * 8 // 10
        assert window.winfo_rooty() + window.winfo_height() <= area[3]
        # Tk cuts off a widget that it gives less than the widget asks for
        for widget in (shown.summary, shown.button):
            assert widget.winfo_height() >= widget.winfo_reqheight()
            assert widget.winfo_y() + widget.winfo_height() <= window.winfo_height()
        assert shown.summary.winfo_reqwidth() <= window.winfo_width()
        assert shown.text.winfo_height() > 20
        assert shown.text.yview() != (0.0, 1.0)
        assert shown.text.get("1.0", "end-1c") == result.details()
        window.destroy()
    finally:
        font.configure(size=before)


def test_a_long_result_fits_a_window_that_tk_limits(tk_root, monkeypatch) -> None:
    made = tk.Toplevel.__init__

    def limited(self, *args, **kwargs) -> None:
        made(self, *args, **kwargs)
        # About what Tk allows on one screen of 640x480
        self.maxsize(644, 461)

    monkeypatch.setattr(tk.Toplevel, "__init__", limited)
    # A path with no spaces, as long as Windows allows
    summary = f"Exported to C:/{'p' * 250}."
    font = tkinter.font.nametofont("TkDefaultFont", tk_root)
    before = font.actual("size")
    font.configure(size=-24)
    try:
        shown = LongMessageWindow(
            tk_root, "Export", summary, _many(100).details(), (0, 0, 1920, 1040)
        )
        shown.window.update()
        assert shown.window.winfo_width() <= 644
        assert shown.summary.winfo_reqwidth() <= shown.window.winfo_width()
        for widget in (shown.summary, shown.button):
            assert widget.winfo_height() >= widget.winfo_reqheight()
        shown.window.destroy()
    finally:
        font.configure(size=before)


def test_waiting_for_a_window_that_is_destroyed_first_returns(tk_root) -> None:
    shown = LongMessageWindow(tk_root, "Export", "Summary", "details", (0, 0, 1920, 1040))
    shown.window.destroy()

    shown.wait()


def test_a_minimised_parent_does_not_keep_the_window_from_taking_the_grab(tk_root) -> None:
    parent = tk.Toplevel(tk_root)
    try:
        parent.update()
        shown = LongMessageWindow(parent, "Export", "Summary", "details", (0, 0, 1920, 1040))
        parent.iconify()
        parent.update()
        seen: dict[str, str] = {}

        def close() -> None:
            seen["grab"] = str(shown.window.grab_current())
            shown.window.destroy()

        shown.window.after(200, close)
        shown.wait()

        assert seen["grab"] == str(shown.window)
    finally:
        parent.destroy()


def test_a_message_box_shows_only_a_short_text() -> None:
    assert fits_message_box("\n".join(["line"] * 18))
    assert not fits_message_box("\n".join(["line"] * 19))
    assert not fits_message_box("word " * 300)
    assert fits_message_box("w" * 1000)
    assert not fits_message_box("W" * 1000)
    assert not fits_message_box("\u4e2d" * 1000)


def test_a_subroutine_named_main_program_has_its_own_line(source: _Source, tmp_path: Path) -> None:
    source.use_main(_rung(Home()), _rung(Coil("C1")))
    source.programs[2] = Program("Main Program", 2, [_rung(Coil("C1")), _rung(Home())])
    # Both programs have the name in the warning, so the fixture gives it for both
    source.warned = [LegacyEncodingWarning("Math", "H70000", "odd.", 1, "Main Program")]

    result = source.export(tmp_path / "copy")

    lines = "  Main Program, rung: 1\n  Main Program (subroutine), rung: 2\n"
    assert lines in result.details()
    # The copy lacks rung 2 of the subroutine, and has rung 2 of the main program
    assert result.older == ("Main Program rung 2, Math H70000: odd.",)


def test_an_empty_rung_is_explained_without_a_marker(source: _Source, tmp_path: Path) -> None:
    source.use_main(*LOOP[:3], _rung(_raw(Next(), "Next")))
    source.programs[2] = Program(SUB_A, 2, [_rung(Coil("C1"))])

    details = source.export(tmp_path / "copy").details()

    assert "marker" not in details
    assert (
        "An empty rung stands in place of it. If it stands in place of a Next and the copy holds "
        "the For above it, that loop runs on to a later Next or to the end of the program. If the "
        "For is left out, the copy has no loop there."
    ) in details


def test_the_command_shows_why_an_export_failed(boxes) -> None:
    _app(_session(ValueError("no Call")))._export_stripped_project()

    (call,) = boxes.showerror.call_args_list
    assert call.args[1].endswith(".\n\nno Call")


def test_the_command_needs_the_database(boxes) -> None:
    _app(None)._export_stripped_project()

    assert boxes.showinfo.call_args.args[1] == (
        "There is no project to export.\n\nConnect to a CLICK window first."
    )
    boxes.askdirectory.assert_not_called()


def test_the_command_stops_if_the_project_changes_during_the_folder_dialog(boxes) -> None:
    session = _session(StrippedExport(5))
    app = _app(session)

    def switch(**_kwargs):
        app._session = _session(StrippedExport(5))
        return "C:/tmp/out"

    boxes.askdirectory.side_effect = switch

    app._export_stripped_project()

    session.export_stripped_project.assert_not_called()
    assert "nothing was exported" in boxes.showinfo.call_args.args[1]


def test_the_session_keeps_the_copy_out_of_click_and_the_workspace(
    tmp_path: Path, monkeypatch
) -> None:
    calls = []
    monkeypatch.setattr(
        stripped_export, "export_stripped_project", lambda *args, **kw: calls.append((args, kw))
    )
    db = tmp_path / "click" / "SC_.mdb"
    monkeypatch.setattr(
        "clicknick.utils.mdb_shared.find_click_database", lambda click_hwnd: str(db)
    )
    session = ConnectionSession(ClickConnection("1", 2, "Main.ckp"), has_database=True)
    session.pairing = SimpleNamespace(config=SimpleNamespace(workspace_path=tmp_path / "ws"))

    session.export_stripped_project(tmp_path / "copy")

    assert calls == [
        ((db.parent, db, tmp_path / "copy"), {"keep_out": [db.parent, session.workspace_dir]})
    ]
    assert session.workspace_dir is not None


def test_the_session_exports_nothing_without_the_database(tmp_path: Path) -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Main.ckp"))

    with pytest.raises(RuntimeError, match="has not loaded CLICK's database"):
        session.export_stripped_project(tmp_path / "copy")
