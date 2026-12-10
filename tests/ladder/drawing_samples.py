"""Rungs for the drawing tests, read from CSV text by laddercodec, and fake font metrics."""

from __future__ import annotations

import tempfile
from pathlib import Path

import laddercodec as lc

from clicknick.ladder.drawing import FONTS, Metrics

COLUMNS = [chr(65 + i) for i in range(26)] + ["AA", "AB", "AC", "AD", "AE", "AF"]
HEADER = "marker," + ",".join(COLUMNS) + "\n"


def _cell(text: str) -> str:
    if "," in text or '"' in text:
        return '"' + text.replace('"', '""') + '"'
    return text


def rung_lines(rows: list[tuple[list[str], str]], comment: str = "") -> str:
    """Return the CSV lines of one rung: each row is its condition cells (padded with blanks) and its AF cell."""
    lines = [f"#,{_cell(c)}\n" for c in comment.splitlines()]
    for i, (conditions, instruction) in enumerate(rows):
        cells = conditions + [""] * (31 - len(conditions))
        lines.append(
            ("R," if i == 0 else ",")
            + ",".join(_cell(c) for c in cells)
            + ","
            + _cell(instruction)
            + "\n"
        )
    return "".join(lines)


def read_rungs(text: str) -> list[lc.Rung]:
    """Read CSV rung lines (without the header) into laddercodec rungs."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "rungs.csv"
        path.write_text(HEADER + text, encoding="utf-8")
        return lc.read_csv(path)


def wired(*cells: str) -> list[str]:
    """Return a row of the given cells, then wires to column AE."""
    return list(cells) + ["-"] * (31 - len(cells))


def one_rung(
    instruction: str, *cells: str, extra: list[tuple[list[str], str]] = (), comment: str = ""
) -> lc.Rung:
    """Return a rung whose first row holds *cells* and *instruction*, with *extra* rows below it."""
    return read_rungs(rung_lines([(wired(*cells), instruction), *extra], comment))[0]


def fake_metrics() -> Metrics:
    """Return metrics for a fixed-width font: 7 px a character (5 in the small fonts), 15 px a line."""

    def measure(text: str, font: str) -> int:
        return len(text) * (5 if font in ("small", "badge") else 7)

    return Metrics.from_fonts(measure, dict.fromkeys(FONTS, 15))


# One rung of each instruction that has a CSV form, keyed by the type that laddercodec reads it as.
BOX_RUNGS = {
    "Timer": ("on_delay(T1,TD1,preset=3000,unit=Tms)", "Timer(ON Delay)"),
    "Counter": ("count_up(CT1,CTD1,preset=100)", "Counter"),
    "Copy": ("copy(DS1,DS20)", "Copy"),
    "BlockCopy": ("blockcopy(DS30..DS33,DS40..DS43)", "Copy"),
    "Fill": ("fill(0,DS50..DS59)", "Copy"),
    "Pack": ("pack_bits(C60..C75,DS60)", "Copy"),
    "Unpack": ("unpack_to_words(DD2,DS61..DS62)", "Copy"),
    "Math": ("math(DS1 * 10 + DS2,DS70,mode=decimal)", "Math"),
    "Search": ("search(DS100..DS109 == DS99,result=DS110,found=C80)", "Search"),
    "Shift": ("shift(C90..C97)", "Shift Register"),
    "Drum": (
        "event_drum(outputs=[C101,C102],events=[C111,C112],pattern=[[1,0],[0,1]],current_step=DS120,"
        "completion_flag=C120)",
        "Drum (EventBase)",
    ),
    "Send": (
        'send(target=ModbusTcpTarget(name="tcp",ip="192.168.1.10",port=502,device_id=1),remote_start="C1",'
        "source=C140,sending=C141,success=C142,error=C143)",
        "Send (CPU Port:1)",
    ),
    "Receive": (
        'receive(target=ModbusRtuTarget(name="rtu",com_port="cpu2",device_id=5),remote_start="DS1",'
        "dest=DS150..DS154,receiving=C151,success=C152,error=C153)",
        "Receive (CPU Port:2)",
    ),
    "ForLoop": ("for(3)", "For"),
    "OutVariant": ("timed(C5,on_acc=TD1,on_preset=DS1,unit=Ts)", "Out"),
    "RawInstruction": ("raw(Thing,ABCD000000000000000000)", "Thing"),
}

# The rows of the pinned boxes, below their main row: the main token's pins.
PIN_ROWS = {
    "Timer": [],
    "Counter": [(wired("C1"), ".reset()")],
    "Shift": [(wired("C1"), ".clock()"), (wired("C2"), ".reset()")],
    "Drum": [(wired("C1"), ".reset()")],
}

# A mix of rungs for the timing test: contacts, a branch, a compare, a timer and a copy.
MIX = (
    rung_lines([(wired("X001", "~X002", "rise(C1)"), "out(Y001)")], "A plain rung")
    + rung_lines([(wired("X001", "T"), "out(C20)"), (["X002"], "")])
    + rung_lines([(wired("DS1==100", "DF1>=1.5"), "reset(C11)")])
    + rung_lines([(wired("C40"), "on_delay(T1,TD1,preset=3000,unit=Tms)")])
    + rung_lines([(wired("C50"), "copy(DS1,DS20)")])
)
