"""Test Help > Export Stripped Project: the copy holds no name and no comment."""

from __future__ import annotations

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
from clicknick.models.address_row import AddressRow
from clicknick.services import analysis_service, stripped_export
from clicknick.services.stripped_export import StrippedExport, export_stripped_project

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
    # CLICK does not store the name of a target, so it is not a private place
    return ModbusTcpTarget(name="target", ip=ip, port=502, device_id=7)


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
    assert [str(item) for item in result.missing] == [
        "rung 5 of Main Program",
        "rung 8 of Main Program",
        "rung 10 of Main Program",
        f"rung 2 of {SUB_A}",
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


def test_a_character_code_stays(source: _Source, tmp_path: Path) -> None:
    source.use_main(_rung(Copy("$41", "TXT1")))

    result = source.export(tmp_path / "copy")

    assert read_bundle(tmp_path / "copy" / "csv").main.rungs[0].instructions[0] == Copy(
        "$41", "TXT1"
    )
    assert "$hh character codes are unchanged" in result.notice()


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
    ) in result.notice()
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
    assert result.notice().startswith(
        "At least 1 rung is missing from the copy, because ClickNick cannot copy it from CLICK:\n"
        "  rung 2 of Main Program, and every rung after it\n"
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

    notice = source.export(tmp_path / "copy").notice()

    assert notice.startswith("At least 4 rungs are missing")
    assert f"  rung 3 of {SUB_A}, and every rung after it\n" in notice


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

    assert result.notice().startswith(
        "At least 2 rungs are missing from the copy, because ClickNick cannot copy them from "
        "CLICK:\n"
        "  rung 9 of Main Program, with nothing in its place, and every rung after it\n"
        f"  rung 5 of {SUB_A}, with nothing in its place\n\n"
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
    ) in result.notice()


def test_a_hardware_problem_reaches_the_user(source: _Source, tmp_path: Path) -> None:
    (source.folder / "Project.ini").write_text("not an ini file", encoding="utf-8")

    result = source.export(tmp_path / "copy")

    assert "could not read the hardware configuration" in result.notice()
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
        _rung(RawInstruction("Math", b"\x01\x02")),
        _rung(Home()),
        _rung(PositionMove()),
        _rung(VelocityMove()),
        *_refused(),
        # The subject comes from an address, so laddercodec cannot tell what is text
        _rung(Email(tag_2237="1", tag_6235=SUBJECT)),
    ],
    ids=["raw call", "raw", "home", "position", "velocity", "copy", "compare", "send", "email"],
)
def test_a_rung_that_cannot_be_stripped_stops_the_export(
    source: _Source, tmp_path: Path, capfd, rung: Rung
) -> None:
    source.programs[2] = Program(SUB_A, 2, [_rung(Coil("C1")), _marker(1, "return"), rung])

    with pytest.raises(ValueError) as caught:
        source.export(tmp_path / "copy")

    message = str(caught.value)
    assert SUB_A in message.splitlines()[0]
    assert "rung 3" in message.splitlines()[0]
    assert "delete the instruction that the message names, or correct its value" in message
    assert message.endswith("Then save in CLICK and export again.")
    assert [path.name for path in tmp_path.iterdir()] == [source.folder.name]
    captured = capfd.readouterr()
    assert SUB_A not in captured.out + captured.err


def test_a_rung_of_the_main_program_is_named(source: _Source, tmp_path: Path) -> None:
    source.use_main(_rung(Coil("C1")), _rung(Home()))

    with pytest.raises(ValueError, match="(?i)main program, rung 2"):
        source.export(tmp_path / "copy")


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
    assert str(caught.value) == f'Subroutine "Sub2", rung 1: no In the copy, Sub2 is {SUB_B}.'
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
    from clicknick.ladder.program import MissingRung

    missing = tuple(MissingRung("Main Program", number) for number in range(1, 13))

    _app(_session(StrippedExport(5, missing)))._export_stripped_project()

    (call,) = boxes.showwarning.call_args_list
    assert "12 rungs are missing from the copy" in call.args[1]
    assert "  rung 10 of Main Program\n  and 2 more\n" in call.args[1]


def test_the_command_shows_why_an_export_failed(boxes) -> None:
    _app(_session(ValueError("no Call")))._export_stripped_project()

    (call,) = boxes.showerror.call_args_list
    assert call.args[1].endswith(": no Call")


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
