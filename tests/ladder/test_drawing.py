"""The rung layout as plain data: a laddercodec rung in, shapes out, with a fixed-width fake font."""

from __future__ import annotations

import ast
import dataclasses
import math
import re
from pathlib import Path
from typing import Any

import laddercodec as lc
import pytest

from clicknick.ladder.boxes import BOXES, Field, box_spec, shown_keys
from clicknick.ladder.drawing import (
    Arc,
    CellLive,
    CellMarks,
    Line,
    Oval,
    Poly,
    Rect,
    RungLive,
    Text,
    address_spots,
    badge_letter,
    bbox,
    column_widths,
    comment_runs,
    has_box,
    lay_out_rung,
    text_box,
    used_columns,
)

from .drawing_samples import (
    BOX_RUNGS,
    PIN_ROWS,
    fake_metrics,
    one_rung,
    read_rungs,
    rung_lines,
    wired,
)

M = fake_metrics()
SRC = Path(__file__).resolve().parents[2] / "src" / "clicknick" / "ladder"


def texts(drawing) -> list[str]:
    return [s.text for s in drawing.shapes if isinstance(s, Text)]


def box_title(drawing) -> str:
    """Return a box's whole title: the bold name, then the plain part on the same line, if any."""
    shown = [s for s in drawing.shapes if isinstance(s, Text)]
    i = next(i for i, s in enumerate(shown) if s.font == "bold")
    title = shown[i].text
    if i + 1 < len(shown) and shown[i + 1].font == "addr" and shown[i + 1].y == shown[i].y:
        title += shown[i + 1].text
    return title


def test_a_box_title_draws_its_name_in_bold_and_its_brackets_plain():
    drawing = lay_out_rung(one_rung("on_delay(T1,TD1,preset=3000,unit=Tms)", "C40"), M)
    fonts = {s.text: s.font for s in drawing.shapes if isinstance(s, Text)}
    assert fonts["Timer"] == "bold"
    assert fonts["(ON Delay)"] == "addr"


def test_the_layout_and_the_box_table_never_import_tkinter():
    for name in ("drawing.py", "boxes.py"):
        tree = ast.parse((SRC / name).read_text(encoding="utf-8"))
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert not any(m.split(".")[0] == "tkinter" for m in imported), name


def test_columns_end_after_the_last_used_column():
    rung = one_rung("out(Y001)", "X001", "X002")
    assert used_columns(rung) == 2


def test_a_t_counts_as_a_used_column():
    # An OR at the rail: the T in column B is the only token after column A.
    rung = read_rungs(
        rung_lines([(wired("X001", "T"), "out(C1)"), (["X002", "|"], ""), (["X003"], "")])
    )[0]
    assert used_columns(rung) == 2


@pytest.mark.parametrize(
    ("instruction", "box"),
    [
        ("out(Y001)", False),
        ("toggle(C5)", False),
        ('call("Rinse")', False),
        ("on_delay(T1,TD1,preset=3000,unit=Tms)", True),
        ("copy(DS1,DS20)", True),
    ],
)
def test_has_box_is_true_only_for_an_instruction_box(instruction, box):
    assert has_box(one_rung(instruction, "X001")) is box


def test_the_instruction_starts_after_the_used_columns():
    narrow = lay_out_rung(one_rung("out(Y001)", "X001"), M)
    wide = lay_out_rung(one_rung("out(Y001)", "X001", "X002", "X003"), M)
    assert wide.width - narrow.width == pytest.approx(2 * M.cell)


def test_each_column_is_as_wide_as_the_widest_thing_in_it():
    names = {"X001": "Start", "X003": "Door_Closed_Sensor"}
    # Column B holds X003. Column C holds only the wires where the branch joins.
    branch = read_rungs(
        rung_lines([(wired("X001", "X003", "T"), "out(C1)"), (["X002", "-", "|"], "")])
    )[0]
    compare = one_rung("out(C2)", "DS1==100")
    widths = column_widths([(branch, names), (compare, names)], M)
    assert len(widths) == 3
    assert widths[2] == 2 * M.line
    # Column A fits the compare contact, which is wider than X001 and its nickname
    assert widths[0] == column_widths([(compare, {})], M)[0]
    assert widths[0] > M.width("Start", "nick")
    # Column B fits the nickname of X003, wrapped onto two lines as CLICK wraps it
    assert M.width("Door_Closed_Sensor", "nick") > widths[1] > M.width("Door_Close", "nick")
    assert widths[1] < M.cell


def test_one_column_table_lines_up_the_columns_of_every_rung():
    first = one_rung("out(Y001)", "X001", "X002", "X004")
    second = one_rung("out(C1)", "X003")
    widths = column_widths([(first, {}), (second, {})], M)
    drawings = [lay_out_rung(rung, M, columns=widths) for rung in (first, second)]
    # Both rungs draw every column of the table, so their outputs start at the same place
    assert drawings[0].output_x == drawings[1].output_x == 1 + sum(widths)
    assert drawings[0].used == drawings[1].used == 3


def test_the_outputs_are_the_shapes_of_the_output_column():
    drawing = lay_out_rung(
        one_rung("copy(DS1,DS20)", "X001"), M, marks=CellMarks("new", rows=frozenset({0}))
    )
    assert drawing.outputs
    assert all(any(shape is kept for kept in drawing.shapes) for shape in drawing.outputs)
    # The mark behind the box reaches 2 pixels left of the column
    assert bbox(drawing.outputs, M)[0] >= drawing.output_x - 2
    assert "Copy" in [s.text for s in drawing.outputs if isinstance(s, Text)]
    assert "X001" not in [s.text for s in drawing.outputs if isinstance(s, Text)]


def test_a_long_rung_draws_on_one_line():
    rung = one_rung("out(C200)", *[f"C{n}" for n in range(1, 32)])
    drawing = lay_out_rung(rung, M)
    assert drawing.used == 31
    assert drawing.width > 31 * M.cell
    assert len(drawing.row_tops) == 1


def test_contacts_draw_their_addresses_with_badges():
    drawing = lay_out_rung(one_rung("out(Y001)", "~X001", "DS1==5"), M)
    assert {"X001", "DS1", "5", "OUT", "Y001"} <= set(texts(drawing))
    # The badge letters: B for the bits, I for DS1 and for 5, which takes DS1's badge.
    badges = [s.text for s in drawing.shapes if isinstance(s, Text) and s.font == "badge"]
    assert badges.count("B") == 2
    assert badges.count("I") == 2


@pytest.mark.parametrize(
    ("cell", "sign"),
    [
        ("DS1==5", "="),
        ("DS1!=5", "≠"),
        ("DS1>5", ">"),
        ("DS1<5", "<"),
        ("DS1>=5", "≥"),
        ("DS1<=5", "≤"),
    ],
)
def test_a_compare_contact_draws_its_sign(cell, sign):
    drawing = lay_out_rung(one_rung("out(Y001)", cell), M)
    assert sign in texts(drawing)


def test_the_coil_kinds_draw_their_words():
    assert "SET" in texts(lay_out_rung(one_rung("latch(C1)", "X001"), M))
    assert "RST" in texts(lay_out_rung(one_rung("reset(C1)", "X001"), M))
    toggle = lay_out_rung(one_rung("toggle(C5)", "X001"), M)
    assert {"OUT", "Toggle"} <= set(texts(toggle))
    coil = [s for s in toggle.shapes if isinstance(s, Arc)]
    assert len(coil) == 2


def test_a_toggle_nickname_takes_one_line_and_keeps_the_whole_name():
    # OUT sticks out above a Toggle coil, so its label has room for one line of nickname.
    name = "A_Very_Long_Nickname_For_A_Small_Cell_Indeed"
    drawing = lay_out_rung(one_rung("toggle(C5)", "X001"), M, nicknames={"C5": name})
    lines = [s for s in drawing.shapes if isinstance(s, Text) and s.font == "nick"]
    assert len(lines) == 1
    assert lines[0].text.endswith("…")
    assert lines[0].full == name


def test_an_immediate_coil_draws_the_blue_badge():
    drawing = lay_out_rung(one_rung("out(immediate(Y002))", "X001"), M)
    assert any(isinstance(s, Rect) and s.fill == "badge.immediate" for s in drawing.shapes)


def test_a_range_coil_draws_both_addresses():
    drawing = lay_out_rung(one_rung("reset(C30..C37)", "X001"), M)
    assert {"C30", "C37", "RST"} <= set(texts(drawing))


@pytest.mark.parametrize(
    ("token", "word"),
    [
        ("end()", "END"),
        ("return()", "RET"),
        ("next()", "NEXT"),
        ("break()", "BREAK"),
        ("continue()", "CONTINUE"),
    ],
)
def test_the_program_stops_draw_their_words(token, word):
    rung = (
        read_rungs(rung_lines([(wired("C1"), token)]))[0]
        if token != "end()"
        else read_rungs(rung_lines([([""] * 31, "end()")]))[0]
    )
    assert word in texts(lay_out_rung(rung, M))


def test_a_call_draws_the_subroutine_name():
    drawing = lay_out_rung(one_rung('call("Rinse")', "C71"), M)
    assert {"Call", "Rinse"} <= set(texts(drawing))


@pytest.mark.parametrize("kind", sorted(BOX_RUNGS))
def test_every_box_row_with_a_csv_form_draws_its_title(kind):
    text, title = BOX_RUNGS[kind]
    rung = one_rung(text, "C1", extra=PIN_ROWS.get(kind, []))
    token = next(t for t in rung.instructions if t)
    assert type(token).__name__ == kind
    drawing = lay_out_rung(rung, M)
    shown = texts(drawing)
    assert box_title(drawing).startswith(title), shown
    assert any(isinstance(s, Rect) and s.outline == "ink" for s in drawing.shapes)


@pytest.mark.parametrize("kind", ["Email", "Home", "VelocityMove", "PositionMove"])
def test_the_boxes_with_no_csv_form_draw_their_titles(kind):
    token = getattr(lc, kind)()
    rung = lc.Rung([["-"] * 31], [token], None)
    assert box_spec(token).title(token) in texts(lay_out_rung(rung, M))


@pytest.mark.parametrize("kind", sorted(BOX_RUNGS))
def test_every_value_key_of_a_box_names_a_field_of_its_instruction(kind):
    text, _title = BOX_RUNGS[kind]
    rung = one_rung(text, "C1", extra=PIN_ROWS.get(kind, []))
    token = next(t for t in rung.instructions if t)
    names = {item.name for item in dataclasses.fields(token)}
    assert shown_keys(token) <= names
    for line in box_spec(token).lines(token):
        if isinstance(line, Field) and line.keys:
            assert len(line.keys) == len(line.values)


def test_every_box_table_row_has_a_test():
    covered = set(BOX_RUNGS) | {
        "Email",
        "Home",
        "VelocityMove",
        "PositionMove",
        "UnknownInstruction",
        "Undecoded",
    }
    assert {cls.__name__ for cls in BOXES} <= covered


def _box_outline(drawing) -> Rect:
    """Return the box: the tallest rectangle with an ink outline. The badges are small ones."""
    rects = [s for s in drawing.shapes if isinstance(s, Rect) and s.outline == "ink"]
    return max(rects, key=lambda s: s.y2 - s.y1)


BOX_ROW_CASES = {
    **{kind: (text, PIN_ROWS.get(kind, [])) for kind, (text, _title) in BOX_RUNGS.items()},
    # A down counter has a slot above its main input, and laddercodec puts a NOP on that row.
    "count_down": ("count_down(CT2,CTD2,preset=50)", [(wired("C48"), ".reset()")]),
}


@pytest.mark.parametrize("case", sorted(BOX_ROW_CASES))
def test_each_box_covers_exactly_the_rows_that_laddercodec_gives_it(case):
    text, extra = BOX_ROW_CASES[case]
    rung = one_rung(text, "C47", extra=extra)
    token = rung.instructions[0]
    span = int(token.cell_params().get("visual_rows", 1)) if hasattr(token, "cell_params") else 1
    drawing = lay_out_rung(rung, M)
    box = _box_outline(drawing)
    assert box.y2 > drawing.row_tops[span - 1]
    if span < len(drawing.row_tops):
        assert box.y2 <= drawing.row_tops[span]
    assert "NOP" not in texts(drawing)


@pytest.mark.parametrize("kind", ["Email", "Home", "VelocityMove", "PositionMove"])
def test_the_motion_and_email_boxes_cover_three_rows(kind):
    token = getattr(lc, kind)()
    rung = lc.Rung([["-"] * 31, [""] * 31, [""] * 31], [token, "", ""], None)
    drawing = lay_out_rung(rung, M)
    assert _box_outline(drawing).y2 > drawing.row_tops[2]


def test_a_raw_box_covers_the_rows_that_it_stores():
    drawing = lay_out_rung(one_rung("raw(Thing,ABCD000000000000000000,rows=3)", "C1"), M)
    assert _box_outline(drawing).y2 > drawing.row_tops[2]


def test_nothing_on_a_box_row_is_drawn_on_its_own():
    box = one_rung(
        "debounce(C7,on_acc=TD1,on_preset=DS1,off_acc=TD2,off_preset=DS2,unit=Tms)", "C1"
    ).instructions[0]
    coil = one_rung("out(C3)", "C2").instructions[0]
    rung = lc.Rung([["-"] * 31, ["-"] * 31, [""] * 31], [box, coil, "NOP"], None)
    drawing = lay_out_rung(rung, M)
    assert _box_outline(drawing).y2 > drawing.row_tops[2]
    assert "C3" not in texts(drawing)
    assert "NOP" not in texts(drawing)


TCP = 'ModbusTcpTarget(name="tcp",ip="192.168.1.10",port=502,device_id=1)'
RTU = 'ModbusRtuTarget(name="rtu",com_port="cpu2",device_id=5)'


@pytest.mark.parametrize(
    ("token", "swap"),
    [
        (
            f'send(target={TCP},remote_start="DS1",source=DS160..DS161,sending=C1,success=C2,error=C3)',
            "OFF",
        ),
        (
            f'send(target={TCP},remote_start="DS1",source=DS160..DS161,sending=C1,success=C2,error=C3,'
            "word_swap=1)",
            "ON",
        ),
        (
            f'receive(target={RTU},remote_start="DS1",dest=DS170..DS171,receiving=C1,success=C2,error=C3)',
            "OFF",
        ),
    ],
)
def test_a_send_or_receive_of_words_shows_word_swap(token, swap):
    shown = texts(lay_out_rung(one_rung(token, "C21"), M))
    assert {"NO. of Master Addresses", "Word Swap", swap} <= set(shown)


@pytest.mark.parametrize(
    "token",
    [
        f'send(target={TCP},remote_start="C1",source=C180..C183,sending=C1,success=C2,error=C3)',
        f'receive(target={RTU},remote_start="C1",dest=C190..C193,receiving=C1,success=C2,error=C3)',
    ],
)
def test_a_send_or_receive_of_bits_counts_bits_and_has_no_word_swap(token):
    shown = texts(lay_out_rung(one_rung(token, "C22"), M))
    assert "NO. of Bits" in shown
    assert "Word Swap" not in shown


@pytest.mark.parametrize(
    ("remote", "source", "letter"), [("DS1", "DS160..DS161", "I"), ("C1", "C180..C183", "B")]
)
def test_slave_id_and_slave_addr_have_a_type_badge(remote, source, letter):
    # CLICK shows an I badge before the Slave ID 1, and the badge of the remote address's bank.
    token = (
        f'send(target={TCP},remote_start="{remote}",source={source},sending=C1,success=C2,error=C3)'
    )
    drawing = lay_out_rung(one_rung(token, "C21"), M)
    shown = [s for s in drawing.shapes if isinstance(s, Text)]
    badge_at = {s.y: s.text for s in shown if s.font == "badge"}
    value_at = {s.text: s.y for s in shown if s.font == "addr"}
    assert badge_at[value_at["1"]] == "I"
    assert badge_at[value_at[remote]] == letter


@pytest.mark.parametrize(
    ("token", "code"),
    [
        (
            f'send(target={TCP},remote_start="DS1",source=DS160..DS161,sending=C1,success=C2,error=C3)',
            "16",
        ),
        (
            f'send(target={TCP},remote_start="C1",source=C180..C183,sending=C1,success=C2,error=C3)',
            "15",
        ),
        (f'send(target={TCP},remote_start="C1",source=C140,sending=C1,success=C2,error=C3)', "05"),
        (
            f'receive(target={RTU},remote_start="DS1",dest=DS170..DS171,receiving=C1,success=C2,error=C3)',
            "03",
        ),
        (
            f'receive(target={RTU},remote_start="C1",dest=C190..C193,receiving=C1,success=C2,error=C3)',
            "01",
        ),
    ],
)
def test_a_send_or_receive_with_no_code_shows_the_code_that_click_shows(token, code):
    # CLICK was observed to show these codes on boxes pasted from a CSV that gave no code.
    drawing = lay_out_rung(one_rung(token, "C21"), M)
    shown = [s for s in drawing.shapes if isinstance(s, Text)]
    label_y = next(s.y for s in shown if s.text == "Modbus Function Code")
    assert code in {s.text for s in shown if s.y == label_y}


def test_a_type_with_no_row_still_draws_as_a_named_box():
    class Gadget:
        pass

    rung = lc.Rung([["-"] * 31], [Gadget()], None)
    assert "Gadget" in texts(lay_out_rung(rung, M))


def test_unknown_instructions_draw_a_named_box():
    rung = lc.Rung([["-"] * 31], [lc.UnknownInstruction(b"\x01\x02")], None)
    assert "Unknown instruction" in texts(lay_out_rung(rung, M))


def test_the_timer_box_lists_its_fields_and_output():
    rung = one_rung("on_delay(T1,TD1,preset=3000,unit=Tms)", "C40")
    shown = set(texts(lay_out_rung(rung, M)))
    assert {
        "Timer",
        "(ON Delay)",
        "T1",
        "Not Retained",
        "ms",
        "SetPoint",
        "3000",
        "Current",
        "TD1",
        "Output",
        "Enable",
    } <= shown


def test_a_pinned_box_labels_its_pin_rows():
    rung = one_rung(
        "count_up(CT1,CTD1,preset=100)",
        "C44",
        extra=[(wired("C45"), ".down()"), (wired("C46"), ".reset()")],
    )
    shown = set(texts(lay_out_rung(rung, M)))
    assert {"Up", "Down", "Reset", "Complete"} <= shown


def test_a_drum_numbers_all_16_output_slots_down_each_column():
    text, _title = BOX_RUNGS["Drum"]
    drawing = lay_out_rung(one_rung(text, "C1", extra=PIN_ROWS["Drum"]), M)
    slots = {s.text: s for s in drawing.shapes if isinstance(s, Text) and "=" in s.text}
    assert {"1=C101", "2=C102", "3=", "16="} <= set(slots)
    # 1 to 4 run down the first column, and 5 starts the second.
    assert slots["1=C101"].x == slots["4="].x < slots["5="].x
    assert slots["1=C101"].y < slots["2=C102"].y
    assert slots["1=C101"].y == slots["5="].y


def _pulse_boxes(drawing) -> list[Rect]:
    """Return the empty badge-sized squares: the one-shot marks."""
    return [
        s
        for s in drawing.shapes
        if isinstance(s, Rect) and s.outline == "ink" and not s.fill and s.x2 - s.x1 == M.badge
    ]


def test_a_one_shot_copy_draws_the_pulse_mark_after_its_title():
    plain = lay_out_rung(one_rung("copy(1,DS21)", "C51"), M)
    assert _pulse_boxes(plain) == []
    drawing = lay_out_rung(one_rung("copy(1,DS21,oneshot=1)", "C51"), M)
    (pulse,) = _pulse_boxes(drawing)
    title = next(s for s in drawing.shapes if isinstance(s, Text) and s.text == "Copy")
    assert pulse.x1 > title.x + M.width("Copy", "bold")
    assert title.y <= pulse.y1 < title.y + M.line


def _branch_rung():
    return read_rungs(
        rung_lines([(wired("X001", "X002", "T"), "out(C20)"), (["", "", "X003"], "latch(C21)")])
    )[0]


def test_a_branch_wire_drops_at_the_left_edge_of_its_column():
    drawing = lay_out_rung(_branch_rung(), M)
    pitch = drawing.row_tops[1] - drawing.row_tops[0]
    x = 1 + 2 * M.cell
    assert Line(x, drawing.first_wire, x, drawing.first_wire + pitch) in drawing.shapes


def test_each_coil_sits_on_the_wire_of_its_own_row():
    drawing = lay_out_rung(_branch_rung(), M)
    pitch = drawing.row_tops[1] - drawing.row_tops[0]
    brackets = [s for s in drawing.shapes if isinstance(s, Arc) and s.extent == 140]
    assert {(s.y1 + s.y2) / 2 for s in brackets} == {
        drawing.first_wire,
        drawing.first_wire + pitch,
    }


def test_nicknames_draw_above_their_addresses():
    drawing = lay_out_rung(
        one_rung("out(Y001)", "X001"), M, nicknames={"X001": "Start_Button", "Y001": "Pump"}
    )
    by_text = {s.text: s for s in drawing.shapes if isinstance(s, Text)}
    assert by_text["Start_Button"].color == "nick"
    assert by_text["Start_Button"].y < by_text["X001"].y
    assert by_text["Pump"].y < by_text["Y001"].y


def test_a_nickname_over_the_first_compare_starts_right_of_the_rail():
    drawing = lay_out_rung(
        one_rung("out(Y001)", "DS1==100"), M, nicknames={"DS1": "Tank_Level_Reading"}
    )
    nickname = next(s for s in drawing.shapes if isinstance(s, Text) and s.color == "nick")
    assert nickname.x - M.width(nickname.text, "nick") / 2 > 1


def test_a_nickname_too_long_for_two_lines_is_cut_and_keeps_its_full_text():
    name = "A_Very_Long_Nickname_For_A_Small_Cell_Indeed"
    drawing = lay_out_rung(one_rung("out(Y001)", "X001"), M, nicknames={"X001": name})
    lines = [s for s in drawing.shapes if isinstance(s, Text) and s.color == "nick"]
    assert len(lines) == 2
    assert max(lines, key=lambda s: s.y).text.endswith("…")
    assert all(s.full == name for s in lines)


LONG = "A_Very_Long_Nickname_For_A_Small_Cell_Indeed"


def _nickname_spans(drawing) -> list[tuple[float, float, float]]:
    """Return the left, the right and the height of each nickname."""
    spans = []
    for s in drawing.shapes:
        if isinstance(s, Text) and s.color == "nick":
            half = M.width(s.text, "nick") / 2
            spans.append((s.x - half, s.x + half, s.y))
    return spans


def _assert_apart(drawing) -> None:
    spans = _nickname_spans(drawing)
    assert len(spans) >= 2
    for i, (a1, a2, ay) in enumerate(spans):
        for b1, b2, by in spans[i + 1 :]:
            if ay == by:
                assert a2 <= b1 or b2 <= a1, spans


# Every sample rung: each box, each kind of contact, coil and compare, and a branch.
EVERY_SAMPLE = [
    *(
        rung_lines([(wired("X001"), token), *PIN_ROWS.get(name, [])])
        for name, (token, _title) in BOX_RUNGS.items()
    ),
    rung_lines([(wired("X001", "~X002", "rise(C1)", "fall(C2)"), "out(Y001)")]),
    rung_lines([(wired("immediate(X003)", "~immediate(X004)"), "out(immediate(Y002))")]),
    rung_lines([(wired("DS1==DS2", "DS3>=100", "DF1<1.5", "DS4!=DS5"), "reset(C11)")]),
    rung_lines([(wired("X001"), "latch(C10)")]),
    rung_lines([(wired("X001"), "out(C6..C9)")]),
    rung_lines([(wired("X001"), "reset(C30..C37)")]),
    rung_lines([(wired("X001"), "toggle(C5)")]),
    rung_lines([(wired("X001", "T"), "out(C20)"), (["X002", "|"], ""), (["X003"], "")]),
    rung_lines([(wired("X001", "X002", "T"), "out(C21)"), (["", "", "X003"], "latch(C22)")]),
    rung_lines([(wired("DS1==DS2", "T"), "out(C1)"), (["DS3>=DS4", "|"], "")]),
    rung_lines([(wired("X001"), "out(C1)")], "A comment above the rung, long enough to matter"),
    rung_lines(
        [
            (
                wired("X001"),
                'send(target=ModbusTcpTarget(name="tcp",ip="192.168.1.10",port=502,device_id=1),'
                'remote_start="DS1",source=DS160,sending=C141,success=C142,error=C143,'
                "exception_response=DS170)",
            )
        ]
    ),
]

# One coil of each kind, each a template for its addresses.
COIL_KINDS = {
    "toggle": "toggle(C{n})",
    "immediate": "out(immediate(Y{n:03}))",
    "one-shot": "out(C{n},oneshot=1)",
    "range": "out(C{n}..C{m})",
    "plain": "out(C{n})",
}
# Two coils stacked on one rung, every kind over every kind.
STACKED_COILS = {
    f"{upper} over {lower}": rung_lines(
        [
            (wired("X001", "T"), COIL_KINDS[upper].format(n=10, m=13)),
            (["", "-"], COIL_KINDS[lower].format(n=21, m=24)),
        ]
    )
    for upper in COIL_KINDS
    for lower in COIL_KINDS
}
EVERY_SAMPLE += STACKED_COILS.values()


def _long_names(csv: str) -> dict[str, str]:
    """Return a different long nickname, which wraps onto two lines, for every address in *csv*."""
    addresses = set(re.findall(r"\b(?:X|Y|C|T|CT|SC|DS|DD|DH|DF|TD|CTD|SD|TXT)\d+\b", csv))
    return {a: f"Conveyor_Motor_{a}_Speed" for a in addresses}


def _arc_box(s: Arc) -> tuple[float, float, float, float]:
    """Return the box of the part of *s* that is drawn, not of its whole ellipse."""
    cx, cy = (s.x1 + s.x2) / 2, (s.y1 + s.y2) / 2
    rx, ry = abs(s.x2 - s.x1) / 2, abs(s.y2 - s.y1) / 2
    angles = [math.radians(s.start + s.extent * k / 20) for k in range(21)]
    xs = [cx + rx * math.cos(a) for a in angles]
    ys = [cy - ry * math.sin(a) for a in angles]
    return min(xs), min(ys), max(xs), max(ys)


def _strokes(drawing) -> list[tuple[Any, tuple[float, float, float, float]]]:
    """Return every stroke with its box: lines, the edges of rectangles, ovals, arcs and polygons."""
    strokes = []
    for s in drawing.shapes:
        if isinstance(s, Line):
            half = s.width / 2
            box = (min(s.x1, s.x2) - half, min(s.y1, s.y2) - half)
            strokes.append((s, (*box, max(s.x1, s.x2) + half, max(s.y1, s.y2) + half)))
        elif isinstance(s, Rect):
            for edge in (
                (s.x1, s.y1, s.x2, s.y1),
                (s.x1, s.y2, s.x2, s.y2),
                (s.x1, s.y1, s.x1, s.y2),
                (s.x2, s.y1, s.x2, s.y2),
            ):
                strokes.append((s, (edge[0] - 0.5, edge[1] - 0.5, edge[2] + 0.5, edge[3] + 0.5)))
        elif isinstance(s, Oval):
            strokes.append((s, (s.x1, s.y1, s.x2, s.y2)))
        elif isinstance(s, Arc):
            strokes.append((s, _arc_box(s)))
        elif isinstance(s, Poly):
            xs, ys = s.points[0::2], s.points[1::2]
            strokes.append((s, (min(xs), min(ys), max(xs), max(ys))))
    return strokes


def _sign(s: Text) -> bool:
    """Return True if *s* is drawn inside a contact or coil, such as "=" in a compare or OUT in a coil.

    A Toggle coil holds two signs, OUT over Toggle.
    """
    return s.font == "addr" and s.color == "ink" and s.anchor in ("center", "s", "n")


def _own(text: Text, stroke: Any, box: tuple[float, float, float, float]) -> bool:
    """Return True if *stroke* is part of the shape that *text* is drawn in.

    A sign is drawn in a contact or coil, near it on its wire: the contact's bars and slash, or the
    coil's brackets. A badge letter is drawn in its badge's square.
    """
    if text.font == "badge":
        return (
            isinstance(stroke, Rect)
            and stroke.x1 <= text.x <= stroke.x2
            and (stroke.y1 <= text.y <= stroke.y2)
        )
    if not _sign(text):
        return False
    near = (
        abs((box[0] + box[2]) / 2 - text.x) <= M.cell / 2
        and abs((box[1] + box[3]) / 2 - text.y) <= M.line
    )
    upright_bar = isinstance(stroke, Line) and stroke.x1 == stroke.x2 and stroke.width > 1
    slash = isinstance(stroke, Line) and stroke.x1 != stroke.x2 and stroke.y1 != stroke.y2
    return near and (isinstance(stroke, Arc) or upright_bar or slash)


def _cross(a, b) -> bool:
    """Return True if boxes *a* and *b* share more than a hairline."""
    return min(a[2], b[2]) - max(a[0], b[0]) > 0.5 and min(a[3], b[3]) - max(a[1], b[1]) > 0.5


@pytest.mark.parametrize("measured", [False, True], ids=["full-columns", "measured-columns"])
@pytest.mark.parametrize("csv", EVERY_SAMPLE)
def test_no_text_covers_other_text_or_ink_and_all_stays_inside_the_drawing(csv, measured):
    rung, names = read_rungs(csv)[0], _long_names(csv)
    columns = column_widths([(rung, names)], M) if measured else None
    drawing = lay_out_rung(rung, M, nicknames=names, columns=columns)
    words = [s for s in drawing.shapes if isinstance(s, Text)]
    strokes = _strokes(drawing)
    for i, a in enumerate(words):
        box_a = text_box(a, M)
        for b in words[i + 1 :]:
            # The two words of one Toggle coil share their coil.
            if not (_sign(a) and _sign(b) and a.x == b.x):
                assert not _cross(box_a, text_box(b, M)), (a.text, b.text)
        for stroke, box in strokes:
            if not _own(a, stroke, box):
                assert not _cross(box_a, box), (a.text, stroke)
    x1, y1, x2, y2 = bbox(drawing.shapes, M)
    assert x1 >= 0 and y1 >= 0, (x1, y1)
    assert x2 <= drawing.width and y2 <= drawing.height, (x2, y2, drawing.width, drawing.height)


@pytest.mark.parametrize(
    ("instruction", "cells", "names"),
    [
        ("out(Y001)", ("DS1==DS2",), {"DS1": LONG, "DS2": LONG + "_Too"}),
        ("out(Y001)", ("X001", "DS1==DS2"), {"X001": LONG, "DS1": LONG, "DS2": LONG}),
        ("out(C6..C9)", ("X001",), {"C6": LONG, "C9": LONG + "_Too"}),
        ("out(Y001)", ("X001",), {"X001": LONG, "Y001": LONG + "_Too"}),
        ("out(Y001)", ("X001", "X002"), {"X001": LONG, "X002": LONG, "Y001": LONG}),
    ],
)
def test_nicknames_never_print_on_top_of_each_other(instruction, cells, names):
    _assert_apart(lay_out_rung(one_rung(instruction, *cells), M, nicknames=names))


def test_a_range_coil_gives_its_first_nickname_half_a_column():
    name = "Tank_Level_R"
    assert M.width(name, "nick") < M.cell / 2 - 4
    drawing = lay_out_rung(one_rung("out(C6..C9)", "X001"), M, nicknames={"C6": name})
    assert name in texts(drawing)


def _nick_lines(drawing) -> list[Text]:
    """Return the nickname lines, top line first."""
    return sorted(
        (s for s in drawing.shapes if isinstance(s, Text) and s.color == "nick"), key=lambda s: s.y
    )


def test_a_long_compare_nickname_wraps_even_when_the_other_side_is_a_number():
    # CLICK wraps Oven_Temp_Upper_Limit over DS3 >= 100 onto two lines.
    name = "Oven_Temp_Upper_Limit"
    drawing = lay_out_rung(one_rung("out(Y001)", "DS3>=100"), M, nicknames={"DS3": name})
    top, low = _nick_lines(drawing)
    assert top.text + low.text == name
    assert top.y < low.y
    assert top.full == low.full == name


def test_a_long_nickname_wraps_onto_two_lines_with_nothing_cut():
    name = "Conveyor_Motor_Start"
    assert M.width(name, "nick") > 0.43 * M.cell
    drawing = lay_out_rung(one_rung("out(Y001)", "X001"), M, nicknames={"X001": name})
    lines = _nick_lines(drawing)
    assert [s.text for s in lines] != [name]
    assert "".join(s.text for s in lines) == name
    assert all(M.width(s.text, "nick") <= 0.43 * M.cell + 1 for s in lines)


def test_a_centred_text_is_measured_from_its_middle():
    # Tk's "center" holds an "e", which once made it measure like an east anchor.
    x1, y1, x2, y2 = text_box(Text(100, 50, "OUT", "addr", "ink", "center"), M)
    assert (x1 + x2) / 2 == 100
    assert (y1 + y2) / 2 == 50


def test_a_short_nickname_sits_on_the_lower_line():
    short = lay_out_rung(one_rung("out(Y001)", "X001"), M, nicknames={"X001": "Pump"})
    wrapped = lay_out_rung(
        one_rung("out(Y001)", "X001"), M, nicknames={"X001": "Conveyor_Motor_Start"}
    )
    (one,) = _nick_lines(short)
    assert one.y == _nick_lines(wrapped)[-1].y
    assert one.full == ""


def test_rows_are_close_to_clicks_and_hold_a_two_line_nickname():
    # In CLICK's editor, with 15 px text, a rung's rows are 61 px apart. A row here also holds a
    # two-line nickname above its contact without reaching the contact in the row above.
    rung = read_rungs(rung_lines([(wired("X001", "T"), "out(C1)"), (["X002", "|"], "")]))[0]
    drawing = lay_out_rung(rung, M)
    top, second = drawing.row_tops
    assert 61 <= second - top <= 61 * 1.1
    above = M.bar + 2 + M.line + 2 * M.height("nick")
    assert drawing.first_wire - top >= above
    assert second - drawing.first_wire >= M.bar


def test_a_two_line_nickname_on_the_first_row_stays_inside_the_rung():
    drawing = lay_out_rung(
        one_rung("out(Y001)", "X001"), M, nicknames={"X001": "Conveyor_Motor_Start"}
    )
    top_line = _nick_lines(drawing)[0]
    assert top_line.y - M.height("nick") >= 0


def test_without_nicknames_no_nickname_is_drawn():
    drawing = lay_out_rung(one_rung("copy(DS1,DS20)", "C50"), M)
    assert not any(isinstance(s, Text) and s.color == "nick" for s in drawing.shapes)


def test_marks_put_the_side_colour_behind_the_changed_cells():
    rung = one_rung("out(Y001)", "X001", "X002")
    marks = CellMarks("goes", frozenset({(0, 1)}), frozenset({0}))
    drawing = lay_out_rung(rung, M, marks=marks)
    rects = [s for s in drawing.shapes if isinstance(s, Rect) and s.fill == "mark.goes"]
    assert len(rects) == 2
    # The marks come first, so every other shape draws on top of them.
    assert drawing.shapes[: len(rects)] == rects
    # The marked cell is column B, not column A.
    cell_rect = min(rects, key=lambda r: r.x1)
    assert cell_rect.x1 >= M.cell - 4


def test_a_changed_wire_cell_is_marked():
    rung = one_rung("out(Y001)", "X001", "-", "X002")
    marks = CellMarks("new", frozenset({(0, 1)}))
    drawing = lay_out_rung(rung, M, marks=marks)
    rects = [s for s in drawing.shapes if isinstance(s, Rect) and s.fill == "mark.new"]
    assert len(rects) == 1
    assert rects[0].x1 >= M.cell - 4


def test_a_changed_comment_is_marked_behind_its_text():
    rung = one_rung("out(Y001)", "X001", comment="Fill the tank\nthen stop")
    drawing = lay_out_rung(rung, M, marks=CellMarks("new", comment=True))
    (rect,) = [s for s in drawing.shapes if isinstance(s, Rect) and s.fill == "mark.new"]
    texts = [s for s in drawing.shapes if isinstance(s, Text) and s.color == "comment"]
    # One mark sits behind both lines of the comment, and above the first wire
    assert rect.y1 <= min(t.y for t in texts)
    assert rect.y2 < drawing.first_wire
    # Without the flag, the comment has no mark
    drawing = lay_out_rung(rung, M, marks=CellMarks("new"))
    assert not any(isinstance(s, Rect) and s.fill == "mark.new" for s in drawing.shapes)


def test_no_marks_no_mark_rectangles():
    drawing = lay_out_rung(one_rung("out(Y001)", "X001"), M)
    assert not any(isinstance(s, Rect) and s.fill.startswith("mark.") for s in drawing.shapes)


def _value_marks(drawing, side: str = "new") -> list[Rect]:
    return [s for s in drawing.shapes if isinstance(s, Rect) and s.fill == f"mark.{side}"]


def _text(drawing, text: str, color: str = "ink") -> Text:
    return next(
        s for s in drawing.shapes if isinstance(s, Text) and s.text == text and s.color == color
    )


def _covers(rect: Rect, shape: Text) -> bool:
    x1, y1, x2, y2 = text_box(shape, M)
    return rect.x1 <= x1 and x2 <= rect.x2 and rect.y1 <= y1 and y2 <= rect.y2


def _values(*keys: str, side: str = "new") -> CellMarks:
    return CellMarks(side, values=frozenset((0, key) for key in keys))


@pytest.mark.parametrize("box_max", [None, 210])
def test_a_changed_value_is_marked_and_the_rest_of_its_box_is_not(box_max):
    rung = one_rung("on_delay(T1,TD1,preset=3000,unit=Tms)", "C40")
    drawing = lay_out_rung(rung, M, marks=_values("preset"), box_max=box_max)
    (mark,) = _value_marks(drawing)
    assert _covers(mark, _text(drawing, "3000"))
    for other in ("TD1", "Timer", "ms"):
        assert not _covers(mark, _text(drawing, other))
    # The mark starts and ends on whole pixels
    assert all(float(v).is_integer() for v in (mark.x1, mark.y1, mark.x2, mark.y2))
    # It sits in the output column, behind every other shape
    assert mark in drawing.outputs
    assert drawing.shapes[0] is mark


def test_the_mark_of_a_changed_value_holds_its_nickname():
    rung = one_rung("copy(DS1,DS20)", "C50")
    names = {"DS1": "Tank_Level", "DS20": "Tank_Level_Copy"}
    drawing = lay_out_rung(rung, M, nicknames=names, marks=_values("source", side="goes"))
    (mark,) = _value_marks(drawing, "goes")
    assert _covers(mark, _text(drawing, "DS1"))
    assert _covers(mark, _text(drawing, "Tank_Level", "nick"))
    assert not _covers(mark, _text(drawing, "DS20"))
    assert not _covers(mark, _text(drawing, "Tank_Level_Copy", "nick"))


def test_the_marks_of_two_values_on_one_line_have_the_same_top_and_bottom():
    rung = one_rung("blockcopy(DS30..DS33,DS40..DS43)", "C1")
    # Only the first value has a nickname, which makes it taller
    drawing = lay_out_rung(
        rung, M, nicknames={"DS30": "Batch_Start"}, marks=_values("source_start", "source_end")
    )
    first, second = sorted(_value_marks(drawing), key=lambda r: r.x1)
    assert (first.y1, first.y2) == (second.y1, second.y2)
    assert _covers(first, _text(drawing, "Batch_Start", "nick"))
    assert _covers(second, _text(drawing, "DS33"))


def test_a_changed_done_bit_is_marked_in_the_corner_and_at_the_output():
    rung = one_rung("on_delay(T1,TD1,preset=3000,unit=Tms)", "C40")
    drawing = lay_out_rung(rung, M, marks=_values("done"))
    marks = _value_marks(drawing)
    shown = [s for s in drawing.shapes if isinstance(s, Text) and s.text == "T1"]
    assert len(marks) == len(shown) == 2
    assert all(any(_covers(mark, text) for mark in marks) for text in shown)


@pytest.mark.parametrize(
    ("instruction", "key"),
    [
        # The Timer's kind shows in its title, not as a value
        ("on_delay(T1,TD1,preset=3000,unit=Tms)", "kind"),
        # A coil is not a box, so it has no values to mark one by one
        ("out(Y001)", "operand"),
    ],
)
def test_a_value_that_cannot_be_marked_alone_marks_the_whole_instruction(instruction, key):
    rung = one_rung(instruction, "C40")
    whole = lay_out_rung(rung, M, marks=CellMarks("new", rows=frozenset({0})))
    drawing = lay_out_rung(rung, M, marks=_values(key))
    assert _value_marks(drawing) == _value_marks(whole)
    assert len(_value_marks(drawing)) == 1


def test_a_comment_draws_its_bold_runs_in_the_bold_font():
    assert comment_runs("plain **bold** end") == [
        [("plain ", False), ("bold", True), (" end", False)]
    ]
    drawing = lay_out_rung(one_rung("out(Y001)", "X001", comment="Line one\nwith **bold** text"), M)
    fonts = {s.text: s.font for s in drawing.shapes if isinstance(s, Text)}
    assert fonts["bold"] == "comment_bold"
    assert fonts["Line one"] == "comment"


def test_the_rail_runs_the_full_height():
    drawing = lay_out_rung(one_rung("out(Y001)", "X001", comment="A comment"), M)
    rail = [s for s in drawing.shapes if isinstance(s, Line) and s.x1 == s.x2 == 1]
    assert rail
    assert rail[0].y1 == 0
    assert rail[0].y2 == drawing.height


@pytest.mark.parametrize("token", ["NOP", lc.End()])
def test_an_empty_rung_draws_its_wire_from_the_rail(token):
    rung = lc.Rung([[""] * 31], [token], None)
    drawing = lay_out_rung(rung, M)
    wires = [
        s for s in drawing.shapes if isinstance(s, Line) and s.y1 == s.y2 == drawing.first_wire
    ]
    assert min(w.x1 for w in wires) == 1


@pytest.mark.parametrize(
    ("convert", "word"),
    [
        ("copy(DS1,TXT1,convert=to_text(suppress_zero=1,termination_code=none))", "Suppress"),
        ("copy(DS1,TXT1,convert=to_text(termination_code=none))", "Not Suppress"),
        ("copy(DF1,TXT1,convert=to_text(termination_code=none))", "Real"),
        ("copy(DD1,TXT1,convert=to_text(termination_code=none))", "Not Suppress"),
        ("copy(DH1,TXT1,convert=to_text(termination_code=none))", "Not Suppress"),
        ("copy(DD2,TXT1,convert=to_text(suppress_zero=1,termination_code=none))", "Suppress"),
        ("copy(DF1,TXT1,convert=to_text(exponential=1,termination_code=none))", "Exp."),
        ("copy(TXT1,DS2,convert=to_value)", "Character"),
        ("copy(TXT1,DS2,convert=to_ascii)", "ASCII Code"),
        ("copy(DS1,TXT1,convert=to_binary)", "Binary"),
    ],
)
def test_a_copy_that_converts_shows_its_option(convert, word):
    shown = texts(lay_out_rung(one_rung(convert, "X003"), M))
    assert "Option" in shown
    assert word in shown


def test_a_copy_that_does_not_convert_has_no_option_line():
    assert "Option" not in texts(lay_out_rung(one_rung("copy(TXT1,TXT2)", "X003"), M))


@pytest.mark.parametrize(
    ("token", "rows"),
    [
        (
            "debounce(C7,on_acc=TD1,on_preset=DS1,off_acc=TD2,off_preset=DS2,unit=Tms)",
            {"On Time", "Off Time"},
        ),
        ("timed(C9,on_acc=TD5,on_preset=DS5,unit=Ts)", {"On Time"}),
    ],
)
def test_an_out_mode_draws_its_rows_and_a_bit_output(token, rows):
    drawing = lay_out_rung(one_rung(token, "X002"), M)
    shown = set(texts(drawing))
    assert {"Unit", "Setpoint", "Current", "Output", *rows} <= shown
    assert any(isinstance(s, Oval) for s in drawing.shapes)
    assert not any(isinstance(s, Arc) and s.extent == 140 for s in drawing.shapes)


def test_a_down_counter_draws_no_wire_into_its_empty_first_row():
    # laddercodec gives a down counter an empty first row, above the row of its Down input.
    rung = one_rung("count_down(CT2,CTD2,preset=50)", "C47", extra=[(wired("C48"), ".reset()")])
    assert all(t in ("", "-") for t in rung.conditions[0])
    drawing = lay_out_rung(rung, M)
    box_left = min(s.x1 for s in drawing.shapes if isinstance(s, Rect))
    wires = [
        s
        for s in drawing.shapes
        if isinstance(s, Line) and s.y1 == s.y2 == drawing.first_wire and s.x2 <= box_left
    ]
    assert wires == []


def test_bit_outputs_draw_circles():
    rung = one_rung("search(DS100..DS109 == DS99,result=DS110,found=C80)", "C58")
    drawing = lay_out_rung(rung, M)
    assert any(isinstance(s, Oval) for s in drawing.shapes)
    assert {"Result", "Found", "DS110", "C80"} <= set(texts(drawing))


def test_badge_letters_follow_the_bank():
    assert badge_letter("X001") == "B"
    assert badge_letter("DS1") == "I"
    assert badge_letter("DD1") == "D"
    assert badge_letter("DF1") == "F"
    assert badge_letter("DH1") == "H"
    assert badge_letter("TXT1") == "T"
    assert badge_letter("1.5", "DF1") == "F"


# ---------------------------------------------------------------- boxes with a width limit

_LONG_FORMULA = "DS1 + DS2 + DS3 + DS4 + DS5 + DS6 + DS7 + DS8 + DS9 + DS10 + DS11 + DS12"


def _output_width(drawing) -> float:
    return drawing.width - drawing.output_x


@pytest.mark.parametrize("nickname", ["Main_Tank_Inlet_Valve_Op", "W" * 24])
@pytest.mark.parametrize("kind", [*BOX_RUNGS, "LongMath"])
def test_every_box_fits_in_its_width_limit(kind, nickname):
    if kind == "LongMath":
        text, extra = f"math({_LONG_FORMULA},DS100)", []
    else:
        text, extra = BOX_RUNGS[kind][0], PIN_ROWS.get(kind, [])
    rung = one_rung(text, "X001", extra=extra)
    # Every address has a nickname of 24 characters, the longest that CLICK takes
    found = f"X001 {text} {extra}"
    addresses = re.findall(r"\b(?:DS|DD|DF|DH|CTD|CT|TD|C|T|X|Y)\d+\b", found)
    names = dict.fromkeys(addresses, nickname)
    assert names
    assert _output_width(lay_out_rung(rung, M, nicknames=names, box_max=210)) <= 210


def test_a_box_without_a_limit_is_as_wide_as_click_draws_it():
    rung = one_rung(f"math({_LONG_FORMULA},DS100)", "X001")
    assert _output_width(lay_out_rung(rung, M)) > 400


def test_a_long_formula_wraps_after_its_operators():
    rung = one_rung(f"math({_LONG_FORMULA},DS100)", "X001")
    drawing = lay_out_rung(rung, M, box_max=210)
    lines = [s.text for s in drawing.outputs if isinstance(s, Text) and s.text.startswith("DS")]
    lines = [line for line in lines if line != "DS100"]
    assert len(lines) > 1
    assert all(line.endswith("+") for line in lines[:-1])
    assert " ".join(lines) == _LONG_FORMULA


def _formula_lines(formula: str) -> list[str]:
    """Return the lines of *formula* in a Math box at a 210 px limit."""
    drawing = lay_out_rung(one_rung(f"math({formula},DS100)", "X001"), M, box_max=210)
    texts = [s.text for s in drawing.outputs if isinstance(s, Text) and s.font == "addr"]
    return [text for text in texts if text != "DS100"]


def test_a_formula_wraps_after_mod():
    formula = " MOD ".join(f"DS{n}" for n in range(1, 13))
    lines = _formula_lines(formula)
    assert len(lines) > 1
    assert all(line.endswith("MOD") for line in lines[:-1])
    assert " ".join(lines) == formula


def test_a_formula_never_wraps_between_a_sign_and_its_number():
    formula = " + ".join(f"DS{n} * ( -5 )" for n in range(1, 9))
    lines = _formula_lines(formula)
    assert len(lines) > 1
    for line in lines[:-1]:
        assert line.endswith("+") or line.endswith("*"), line
        assert not line.endswith("-")
    assert " ".join(lines) == formula


def test_a_narrow_box_stacks_its_fields_under_their_names():
    rung = one_rung("blockcopy(DS30..DS33,DS40..DS43)", "X001")
    wide = lay_out_rung(rung, M)
    narrow = lay_out_rung(rung, M, box_max=150)
    assert _output_width(narrow) <= 150
    # Every value is still drawn, one under the other
    assert {"DS30", "DS33", "DS40", "DS43"} <= set(texts(narrow))
    assert narrow.height > wide.height


def test_a_nickname_too_long_for_its_box_is_cut_and_keeps_the_whole_name():
    long_name = "Main_Tank_Inlet_Valve_Open_Feedback_Timer"
    rung = one_rung("copy(DS1,DS20)", "X001")
    drawing = lay_out_rung(rung, M, nicknames={"DS1": long_name}, box_max=210)
    (shown,) = [s for s in drawing.shapes if isinstance(s, Text) and s.font == "nick"]
    assert shown.text.endswith("…")
    assert shown.full == long_name
    assert _output_width(drawing) <= 210


def test_a_drum_too_wide_for_its_limit_keeps_the_steps_that_fit():
    outputs = ",".join(f"C{n}" for n in range(101, 117))
    steps = ",".join(["[" + ",".join(["1"] * 16) + "]"] * 2)
    rung = one_rung(
        f"event_drum(outputs=[{outputs}],events=[C111,C112],pattern=[{steps}],current_step=DS120,"
        "completion_flag=C120)",
        "X001",
        extra=[(wired("C1"), ".reset()")],
    )
    whole = lay_out_rung(rung, M)
    cut = lay_out_rung(rung, M, box_max=210)
    squares = [s for s in cut.shapes if isinstance(s, Rect) and s.x2 - s.x1 == M.badge]
    assert _output_width(cut) <= 210
    assert "…" in texts(cut)
    assert 0 < len(squares) < len([s for s in whole.shapes if isinstance(s, Rect)])


# ---------------------------------------------------------------- the marks of changed cells


def _marks(drawing) -> list[Rect]:
    return [s for s in drawing.shapes if isinstance(s, Rect) and s.fill.startswith("mark.")]


def _new(*cells: tuple[int, int]) -> CellMarks:
    return CellMarks("new", cells=frozenset(cells))


def test_marks_of_contacts_side_by_side_fill_their_cells_and_line_up():
    drawing = lay_out_rung(one_rung("out(C1)", "X001", "X002"), M, marks=_new((0, 0), (0, 1)))
    first, second = sorted(_marks(drawing), key=lambda r: r.x1)
    assert (first.y1, first.y2) == (second.y1, second.y2)
    assert first.y1 == drawing.row_tops[0]
    assert first.x2 == second.x1


def test_marks_of_contacts_in_rows_one_above_the_other_meet():
    rung = read_rungs(rung_lines([(wired("X001", "T"), "out(C1)"), (["X002"], "")]))[0]
    drawing = lay_out_rung(rung, M, marks=_new((0, 0), (1, 0)))
    upper, lower = sorted(_marks(drawing), key=lambda r: r.y1)
    assert upper.y1 == drawing.row_tops[0]
    assert upper.y2 == lower.y1 == drawing.row_tops[1]
    assert (upper.x1, upper.x2) == (lower.x1, lower.x2)


def test_a_contact_in_a_row_that_a_box_makes_taller_fills_the_whole_row():
    rung = read_rungs(
        rung_lines([(wired("X001", "T"), f"math({_LONG_FORMULA},DS100)"), (["X002"], "")])
    )[0]
    drawing = lay_out_rung(rung, M, box_max=210, marks=_new((0, 0)))
    (mark,) = _marks(drawing)
    top, second = drawing.row_tops
    assert second - top > M.row
    assert (mark.y1, mark.y2) == (top, second)


def test_a_changed_junction_gets_two_bands_that_meet_at_its_corner():
    rung = read_rungs(rung_lines([(wired("X001", "T"), "out(C1)"), (["X002"], "")]))[0]
    drawing = lay_out_rung(rung, M, marks=_new((0, 1)))
    across, down = sorted(_marks(drawing), key=lambda r: r.y2 - r.y1)
    assert across.y2 - across.y1 == down.x2 - down.x1
    assert down.x1 < across.x1 < down.x2
    assert down.y1 == across.y1
    assert down.y2 > drawing.row_tops[1]


def test_a_changed_contact_with_a_wire_down_marks_its_cell_and_the_wire():
    rung = read_rungs(rung_lines([(wired("X001", "T:X002"), "out(C1)"), (["", "X003"], "")]))[0]
    drawing = lay_out_rung(rung, M, marks=_new((0, 1)))
    cell, band = sorted(_marks(drawing), key=lambda r: r.x2 - r.x1, reverse=True)
    assert cell.y1 == drawing.row_tops[0]
    assert cell.y2 == drawing.row_tops[1]
    # The cell's mark reaches out to the band's edge, so the two make one straight edge
    assert cell.x1 == band.x1
    assert band.y2 > drawing.row_tops[1]
    # The wire down runs at the column's left edge, with as many pixels of band on each side
    x = 1 + M.cell
    assert x - band.x1 == band.x2 - (x + 1)


def test_a_contact_away_from_a_band_keeps_its_cell():
    # The T's wire runs down from row 0 to row 1 only. The contacts on row 2 stay as wide as
    # their cells.
    rows = [(wired("X001", "T"), "out(C1)"), (["X002"], ""), (["X003", "X004"], "")]
    rung = read_rungs(rung_lines(rows))[0]
    drawing = lay_out_rung(rung, M, marks=_new((0, 1), (2, 0), (2, 1)))
    row_two = sorted(
        (r for r in _marks(drawing) if r.y1 == drawing.row_tops[2]), key=lambda r: r.x1
    )
    assert [(r.x1, r.x2) for r in row_two] == [(1, 1 + M.cell), (1 + M.cell, 1 + 2 * M.cell)]


def test_a_band_holds_its_wire_in_the_middle():
    rung = read_rungs(rung_lines([(wired("X001", "T"), "out(C1)"), (["X002"], "")]))[0]
    drawing = lay_out_rung(rung, M, marks=_new((0, 1)))
    across, down = sorted(_marks(drawing), key=lambda r: r.y2 - r.y1)
    # A wire of 1 px covers the pixels from its position to its position + 1
    assert drawing.first_wire - across.y1 == across.y2 - (drawing.first_wire + 1)
    assert across.x1 - down.x1 == down.x2 - (across.x1 + 1)


def test_a_contact_beside_a_changed_wire_down_reaches_the_band_edge():
    rung = read_rungs(rung_lines([(wired("X001", "T"), "out(C1)"), (["X002"], "")]))[0]
    drawing = lay_out_rung(rung, M, marks=_new((0, 1), (1, 0)))
    marks = _marks(drawing)
    down = max(marks, key=lambda r: (r.y2 - r.y1) / (r.x2 - r.x1))
    cell = next(r for r in marks if r.y1 == drawing.row_tops[1])
    assert cell.x2 == down.x2


def test_a_changed_contact_on_the_last_row_gets_one_mark():
    rung = read_rungs(rung_lines([(wired("X001", "T"), "out(C1)"), (["X002"], "")]))[0]
    drawing = lay_out_rung(rung, M, marks=_new((1, 0)))
    (mark,) = _marks(drawing)
    assert mark.y1 == drawing.row_tops[1]


def test_a_contacts_middle_has_as_many_empty_pixels_on_each_side():
    # In Tk, a 2 px line at x covers the pixels x - 1 and x, and a 1 px line at x covers x
    rung = read_rungs(rung_lines([(wired("rise(X001)"), "out(C1)")]))[0]
    drawing = lay_out_rung(rung, M)
    lines = [s for s in drawing.shapes if isinstance(s, Line) and s.x1 == s.x2]
    left, right = sorted(s.x1 for s in lines if s.width == 2)
    (shaft,) = [s.x1 for s in lines if s.width == 1 and left < s.x1 < right]
    assert shaft - (left + 1) == (right - 2) - shaft


@pytest.mark.parametrize("columns", [None, [201.0], [201.5], [237.0]])
def test_a_compare_sign_sits_the_same_way_between_its_bars_at_any_column_width(columns):
    # An odd column width puts the cell's middle on a half pixel. Tk rounds a half pixel one way
    # for a line and another way for text, so the middle is rounded to a whole pixel first.
    rung = read_rungs(rung_lines([(wired("DS1>5"), "out(C1)")]))[0]
    drawing = lay_out_rung(rung, M, columns=columns)
    left, right = sorted(s.x1 for s in drawing.shapes if isinstance(s, Line) and s.width == 2)[:2]
    (sign,) = [s for s in drawing.shapes if isinstance(s, Text) and s.text == ">"]
    assert left == int(left)
    # The sign sits as far from the left bar as from the right one
    assert sign.x - left == right - sign.x


# ---------------------------------------------------------------- live values


def live_fills(drawing) -> list[str]:
    return [s.fill for s in drawing.shapes if isinstance(s, Rect) and s.fill.startswith("live.")]


def test_a_contact_and_a_coil_show_whether_they_pass_power():
    rung = one_rung("out(Y001)", "X001", "~X002", "X003")
    live = RungLive({(0, 0): CellLive(True), (0, 1): CellLive(False)}, {0: False})
    assert live_fills(lay_out_rung(rung, M, live=live)) == ["live.on", "live.off", "live.off"]
    assert live_fills(lay_out_rung(rung, M)) == []


def test_a_compare_shows_the_value_of_each_word_and_its_column_has_room():
    rung = one_rung("out(Y001)", "DS1==DS2")
    live = RungLive({(0, 0): CellLive(False, {"DS1": "-12345", "DS2": "7"})})
    columns = column_widths([(rung, {})], M, live)
    assert columns[0] > column_widths([(rung, {})], M)[0]
    drawing = lay_out_rung(rung, M, columns=columns, live=live)
    left, right = (
        next(s for s in drawing.shapes if isinstance(s, Text) and s.text == text)
        for text in ("DS1 = -12345", "DS2 = 7")
    )
    assert text_box(left, M)[2] < text_box(right, M)[0], "the two sides do not overlap"


def test_a_box_shows_the_values_that_it_read_and_no_others():
    rung = one_rung("copy(DS1,DS2)", "X001")
    live = RungLive({}, {0: True}, {0: {"DS1": "5"}})
    drawing = lay_out_rung(rung, M, live=live)
    assert "DS1 = 5" in texts(drawing) and "DS2" in texts(drawing)
    assert live_fills(drawing) == ["live.on"]


def test_each_address_has_a_spot_that_covers_its_text_and_its_contact():
    rung = one_rung("copy(DS1,DS2)", "X001", "DS3==5")
    live = RungLive({(0, 1): CellLive(True, {"DS3": "5"})})
    drawing = lay_out_rung(rung, M, live=live, nicknames={"X001": "StartTheMotor"})
    spots = {s.address: s for s in address_spots(drawing, M)}
    assert set(spots) == {"X001", "DS1", "DS2", "DS3"}, "a constant has no spot"
    contact = spots["X001"]
    assert contact.y1 < contact.y2 and contact.y2 >= drawing.first_wire, "down to the wire"
    name = next(
        s
        for s in drawing.shapes
        if isinstance(s, Text) and s.address == "X001" and s.font == "nick"
    )
    left, top, right, _bottom = text_box(name, M)
    assert contact.y1 <= top and contact.x1 <= left and right <= contact.x2, "round the nickname"
    source, target = spots["DS1"], spots["DS2"]
    assert source.y2 <= target.y1 or target.y2 <= source.y1, "the lines of a box do not overlap"
