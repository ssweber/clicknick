"""Tests of the match between pyrung's answer to ``why`` and CLICK's rungs, with no simulation.

The user checks in ``user_checks/test_simulator_why.py`` ask a real simulation.
"""

from __future__ import annotations

from typing import Any

import pytest
from ladder.drawing_samples import read_rungs, rung_lines, wired

from clicknick.ladder.drawing import CellLive
from clicknick.services.why_rungs import (
    Ladder,
    LadderProgram,
    explain,
    output_rows,
    rung_live,
    rung_spans,
    show_value,
)

ADDRESSES = {"Go": "X001", "Seen": "C1", "Early": "Y001", "Late": "Y002", "Level": "DS1"}


def address(tag: str) -> str:
    return ADDRESSES.get(tag, tag)


def contact(kind: str, tag: str, on: bool | None, value: Any = None, *rest: str) -> dict[str, Any]:
    """Return a contact as pyrung sends it. *rest* is the operator and the constant of a compare."""
    return {
        "kind": kind, "operands": [tag, *rest[1:]], "operator": rest[0] if rest else None,
        "immediate": False, "tags": [tag], "values": [value], "known": True, "on": on,
    }  # fmt: skip


def entry(writes: list[str], contacts: list[dict[str, Any]], **changes: Any) -> dict[str, Any]:
    return {
        "subroutine": None, "rung_index": 0, "branch": [], "run": 1, "source_file": "main.py",
        "source_line": 1, "powered": True, "ran": True, "leads_to": writes, "writes": writes,
        "instructions": [f"out({name})" for name in writes], "others": 0, "contacts": contacts,
        "pins": {}, "reads": [], "label": "r1", "lines": ["out(...)", "..."], **changes,
    }  # fmt: skip


def answer(*rungs: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {
        "effect": {"tag": "Early", "scan": 7, "from": None, "to": True}, "rungs": list(rungs),
        "forced": {}, "force_pending": {}, "changing": {}, "stopped": False, "ran": True,
        **changes,
    }  # fmt: skip


def branches():
    """Return a rung with the contact ~C1 in two branches, and a coil between them that sets C1."""
    rows = [
        (["X001", "T:~C1", *["-"] * 29], "out(Y001)"),
        (["", "T", *["-"] * 29], "latch(C1)"),
        (["", "~C1", *["-"] * 29], "out(Y002)"),
    ]
    return read_rungs(rung_lines(rows))[0]


def test_each_contact_feeds_the_outputs_that_its_wires_reach():
    assert output_rows(branches()) == {
        (0, 0): frozenset({0, 1, 2}),
        (0, 1): frozenset({0}),
        (2, 1): frozenset({2}),
    }


def test_a_contact_that_is_in_two_branches_takes_its_state_from_its_own_branch():
    go = contact("no", "Go", True, True)
    early = entry(["Early"], [go, contact("nc", "Seen", True, False)], branch=[0])
    late = entry(["Late"], [go, contact("nc", "Seen", False, True)], branch=[2], powered=False)

    both = rung_live(branches(), [early, late], address)
    assert both.cells == {
        (0, 0): CellLive(True), (0, 1): CellLive(True), (2, 1): CellLive(False),
    }  # fmt: skip
    assert both.rows == {0: True, 2: False}

    one = rung_live(branches(), [late], address)
    assert (0, 1) not in one.cells, "the answer says nothing about the first branch"


@pytest.mark.parametrize("name", ["count_up", "count_down"])
def test_the_contacts_of_a_counter_and_its_reset_have_a_state(name):
    """A Count Down has an empty row above its main input. A Count Up has none."""
    lines = rung_lines([(wired("X001"), f"{name}(CT1,CTD1,preset=5)"), (wired("C1"), ".reset()")])
    (rung,) = read_rungs(lines)
    asked = entry(
        ["CT1"],
        [contact("no", "Go", True)],
        pins={"reset": {"contacts": [contact("no", "Seen", False)]}},
    )
    live = rung_live(rung, [asked], address)
    assert [live.cells[at].on for at in sorted(live.cells)] == [True, False]


def test_a_contact_that_two_entries_disagree_about_has_no_state():
    first = entry(["Early"], [contact("no", "Go", True, True)])
    second = entry(["Late"], [contact("no", "Go", False, False)])
    assert rung_live(branches(), [first, second], address).cells[(0, 0)] == CellLive(None)


@pytest.mark.parametrize(
    ("cell", "constant"),
    [("DS1==1", "1"), ("DS1==1", "1.0"), ("DH1==Ah", "10"), ('TXT1=="A"', "'A'")],
)
def test_a_constant_matches_however_it_is_written(cell, constant):
    rung = read_rungs(rung_lines([(wired(cell), "out(Y001)")]))[0]
    tag = cell.split("=")[0]
    live = rung_live(
        rung, [entry(["Early"], [contact("compare", tag, True, 1, "==", constant)])], address
    )
    assert live.cells[(0, 0)].on is True


def test_compares_with_the_same_address_do_not_mix():
    rows = [(["DS1==1", "T", *["-"] * 29], "out(Y001)"), (["DS1==2", *[""] * 30], "")]
    rung = read_rungs(rung_lines(rows))[0]
    both = [
        contact("compare", "Level", False, 2, "==", "1"),
        contact("compare", "Level", True, 2, "==", "2"),
    ]
    assert rung_live(rung, [entry(["Early"], both)], address).cells == {
        (0, 0): CellLive(False, {"DS1": "2"}),
        (1, 0): CellLive(True, {"DS1": "2"}),
    }


LOOP = """\
with Program() as logic:
    comment('Total')
    with rung(Go):  # R1
        with forloop(3):
            comment('Inside')
            math(Total + 1, Total)
            with rung(Seen):
                latch(Late)

    with rung(
        Go,
    ):  # R5
        out(Early)
    with rung().continued():
        out(Late)
"""


def loop_rungs(*after: str):
    """Return the CLICK rungs of ``LOOP``: a For, its two rungs, then *after*."""
    rows = ["for(3)", "math(DS1 + 1,DS1,mode=decimal)", "latch(Y002)", *after]
    return tuple(read_rungs("".join(rung_lines([(wired(), text)]) for text in rows)))


def test_click_counts_the_for_its_rungs_and_the_next():
    rungs = loop_rungs("next()", "out(Y001)")
    program = LadderProgram(rungs, rung_spans(LOOP, rungs))
    lines = {3: 1, 6: 2, 7: 3, 8: 3, 10: 5, 13: 5, 14: 5, 1: None, None: None}
    assert {line: program.number_at(line) for line in lines} == lines


def test_a_loop_that_does_not_line_up_with_click_keeps_the_number_of_its_for():
    rungs = loop_rungs("out(Y001)", "next()")
    program = LadderProgram(rungs, rung_spans(LOOP, rungs))
    assert program.number_at(7) == 1


def ladder() -> Ladder:
    rung = branches()
    source = "with rung(Go):  # R1\n    out(Early)\n"
    return Ladder({"": LadderProgram((rung,), rung_spans(source, (rung,)))}, {"Y001": "Early"})


def test_the_branches_of_a_rung_share_one_drawing():
    early, late = entry(["Early"], [], branch=[0]), entry(["Late"], [], branch=[2])
    found = explain("Y001", answer(early, late), ladder(), address)
    assert (found.nickname, found.value, found.scan) == ("Early", "ON", 7)
    assert [rung.title for rung in found.rungs] == ["Main Program, rung 1"]

    twice = explain("Y001", answer(early, {**early, "run": 2}), ladder(), address)
    assert [rung.title for rung in twice.rungs] == [
        "Main Program, rung 1",
        "Main Program, rung 1 (call 2 in the scan)",
    ]


def test_without_a_ladder_the_answer_has_the_text_and_says_why():
    found = explain("Y001", answer(entry(["Early"], [])), None, address)
    assert found.rungs[0].rung is None and found.rungs[0].lines == ("out(...)", "...")
    assert "cannot draw" in found.notes[0]


def test_the_notes_name_forces_and_stop():
    why = answer(forced={"Early": False}, force_pending={"Level": 3}, stopped=True, ran=False)
    assert explain("Y001", why, ladder(), address).notes == (
        "The PLC is in STOP. These are the rungs of the last scan.",
        "The simulation cannot repeat this scan, so the rungs show the values after it.",
        "Y001 Early is forced OFF. A rung cannot change it.",
        "DS1 is forced 3 from the next scan.",
        "No rung writes this address.",
    )


def test_in_stop_before_any_scan_the_note_names_no_last_scan():
    effect = {"tag": "Early", "scan": 0, "from": None, "to": False}
    why = answer(entry(["Early"], []), stopped=True, effect=effect)
    assert explain("Y001", why, ladder(), address).notes == (
        "The PLC is in STOP, and no scan has run yet.",
    )


def test_the_rungs_that_write_the_address_are_direct():
    why = answer(
        entry(["Early"], []), entry(["Seen"], []), entry(["Early"], [], powered=False)
    )  # fmt: skip
    assert [r.direct for r in explain("Y001", why, None, address).rungs] == [True, False, True]


def test_the_calls_of_a_rung_that_the_scan_did_not_reach_are_direct():
    """The rung cannot say why it did not run. The call does, and a return above the rung."""

    def call(name: str, **changes: Any) -> dict[str, Any]:
        texts = [f'call("{name}")']
        return entry([], [], leads_to=["a call"], instructions=texts, **changes)

    def rungs(ran: bool) -> list[dict[str, Any]]:
        return [
            entry(["Early"], [], subroutine="Mixer", ran=ran),
            entry([], [], subroutine="Mixer", leads_to=["a return"]),
            call("Mixer", subroutine="Outer", ran=ran),
            call("Outer"),
            call("Other"),
            entry(["Seen"], []),
        ]

    def direct(ran: bool) -> list[bool]:
        return [r.direct for r in explain("Y001", answer(*rungs(ran)), None, address).rungs]

    assert direct(ran=True) == [True, False, False, False, False, False]
    assert direct(ran=False) == [True, True, True, True, False, False]


@pytest.mark.parametrize(
    ("crumb", "since"),
    [
        ({"scan": 4, "kind": "same"}, 4),
        ({"scan": 7, "kind": "changed"}, None),
        ({"scan": 0, "kind": "same"}, None),
        ({"scan": None, "kind": "same"}, None),
        (None, None),
    ],
)
def test_the_answer_names_the_earlier_scan_that_set_the_value(crumb, since):
    """The answer is about scan 7. Scan 0 means that the history does not hold the change."""
    effect = {"tag": "Early", "scan": 7, "from": None, "to": True, "crumb": crumb}
    why = answer(entry(["Early"], []), effect=effect)
    assert explain("Y001", why, None, address).since == since


def test_every_rung_is_direct_if_none_says_that_it_writes_the_address():
    why = answer(entry(["Seen"], []), entry(["Late"], []))
    assert all(r.direct for r in explain("Y001", why, None, address).rungs)


def test_values_read_as_click_shows_them():
    shown = [show_value(a, v) for a, v in [("DH1", 10), ("DF1", 2.5), ("TXT1", "A"), ("DS1", -3)]]
    assert shown == ["Ah", "2.5", '"A"', "-3"]
    assert show_value("DS1", None) == "?"


def test_the_trace_ends_at_an_input():
    notes = explain("X001", answer(), ladder(), address).notes
    assert notes == ("X001 is an input, and no rung writes it. The trace ends here.",)
