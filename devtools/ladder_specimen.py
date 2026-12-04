"""Build the specimen page of the rung drawings: CLICK's picture on the left, ClickNick's on the right.

    UV_NO_SYNC=1 uv run python devtools/ladder_specimen.py [--click DIR] [--out DIR]

*--click* names a folder of the runner's probe CSVs and CLICK's screenshots. Give it once for each folder.
Without it, the script reads the ``click`` folders of the ``ladder-draw`` and ``ladder-draw-build`` jobs.
The page goes to ``dist/specimen/ladder.html``, which git ignores. The script never ships, and it starts
no CLICK.

Each drawing is painted by the code that ships (`ladder/drawing.py` and `widgets/rung_canvas.py`) on a Tk
Canvas in a window that the user cannot see. ``PrintWindow`` copies the Canvas into a PNG. The page crops each
CLICK screenshot with CSS.
"""

from __future__ import annotations

import argparse
import ctypes
import html
import shutil
import struct
import sys
import time
import tkinter as tk
import zlib
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

import laddercodec as lc

from clicknick.ladder.drawing import CellMarks, lay_out_rung
from clicknick.widgets.rung_canvas import FontSet, paint

ROOT = Path(__file__).resolve().parents[1]
# The job folders that hold the runner's probe CSVs and CLICK's pictures, when the worktree sits beside them.
JOBS = ROOT.parent / "buildbot" / "jobs"
DEFAULT_CLICK = [JOBS / "ladder-draw" / "click", JOBS / "ladder-draw-build" / "click"]

# The invented nicknames that the runner wrote into CLICK's database before it took the pictures.
NICKNAMES = {
    "X001": "Start_Button",
    "Y001": "Pump",
    "C10": "Rinse_Done",
    "DS1": "Tank_Level",
    "T1": "Fill_Timer",
    "CT1": "Batch_Count",
    "C40": "_TUMBLER_Run",
    "DS20": "Tank_Level_Copy",
    # Written by shoot2.py for probe2.csv
    "C5": "Lamp_Toggle",
    "TXT1": "Batch_Name",
}

# The nicknames that one probe's CLICK project used in place of the ones above
PROBE_NICKNAMES = {
    # Written by shoot3.py for probe3.csv
    "probe3": {
        "X001": "Start_Button",
        "DS1": "Mixer_Speed_Setpoint",
        "DS2": "Mixer_Speed_Feedback",
        "DS3": "Oven_Temp_Upper_Limit",
        "DS4": "Pump",
        "DS5": "Return_Flow_Total_Gal",
        "C10": "Conveyor_Motor_Start",
        "C12": "Conveyor_Motor_Stop_X",
    },
    # Written by shoot5.py for probe5.csv
    "probe5": {
        "DS1": "Mixer_Speed_Setpoint",
        "DS20": "Mixer_Speed_Feedback",
        "T1": "Oven_Heat_Timer_Done",
        "TD1": "Oven_Heat_Timer_Accum",
        "DS6": "Oven_Heat_Time_Preset",
        "C141": "Conveyor_Send_Active",
        "C142": "Conveyor_Send_Success",
        "C143": "Conveyor_Send_Failed_X",
        "DS160": "Return_Flow_Total_Gal",
        "DS99": "Batch_Target_Value_X",
        "DS110": "Batch_Search_Result_X",
        "C80": "Batch_Search_Found_X",
    },
}


@dataclass(frozen=True)
class Row:
    """One row of the page: a rung of a probe CSV, and where CLICK's picture of it is."""

    name: str
    probe: str
    rung: int
    shot: str = ""
    crops: tuple[tuple[int, int, int, int], ...] = ()
    marks: CellMarks | None = None
    nicknames: bool = True
    note: str = ""


P1, P2, P3, P4 = (f"screens/preview-page-{n}.png" for n in (1, 2, 3, 4))


def editor(
    page: int,
    y1: int,
    y2: int,
    af: int,
    left: int = 250,
    right: int = 1460,
    folder: str = "screens",
) -> dict:
    """Return the picture of a rung in CLICK's editor: the rail and column A, then the AF column.

    The editor runs every wire across the empty columns to AF at the right edge. Cutting out that middle
    puts the instruction near the contacts, as in Print Preview.
    """
    return {
        "shot": f"{folder}/editor-page-{page:02}.png",
        "crops": ((0, y1, left, y2), (af, y1, right, y2)),
    }


def editor2(page: int, y1: int, y2: int) -> dict:
    """Return the picture of a rung of probe2.csv in CLICK's editor (the shots of ``shoot2.py``)."""
    return editor(page, y1, y2, 1085, left=250, right=1455, folder="screens2")


def editor3(page: int, y1: int, y2: int) -> dict:
    """Return the picture of a rung of probe3.csv in CLICK's editor (the shots of ``shoot3.py``).

    The left part keeps columns A and B, because a compare's nicknames reach into B.
    """
    return editor(page, y1, y2, 1075, left=460, right=1470, folder="screens3")


def editor4(y1: int, y2: int) -> dict:
    """Return the picture of a rung of probe4.csv in CLICK's editor (the shots of ``shoot4.py``)."""
    return editor(1, y1, y2, 1210, left=250, right=1460, folder="screens4")


def editor5(page: int, y1: int, y2: int) -> dict:
    """Return the picture of a rung of probe5.csv in CLICK's editor (the shots of ``shoot5.py``)."""
    return editor(page, y1, y2, 1075, left=250, right=1470, folder="screens5")


def preview(page: str, x2: int, y1: int, y2: int) -> dict:
    return {"shot": page, "crops": ((140, y1, x2, y2),)}


GOES = CellMarks("goes", frozenset({(0, 1)}), frozenset({0}))
NEW = CellMarks("new", frozenset({(0, 0)}), frozenset({0}))

ROWS = [
    Row("NO contact, Out coil", "probe", 0, **preview(P1, 560, 135, 207)),
    Row("NC, Rise and Fall contacts, Set coil", "probe", 1, **preview(P1, 960, 212, 285)),
    Row("Immediate NO and NC, immediate Out", "probe", 2, **preview(P1, 760, 290, 362)),
    Row("Compare contacts, Reset coil", "probe", 3, **preview(P1, 1160, 366, 445)),
    Row("Reset of a range", "probe", 4, **preview(P1, 760, 448, 527)),
    Row("OR of three at the rail", "probe", 5, **preview(P1, 760, 530, 727)),
    Row("OR in the middle", "probe", 6, **preview(P1, 960, 730, 862)),
    Row(
        "Three outputs, one with a branch contact",
        "probe",
        7,
        **editor(2, 356, 555, 1085, left=660),
    ),
    Row("Timer, on delay", "probe", 8, **editor(3, 85, 250, 1085)),
    Row("Timer, retentive with reset", "probe", 9, **editor(3, 250, 416, 1085)),
    Row("Timer, off delay", "probe", 10, **editor(3, 418, 585, 1085)),
    Row("Counter, up with down and reset", "probe", 11, **preview(P2, 760, 135, 337)),
    Row("Counter, down", "probe", 12, **preview(P2, 760, 337, 518)),
    Row("Copy, single", "probe", 13, **preview(P2, 760, 520, 655)),
    Row("Copy, one-shot", "probe", 14, **preview(P2, 760, 657, 793)),
    Row("Copy, block", "probe", 15, **preview(P2, 760, 795, 930)),
    Row("Copy, fill", "probe", 16, **editor(5, 357, 494, 1045, right=1300)),
    Row("Copy, pack", "probe", 17, **editor(5, 495, 632, 1045, right=1300)),
    Row("Copy, unpack", "probe", 18, **editor(5, 633, 770, 1045, right=1300)),
    Row("Math, decimal", "probe", 19, **editor(5, 772, 850, 1045, right=1430)),
    Row("Search", "probe", 21, **preview(P3, 760, 135, 290)),
    Row("Shift register", "probe", 22, **preview(P3, 760, 290, 490)),
    Row("Drum, event", "probe", 23, **preview(P3, 860, 490, 750)),
    Row("Drum, time", "probe", 24, **preview(P3, 860, 750, 990)),
    Row("Send", "probe", 25, **editor(8, 392, 574, 955, right=1300)),
    Row("Receive", "probe", 26, **editor(9, 75, 313, 1075, right=1430)),
    Row("For", "probe", 27, **editor(9, 315, 402, 1075)),
    Row("Copy with no contact", "probe", 28, **preview(P4, 760, 140, 264)),
    Row("Next", "probe", 29, **preview(P4, 760, 266, 324)),
    Row("Call", "probe", 30, **preview(P4, 760, 328, 399)),
    Row(
        "A long rung of 31 contacts",
        "probe",
        31,
        **preview(P4, 1240, 404, 802),
        note="CLICK's Print Preview wraps it. ClickNick draws one line, and the pane scrolls sideways.",
    ),
    Row("A comment of three lines, with bold text", "probe", 32, **preview(P4, 760, 805, 975)),
    Row("Out (Toggle)", "probe2", 0, **editor2(1, 20, 97)),
    Row("Out, one-shot", "probe2", 1, **editor2(1, 97, 174)),
    Row("Out of a range", "probe2", 2, **editor2(1, 174, 251)),
    Row("Out (Debounce)", "probe2", 3, **editor2(1, 251, 494)),
    Row("Out (Flasher)", "probe2", 4, **editor2(2, 20, 263)),
    Row("Out (Timed)", "probe2", 5, **editor2(2, 263, 431)),
    Row("Copy to text, Suppress", "probe2", 6, **editor2(2, 431, 585)),
    Row("Copy text to a value", "probe2", 7, **editor2(2, 585, 739)),
    Row("Copy binary to text", "probe2", 8, **editor2(2, 739, 893)),
    Row("Copy text to text (the text badge)", "probe2", 9, **editor2(3, 327, 465)),
    Row("Search on text", "probe2", 10, **editor2(3, 465, 619)),
    Row("Copy hex to double (the H and D badges)", "probe2", 11, **editor2(3, 619, 757)),
    Row("Break", "probe2", 13, **editor2(4, 383, 460)),
    Row("Continue", "probe2", 14, **editor2(4, 460, 537)),
    Row("Set, immediate", "probe2", 16, **editor2(4, 598, 675)),
    Row("End", "probe2", 17, **editor2(4, 675, 730)),
    Row(
        "Changed cells in a rung that goes away",
        "probe",
        3,
        **preview(P1, 1160, 366, 445),
        marks=GOES,
        note="Column B and the coil are marked.",
    ),
    Row(
        "Changed cells in a new rung",
        "probe",
        13,
        **preview(P2, 760, 520, 655),
        marks=NEW,
        note="Column A and the Copy are marked.",
    ),
    Row(
        "Nicknames off",
        "probe",
        13,
        **preview(P2, 760, 520, 655),
        nicknames=False,
        note="CLICK's picture has nicknames on.",
    ),
    Row("Compare: two long nicknames", "probe3", 0, **editor3(1, 20, 116)),
    Row("Compare: a long nickname and a number", "probe3", 1, **editor3(1, 116, 213)),
    Row("Compare: a short then a long nickname", "probe3", 2, **editor3(1, 213, 310)),
    Row("A contact, then a compare with two long nicknames", "probe3", 3, **editor3(1, 310, 407)),
    Row(
        "Range coil with long nicknames",
        "probe3",
        4,
        **editor3(1, 407, 499),
        note="CLICK lets the two nicknames run into each other. ClickNick keeps them apart.",
    ),
    Row("Send of words", "probe3", 5, **editor3(2, 20, 212)),
    Row("Send of bits", "probe3", 6, **editor3(2, 212, 397)),
    Row("Receive into words", "probe3", 7, **editor3(2, 397, 582)),
    Row("Receive into bits", "probe3", 8, **editor3(3, 127, 312)),
    Row("Send of words, Word Swap on", "probe3", 9, **editor3(3, 312, 505)),
    Row("Receive into words, Word Swap on", "probe3", 10, **editor3(3, 505, 690)),
    Row("Copy: a real to text", "probe4", 0, **editor4(20, 173), nicknames=False),
    Row("Copy: a real to text, exponential", "probe4", 1, **editor4(173, 327), nicknames=False),
    Row("Copy: a number to text", "probe4", 2, **editor4(327, 481), nicknames=False),
    Row("Copy: a number to text, suppress zero", "probe4", 3, **editor4(481, 635), nicknames=False),
    Row("Copy: text to a number as ASCII", "probe4", 4, **editor4(635, 789), nicknames=False),
    Row("Copy with long nicknames", "probe5", 0, **editor5(1, 20, 157)),
    Row("Timer with long nicknames", "probe5", 1, **editor5(1, 157, 325)),
    Row("Send with long output nicknames", "probe5", 2, **editor5(1, 325, 539)),
    Row("Search with long nicknames", "probe5", 3, **editor5(1, 539, 693)),
    Row("Copy: DD to text", "probe5", 4, **editor5(1, 693, 847)),
    Row("Copy: DH to text", "probe5", 5, **editor5(2, 327, 481)),
    Row("Copy: DD to text, suppress zero", "probe5", 6, **editor5(2, 481, 635)),
]

# ---------------------------------------------------------------- capture

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def _png(width: int, height: int, bgra: bytes) -> bytes:
    """Return a PNG of top-down 32-bit BGRA pixels."""
    rgb = bytearray(width * height * 3)
    rgb[0::3] = bgra[2::4]
    rgb[1::3] = bgra[1::4]
    rgb[2::3] = bgra[0::4]
    stride = width * 3
    raw = b"".join(b"\x00" + rgb[y * stride : (y + 1) * stride] for y in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        + chunk(b"IEND", b"")
    )


def capture(hwnd: int, width: int, height: int) -> bytes:
    """Return a PNG of the window *hwnd*, *width* by *height* pixels, copied with PrintWindow."""
    user32.GetDC.restype = wintypes.HDC
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.c_void_p,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    screen = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(screen)
    header = _BitmapInfoHeader()
    header.biSize = ctypes.sizeof(_BitmapInfoHeader)
    header.biWidth, header.biHeight, header.biPlanes, header.biBitCount = width, -height, 1, 32
    bits = ctypes.c_void_p()
    bitmap = gdi32.CreateDIBSection(screen, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
    previous = gdi32.SelectObject(mem, bitmap)
    user32.PrintWindow(hwnd, mem, 2)  # PW_RENDERFULLCONTENT
    data = ctypes.string_at(bits.value, width * height * 4)
    gdi32.SelectObject(mem, previous)
    gdi32.DeleteObject(bitmap)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(None, screen)
    return _png(width, height, data)


class Painter:
    """A Canvas in a window off screen, which paints one rung at a time and saves it as a PNG."""

    def __init__(self) -> None:
        self.root = tk.Tk()
        # PrintWindow copies nothing from a window that sits off screen. A window with an alpha of 0 is
        # on screen, but the user never sees it.
        self.root.overrideredirect(True)
        self.root.attributes("-alpha", 0.0)
        self.root.geometry("+0+0")
        self.canvas = tk.Canvas(
            self.root, background="#ffffff", highlightthickness=0, borderwidth=0
        )
        self.canvas.pack()
        self.fonts = FontSet(self.root)
        self.metrics = self.fonts.metrics()

    def draw(
        self,
        rung: lc.Rung,
        nicknames: dict[str, str],
        marks: CellMarks | None,
        path: Path,
        number: int,
    ) -> tuple[int, int]:
        drawing = lay_out_rung(rung, self.metrics, nicknames=nicknames, marks=marks)
        gutter = 40
        width = int(drawing.width + gutter + 4)
        height = int(drawing.height + 2)
        self.canvas.delete("all")
        self.canvas.configure(width=width, height=height)
        if marks is not None:
            pale = {"goes": "#ffeef0", "new": "#e6ffed"}[marks.side]
            self.canvas.create_rectangle(0, 0, width, height, fill=pale, width=0)
        self.canvas.create_text(
            gutter - 8,
            drawing.first_wire,
            text=str(number),
            anchor="e",
            font=self.fonts.fonts["addr"],
        )
        paint(self.canvas, drawing, self.fonts, gutter, 0)
        self.root.update()
        time.sleep(0.05)
        self.root.update()
        path.write_bytes(capture(self.canvas.winfo_id(), width, height))
        return width, height

    def close(self) -> None:
        self.root.destroy()


# ---------------------------------------------------------------- the page


# ---------------------------------------------------------------- the page

PAGE_HEAD = """<!doctype html>
<html><head><meta charset="utf-8"><title>ClickNick rung drawings: specimen</title>
<style>
body { font-family: Segoe UI, sans-serif; margin: 16px; background: #f4f4f4; }
h1 { font-size: 18px; margin: 0 0 4px; }
.row { background: #fff; border: 1px solid #ccc; margin: 0 0 10px; padding: 8px; }
.name { font-weight: 600; font-size: 13px; margin-bottom: 6px; }
.note { font-weight: normal; color: #666; font-size: 12px; margin-left: 8px; }
.pair { display: flex; gap: 24px; align-items: flex-start; }
.side { font-size: 11px; color: #888; margin-bottom: 2px; }
.crops { display: flex; gap: 6px; }
.crop { background-repeat: no-repeat; border: 1px solid #ddd; }
.none { color: #999; font-style: italic; font-size: 12px; }
img { border: 1px solid #ddd; display: block; }
.wide { max-width: 1200px; overflow-x: auto; }
</style></head><body>
<h1>Rung drawings: CLICK on the left, ClickNick on the right</h1>
<p>Built by devtools/ladder_specimen.py. CLICK's pictures come from CLICK 4.00, offline, with invented names.
A CLICK picture from the editor leaves out the empty columns between column A and the instruction.</p>
"""


def _png_size(path: Path) -> tuple[int, int]:
    with path.open("rb") as f:
        head = f.read(24)
    width, height = struct.unpack(">II", head[16:24])
    return width, height


def click_part(row: Row, shots: list[Path], out: Path) -> str:
    """Return the HTML of CLICK's picture of *row*: its crops, side by side."""
    if not row.shot:
        return '<div class="none">No CLICK picture yet</div>'
    source = next((folder / row.shot for folder in shots if (folder / row.shot).exists()), None)
    if source is None:
        return f'<div class="none">Missing: {html.escape(row.shot)}</div>'
    target = out / "click" / f"{source.parent.parent.name}_{source.parent.name}_{source.name}"
    if not target.exists():
        shutil.copyfile(source, target)
    full_w, full_h = _png_size(source)
    parts = []
    for x1, y1, x2, y2 in row.crops:
        style = (
            f"width:{x2 - x1}px;height:{y2 - y1}px;background-image:url('click/{target.name}');"
            f"background-size:{full_w}px {full_h}px;background-position:-{x1}px -{y1}px"
        )
        parts.append(f'<div class="crop" style="{style}"></div>')
    return f'<div class="crops">{"".join(parts)}</div>'


def build(click_dirs: list[Path], out: Path) -> Path:
    """Write the page and its pictures into *out*, and return the page's path."""
    (out / "click").mkdir(parents=True, exist_ok=True)
    (out / "drawn").mkdir(parents=True, exist_ok=True)
    probes = {}
    for folder in click_dirs:
        for csv in sorted(folder.glob("probe*.csv")):
            probes[csv.stem] = lc.read_csv(csv)
    painter = Painter()
    parts = [PAGE_HEAD]
    try:
        for i, row in enumerate(ROWS):
            rungs = probes.get(row.probe)
            name = html.escape(row.name)
            note = f'<span class="note">{html.escape(row.note)}</span>' if row.note else ""
            head = f'<div class="row"><div class="name">{name}{note}</div>'
            if rungs is None or row.rung >= len(rungs):
                parts.append(
                    f'{head}<div class="none">The probe CSV has no such rung.</div></div>\n'
                )
                continue
            png = out / "drawn" / f"{i:03}.png"
            # A probe with its own list uses only that list: the names its CLICK project had.
            names = PROBE_NICKNAMES.get(row.probe, NICKNAMES) if row.nicknames else {}
            painter.draw(rungs[row.rung], names, row.marks, png, row.rung + 1)
            parts.append(
                f'{head}<div class="pair"><div><div class="side">CLICK</div>{click_part(row, click_dirs, out)}</div>'
                f'<div><div class="side">ClickNick</div><div class="wide"><img src="drawn/{png.name}"></div></div>'
                "</div></div>\n"
            )
    finally:
        painter.close()
    parts.append("</body></html>\n")
    page = out / "ladder.html"
    page.write_text("".join(parts), encoding="utf-8")
    return page


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--click", type=Path, action="append", help="a folder of probe CSVs and screenshots"
    )
    parser.add_argument("--out", type=Path, default=ROOT / "dist" / "specimen")
    args = parser.parse_args()
    page = build(args.click or DEFAULT_CLICK, args.out)
    print(page)
    return 0


if __name__ == "__main__":
    sys.exit(main())
