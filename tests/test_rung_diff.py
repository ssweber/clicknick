"""rung_diff: compare a ladder CSV bundle with CLICK's saved program, rung by rung."""

from __future__ import annotations

import copy
import dataclasses
import json
import random
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from laddercodec import (
    CSV_HEADER,
    Call,
    Coil,
    CompareContact,
    Contact,
    Copy,
    CsvWriteError,
    End,
    Fill,
    Math,
    RawInstruction,
    Return,
    Rung,
    Tee,
    Timer,
    Undecoded,
    marker_rung,
    read_csv,
    write_csv,
)

from clicknick.data.data_source import CsvDataSource
from clicknick.ladder.drawing import CellMarks
from clicknick.ladder.program import (
    STAND_IN_COMMENT,
    LegacyEncoding,
    UnreadComment,
    empty_rung,
    unreadable_copy,
    write_legacy_encodings,
    write_unread_comments,
)
from clicknick.services import rung_diff
from clicknick.services.rung_diff import (
    BundleComparison,
    BundleSources,
    LostEnds,
    PasteStep,
    ProgramChange,
    ShownRung,
    carry_skipped,
    cell_marks,
    click_nicknames,
    compare_bundle,
    compare_rungs,
    difference_markdown,
    difference_panes,
    format_group,
    load_bundle,
    lost_ends,
    paste_groups,
    program_panes,
    recompare,
    render_diff,
    respaced_comments,
    rung_text,
    step_rungs,
)


def _rungs(*coils: str) -> list[Rung]:
    return [
        Rung(
            conditions=[["-"] * 31],
            instructions=[Coil(coil)],
            comment=None,
        )
        for coil in coils
    ]


def _commented(*comments: str) -> list[Rung]:
    return [
        Rung(conditions=[["-"] * 31], instructions=[""], comment=comment) for comment in comments
    ]


def _bundle(root: Path, programs: dict[str, list[Rung]], *, index: bool = False) -> Path:
    """Write {relative name: rungs} the way program_save writes its output."""
    for name, rungs in programs.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        write_csv(path, rungs, index=index)
    return root


def _compare(proposed: Path, current: Path) -> BundleComparison:
    return compare_bundle(load_bundle(proposed), current)


def _program(*rungs: tuple[str, str, str]) -> str:
    lines = ["from pyrung import Program, comment, copy, rung", "", "with Program() as logic:"]
    for number, label, instruction in rungs:
        lines.extend(
            [
                f"    comment({label!r})",
                f"    with rung(C1):  # R{number}",
                f"        {instruction}",
                "",
            ]
        )
    return "\n".join(lines)


def _sources(text: str, rung_lines: dict[int, list[int]] | None = None) -> BundleSources:
    return BundleSources({"main.csv": text}, {"main.csv": rung_lines} if rung_lines else {})


# ---------------------------------------------------------------------------
# Loading and comparing a bundle
# ---------------------------------------------------------------------------


def test_reports_changed_unchanged_and_new_programs(tmp_path: Path) -> None:
    # CLICK's copy has the rung index column, the same as the workspace writes it.
    current = _bundle(
        tmp_path / "current",
        {
            "main.csv": _rungs("Y001", "Y002"),
            "subroutines/Fill.csv": _rungs("Y003"),
            "subroutines/Drain.csv": _rungs("Y004"),
        },
        index=True,
    )
    proposed = _bundle(
        tmp_path / "proposed",
        {
            "main.csv": _rungs("Y001", "Y002"),
            "subroutines/fill.csv": _rungs("Y003"),  # The names match without regard to case.
            "subroutines/Drain.csv": _rungs("Y004", "Y005"),
            "subroutines/Rinse.csv": _rungs("Y006"),  # This program is not in CLICK yet.
        },
    )

    comparison = _compare(proposed, current)

    assert {name: change.differs for name, change in comparison.changes.items()} == {
        "main.csv": False,
        "subroutines/fill.csv": False,
        "subroutines/Drain.csv": True,
        "subroutines/Rinse.csv": True,
    }
    assert comparison.changes["subroutines/Drain.csv"].changed == (2,)
    assert comparison.changes["subroutines/Rinse.csv"].changed == (1,)
    assert comparison.missing_in_click == {"subroutines/Rinse.csv"}


def test_a_tcp_address_with_leading_zeros_matches_clicks_form(tmp_path: Path) -> None:
    """laddercodec 0.5.0 reads ``192.168.001.010`` as CLICK's dialog saves it, ``192.168.1.10``."""
    from laddercodec import read_csv

    def receive(ip: str) -> str:
        cells = ",".join(["R", "C10", *["-"] * 30])
        target = f'ModbusTcpTarget(name=""tcp"",ip=""{ip}"",port=502,device_id=1)'
        instruction = (
            f'"receive(target={target},remote_start=""C1"",dest=C11..C15,receiving=C1,'
            'success=C2,error=C3,exception_response=DS100)"'
        )
        header = ",".join(["marker", *"ABCDEFGHIJKLMNOPQRSTUVWXYZ", "AA", "AB", "AC", "AD", "AE"])
        return f"{header},AF\n{cells},{instruction}\n"

    plain = tmp_path / "plain.csv"
    plain.write_text(receive("192.168.1.10"), encoding="utf-8")
    current = _bundle(tmp_path / "current", {"main.csv": read_csv(plain)}, index=True)
    proposed = tmp_path / "proposed"
    proposed.mkdir()
    (proposed / "main.csv").write_text(receive("192.168.001.010"), encoding="utf-8")

    comparison = _compare(proposed, current)

    assert comparison.changes["main.csv"].differs is False


def test_lists_programs_only_in_click(tmp_path: Path) -> None:
    current = _bundle(
        tmp_path / "current",
        {
            "main.csv": _rungs("Y001"),
            "subroutines/Fill.csv": _rungs("Y002"),
            "subroutines/Old Alarm.csv": _rungs("Y003", "Y004"),
        },
    )
    proposed = _bundle(
        tmp_path / "proposed",
        {"main.csv": _rungs("Y001"), "subroutines/FILL.csv": _rungs("Y002")},
    )

    comparison = _compare(proposed, current)

    assert list(comparison.only_in_click) == ["subroutines/Old Alarm.csv"]
    assert comparison.only_in_click["subroutines/Old Alarm.csv"].removed == (1, 2)
    assert "subroutines/Old Alarm.csv" not in comparison.changes


def test_loads_subroutines_before_main(tmp_path: Path) -> None:
    folder = _bundle(
        tmp_path,
        {"main.csv": _rungs("Y001", "Y002"), "subroutines/Fill.csv": _rungs("Y003")},
    )
    (folder / "nicknames.csv").write_text("", encoding="utf-8")

    programs = load_bundle(folder)

    assert [(program.name, program.rung_count) for program in programs] == [
        ("subroutines/Fill.csv", 1),
        ("main.csv", 2),
    ]


def test_folder_without_main_is_not_compared(tmp_path: Path) -> None:
    current = _bundle(
        tmp_path / "current",
        {"main.csv": _rungs("Y001"), "subroutines/Fill.csv": _rungs("Y002")},
    )
    fixtures = _bundle(tmp_path / "fixtures", {"coil.csv": _rungs("Y001")})

    assert _compare(fixtures, current) == BundleComparison()


def test_unreadable_program_is_unknown(tmp_path: Path) -> None:
    current = _bundle(tmp_path / "current", {"main.csv": _rungs("Y001")})
    proposed = _bundle(tmp_path / "proposed", {"main.csv": _rungs("Y001")})
    (proposed / "subroutines").mkdir()
    (proposed / "subroutines" / "Broken.csv").write_text("not,a,ladder\n", encoding="utf-8")

    programs = load_bundle(proposed)
    comparison = compare_bundle(programs, current)

    broken = next(program for program in programs if program.name == "subroutines/Broken.csv")
    assert broken.rungs is None
    assert broken.error
    assert list(comparison.changes) == ["main.csv"]
    assert comparison.missing_in_click == {"subroutines/Broken.csv"}


def test_comparison_outlives_the_folder(tmp_path: Path) -> None:
    # A CLICK save regenerates the workspace and removes csv_output/.
    current = _bundle(tmp_path / "current", {"main.csv": _rungs("Y001")})
    proposed = _bundle(tmp_path / "proposed", {"main.csv": _rungs("Y001", "Y002")})
    programs = load_bundle(proposed)
    (proposed / "main.csv").unlink()

    assert compare_bundle(programs, current).changes["main.csv"].changed == (2,)


# ---------------------------------------------------------------------------
# Comments that program_save left out
# ---------------------------------------------------------------------------


def test_a_rung_whose_comment_the_save_left_out_stays_equal_and_readable(tmp_path: Path) -> None:
    programs = {"main.csv": _rungs("Y001", "Y002"), "subroutines/Fill.csv": _rungs("Y003")}
    current = _bundle(tmp_path / "current", programs)
    write_unread_comments(
        current,
        [
            UnreadComment("main.csv", "Main Program", 2),
            UnreadComment("subroutines/Fill.csv", "Fill", None),
        ],
    )
    proposed = _bundle(tmp_path / "proposed", programs)

    comparison = _compare(proposed, current)

    main, fill = comparison.changes["main.csv"], comparison.changes["subroutines/Fill.csv"]
    assert not main.differs
    assert not main.unreadable
    assert main.unread_comments_before == (2,)
    assert main.unread_comments_after == ()
    assert not fill.differs
    assert fill.unread_comments_before == (None,)


def test_the_proposals_own_record_names_the_rungs_that_arrive_without_a_comment(
    tmp_path: Path,
) -> None:
    """Compare with > Other CLICK window copies that window's save with program_save."""
    current = _bundle(tmp_path / "current", {"main.csv": _rungs("Y001")})
    proposed = _bundle(tmp_path / "proposed", {"main.csv": _rungs("Y001", "Y002", "Y003")})
    # Rung 9 is past the proposal's last rung
    write_unread_comments(
        proposed,
        [UnreadComment("main.csv", "Main Program", 2), UnreadComment("main.csv", "Main", 9)],
    )

    change = _compare(proposed, current).changes["main.csv"]

    assert change.unread_comments_before == ()
    assert change.unread_comments_after == (2,)
    [step] = change.steps()
    assert step == PasteStep((2, 3))
    assert change.unread_comments_in(step) == ((), (2,))


def test_a_step_that_deletes_a_moved_rung_erases_its_unread_comment(tmp_path: Path) -> None:
    click = _rungs("Y001", "Y002", "Y003", "Y004")
    current = _bundle(tmp_path / "current", {"main.csv": click})
    write_unread_comments(current, [UnreadComment("main.csv", "Main Program", 1)])
    # The user moved rung 1 below rung 3
    proposed = _bundle(tmp_path / "proposed", {"main.csv": [*click[1:3], click[0], click[3]]})

    change = _compare(proposed, current).changes["main.csv"]

    delete, insert = change.steps()
    assert delete == PasteStep(delete=(1,), block=0)
    assert change.unread_comments_in(delete) == ((1,), ())
    assert insert == PasteStep((3,), above=3, block=1)
    assert change.unread_comments_in(insert) == ((), ())


def test_most_rungs_counts_the_larger_side_of_each_difference() -> None:
    click = _rungs("Y001", "Y002", "Y003", "Y004")
    # Rungs 2 and 3 become three rungs, and one rung is added at the end
    change = compare_rungs(click, _rungs("Y001", "Y007", "Y008", "Y009", "Y004", "Y010"))
    assert change.most_rungs == 6
    assert compare_rungs(click, click).most_rungs == 4
    assert compare_rungs([], _rungs("Y001", "Y002")).most_rungs == 2


def test_a_paste_names_the_unread_comment_of_every_rung_that_it_replaces() -> None:
    click = _rungs("Y001", "Y002", "Y003", "Y004")
    change = replace(compare_rungs(click, _rungs("Y001", "Y009")), unread_comments_before=(1, 2, 4))

    [paste] = change.steps()

    assert paste == PasteStep((2,), over=(2, 3, 4))
    assert change.unread_comments_in(paste) == ((2, 4), ())


def test_unread_comments_are_numbered_as_click_shows_the_rungs_at_the_step() -> None:
    """Two rungs go in above, so CLICK's rungs 2 to 4 are rungs 4 to 6 at the paste."""
    click = _rungs("Y001", "Y002", "Y003", "Y004")
    proposed = _rungs("Y101", "Y102", "Y001", "Y009", "Y010")
    change = replace(compare_rungs(click, proposed), unread_comments_before=(3, 4))

    _insert, paste = change.steps()

    assert paste == PasteStep((4, 5), over=(4, 5, 6), block=1)
    assert change.unread_comments_in(paste) == ((5, 6), ())


def test_a_program_only_in_click_keeps_its_record(tmp_path: Path) -> None:
    """The user renamed subroutine Fill. CLICK's copy is deleted with its comment."""
    current = _bundle(
        tmp_path / "current",
        {"main.csv": _rungs("Y001"), "subroutines/Fill.csv": _rungs("Y002", "Y003")},
    )
    write_unread_comments(current, [UnreadComment("subroutines/Fill.csv", "Fill", 2)])
    proposed = _bundle(
        tmp_path / "proposed",
        {"main.csv": _rungs("Y001"), "subroutines/Filling.csv": _rungs("Y002", "Y003")},
    )

    comparison = _compare(proposed, current)

    assert comparison.only_in_click["subroutines/Fill.csv"].unread_comments_before == (2,)
    assert comparison.unread_comments == {}


def test_a_folder_without_main_still_gets_clicks_record(tmp_path: Path) -> None:
    """Nothing is compared, so every program is copied whole and loses the comment."""
    current = _bundle(
        tmp_path / "current",
        {"main.csv": _rungs("Y001"), "subroutines/Fill.csv": _rungs("Y002", "Y003")},
    )
    write_unread_comments(
        current,
        [
            UnreadComment("main.csv", "Main Program", 1),
            UnreadComment("subroutines/Fill.csv", "Fill", 2),
        ],
    )
    proposed = _bundle(tmp_path / "proposed", {"subroutines/fill.csv": _rungs("Y009")})

    comparison = _compare(proposed, current)

    assert not comparison.compared
    assert comparison.changes == {}
    assert comparison.unread_comments == {"subroutines/fill.csv": (2,)}


def _legacy(file: str, rung: int | None) -> LegacyEncoding:
    detail = "it is stored as 16-bit and CLICK runs it as 4464."
    return LegacyEncoding(file, "P", rung, "Math", "H70000", detail)


def test_rung_click_holds_in_a_legacy_encoding_differs_though_its_text_matches(
    tmp_path: Path,
) -> None:
    programs = {"main.csv": _rungs("Y001", "Y002", "Y003"), "subroutines/Fill.csv": _rungs("Y004")}
    current = _bundle(tmp_path / "current", programs, index=True)
    proposed = _bundle(tmp_path / "proposed", programs)
    # Files are matched without regard to case, the same as program names.
    write_legacy_encodings(current, [_legacy("main.csv", 2), _legacy("subroutines/fill.csv", 1)])

    comparison = _compare(proposed, current)

    main = comparison.changes["main.csv"]
    assert main.differs
    assert main.changed == (2,)
    assert main.removed == ()
    assert main.steps() == (PasteStep((2,), over=(2,)),)
    assert main.legacy == (_legacy("main.csv", 2),)
    assert comparison.changes["subroutines/Fill.csv"].changed == (1,)

    # Once CLICK saves a clean copy, the record is gone and nothing differs.
    write_legacy_encodings(current, [])
    assert not any(change.differs for change in _compare(proposed, current).changes.values())


def test_legacy_encoding_without_a_rung_number_stands_for_the_whole_program() -> None:
    rungs = _rungs("Y001", "Y002")

    change = compare_rungs(rungs, rungs, [_legacy("main.csv", None)])

    assert change.changed == (1, 2)
    assert change.steps() == (PasteStep((1, 2), over=(1, 2)),)


def test_legacy_rung_past_the_end_is_ignored() -> None:
    rungs = _rungs("Y001")

    change = compare_rungs(rungs, rungs, [_legacy("main.csv", 5)])

    assert not change.differs
    assert change.legacy == ()


def test_a_program_with_a_rung_program_save_cannot_read_is_pasted_whole(
    tmp_path: Path, monkeypatch
) -> None:
    from laddercodec import Program, UnknownCondition

    from clicknick.ladder.program import program_save

    good = _rungs("Y001", "Y002", "Y003")
    refused = Rung(
        conditions=[[UnknownCondition(raw=b"Compare"), *["-"] * 30]],
        instructions=good[1].instructions,
        comment=None,
    )
    scr = tmp_path / "scr"
    scr.mkdir()
    (scr / "Scr1.tmp").write_bytes(b"")
    monkeypatch.setattr(
        "clicknick.ladder.program.decode_program",
        lambda _data: Program("Main Program", 1, [good[0], refused, good[2]]),
    )
    current = tmp_path / "current"
    program_save(scr, current, index=True)
    proposed = _bundle(tmp_path / "proposed", {"main.csv": good})

    main = _compare(proposed, current).changes["main.csv"]

    assert main.changed == (2,)
    assert main.unreadable
    assert main.steps() == ()
    # CLICK's copy holds laddercodec's marker. Review Changes reads it with no finding for the
    # whole program. The record still names the rung.
    assert [type(af).__name__ for af in main.before[1].instructions] == ["Undecoded"]
    assert [(item.rung, item.instruction, item.unreadable) for item in main.legacy] == [
        (2, "Compare", True)
    ]
    # A skip cannot keep CLICK's marker in the paste
    assert main.merged(set(main.differences)) == tuple(good)


def test_a_whole_paste_of_a_folder_that_holds_a_marker_is_refused(
    tmp_path: Path, monkeypatch
) -> None:
    """The folder is a copy of CLICK's save, so it holds the marker for the rung."""
    from laddercodec import Program, UnknownCondition

    from clicknick.ladder.program import UnreadableRungError, prepare_rungs_load, program_save

    good = _rungs("Y001", "Y002", "Y003")
    refused = Rung(
        conditions=[[UnknownCondition(raw=b"Compare"), *["-"] * 30]],
        instructions=good[1].instructions,
        comment=None,
    )
    scr = tmp_path / "scr"
    scr.mkdir()
    (scr / "Scr1.tmp").write_bytes(b"")
    monkeypatch.setattr(
        "clicknick.ladder.program.decode_program",
        lambda _data: Program("Main Program", 1, [good[0], refused, good[2]]),
    )
    current = tmp_path / "current"
    program_save(scr, current, index=True)
    proposed = tmp_path / "proposed"
    program_save(scr, proposed, index=True)

    main = _compare(proposed, current).changes["main.csv"]

    assert main.unreadable
    assert main.marker_rungs == (2,)
    pasted = main.merged()
    with pytest.raises(UnreadableRungError, match=r"^Rung 2 is an UNDECODED marker\. "):
        prepare_rungs_load(list(pasted), click_v4=True)


_HEADER = "marker," + ",".join(chr(65 + i) for i in range(26)) + ",AA,AB,AC,AD,AE,AF\n"


def _unreadable_csv(path: Path, *outputs: str) -> None:
    """Write a ladder CSV whose AF tokens a strict read rejects and a lenient read drops."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = ["R," + ",".join(["-"] * 31) + f",{output}\n" for output in outputs]
    path.write_text(_HEADER + "".join(rows), encoding="utf-8")


def test_click_copy_that_cannot_be_read_is_a_whole_program_to_paste_again(
    tmp_path: Path,
) -> None:
    current = _bundle(tmp_path / "current", {"main.csv": _rungs("Y001")})
    _unreadable_csv(current / "subroutines" / "Fill.csv", "out(Y002)", "bogus(Y003)")
    proposed = _bundle(
        tmp_path / "proposed",
        {"main.csv": _rungs("Y001"), "subroutines/Fill.csv": _rungs("Y002", "Y003")},
    )

    fill = _compare(proposed, current).changes["subroutines/Fill.csv"]

    (finding,) = fill.legacy
    assert finding.unreadable
    assert finding.rung is None
    # The finding leaves out laddercodec's location, which names a file the build may remove
    assert finding.detail == (
        "ClickNick cannot read CLICK's copy of this program. Could not read 'bogus(Y003)' as an"
        " instruction. Check its name and its parentheses."
    )
    assert fill.unreadable
    assert fill.changed == (1, 2)
    # The whole program gets pasted, after all of CLICK's rungs are deleted.
    assert fill.steps() == ()


_REFUSED_COMPARE = (
    "R1,DH70==DS3920," + ",".join(["-"] * 30) + ",out(Y001)\n"
    "#,Second rung\n"
    "R2,DH70==DS3920," + ",".join(["-"] * 30) + ",out(Y002)\n"
    "," + ",".join(["-"] * 31) + ",out(Y003)\n"
)


def test_click_copy_no_read_accepts_keeps_its_rung_count_from_the_text(
    tmp_path: Path,
) -> None:
    """The lenient read also fails on ``DH70 == DS3920``, which CLICK's dialog rejects."""
    current = _bundle(tmp_path / "current", {"main.csv": _rungs("Y001")})
    (current / "main.csv").write_text(_HEADER + _REFUSED_COMPARE, encoding="utf-8")
    proposed = _bundle(tmp_path / "proposed", {"main.csv": _rungs("Y001", "Y002", "Y003")})

    main = _compare(proposed, current).changes["main.csv"]

    assert len(main.before) == 2
    assert main.unreadable
    assert "'DS3920'" in main.legacy[0].detail
    assert main.differs
    assert main.steps() == ()


def test_a_read_back_finding_from_the_save_is_not_repeated(tmp_path: Path) -> None:
    current = _bundle(tmp_path / "current", {"main.csv": _rungs("Y001")})
    (current / "main.csv").write_text(_HEADER + _REFUSED_COMPARE, encoding="utf-8")
    saved = unreadable_copy("main.csv", "Main Program", ValueError("Saved reason"))
    write_legacy_encodings(current, [saved])
    proposed = _bundle(tmp_path / "proposed", {"main.csv": _rungs("Y001")})

    main = _compare(proposed, current).changes["main.csv"]

    assert main.legacy == (saved,)


# ---------------------------------------------------------------------------
# A program with a rung ClickNick cannot read: whole or nothing
# ---------------------------------------------------------------------------


def _unreadable(rung: int) -> LegacyEncoding:
    return LegacyEncoding("main.csv", "Main Program", rung, "Compare", "", "", unreadable=True)


_STAND_IN = empty_rung(f"{STAND_IN_COMMENT}\nClickNick cannot read its Compare.")


def test_edits_around_a_stand_in_give_no_step_that_could_delete_clicks_rung() -> None:
    """Give no step that could delete CLICK's rung when edits surround a stand-in.

    The user edited X, deleted Y and deleted the stand-in's comment. If the steps came from
    the diff, they would paste the empty rung over rung 1 and delete rungs 3 to 4.
    That includes CLICK's real rung.
    """
    before = [*_rungs("Y001", "Y002"), _STAND_IN]
    after = [*_rungs("Y009"), empty_rung("")]

    change = compare_rungs(before, after, [_unreadable(3)])

    assert change.unreadable
    assert change.steps() == ()
    assert change.empty_rungs == (2,)


def test_a_program_differing_only_by_its_stand_in_still_differs() -> None:
    """With no edits in the workspace flow, the program is out of date until the rung is pasted."""
    before = [*_rungs("Y001"), _STAND_IN, *_rungs("Y003")]

    change = compare_rungs(before, before, [_unreadable(2)])

    assert change.differs
    assert change.touches([1])
    assert change.steps() == ()
    assert change.empty_rungs == (2,)


def test_the_users_own_copy_has_no_empty_rung() -> None:
    before = [*_rungs("Y001"), _STAND_IN, *_rungs("Y003")]

    change = compare_rungs(before, _rungs("Y001", "Y002", "Y003"), [_unreadable(2)])

    assert change.changed == (2,)
    assert change.empty_rungs == ()
    assert change.marker_rungs == ()
    assert change.steps() == ()


# CLICK's copy of a program in the workspace: rung 2 is the marker for a rung that
# ClickNick cannot read. The marker's comment sits on that rung.
_BAD = marker_rung(Undecoded("bad", rung=1, row=0))
_MARKED = [*_rungs("Y001"), _BAD, *_rungs("Y003", "Y004")]


@pytest.mark.parametrize(
    "after",
    [
        _rungs("Y001", "Y003", "Y004"),
        # Deleting only the undecoded() call leaves its comment on the next rung
        [
            *_rungs("Y001"),
            Rung([["-"] * 31], [Coil("Y003")], _BAD.comment),
            *_rungs("Y004"),
        ],
        _rungs("Y001"),
    ],
    ids=["rung-and-comment", "call-only", "with-the-rungs-below"],
)
def test_a_proposal_without_the_unreadable_rung_drops_it(after: list[Rung]) -> None:
    change = compare_rungs(_MARKED, after, [_unreadable(2)])

    assert change.dropped_unreadable == (2,)


@pytest.mark.parametrize(
    ("after", "found"),
    [
        (_rungs("Y001", "Y002", "Y003", "Y004"), [_unreadable(2)]),
        (_rungs("Y001", "Y002", "Y002", "Y003", "Y004"), [_unreadable(2)]),
        # A deleted rung that ClickNick can read is the user's own edit
        (_rungs("Y001", "Y002", "Y003"), [_unreadable(2)]),
        # Nothing ties a finding with no rung number to a rung
        (
            _rungs("Y001"),
            [LegacyEncoding("main.csv", "Main Program", None, "", "", "", unreadable=True)],
        ),
    ],
    ids=["logic-in-place", "two-rungs-in-place", "readable-rung-deleted", "no-rung-number"],
)
def test_a_proposal_with_the_unreadable_rungs_logic_drops_nothing(
    after: list[Rung], found: list[LegacyEncoding]
) -> None:
    change = compare_rungs(_MARKED, after, found)

    assert change.dropped_unreadable == ()


def test_a_marker_read_from_the_folder_is_listed(tmp_path: Path) -> None:
    """Find laddercodec's marker for a rung in a folder CSV, numbered from 1."""
    current = _bundle(tmp_path / "current", {"main.csv": [*_rungs("Y001"), _STAND_IN]})
    write_legacy_encodings(current, [_unreadable(2)])
    marker = marker_rung(Undecoded("bad bytes after DS1", rung=1, row=0))
    proposed = _bundle(tmp_path / "proposed", {"main.csv": [*_rungs("Y001"), marker]})

    main = _compare(proposed, current).changes["main.csv"]

    assert main.unreadable
    assert main.marker_rungs == (2,)
    assert main.empty_rungs == ()


def test_skipping_a_difference_cannot_leave_part_of_a_program_pasted() -> None:
    """A skip would keep CLICK's empty rung where the unreadable rung is."""
    before = [*_rungs("Y001"), _STAND_IN, *_rungs("Y003")]
    after = _rungs("Y001", "Y002", "Y003", "Y004")
    readable = compare_rungs(before, after)
    change = compare_rungs(before, after, [_unreadable(2)])
    skipped = set(change.differences)

    assert change.steps(skipped=skipped) == ()
    assert change.steps(pasted=skipped) == ()
    assert change.merged(skipped) == tuple(after)
    # Skips made before CLICK's copy became unreadable do not carry over.
    assert carry_skipped(set(readable.differences), readable, change) == frozenset()
    assert carry_skipped(skipped, change, change) == frozenset()


def test_a_legacy_encoding_alone_still_steps_rung_by_rung() -> None:
    before = _rungs("Y001", "Y002")
    legacy = LegacyEncoding("main.csv", "Main Program", 2, "Math", "H70000", "it is stored...")

    change = compare_rungs(before, before, [legacy])

    assert not change.unreadable
    assert change.steps() == (PasteStep((2,), over=(2,)),)


def test_click_only_copy_that_cannot_be_read_is_flagged(tmp_path: Path) -> None:
    current = _bundle(tmp_path / "current", {"main.csv": _rungs("Y001")})
    _unreadable_csv(current / "subroutines" / "Old.csv", "bogus(Y002)")
    proposed = _bundle(tmp_path / "proposed", {"main.csv": _rungs("Y001")})

    old = _compare(proposed, current).only_in_click["subroutines/Old.csv"]

    assert [item.unreadable for item in old.legacy] == [True]


# ---------------------------------------------------------------------------
# Which rungs differ
# ---------------------------------------------------------------------------


def test_inserted_rung_does_not_select_renumbered_neighbors() -> None:
    change = compare_rungs(_rungs("Y001", "Y002"), _rungs("Y001", "Y009", "Y002"))

    assert change.changed == (2,)
    assert change.removed == ()


def test_two_inserted_rungs_are_both_selected() -> None:
    assert compare_rungs(_rungs("Y001"), _rungs("Y001", "Y002", "Y003")).changed == (2, 3)


def test_modified_rung_is_selected_and_not_counted_as_removed() -> None:
    change = compare_rungs(_rungs("Y001", "Y002"), _rungs("Y001", "Y009"))

    assert change.changed == (2,)
    assert change.removed == ()


def test_dropped_rung_is_removed_with_nothing_to_paste() -> None:
    change = compare_rungs(_rungs("Y001", "Y002", "Y003"), _rungs("Y001", "Y003"))

    assert change.differs
    assert change.changed == ()
    assert change.removed == (2,)


def test_rungs_are_compared_by_their_compare_key(monkeypatch) -> None:
    monkeypatch.setattr(
        "clicknick.services.rung_diff.compare_key",
        lambda rung, **_options: (rung.comment or "").casefold(),
    )

    change = compare_rungs(_commented("A", "B"), _commented("a", "C"))

    assert change.opcodes[0] == ("equal", 0, 1, 0, 1)
    assert change.changed == (2,)
    assert [(key.before, key.after) for key in change.differences] == [(("b",), ("c",))]


def test_rungs_that_differ_only_in_their_comment_bytes_are_the_same() -> None:
    before = [Rung([["-"] * 31], [Coil("Y001")], comment="Pump", comment_rtf=b"{\\rtf1 Pump}")]
    after = [Rung([["-"] * 31], [Coil("Y001")], comment="Pump", comment_rtf=None)]

    assert not compare_rungs(before, after).differs


# ---------------------------------------------------------------------------
# Math formulas compare as pyrung's parse
# ---------------------------------------------------------------------------


def _math(
    expression: str, dest: str = "DS100", *, mode: str = "decimal", oneshot: bool = False
) -> Rung:
    return Rung(
        conditions=[["-"] * 31],
        instructions=[Math(expression, dest, mode=mode, oneshot=oneshot)],
        comment=None,
    )


def _differs(click: Rung, proposed: Rung) -> bool:
    return compare_rungs([click], [proposed]).differs


def test_the_key_holds_every_field_that_rung_equality_compares() -> None:
    """``compare_key`` builds its key from these fields. A new field would go unseen."""
    compared = [field.name for field in dataclasses.fields(Rung) if field.compare]

    assert compared == ["conditions", "instructions", "comment"]


@pytest.mark.parametrize(
    ("click", "proposed"),
    [
        ("DS1 + DS2 * 3", "DS1 + ( DS2 * 3 )"),
        ("( DS181 * 10 ) + 2991", "DS181 * 10 + 2991"),
        ("DS1 / 2.0 + 3", "( DS1 / 2.0 ) + 3"),
    ],
)
def test_a_formula_that_differs_only_in_its_brackets_is_the_same(click: str, proposed: str) -> None:
    assert not _differs(_math(click), _math(proposed))


def test_a_formula_that_laddercodec_writes_the_same_still_matches() -> None:
    """laddercodec writes each address as CLICK shows it, so ``X1`` and ``X001`` give one text."""
    assert not _differs(_math("SUM ( X001 : X010 ) + DS1"), _math("SUM ( X1 : X10 ) + DS1"))


@pytest.mark.parametrize(
    ("click", "proposed"),
    [("DS1 / 2", "DS1 / 2.0"), ("DS1 + 100000", "DS1 + 1E5")],
)
def test_a_constant_compares_as_the_formula_holds_it(click: str, proposed: str) -> None:
    """pyrung's parse calls these formulas equal, because it compares each constant by value."""
    parse = rung_diff.parse_click_formula
    assert parse(click) is not None
    assert parse(click) == parse(_math(proposed).instructions[0].expression)

    assert _differs(_math(click), _math(proposed))


def test_brackets_that_change_what_a_hex_minus_sign_negates_count() -> None:
    """``- 5h + 1h`` and ``- ( 5h + 1h )`` are different formulas, whatever pyrung has confirmed.

    A CLICK was observed to store FFFCh for ``- 5h + 1h``, so it applies the minus sign first.
    The first formula adds 1h to -5h, and the second negates the sum. In the second formula, the brackets
    keep the two operators apart, so pyrung needs no settled order to parse it. If pyrung has
    not confirmed the order of the first formula's operators, its parse returns None. That
    formula then compares as its text, and the rungs differ too.
    """
    proposed = "- ( 5h + 1h )"
    assert rung_diff.parse_click_formula(proposed, hex_mode=True) is not None

    click = _math("- 5h + 1h", "DH100", mode="hex")
    assert _differs(click, _math(proposed, "DH100", mode="hex"))


def test_a_formula_that_parses_differently_is_a_change() -> None:
    assert rung_diff.parse_click_formula("DS1 - DS2 + DS3") is not None
    assert rung_diff.parse_click_formula("DS1 - ( DS2 + DS3 )") is not None
    assert _differs(_math("DS1 - DS2 + DS3"), _math("DS1 - ( DS2 + DS3 )"))


@pytest.mark.parametrize(
    "proposed",
    [
        _math("DS1 + ( DS2 * 3 )", "DS101"),
        _math("DS1 + ( DS2 * 3 )", oneshot=True),
    ],
    ids=["dest", "oneshot"],
)
def test_the_other_fields_of_a_math_still_count(proposed: Rung) -> None:
    assert _differs(_math("DS1 + DS2 * 3"), proposed)


def test_the_mode_of_a_math_still_counts() -> None:
    """No result register suits both modes, so the decimal copy skips laddercodec's checks."""
    hex_rung = _math("DH1 + 1h", "DH100", mode="hex")
    decimal = copy.copy(hex_rung.instructions[0])
    object.__setattr__(decimal, "mode", "decimal")
    assert rung_diff.parse_click_formula(decimal.expression) is not None

    assert _differs(hex_rung, Rung([["-"] * 31], [decimal], comment=None))


def test_a_hex_formula_compares_as_its_parse_in_hex_mode(monkeypatch) -> None:
    hex_modes: list[bool] = []
    parse = rung_diff.parse_click_formula

    def _parse(text: str, *, hex_mode: bool = False):
        hex_modes.append(hex_mode)
        return parse(text, hex_mode=hex_mode)

    monkeypatch.setattr("clicknick.services.rung_diff.parse_click_formula", _parse)
    click = _math("DH1 AND Fh OR DH2", "DH100", mode="hex")

    assert not _differs(click, _math("( DH1 AND Fh ) OR DH2", "DH100", mode="hex"))
    assert _differs(click, _math("DH1 AND ( Fh OR DH2 )", "DH100", mode="hex"))
    assert hex_modes and all(hex_modes)

    hex_modes.clear()
    assert not _differs(_math("DS1 + DS2 * 3"), _math("DS1 + ( DS2 * 3 )"))
    assert hex_modes and not any(hex_modes)


def _no_tree(text: str, *, hex_mode: bool = False) -> None:
    """Stand in for pyrung's parse when it returns None.

    pyrung returns None when the value that CLICK stores could depend on an order of two
    operators that no test on a real CLICK has settled.
    """
    return None


def _not_a_formula(text: str, *, hex_mode: bool = False) -> None:
    raise ValueError(f"Cannot read the Math formula {text!r}.")


@pytest.mark.parametrize("parse", [_no_tree, _not_a_formula], ids=["None", "ValueError"])
def test_a_formula_that_pyrung_cannot_parse_compares_as_its_text(monkeypatch, parse) -> None:
    monkeypatch.setattr("clicknick.services.rung_diff.parse_click_formula", parse)

    assert _differs(_math("DS1 + DS2 * 3"), _math("DS1 + ( DS2 * 3 )"))
    assert not _differs(_math("DS1 + DS2 * 3"), _math("DS1 + DS2 * 3"))


def test_a_formula_compares_as_its_text_when_one_side_has_no_parse(monkeypatch) -> None:
    parse = rung_diff.parse_click_formula

    def _parse(text: str, *, hex_mode: bool = False):
        return None if "(" in text else parse(text, hex_mode=hex_mode)

    monkeypatch.setattr("clicknick.services.rung_diff.parse_click_formula", _parse)

    assert _differs(_math("DS1 + DS2 * 3"), _math("DS1 + ( DS2 * 3 )"))


# Every Math rung of one sample program that CLICK holds in one form and pyrung's export writes in
# another, as (rung, CLICK's formula, pyrung's formula, destination). The program is in laddercodec's
# and pyrung's tests/fixtures/tumbler.
_MIXER = [
    (
        "PLCDateTime R6",
        "SD20 * 10000 + SD21 * 100 + SD22",
        "( ( SD20 * 10000 ) + ( SD21 * 100 ) ) + SD22",
        "DD39",
    ),
    (
        "PLCDateTime R7",
        "SD24 * 10000 + SD25 * 100 + SD26",
        "( ( SD24 * 10000 ) + ( SD25 * 100 ) ) + SD26",
        "DD40",
    ),
    (
        "PLCDateTime R8",
        "SD19 * 10000 + SD21 * 100 + SD22",
        "( ( SD19 * 10000 ) + ( SD21 * 100 ) ) + SD22",
        "DD37",
    ),
    (
        "PLCDateTime R9",
        "SD24 * 10000 + SD25 * 100 + SD26",
        "( ( SD24 * 10000 ) + ( SD25 * 100 ) ) + SD26",
        "DD38",
    ),
    ("PLCDateTime R10", "SD21 * 100 + SD22", "( SD21 * 100 ) + SD22", "DD41"),
    ("PLCDateTime R11", "SD24 * 100 + SD25", "( SD24 * 100 ) + SD25", "DD42"),
    ("AckAlarm R1", "( DS7 * 10 ) + 2991 + 8", "( ( DS7 * 10 ) + 2991 ) + 8", "DS121"),
    ("AckWarning R1", "( DS8 * 10 ) + 3991 + 8", "( ( DS8 * 10 ) + 3991 ) + 8", "DS122"),
]


@pytest.mark.parametrize(
    ("click", "proposed", "dest"),
    [pytest.param(click, proposed, dest, id=name) for name, click, proposed, dest in _MIXER],
)
def test_sample_math_rungs_are_the_same_as_pyrung_exports_them(
    click: str, proposed: str, dest: str
) -> None:
    assert rung_diff.parse_click_formula(click) is not None

    assert not _differs(_math(click, dest), _math(proposed, dest))


def _compare_rung(right: str, *, tee: bool = False, left: str = "DH1") -> Rung:
    contact = CompareContact("==", left, right)
    first = Tee(contact) if tee else contact
    return Rung([["-", first, *["-"] * 29]], [Coil("Y001")], None)


def _af(token: object) -> Rung:
    return Rung([["-"] * 31], [token], None)


@pytest.mark.parametrize("tee", [False, True])
@pytest.mark.parametrize(("click", "proposed"), [("0000h", "0h"), ("000Fh", "Fh"), ("0A0h", "A0h")])
def test_leading_hex_zeros_do_not_count_in_a_compare(click: str, proposed: str, tee: bool) -> None:
    assert not _differs(_compare_rung(click, tee=tee), _compare_rung(proposed, tee=tee))


@pytest.mark.parametrize("dest", ["DH1", "DH[DS1]"])
def test_leading_hex_zeros_do_not_count_in_a_copy_into_dh(dest: str) -> None:
    assert not _differs(_af(Copy("0000h", dest)), _af(Copy("0h", dest)))
    assert _differs(_af(Copy("0000h", dest)), _af(Copy("1h", dest)))
    assert _differs(_af(Copy("000Fh", dest)), _af(Copy("Fh", dest, oneshot=True)))


@pytest.mark.parametrize(
    ("click", "proposed"),
    [
        (_compare_rung("10h"), _compare_rung("1h")),
        (_compare_rung("00015", left="DS1"), _compare_rung("15", left="DS1")),
        (_compare_rung('"000Fh"', left="TXT1"), _compare_rung('"Fh"', left="TXT1")),
        (
            _af(Copy("0000h", "TXT1", convert="to_text")),
            _af(Copy("0h", "TXT1", convert="to_text")),
        ),
        (_af(Fill("000Fh", "DH1", "DH2")), _af(Fill("Fh", "DH1", "DH2"))),
    ],
)
def test_other_zeros_still_count(click: Rung, proposed: Rung) -> None:
    assert _differs(click, proposed)


# ---------------------------------------------------------------------------
# Comment spacing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("click", "proposed"),
    [
        ("\n  Start\n    the pump  \n\n", "Start\nthe pump"),
        ("\tStart\t", "Start"),
        ("  \n\t", None),
        ("One\n   \nTwo", "One\n\nTwo"),
    ],
)
def test_comment_spacing_counts_only_when_it_is_not_ignored(
    click: str, proposed: str | None
) -> None:
    before, after = _commented(click), _commented(proposed)

    ignored = compare_rungs(before, after, ignore_spacing=True)
    assert not ignored.differs
    assert ignored.spacing_only == (1,)
    assert ignored.merged() == tuple(before)
    assert ignored.steps() == ()

    counted = recompare(ignored, ignore_spacing=False)
    assert counted == compare_rungs(before, after)
    assert counted.differs
    assert counted.spacing_only == ()


@pytest.mark.parametrize(
    "proposed", ["Start  the pump", "Start\nthe pump", "Stop the pump", None, "Start\u00a0the pump"]
)
def test_other_comment_changes_count_with_spacing_ignored(proposed: str | None) -> None:
    before = _commented("Start the pump")
    assert compare_rungs(before, _commented(proposed), ignore_spacing=True).differs


def test_a_blank_line_in_the_middle_of_a_comment_counts() -> None:
    assert compare_rungs(
        _commented("One\nTwo"), _commented("One\n\nTwo"), ignore_spacing=True
    ).differs


def test_a_rung_shown_for_another_reason_notes_its_comment_spacing() -> None:
    before = [replace(_rungs("Y001")[0], comment="Start\n\n")]
    after = [replace(_rungs("Y002")[0], comment="Start")]

    diff = render_diff(
        compare_rungs(before, after, ignore_spacing=True),
        "main.csv",
        before=BundleSources(),
        after=BundleSources(),
    )

    assert diff.splitlines(True)[-1] == "\\ R1 changes the spacing of CLICK's comment\n"


def _spaced(coil: str, comment: str | None) -> Rung:
    return replace(_rungs(coil)[0], comment=comment)


def _spacing_notes(change) -> list[str]:
    diff = render_diff(change, "main.csv", before=BundleSources(), after=BundleSources())
    return [line.split()[1] for line in diff.splitlines() if line.startswith("\\")]


def test_a_whole_paste_of_an_unread_program_shows_each_comment_it_respaces() -> None:
    """The paste writes every proposed comment, so no spacing is ignored."""
    before = [_rungs("Y001")[0], _spaced("Y002", "  indented\n\n"), _rungs("Y003")[0]]
    after = [_rungs("Y001")[0], _spaced("Y002", "indented"), _rungs("Y003")[0]]
    unread = LegacyEncoding("main.csv", "Main Program", 1, "", "", "x", unreadable=True)

    change = compare_rungs(before, after, [unread], ignore_spacing=True)

    assert change.merged() == tuple(after)
    assert change.changed == (1, 2)
    assert change.spacing_only == ()
    assert _spacing_notes(change) == ["R2"]
    assert recompare(change, ignore_spacing=False) == change


@pytest.mark.parametrize(
    ("click", "proposed", "noted"),
    [
        # Two comments of one difference have the same text
        (
            [("Y001", " a"), ("Y002", "a")],
            [("Y011", "a"), ("Y012", "a")],
            ["R1"],
        ),
        # The rung that keeps its logic is matched first
        ([("Y001", "a"), ("Y002", " a")], [("Y012", "a"), ("Y002", "a")], ["R2"]),
        # CLICK has more of them, and either one can be the one that stays
        ([("Y001", "a"), ("Y002", " a")], [("Y012", "a")], ["R1"]),
        # The rung moved
        (
            [("Y001", " a"), ("Y002", None), ("Y003", None)],
            [("Y002", None), ("Y003", None), ("Y001", "a")],
            ["R3"],
        ),
        # The rung moved and its logic changed
        (
            [("Y001", " a"), ("Y002", None), ("Y003", None)],
            [("Y002", None), ("Y003", None), ("Y004", "a")],
            ["R3"],
        ),
        # An added rung has no comment in CLICK
        ([("Y001", "b")], [("Y011", "b"), ("Y012", " c")], []),
    ],
)
def test_each_comment_that_a_paste_respaces_is_noted(click, proposed, noted) -> None:
    before = [_spaced(coil, comment) for coil, comment in click]
    after = [_spaced(coil, comment) for coil, comment in proposed]

    assert _spacing_notes(compare_rungs(before, after)) == noted


def test_a_spacing_change_that_the_source_does_not_show_still_has_a_diff() -> None:
    before, after = [_spaced("Y001", "a\n\n")], [_spaced("Y001", "a")]
    diff = render_diff(
        compare_rungs(before, after), "main.csv", before=BundleSources(), after=BundleSources()
    )

    assert diff.splitlines(True)[-1] == "\\ R1 changes the spacing of CLICK's comment\n"


def test_a_whole_paste_keeps_clicks_formula_for_an_equal_rung() -> None:
    click = [_math("DS1 + DS2 * 3"), *_rungs("Y001")]
    proposed = [_math("DS1 + ( DS2 * 3 )"), *_rungs("Y002")]
    change = compare_rungs(click, proposed)
    assert change.opcodes[0] == ("equal", 0, 1, 0, 1)

    merged = change.merged()

    assert merged[0].instructions[0].expression == "DS1 + DS2 * 3"
    assert merged[1] == proposed[1]
    assert change.merged(skipped=set(change.differences)) == tuple(click)


def test_same_rungs_do_not_differ() -> None:
    change = compare_rungs(_rungs("Y001", "Y002"), _rungs("Y001", "Y002"))

    assert not change.differs
    assert change.changed == change.removed == ()


def test_touches_only_selected_rungs_that_need_pasting() -> None:
    change = compare_rungs(_rungs("Y001", "Y002"), _rungs("Y001", "Y009", "Y002"))

    assert change.touches([2, 3])
    assert not change.touches([1, 3])


def test_steps_number_rungs_as_click_shows_them_working_down() -> None:
    # CLICK:    A  B  C  D  E  F
    # proposed: A  N1 N2 B  X  E  (C, D -> X; F dropped)
    change = compare_rungs(
        _commented("A", "B", "C", "D", "E", "F"), _commented("A", "N1", "N2", "B", "X", "E")
    )

    assert change.steps() == (
        # New rungs 2 to 3 go in above CLICK's rung 2 (B).
        PasteStep(rungs=(2, 3), above=2, block=0),
        # With those in, C and D are rungs 5 and 6. The paste replaces both.
        PasteStep(rungs=(5,), over=(5, 6), block=1),
        # With D gone, F is rung 7.
        PasteStep(delete=(7,), block=2),
    )


def test_new_rungs_at_the_bottom_have_no_rung_to_go_above() -> None:
    assert compare_rungs(_commented("A"), _commented("A", "B")).steps() == (
        PasteStep(rungs=(2,), above=None, block=0),
    )
    assert compare_rungs([], _commented("A")).steps() == (
        PasteStep(rungs=(1,), above=None, block=0),
    )


@pytest.mark.parametrize(
    ("click", "proposed", "step"),
    [
        ("A X Y D", "A P Q D", PasteStep((2, 3), over=(2, 3))),
        ("A X Y Z D", "A P D", PasteStep((2,), over=(2, 3, 4))),
        ("A X D", "A P Q D", PasteStep((2, 3), over=(2,))),
        ("A X Y D", "A P Q R D", PasteStep((2, 3, 4), over=(2, 3))),
        # The last rungs of the program
        ("A X Y", "A P Q", PasteStep((2, 3), over=(2, 3))),
        ("A X Y", "A P", PasteStep((2,), over=(2, 3))),
        # Every rung of the program
        ("X Y Z", "P Q", PasteStep((1, 2), over=(1, 2, 3))),
    ],
)
def test_a_paste_goes_over_every_rung_that_it_replaces(
    click: str, proposed: str, step: PasteStep
) -> None:
    change = compare_rungs(_commented(*click.split()), _commented(*proposed.split()))

    assert change.steps() == (step,)


def _do_in_click(
    held: Sequence[Rung], change: ProgramChange, steps: Sequence[PasteStep]
) -> list[Rung]:
    """Return what CLICK holds after the user does *steps*, in a model of CLICK.

    In the model, a paste or a delete removes every selected rung, and the pasted rungs take
    their place. No one has checked in CLICK that a paste of fewer or more rungs than are
    selected does this.
    """
    rungs = list(held)
    for step in steps:
        pasted = [change.after[number - 1] for number in step.rungs]
        selected = step.over or step.delete
        assert not (step.delete and (pasted or step.over))
        if not selected:
            place = len(rungs) + 1 if step.above is None else step.above
            assert 1 <= place <= len(rungs) + 1
            rungs.insert(place - 1, empty_rung(""))
            selected = (place,)
        assert selected == tuple(range(selected[0], selected[-1] + 1))
        assert selected[0] >= 1 and selected[-1] <= len(rungs)
        rungs[selected[0] - 1 : selected[-1]] = pasted
    return rungs


@pytest.mark.parametrize("seed", range(300))
def test_the_steps_turn_clicks_program_into_the_chosen_one(seed: int) -> None:
    """Choices and pastes at random. Any number of steps may be done before the rest."""
    rng = random.Random(seed)
    click = _commented(*rng.choices("ABCDEFGH", k=rng.randrange(0, 12)))
    proposed = [rung for rung in click if rng.random() < 0.6]
    for _ in range(rng.randrange(0, 6)):
        proposed[rng.randrange(0, len(proposed) + 1) : 0] = _commented(rng.choice("ABPQRS"))
    legacy = [_legacy("main.csv", number + 1) for number in range(len(click)) if not number % 5]
    change = compare_rungs(click, proposed, legacy if seed % 3 == 0 else ())
    keys = list(change.differences)
    skipped = frozenset(key for key in keys if rng.random() < 0.25)
    pasted = frozenset(key for key in keys if key not in skipped and rng.random() < 0.25)
    steps = change.steps(skipped, pasted)

    # A difference is one step, so no delete follows a paste
    assert [step.block for step in steps] == [
        block for block, key in enumerate(keys) if key not in skipped | pasted
    ]
    held: list[Rung] = list(change.merged(frozenset(keys) - pasted))
    if seed % 2:
        assert _do_in_click(held, change, steps) == list(change.merged(skipped))
        return
    # After each step, the steps are worked out again from what is pasted
    while steps:
        held = _do_in_click(held, change, steps[:1])
        pasted |= {keys[steps[0].block]}
        assert change.steps(skipped, pasted) == steps[1:]
        steps = change.steps(skipped, pasted)
    assert held == list(change.merged(skipped))


def test_the_model_of_click_fails_a_delete_after_the_paste() -> None:
    """The steps of 0.28.0 leave out a rung if the user pastes over every replaced rung."""
    change = compare_rungs(_commented("X", "Y", "D"), _commented("P", "Q", "D"))
    old = (PasteStep((1, 2), over=(1, 2)), PasteStep(delete=(3,)))

    assert _do_in_click(change.before, change, old) != list(change.after)


def test_same_rungs_need_no_steps() -> None:
    assert compare_rungs(_commented("A", "B"), _commented("A", "B")).steps() == ()


# ---------------------------------------------------------------------------
# Taking some differences and skipping others
# ---------------------------------------------------------------------------

# CLICK:    A  B  C  D  E  F
# proposed: A  N1 N2 B  X  E  (N1, N2 new; C, D -> X; F dropped)
_CLICK_LABELS = ("A", "B", "C", "D", "E", "F")
_PROPOSED_LABELS = ("A", "N1", "N2", "B", "X", "E")


def _three_differences():
    return compare_rungs(_commented(*_CLICK_LABELS), _commented(*_PROPOSED_LABELS))


def test_skipped_difference_is_left_as_click_has_it_and_rungs_below_count_it() -> None:
    change = _three_differences()
    new_rungs, _replaced, _dropped = change.differences

    assert change.steps(skipped={new_rungs}) == (
        # Without N1 and N2, C is still rung 3.
        PasteStep(rungs=(5,), over=(3, 4), block=1),
        # With A B X E F, F is rung 5.
        PasteStep(delete=(5,), block=2),
    )


def test_a_paste_after_a_paste_of_another_size_counts_the_rungs_that_click_holds() -> None:
    change = compare_rungs(
        _commented("X", "Y", "Z", "B", "C", "D"), _commented("P", "B", "Q", "R", "S")
    )
    first, _second = change.differences

    assert change.steps() == (
        PasteStep((1,), over=(1, 2, 3), block=0),
        PasteStep((3, 4, 5), over=(3, 4), block=1),
    )
    assert change.steps(pasted={first}) == change.steps()[1:]
    assert change.steps(skipped={first}) == (PasteStep((3, 4, 5), over=(5, 6), block=1),)


def test_skipping_a_difference_leaves_the_ones_above_it_alone() -> None:
    change = _three_differences()
    _new_rungs, replaced, _dropped = change.differences

    assert change.steps(skipped={replaced}) == (
        PasteStep(rungs=(2, 3), above=2, block=0),
        # With A N1 N2 B C D E F, F is rung 8.
        PasteStep(delete=(8,), block=2),
    )


def test_pasted_difference_has_no_steps_and_its_rungs_count_as_in_click() -> None:
    change = _three_differences()
    new_rungs, _replaced, _dropped = change.differences

    assert change.steps(pasted={new_rungs}) == change.steps()[1:]


def test_a_difference_pasted_out_of_order_counts_only_for_the_rungs_below_it() -> None:
    change = _three_differences()
    new_rungs, replaced, dropped = change.differences

    # X was pasted before N1 and N2. N1 and N2 still go above B, and F is rung 7.
    assert change.steps(pasted={replaced}) == (
        PasteStep(rungs=(2, 3), above=2, block=0),
        PasteStep(delete=(7,), block=2),
    )
    assert change.steps(skipped={new_rungs, dropped}, pasted={replaced}) == ()


def test_new_rung_and_removal_each_skipped_in_turn() -> None:
    # CLICK: A B C; proposed: A N B (N new; C dropped)
    change = compare_rungs(_commented("A", "B", "C"), _commented("A", "N", "B"))
    new_rung, dropped = change.differences

    assert change.steps(skipped={dropped}) == (PasteStep(rungs=(2,), above=2, block=0),)
    assert change.steps(skipped={new_rung}) == (PasteStep(delete=(3,), block=1),)


def test_same_change_in_two_places_is_two_differences() -> None:
    change = compare_rungs(_commented("A", "X", "B", "X"), _commented("A", "Y", "B", "Y"))
    first, second = change.differences

    assert first != second
    assert (first.occurrence, second.occurrence) == (0, 1)
    assert change.steps(skipped={first}) == (PasteStep(rungs=(4,), over=(4,), block=1),)


def test_differences_holding_rungs_asked_for_by_number() -> None:
    change = _three_differences()
    new_rungs, replaced, _dropped = change.differences

    assert change.blocks_holding([3]) == {new_rungs}
    assert change.blocks_holding([1, 5, 6]) == {replaced}
    # A removal pastes nothing, so no rung number belongs to it.
    assert change.blocks_holding([1, 4, 6]) == frozenset()


def test_merged_program_keeps_click_rungs_where_skipped() -> None:
    change = _three_differences()
    new_rungs, _replaced, dropped = change.differences

    merged = change.merged(skipped={new_rungs, dropped})

    assert [rung.comment for rung in merged] == ["A", "B", "X", "E", "F"]
    assert change.merged() == change.after


def test_skips_outlive_a_click_save_of_the_differences_taken() -> None:
    old = _three_differences()
    new_rungs, replaced, dropped = old.differences
    # CLICK pasted and saved the new rungs and skipped the rest.
    new = compare_rungs(_commented("A", "N1", "N2", *_CLICK_LABELS[1:]), old.after)

    assert new.differences == (replaced, dropped)
    assert carry_skipped({replaced, dropped}, old, new) == {replaced, dropped}
    assert carry_skipped({replaced}, old, new) == {replaced}


def test_skip_of_a_repeated_change_outlives_pasting_the_other() -> None:
    old = compare_rungs(_commented("A", "X", "B", "X"), _commented("A", "Y", "B", "Y"))
    first, second = old.differences
    # The first was pasted and CLICK saved, so only the skipped one is left.
    new = compare_rungs(_commented("A", "Y", "B", "X"), old.after)

    assert carry_skipped({second}, old, new) == set(new.differences)
    # Nothing is saved yet, so each difference keeps its own choice.
    assert carry_skipped({second}, old, old) == {second}
    assert carry_skipped({first}, old, old) == {first}


def test_paste_groups_are_contiguous_runs() -> None:
    assert paste_groups([10, 5, 3, 6, 7, 5]) == [[3], [5, 6, 7], [10]]
    assert paste_groups([]) == []
    assert [format_group(group) for group in ([3], [5, 6, 7])] == ["r3", "r5..7"]


# ---------------------------------------------------------------------------
# Showing the difference as source
# ---------------------------------------------------------------------------


def test_diff_shows_insert_and_neutral_renumber() -> None:
    common = [f"Existing {number}" for number in range(1, 7)]
    before_labels = [*common, "Bottom minimum"]
    after_labels = [*common, "Bottom shift", "Bottom minimum"]

    def _source(labels: list[str]) -> str:
        return _program(
            *(
                (str(number), label, f"copy(DS{number}, DS{number + 100})")
                for number, label in enumerate(labels, start=1)
            )
        )

    change = compare_rungs(_commented(*before_labels), _commented(*after_labels))
    diff = render_diff(
        change,
        "main.csv",
        before=_sources(_source(before_labels)),
        after=_sources(_source(after_labels)),
    )

    assert change.changed == (7,)
    assert "+    comment('Bottom shift')" in diff
    assert "+    with rung(C1):  # R7" in diff
    # The rung below is shown unchanged, as proposed, moved down one.
    assert "     comment('Bottom minimum')\n     with rung(C1):  # R8" in diff
    assert "-    comment('Bottom minimum')" not in diff
    assert "+    comment('Bottom minimum')" not in diff


def test_unchanged_rungs_beyond_the_one_beside_a_difference_are_a_separator() -> None:
    # One rung inserted near the top moves every rung below it down.
    change = compare_rungs(_commented("A", "B", "C", "D"), _commented("A", "New", "B", "C", "D"))

    diff = render_diff(change, "main.csv", before=BundleSources(), after=BundleSources())

    assert diff.splitlines(True)[2:] == [
        " R1  # A\n",
        "+R2  # New\n",
        " R3  # B\n",
        "@@ R3..4 unchanged, now R4..5 @@\n",
    ]


def test_selected_rungs_are_shown_without_unchanged_rungs() -> None:
    change = compare_rungs(_commented("A", "B", "C"), _commented("A", "B1", "C"))

    diff = render_diff(
        change, "main.csv", before=BundleSources(), after=BundleSources(), selected=[2]
    )

    assert diff.splitlines(True)[2:] == ["-R2  # B\n", "+R2  # B1\n"]


def test_diff_uses_exporter_manifest_for_source_chunk() -> None:
    before = _program(("1", "Existing", "copy(DS1, DS101)"))
    after = _program(
        ("1", "Existing", "copy(DS1, DS101)"),
        ("70", "New rung", "copy(DS2, DS102)"),
    )
    new_marker_line = next(
        index for index, line in enumerate(after.splitlines(), start=1) if line.endswith("# R70")
    )

    change = compare_rungs(_commented("Existing"), _commented("Existing", "New rung"))
    diff = render_diff(
        change,
        "main.csv",
        before=_sources(before),
        after=_sources(after, {1: [], 2: [new_marker_line]}),
    )

    assert change.changed == (2,)
    assert "+    with rung(C1):  # R70" in diff
    assert "+R2  # New rung" not in diff


def _hand_written(*blocks: tuple[str | None, str, str]) -> str:
    """Return a program from (marker, comment, instruction) blocks. A marker of None writes none."""
    lines = ["from pyrung import Program, comment, copy, rung", "", "with Program() as logic:"]
    for marker, label, instruction in blocks:
        suffix = "" if marker is None else f"  # R{marker}"
        lines.extend(
            [f"    comment({label!r})", f"    with rung(C1):{suffix}", f"        {instruction}", ""]
        )
    return "\n".join(lines)


def _line_of(source: str, text: str) -> int:
    return next(index for index, line in enumerate(source.splitlines(), start=1) if text in line)


def test_an_inserted_rung_without_a_marker_shows_its_own_source() -> None:
    before = _hand_written(("1", "A", "copy(DS1, DS101)"), ("2", "B", "copy(DS3, DS103)"))
    # The new rung has no marker, and the markers after it are stale.
    after = _hand_written(
        ("1", "A", "copy(DS1, DS101)"),
        (None, "New", "copy(DS2, DS102)"),
        ("2", "B", "copy(DS3, DS103)"),
    )

    change = compare_rungs(_commented("A", "B"), _commented("A", "New", "B"))
    diff = render_diff(
        change,
        "main.csv",
        before=_sources(before, {1: [_line_of(before, "# R1")], 2: [_line_of(before, "# R2")]}),
        after=_sources(
            after,
            {
                1: [_line_of(after, "# R1")],
                2: [_line_of(after, "copy(DS2, DS102)") - 1],
                3: [_line_of(after, "# R2")],
            },
        ),
    )

    assert change.changed == (2,)
    assert "+    comment('New')" in diff
    assert "+    with rung(C1):\n" in diff
    assert "+        copy(DS2, DS102)" in diff
    assert "+R2" not in diff
    # The rung with the stale marker is shown once, as rung 3, and not as the new rung.
    assert diff.count("copy(DS3, DS103)") == 1
    assert "+        copy(DS3, DS103)" not in diff


def test_a_moved_rung_is_shown_from_the_manifest_not_the_marker() -> None:
    # Rung B moved below C. The moved block has no marker, and the markers before it are stale.
    before = _hand_written(
        ("1", "A", "copy(DS1, DS101)"),
        ("2", "B", "copy(DS2, DS102)"),
        ("3", "C", "copy(DS3, DS103)"),
    )
    after = _hand_written(
        ("1", "A", "copy(DS1, DS101)"),
        ("3", "C", "copy(DS3, DS103)"),
        (None, "B", "copy(DS2, DS102)"),
    )

    change = compare_rungs(_commented("A", "B", "C"), _commented("A", "C", "B"))
    diff = render_diff(
        change,
        "main.csv",
        before=_sources(
            before,
            {number: [_line_of(before, f"# R{number}")] for number in (1, 2, 3)},
        ),
        after=_sources(
            after,
            {
                1: [_line_of(after, "# R1")],
                2: [_line_of(after, "# R3")],
                3: [_line_of(after, "copy(DS2, DS102)") - 1],
            },
        ),
    )

    # C moved up from CLICK's rung 3 to rung 2, and each rung is shown with its own source.
    assert diff.splitlines(True)[2:] == [
        "     comment('A')\n",
        "     with rung(C1):  # R1\n",
        "         copy(DS1, DS101)\n",
        "+    comment('C')\n",
        "+    with rung(C1):  # R3\n",
        "+        copy(DS3, DS103)\n",
        "     comment('B')\n",
        "     with rung(C1):\n",
        "         copy(DS2, DS102)\n",
        "-    comment('C')\n",
        "-    with rung(C1):  # R3\n",
        "-        copy(DS3, DS103)\n",
    ]


def test_a_manifest_line_that_matches_no_chunk_falls_back_to_the_summary() -> None:
    before = _hand_written(("1", "A", "copy(DS1, DS101)"))
    after = _hand_written(("1", "A", "copy(DS1, DS101)"), ("2", "B", "copy(DS2, DS102)"))

    change = compare_rungs(_commented("A"), _commented("A", "B"))
    diff = render_diff(
        change,
        "main.csv",
        before=_sources(before, {1: [_line_of(before, "# R1")]}),
        # Rung 2 points at line 1, which is in no rung. Its marker must not place it.
        after=_sources(after, {1: [_line_of(after, "# R1")], 2: [1]}),
    )

    assert "+R2  # B\n" in diff
    assert "+        copy(DS2, DS102)" not in diff


def test_diff_renders_multiline_rung_replacing_placeholder() -> None:
    before = """\
from pyrung import Program, rung

with Program() as logic:
    with rung():  # R9
        pass
"""
    after = """\
from pyrung import Or, Program, comment, out, rung

with Program() as logic:
    comment('Flag bottom thickness outside tolerance while recording')
    with rung(
        C2,
        Or(
            DS201 < DS3,
            DS201 > DS4,
        ),
    ):  # R9
        out(C4)
"""
    marker_line = next(
        index for index, line in enumerate(after.splitlines(), start=1) if "with rung(" in line
    )

    change = compare_rungs(
        _commented(""), _commented("Flag bottom thickness outside tolerance while recording")
    )
    diff = render_diff(
        change,
        "main.csv",
        before=_sources(before, {1: [4]}),
        after=_sources(after, {1: [marker_line]}),
    )

    assert change.changed == (1,)
    assert "-    with rung():  # R9" in diff
    assert "+    with rung(" in diff
    assert "+            DS201 < DS3," in diff
    assert "+        out(C4)" in diff
    assert "+R1  # Flag bottom thickness" not in diff


def test_diff_lists_rungs_by_number_without_source() -> None:
    change = compare_rungs(_commented("Keep"), _commented("Keep", "Start the pump"))

    diff = render_diff(change, "main.csv", before=BundleSources(), after=BundleSources())

    assert diff.splitlines(True) == [
        "--- CLICK/main.csv\n",
        "+++ proposed/main.csv\n",
        " R1  # Keep\n",
        "+R2  # Start the pump\n",
    ]


def test_diff_without_source_names_each_rungs_instructions() -> None:
    change = compare_rungs(_rungs("Y001"), _rungs("Y001", "Y002"))

    diff = render_diff(change, "main.csv", before=BundleSources(), after=BundleSources())

    assert diff.splitlines(True)[2:] == [" R1  out(Y001)\n", "+R2  out(Y002)\n"]


def _laddered(tmp_path: Path, comment: str, *conditions: str) -> Rung:
    """Return a rung with *conditions* in series before ``out(Y001)``."""
    cells = [*conditions, *["-"] * (31 - len(conditions))]
    path = tmp_path / "rung.csv"
    lines = [
        ",".join(CSV_HEADER),
        f"#,{comment}" if comment else "",
        f"R,{','.join(cells)},out(Y001)",
    ]
    path.write_text("\n".join(line for line in lines if line) + "\n", encoding="utf-8")
    [rung] = read_csv(path)
    return rung


def test_rung_text_names_the_conditions_the_instructions_and_the_comment(tmp_path: Path) -> None:
    assert rung_text(_laddered(tmp_path, "Start the pump", "X001", "~X002")) == (
        "X001, ~X002, out(Y001)  # Start the pump"
    )
    assert rung_text(_laddered(tmp_path, "")) == "out(Y001)"


def test_rung_text_shows_every_condition_of_a_long_rung_and_cuts_the_comment(
    tmp_path: Path,
) -> None:
    conditions = [f"C{n}" for n in range(1, 31)]
    long = rung_text(_laddered(tmp_path, "word " * 40, *conditions))

    logic, comment = long.split("  # ")
    assert logic == ", ".join([*conditions, "out(Y001)"])
    assert comment.endswith("...") and len(comment) <= 60


def test_rung_text_shows_a_very_long_instruction_whole() -> None:
    formula = " + ".join(f"DS{n}" for n in range(1, 41))
    rung = dataclasses.replace(_rungs("Y001")[0], instructions=[Math(formula, "DS100")])

    assert rung_text(rung) == f"math({formula},DS100,mode=decimal)"


def test_rung_text_shows_the_pins_of_an_instruction(tmp_path: Path) -> None:
    path = tmp_path / "rung.csv"
    wires = ",".join(["-"] * 30)
    path.write_text(
        ",".join(CSV_HEADER)
        + f'\nR,X001,{wires},"on_delay(T1,TD1,preset=100,unit=Tms)"\n,X002,{wires},.reset()\n',
        encoding="utf-8",
    )
    [rung] = read_csv(path)

    assert rung_text(rung).startswith("X001, X002, on_delay(T1")
    assert rung_text(rung).endswith(", .reset()")


# ---------------------------------------------------------------------------
# Nicknames in the list of rungs
# ---------------------------------------------------------------------------


def _instructed(instruction: object, *conditions: str, comment: str | None = None) -> Rung:
    cells = [*conditions, *["-"] * (31 - len(conditions))]
    return Rung(conditions=[cells], instructions=[instruction], comment=comment)


@pytest.mark.parametrize(
    ("nicknames", "text"),
    [
        ({"X001": "Start", "Y001": "Motor"}, "Start (X001), ~X002, out(Motor (Y001))"),
        ({"X002": "Stop"}, "X001, ~Stop (X002), out(Y001)"),
        ({}, "X001, ~X002, out(Y001)"),
        ({"X0010": "Other", "C1": "Other"}, "X001, ~X002, out(Y001)"),
    ],
)
def test_rung_text_shows_each_nickname_with_its_address(
    tmp_path: Path, nicknames: dict[str, str], text: str
) -> None:
    assert rung_text(_laddered(tmp_path, "", "X001", "~X002"), nicknames) == text


def test_rung_text_names_both_ends_of_a_range_and_a_pointers_index() -> None:
    names = {"DS1": "First", "DS4": "Last"}

    assert rung_text(_instructed(Fill("0", "DS1", "DS4")), names) == (
        "fill(0,First (DS1)..Last (DS4))"
    )
    assert rung_text(_instructed(Copy("DS[DS1]", "DS9")), names) == "copy(DS[First (DS1)],DS9)"
    out = _instructed(Coil("C1", range_end="C4"))
    assert rung_text(out, {"C1": "First"}) == "out(First (C1)..C4)"


@pytest.mark.parametrize(
    "text",
    [
        '"X001"',
        '"X001\\"',
        '"\\"X001"',
        '"a,""b"" X001"',
        '"A" X001 "B"',
        '"A"X001"',
        '"it\'s X001"',
    ],
)
def test_rung_text_leaves_a_quoted_text_as_it_is(text: str) -> None:
    rung = _instructed(Copy(text, "TXT1"))

    assert rung_text(rung, {"X001": "Start", "TXT1": "Line"}) == rung_text(rung).replace(
        "TXT1", "Line (TXT1)"
    )


def test_rung_text_leaves_a_comment_a_hex_constant_a_raw_cell_and_a_name_as_they_are() -> None:
    names = {"X001": "Start", "C1": "Pump", "DH1": "Word", "AB12": "No"}

    assert rung_text(_instructed(Coil("Y001"), comment="Uses X001 and C1"), names) == (
        "out(Y001)  # Uses X001 and C1"
    )
    assert rung_text(_instructed(Copy("0C1h", "DH1")), names) == "copy(0C1h,Word (DH1))"
    assert rung_text(_instructed(Call("X001")), names) == 'call("X001")'
    raw = _instructed(RawInstruction("C1", bytes.fromhex("c1" * 11)))
    assert rung_text(raw, names) == rung_text(raw)


def test_click_nicknames_reads_the_saves_nickname_file(tmp_path: Path) -> None:
    assert click_nicknames(tmp_path) == {}
    path = tmp_path / "nicknames.csv"
    path.write_text(
        "Address,Data Type,Nickname,Initial Value,Retentive,Address Comment\n"
        'X001,BIT,"Start",0,No,""\nY001,BIT,"",0,No,"A comment"\nXD0u,HEX,"Inputs",0,No,""\n',
        encoding="utf-8",
    )
    assert click_nicknames(tmp_path) == {"X001": "Start", "XD0u": "Inputs"}

    path.write_text("Address\nNot an address\n", encoding="utf-8")
    assert click_nicknames(tmp_path) == {}


def test_rung_text_of_a_rung_with_nothing_in_it() -> None:
    assert rung_text(empty_rung("")) == "an empty rung"
    assert rung_text(empty_rung("Spare")) == "an empty rung  # Spare"


def test_rung_text_of_a_rung_that_laddercodec_cannot_write(monkeypatch) -> None:
    def _refuse(_rungs: object) -> None:
        raise CsvWriteError("too tall")

    monkeypatch.setattr(rung_diff, "csv_rows", _refuse)

    assert rung_text(_rungs("Y001")[0]) == "a rung that ClickNick cannot show"


def test_diff_of_a_new_program_is_all_added_and_of_a_dropped_one_all_removed() -> None:
    source = _program(("1", "First", "copy(DS1, DS2)"), ("2", "Second", "copy(DS3, DS4)"))
    rungs = _commented("First", "Second")

    added = render_diff(
        compare_rungs([], rungs), "main.csv", before=BundleSources(), after=_sources(source)
    )
    removed = render_diff(
        compare_rungs(rungs, []), "main.csv", before=_sources(source), after=BundleSources()
    )

    assert [line[0] for line in added.splitlines()[2:]] == ["+"] * 6
    assert [line[0] for line in removed.splitlines()[2:]] == ["-"] * 6


def test_diff_can_be_limited_to_selected_rungs() -> None:
    change = compare_rungs(_commented("A", "B", "C"), _commented("A1", "B", "C1"))

    diff = render_diff(
        change, "main.csv", before=BundleSources(), after=BundleSources(), selected=[3]
    )

    assert diff.splitlines(True)[2:] == ["-R3  # C\n", "+R3  # C1\n"]
    assert not render_diff(
        change, "main.csv", before=BundleSources(), after=BundleSources(), selected=[2]
    )


def test_no_diff_when_nothing_differs() -> None:
    change = compare_rungs(_commented("A"), _commented("A"))

    assert render_diff(change, "main.csv", before=BundleSources(), after=BundleSources()) == ""


# ---------------------------------------------------------------------------
# The panes of Review Changes
# ---------------------------------------------------------------------------


def _pane(rungs: Sequence[ShownRung]) -> list[tuple[int | None, str, str]]:
    """Return the rungs of a pane, without the rows that show more rungs."""
    return [(rung.number, rung.state, rung.text) for rung in _real(rungs)]


def _real(rungs: Sequence[ShownRung]) -> list[ShownRung]:
    return [rung for rung in rungs if rung.more is None]


def _rows(rungs: Sequence[ShownRung]) -> list[str]:
    """Return a pane's numbers, and the texts of its rows that show more rungs."""
    return [rung.text if rung.more else str(rung.number) for rung in rungs]


def _press(extra, rungs: Sequence[ShownRung], text: str) -> dict:
    """Return *extra* after a click on the first row with *text*."""
    more = next(rung.more for rung in rungs if rung.more and rung.text == text)
    return {**extra, more.place: extra.get(more.place, 0) + more.count}


def _difference(change: ProgramChange, block: int, **kwargs):
    return difference_panes(
        change, "main.csv", block, before=BundleSources(), after=BundleSources(), **kwargs
    )


def _whole(change: ProgramChange, **kwargs):
    return program_panes(
        change, "main.csv", before=BundleSources(), after=BundleSources(), **kwargs
    )


def test_the_panes_of_a_replaced_rung_count_as_click_does() -> None:
    # The first difference adds two rungs, so CLICK's rung 3 is rung 5 at the second one
    change = compare_rungs(
        _rungs("Y001", "Y002", "Y003", "Y004"),
        _rungs("Y001", "Y011", "Y012", "Y002", "Y013", "Y014", "Y004"),
    )
    first, second = change.steps()
    assert (first.above, second.over) == (2, (5,))

    panes = _difference(change, 1)

    assert _pane(panes.now) == [
        (4, "same", "out(Y002)"),
        (5, "goes", "out(Y003)"),
        (6, "same", "out(Y004)"),
    ]
    # The second pane shows the same unchanged rungs, with the numbers after the paste
    assert _pane(panes.after) == [
        (4, "same", "out(Y002)"),
        (5, "new", "out(Y013)"),
        (6, "new", "out(Y014)"),
        (7, "same", "out(Y004)"),
    ]


def test_the_rows_put_each_rung_opposite_its_place_in_the_other_pane() -> None:
    change = compare_rungs(
        _rungs("Y001", "Y002", "Y003", "Y004"),
        _rungs("Y001", "Y002", "Y013", "Y014", "Y004"),
    )

    panes = _difference(change, 0)

    assert [_rows(row.now) + _rows(row.after) for row in panes.rows][0] == ["▲ 1 more"] * 2
    assert [([r.number for r in row.now], [r.number for r in row.after]) for row in panes.rows] == [
        ([None], [None]),
        ([2], [2]),
        ([3], [3, 4]),
        ([4], [5]),
    ]


def test_a_skipped_difference_above_does_not_move_the_panes_numbers() -> None:
    change = compare_rungs(
        _rungs("Y001", "Y002", "Y003"), _rungs("Y011", "Y012", "Y001", "Y002", "Y013")
    )
    skipped = {change.differences[0]}
    [step] = change.steps(skipped)
    assert step.over == (3,)

    panes = _difference(change, 1, skipped=skipped)

    assert [rung.number for rung in _real(panes.now)] == [2, 3]
    assert [rung.number for rung in _real(panes.after)] == [2, 3]


def test_the_panes_of_every_step_agree_with_its_rung_numbers() -> None:
    dealer = random.Random(7)
    for _ in range(200):
        coils = [f"Y{dealer.randint(1, 6):03d}" for _ in range(dealer.randint(0, 9))]
        other = [coil for coil in coils if dealer.random() < 0.7]
        for _ in range(dealer.randint(0, 3)):
            other.insert(dealer.randint(0, len(other)), f"Y{dealer.randint(1, 9):03d}")
        change = compare_rungs(_rungs(*coils), _rungs(*other))
        skipped = {key for key in change.differences if dealer.random() < 0.3}
        for step in change.steps(skipped):
            panes = _difference(change, step.block, skipped=skipped)
            goes = tuple(rung.number for rung in panes.now if rung.state == "goes")
            assert goes == step.over + step.delete
            assert sum(rung.state == "new" for rung in panes.after) == len(step.rungs)
            if step.above is not None:
                assert [rung.number for rung in panes.now if rung.rung][-1] == step.above


def test_the_panes_of_added_rungs_mark_the_place_for_the_empty_rung() -> None:
    change = compare_rungs(_rungs("Y001", "Y002"), _rungs("Y001", "Y009", "Y002"))

    panes = _difference(change, 0)

    assert _pane(panes.now) == [
        (1, "same", "out(Y001)"),
        (None, "new", "insert an empty rung here"),
        (2, "same", "out(Y002)"),
    ]
    assert panes.now[1].rung is None
    assert _pane(panes.after) == [
        (1, "same", "out(Y001)"),
        (2, "new", "out(Y009)"),
        (3, "same", "out(Y002)"),
    ]


def test_a_skipped_difference_shows_nothing_that_goes_away() -> None:
    change = compare_rungs(_rungs("Y001", "Y002"), _rungs("Y001", "Y009"))

    panes = _difference(change, 0, skipped=set(change.differences))

    assert _pane(panes.now) == [(1, "same", "out(Y001)"), (2, "same", "out(Y002)")]
    assert _pane(panes.after) == [(1, "same", "out(Y001)"), (None, "same", "out(Y009)")]


def test_a_long_rung_keeps_every_condition_in_the_panes(tmp_path: Path) -> None:
    conditions = [f"C{n}" for n in range(1, 31)]
    before = [_laddered(tmp_path, "", *conditions)]
    after = [dataclasses.replace(before[0], instructions=[Coil("Y002")])]

    panes = _difference(compare_rungs(before, after), 0)

    assert panes.now[0].text == ", ".join([*conditions, "out(Y001)"])
    assert panes.after[0].text == ", ".join([*conditions, "out(Y002)"])


def test_a_rung_without_source_shows_its_whole_comment_in_the_panes() -> None:
    before = [_spaced("Y001", "Motor\nOld note")]
    after = [_spaced("Y001", "Motor\nOther note")]

    panes = _difference(compare_rungs(before, after), 0)

    assert panes.now[0].text == "# Motor\n# Old note\nout(Y001)"
    assert panes.after[0].text == "# Motor\n# Other note\nout(Y001)"


def test_the_panes_show_source_without_markers_and_mark_the_changed_instruction() -> None:
    before = _program(("9", "Pump", "copy(DS1, DS101)"))
    after = _program(("10", "Pump", "copy(DS2, DS101)"))

    panes = difference_panes(
        compare_rungs(_rungs("Y001"), _rungs("Y002")),
        "main.csv",
        0,
        before=_sources(before, {1: [5]}),
        after=_sources(after, {1: [5]}),
    )

    [old], [new] = panes.now, panes.after
    assert old.text == "comment('Pump')\nwith rung(C1):\n    copy(DS1, DS101)"
    assert old.marks == CellMarks("goes", frozenset(), frozenset({0}))
    assert new.marks == CellMarks("new", frozenset(), frozenset({0}))


def _grid(*rows: tuple[list[str], str]) -> Rung:
    """Return a rung whose rows hold the condition cells and the coil of each pair."""
    return Rung(
        conditions=[[*cells, *(["-"] * (31 - len(cells)))] for cells, _coil in rows],
        instructions=[Coil(coil) if coil else "" for _cells, coil in rows],
        comment=None,
    )


def test_cell_marks_name_each_changed_contact_on_both_sides() -> None:
    old = _grid((["X001", "X002"], "Y001"))
    new = _grid((["X001", "X003"], "Y001"))

    assert cell_marks(old, new) == (
        CellMarks("goes", frozenset({(0, 1)})),
        CellMarks("new", frozenset({(0, 1)})),
    )


def test_cell_marks_mark_a_row_that_only_one_rung_has_whole() -> None:
    old = _grid((["X001", "T"], "Y001"), (["X002", "-"], ""))
    new = _grid((["X001", "-"], "Y001"))

    goes, arrives = cell_marks(old, new)

    # The tee in row 0 became a wire, and row 1 is gone with its branch
    assert goes.cells == {(0, 1)} | {(1, column) for column in range(31)}
    assert goes.rows == {1}
    assert arrives == CellMarks("new", frozenset({(0, 1)}))


def test_cell_marks_mark_a_removed_contact_or_coil_only_where_it_is() -> None:
    old = _grid((["X001", "X002"], "Y001"), (["X003"], "Y002"))
    new = _grid((["X001", "-"], "Y001"), (["X003"], ""))

    goes, arrives = cell_marks(old, new)

    # The side that is only a wire now has nothing to mark
    assert goes == CellMarks("goes", frozenset({(0, 1)}), frozenset({1}))
    assert arrives == CellMarks("new")
    # An added contact or coil is marked only in the new rung
    assert cell_marks(new, old) == (
        CellMarks("goes"),
        CellMarks("new", frozenset({(0, 1)}), frozenset({1})),
    )


def test_cell_marks_mark_a_changed_comment() -> None:
    old = replace(_grid((["X001"], "Y001")), comment="Fill the tank")
    new = replace(old, comment="Fill the pump")
    spaced = replace(old, comment="  Fill the tank\n")

    assert cell_marks(old, new) == (CellMarks("goes", comment=True), CellMarks("new", comment=True))
    # A comment that only one rung has is marked only in that rung
    assert cell_marks(old, replace(old, comment=None)) == (
        CellMarks("goes", comment=True),
        CellMarks("new"),
    )
    # Spacing counts only when the comparison counts it
    assert cell_marks(old, spaced)[0].comment
    assert cell_marks(old, spaced, ignore_spacing=True) == (CellMarks("goes"), CellMarks("new"))


def test_cell_marks_leave_out_what_the_comparison_does_not_count() -> None:
    """Brackets in a Math formula and leading zeros of a hex constant mark nothing."""
    wires = ["-"] * 29
    old = Rung(
        conditions=[
            [CompareContact("==", "DH1", "0001h"), "X001", *wires],
            [Tee(CompareContact("==", "DH2", "0002h")), "X001", *wires],
        ],
        instructions=[Math("( DS1 * 2 ) + DS2", "DS100"), Copy("0001h", "DH3")],
        comment=None,
    )
    new = Rung(
        conditions=[
            [CompareContact("==", "DH1", "1h"), "X002", *wires],
            [Tee(CompareContact("==", "DH2", "2h")), "X001", *wires],
        ],
        instructions=[Math("DS1 * 2 + DS2", "DS100"), Copy("1h", "DH3")],
        comment=None,
    )

    # Only the contact that changed from X001 to X002 is marked
    assert cell_marks(old, new) == (
        CellMarks("goes", frozenset({(0, 1)})),
        CellMarks("new", frozenset({(0, 1)})),
    )


def _boxed(token: object) -> Rung:
    """Return a rung of one contact and the instruction *token*."""
    return Rung(conditions=[["X001", *(["-"] * 30)]], instructions=[token], comment=None)


def _timer(preset: str = "500", kind: str = "on_delay") -> Timer:
    return Timer(kind, "T1", "TD1", preset, "Tms")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("old", "new", "values"),
    [
        (_timer("500"), _timer("750"), {"preset"}),
        (Copy("DS1", "DS101"), Copy("DS2", "DS101"), {"source"}),
        (Copy("DS1", "DS101"), Copy("DS2", "DS102"), {"source", "dest"}),
        # The brackets do not count, so only the destination is marked
        (Math("( DS1 * 2 ) + DS2", "DS100"), Math("DS1 * 2 + DS2", "DS101"), {"dest"}),
        # The leading zeros of a hex constant in a Copy into DH do not count
        (Copy("0001h", "DH3"), Copy("2h", "DH3"), {"source"}),
    ],
)
def test_cell_marks_mark_only_the_changed_values_of_a_box(
    old: object, new: object, values: set[str]
) -> None:
    goes, arrives = cell_marks(_boxed(old), _boxed(new))

    marked = frozenset((0, key) for key in values)
    assert goes == CellMarks("goes", values=marked)
    assert arrives == CellMarks("new", values=marked)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # The instruction's kind changed
        (_timer(kind="on_delay"), _timer(kind="off_delay")),
        (Copy("DS1", "DS101"), Fill("DS1", "DS101", "DS102")),
        # A formula is not one value
        (Math("DS1 + DS2", "DS100"), Math("DS1 + DS3", "DS100")),
        # The one-shot shows as a small pulse, not as a value
        (Copy("DS1", "DS101"), Copy("DS1", "DS101", oneshot=True)),
        # A coil is not a box
        (Coil("Y001"), Coil("Y002")),
    ],
)
def test_cell_marks_mark_the_whole_instruction_when_no_value_can_be_marked_alone(
    old: object, new: object
) -> None:
    assert cell_marks(_boxed(old), _boxed(new)) == (
        CellMarks("goes", rows=frozenset({0})),
        CellMarks("new", rows=frozenset({0})),
    )


def test_the_panes_pair_the_rungs_of_a_difference_in_order() -> None:
    change = compare_rungs(_rungs("Y001", "Y002"), _rungs("Y009"))

    panes = _difference(change, 0)

    first, second = panes.now
    assert first.marks == CellMarks("goes", frozenset(), frozenset({0}))
    # The second rung that goes has no new rung opposite it, so only its band shows
    assert second.marks is None
    assert panes.after[0].marks == CellMarks("new", frozenset(), frozenset({0}))


def test_the_panes_show_clicks_nicknames_on_both_sides() -> None:
    change = compare_rungs(_rungs("Y001"), _rungs("Y002"))

    panes = _difference(change, 0, nicknames={"Y001": "Motor", "Y002": "Pump"})

    assert panes.now[0].text == "out(Motor (Y001))"
    assert panes.after[0].text == "out(Pump (Y002))"


def test_a_respaced_comment_has_the_number_that_click_shows_after_the_paste() -> None:
    before = [*_rungs("Y001", "Y002"), _spaced("Y003", "a\n\n")]
    after = [*_rungs("Y008", "Y009", "Y001", "Y002"), _spaced("Y003", "a")]
    change = compare_rungs(before, after)

    assert respaced_comments(change, 1) == [5]
    assert respaced_comments(change, 1, {change.differences[0]}) == [3]
    assert respaced_comments(change, 0) == []
    assert respaced_comments(change, None) == [5]


def test_the_panes_of_a_whole_copy_show_each_difference() -> None:
    change = compare_rungs(
        _rungs("Y001", "Y002", "Y003", "Y004", "Y005"),
        _rungs("Y001", "Y012", "Y013", "Y003", "Y004"),
    )

    panes = _whole(change)

    assert _pane(panes.now) == [
        (1, "same", "out(Y001)"),
        (2, "goes", "out(Y002)"),
        (3, "same", "out(Y003)"),
        (4, "same", "out(Y004)"),
        (5, "goes", "out(Y005)"),
    ]
    assert _pane(panes.after) == [
        (1, "same", "out(Y001)"),
        (2, "new", "out(Y012)"),
        (3, "new", "out(Y013)"),
        (4, "same", "out(Y003)"),
        (5, "same", "out(Y004)"),
    ]


def test_the_panes_of_a_whole_copy_count_what_is_pasted_and_skipped() -> None:
    change = compare_rungs(
        _rungs("Y001", "Y002", "Y003", "Y004"),
        _rungs("Y011", "Y012", "Y002", "Y013", "Y004", "Y005"),
    )
    pasted, skipped = {change.differences[0]}, {change.differences[1]}

    panes = _whole(change, pasted=pasted, skipped=skipped)

    assert _pane(panes.now) == [
        (1, "same", "out(Y011)"),
        (2, "same", "out(Y012)"),
        (3, "same", "out(Y002)"),
        (4, "same", "out(Y003)"),
        (5, "same", "out(Y004)"),
    ]
    assert _pane(panes.after)[-1] == (6, "new", "out(Y005)")
    merged = change.merged(skipped)
    assert all(merged[rung.number - 1] == rung.rung for rung in panes.after)
    unplaced = _whole(change, numbered=False)
    assert {rung.number for rung in unplaced.now} == {None}


def test_the_panes_of_a_whole_copy_agree_with_the_merged_program() -> None:
    dealer = random.Random(11)
    for _ in range(200):
        coils = [f"Y{dealer.randint(1, 6):03d}" for _ in range(dealer.randint(0, 9))]
        other = [coil for coil in coils if dealer.random() < 0.7]
        other.append(f"Y{dealer.randint(1, 9):03d}")
        change = compare_rungs(_rungs(*coils), _rungs(*other))
        skipped = {key for key in change.differences if dealer.random() < 0.3}
        merged = change.merged(skipped)
        extra = {}
        while True:
            panes = _whole(change, skipped=skipped, extra=extra)
            assert all(merged[rung.number - 1] == rung.rung for rung in _real(panes.after))
            assert all(change.before[rung.number - 1] == rung.rung for rung in _real(panes.now))
            rows = [rung.text for rung in (*panes.now, *panes.after) if rung.more]
            if not rows:
                break
            extra = _press(extra, (*panes.now, *panes.after), dealer.choice(rows))
        if change.differs:
            assert [rung.rung for rung in panes.now] == list(change.before)
            assert [rung.rung for rung in panes.after] == list(merged)


def _numbered(first: int, last: int) -> list[Rung]:
    return _rungs(*(f"C{n}" for n in range(first, last + 1)))


def test_each_click_shows_five_more_rungs_with_clicks_numbers() -> None:
    """The first difference adds two rungs, so CLICK's rung 11 is rung 13 at the second one."""
    before = _numbered(1, 20)
    after = [*_rungs("Y001", "Y002"), *before[:10], *_rungs("Y003", "Y004"), *before[11:]]
    change = compare_rungs(before, after)

    panes = _difference(change, 1)
    assert _rows(panes.now) == [
        "▲ 5 more", "12", "13", "14", "▼ 5 more",
    ]  # fmt: skip
    assert _rows(panes.after) == [
        "▲ 5 more", "12", "13", "14", "15", "▼ 5 more",
    ]  # fmt: skip

    extra = _press({}, panes.now, "▲ 5 more")
    panes = _difference(change, 1, extra=extra)
    assert _rows(panes.now) == [
        "▲ 4 more", "7", "8", "9", "10", "11", "12", "13", "14", "▼ 5 more",
    ]  # fmt: skip
    # The other pane shows the same rungs, so the two stay lined up
    assert _rows(panes.after)[:7] == ["▲ 4 more", "7", "8", "9", "10", "11", "12"]
    merged = change.merged()

    while any(rung.more for rung in (*panes.now, *panes.after)):
        rungs = [rung for rung in (*panes.now, *panes.after) if rung.more]
        extra = _press(extra, rungs, rungs[0].text)
        panes = _difference(change, 1, extra=extra)
    assert _rows(panes.now) == [str(n) for n in range(3, 23)]
    assert _rows(panes.after) == [str(n) for n in range(3, 24)]
    assert [rung.rung for rung in panes.after] == list(merged[2:])
    assert [rung.rung for rung in panes.now] == list(before)


def test_a_difference_at_the_start_or_end_has_rows_on_one_side_only() -> None:
    rungs = _numbered(1, 3)
    first = _difference(compare_rungs(rungs, [*_rungs("Y001"), *rungs]), 0)
    last = _difference(compare_rungs(rungs, [*rungs, *_rungs("Y001")]), 0)

    assert _rows(first.now) == ["None", "1", "▼ 2 more"]
    assert _rows(first.after) == ["1", "2", "▼ 2 more"]
    assert _rows(last.now) == ["▲ 2 more", "3", "None"]
    assert _rows(last.after) == ["▲ 2 more", "3", "4"]


def test_one_hidden_rung_is_named_as_one() -> None:
    rungs = _numbered(1, 2)

    panes = _difference(compare_rungs(rungs, [*rungs, *_rungs("Y001")]), 0)

    assert _rows(panes.now)[0] == "▲ 1 more"


def test_a_delete_has_nothing_opposite_the_rungs_that_go_away() -> None:
    rungs = _numbered(1, 9)
    panes = _difference(compare_rungs(rungs, [*rungs[:4], *rungs[5:]]), 0)

    assert [(_rows(row.now), _rows(row.after)) for row in panes.rows] == [
        (["▲ 3 more"], ["▲ 3 more"]),
        (["4"], ["4"]),
        (["5"], []),
        (["6"], ["5"]),
        (["▼ 3 more"], ["▼ 3 more"]),
    ]


def test_a_skipped_difference_keeps_clicks_numbers_on_both_sides() -> None:
    rungs = _numbered(1, 9)
    change = compare_rungs(rungs, [*rungs[:4], *_rungs("Y001", "Y002"), *rungs[5:]])

    panes = _difference(change, 0, skipped=set(change.differences))

    assert _rows(panes.now) == ["▲ 3 more", "4", "5", "6", "▼ 3 more"]
    assert _rows(panes.after) == ["▲ 3 more", "4", "None", "None", "6", "▼ 3 more"]


def test_a_whole_copy_has_one_row_for_a_short_run_and_two_for_a_long_one() -> None:
    rungs = _numbered(1, 30)
    after = [*rungs[:9], *_rungs("Y001"), *rungs[10:17], *_rungs("Y002"), *rungs[18:]]
    panes = _whole(compare_rungs(rungs, after))

    assert _rows(panes.now) == [
        "▲ 5 more", "9", "10", "11",
        "↕ 5 more", "17", "18", "19",
        "▼ 5 more",
    ]  # fmt: skip

    after = [*rungs[:9], *_rungs("Y001"), *rungs[10:18], *_rungs("Y002"), *rungs[19:]]
    change = compare_rungs(rungs, after)
    panes = _whole(change)
    assert _rows(panes.now)[3:7] == ["11", "▼ 5 more", "▲ 5 more", "18"]
    below = _press({}, panes.now, "▼ 5 more")
    assert _rows(_whole(change, extra=below).now)[3:10] == [
        "11", "12", "13", "14", "15", "16", "↕ 1 more",
    ]  # fmt: skip


def test_an_end_or_return_that_the_paste_does_not_have_is_lost() -> None:
    end = replace(_rungs("Y001")[0], instructions=[End()])
    back = replace(_rungs("Y001")[0], instructions=[Return()])
    coil = _rungs("Y002")[0]

    assert lost_ends([(7, end)], [coil]) == [LostEnds("End", False, (7,), True)]
    assert lost_ends([(3, back), (4, back)], []) == [LostEnds("Return", False, (3, 4), True)]
    assert lost_ends([(7, end)], [coil, end]) == []
    assert lost_ends([(7, end)], [back]) == [LostEnds("End", False, (7,), True)]
    assert lost_ends([(7, coil)], [coil]) == []


@pytest.mark.parametrize(("word", "last"), [("End", End()), ("Return", Return())])
def test_ends_with_and_without_a_condition_are_counted_apart(word: str, last) -> None:
    plain = replace(_rungs("Y001")[0], conditions=[["-"] * 31], instructions=[last])
    cond = replace(plain, conditions=[[Contact("X001"), *["-"] * 30]])
    other = replace(plain, conditions=[[Contact("X002"), *["-"] * 30]])

    assert lost_ends([(1, cond), (2, plain)], [cond]) == [LostEnds(word, False, (2,), True)]
    assert lost_ends([(1, cond), (2, plain)], [plain]) == [LostEnds(word, True, (1,), True)]
    assert lost_ends([(1, plain)], [cond]) == [LostEnds(word, False, (1,), True)]
    assert lost_ends([(1, cond), (2, other)], [other]) == [LostEnds(word, True, (1,), False)]
    # Unchanged, moved, or with another condition
    assert lost_ends([(1, cond), (2, plain)], [cond, plain]) == []
    assert lost_ends([(1, cond), (2, plain)], [plain, cond]) == []
    assert lost_ends([(1, cond), (2, plain)], [other, plain]) == []


# ---------------------------------------------------------------------------
# Where the source comes from
# ---------------------------------------------------------------------------


def test_workspace_sources_are_named_by_subroutine_title_and_carry_the_manifest(
    tmp_path: Path,
) -> None:
    source_dir = tmp_path / "src" / "plc"
    (source_dir / "subroutines").mkdir(parents=True)
    (source_dir / "main.py").write_text("main source\n", encoding="utf-8")
    (source_dir / "tags.py").write_text("tags\n", encoding="utf-8")
    (source_dir / "subroutines" / "__init__.py").write_text("", encoding="utf-8")
    (source_dir / "subroutines" / "fill_tank.py").write_text(
        '@subroutine("Fill Tank")\ndef fill_tank(): ...\n', encoding="utf-8"
    )
    bundle_dir = tmp_path / "csv_output"
    bundle_dir.mkdir()
    manifest = {
        "version": 1,
        "main": [{"rung": 1, "sources": [{"source_line": 7, "end_line": 8}]}],
        "subroutines": {"Fill Tank": [{"rung": 2, "sources": [{"source_line": 3}]}]},
    }
    (bundle_dir / "rung_sources.json").write_text(json.dumps(manifest), encoding="utf-8")

    sources = BundleSources.workspace(source_dir, bundle_dir)

    assert sources.text("main.csv") == "main source\n"
    assert sources.text("subroutines/fill tank.csv").startswith('@subroutine("Fill Tank")')
    assert set(sources.texts) == {"main.csv", "subroutines/fill tank.csv"}
    assert sources.lines("main.csv") == {1: [7]}
    assert sources.lines("subroutines/Fill Tank.csv") == {2: [3]}


def test_workspace_sources_without_a_manifest_still_have_text(tmp_path: Path) -> None:
    source_dir = tmp_path / "src" / "plc"
    source_dir.mkdir(parents=True)
    (source_dir / "main.py").write_text("main source\n", encoding="utf-8")

    sources = BundleSources.workspace(source_dir, tmp_path / "csv_output")

    assert sources.text("main.csv") == "main source\n"
    assert sources.lines("main.csv") == {}


def test_round_trip_generates_numbered_source_for_a_bundle(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path / "csv", {"main.csv": _rungs("Y001", "Y002")}, index=True)

    sources = BundleSources.round_trip(bundle)
    change = compare_rungs(_rungs("Y001"), _rungs("Y001", "Y002"))
    diff = render_diff(change, "main.csv", before=BundleSources(), after=sources)

    assert diff.splitlines(True)[2:] == [
        "     with rung():  # R1\n",
        "         out(Y001)\n",
        "+    with rung():  # R2\n",
        "+        out(Y002)\n",
    ]


def test_round_trip_of_something_pyrung_cannot_convert_has_no_text(tmp_path: Path) -> None:
    sources = BundleSources.round_trip(tmp_path / "missing")

    assert sources.texts == {}
    assert sources.error


def test_round_trip_says_which_line_of_nicknames_csv_pyrung_refuses(tmp_path: Path) -> None:
    """ClickNick's own reader rejects the same file, so staging and the diff agree."""
    bundle = _bundle(tmp_path / "csv", {"main.csv": _rungs("Y001")}, index=True)
    nicknames = bundle / "nicknames.csv"
    nicknames.write_bytes(b'Address,Data Type,Nickname\r\nY001,INT,"Lamp"\r\n')

    sources = BundleSources.round_trip(bundle)

    assert sources.texts == {}
    assert "nicknames.csv line 2: Data Type 'INT' is not the type of Y001 (BIT)" in sources.error
    with pytest.raises(ValueError, match=r"^nicknames\.csv line 2: Data Type 'INT'"):
        CsvDataSource(str(nicknames)).load_all_addresses()


def _workspace_with_helper(tmp_path: Path, *, recorded: str) -> tuple[Path, Path]:
    """Write a workspace whose main program and subroutine each have a rung built in helpers.py.

    The helper's rung is on the same line number as a rung of the program that calls it.
    *recorded* is the source_file that the manifest records for the helper's rungs.
    """
    source_dir = tmp_path / "src" / "plc"
    (source_dir / "subroutines").mkdir(parents=True)
    program = _hand_written(("1", "A", "copy(DS1, DS101)"), ("2", "B", "copy(DS2, DS102)"))
    (source_dir / "main.py").write_text(program, encoding="utf-8")
    sub = '@subroutine("Fill")\n' + program
    (source_dir / "subroutines" / "fill.py").write_text(sub, encoding="utf-8")
    (source_dir / "helpers.py").write_text(program, encoding="utf-8")
    line = _line_of(program, "# R2")
    own = str(source_dir / "main.py")
    manifest = {
        "version": 1,
        "main": [
            {
                "rung": 1,
                "sources": [{"source_file": own, "source_line": _line_of(program, "# R1")}],
            },
            {"rung": 2, "sources": [{"source_file": recorded, "source_line": line}]},
        ],
        "subroutines": {
            "Fill": [
                {"rung": 1, "sources": [{"source_file": recorded, "source_line": line + 1}]},
            ]
        },
    }
    bundle_dir = tmp_path / "csv_output"
    bundle_dir.mkdir()
    (bundle_dir / "rung_sources.json").write_text(json.dumps(manifest), encoding="utf-8")
    return source_dir, bundle_dir


@pytest.mark.parametrize("spelling", ["same", "copied workspace", "upper case"])
def test_a_rung_built_in_a_helper_module_is_not_placed_in_the_program_by_line_number(
    tmp_path: Path, spelling: str
) -> None:
    source_dir = tmp_path / "src" / "plc"
    recorded = {
        "same": str(source_dir / "helpers.py"),
        "copied workspace": str(tmp_path / "elsewhere" / "src" / "plc" / "helpers.py"),
        "upper case": str(source_dir / "helpers.py").upper(),
    }[spelling]
    source_dir, bundle_dir = _workspace_with_helper(tmp_path, recorded=recorded)

    sources = BundleSources.workspace(source_dir, bundle_dir)

    # Each helper rung keeps no line, so it is shown as its summary.
    assert sources.lines("main.csv")[2] == []
    assert sources.lines("subroutines/Fill.csv")[1] == []
    change = compare_rungs(_commented("A"), _commented("A", "B"))
    diff = render_diff(
        change,
        "main.csv",
        before=_sources(_hand_written(("1", "A", "copy(DS1, DS101)"))),
        after=sources,
    )
    assert "+R2  # B\n" in diff
    assert "+        copy(DS2, DS102)" not in diff


def test_a_rung_in_the_programs_own_file_keeps_its_line_if_the_workspace_was_copied(
    tmp_path: Path,
) -> None:
    source_dir, bundle_dir = _workspace_with_helper(tmp_path, recorded="")
    manifest_path = bundle_dir / "rung_sources.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    own = str(tmp_path / "elsewhere" / "src" / "plc" / "main.py").upper()
    manifest["main"][0]["sources"][0]["source_file"] = own
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    sources = BundleSources.workspace(source_dir, bundle_dir)

    program = (source_dir / "main.py").read_text(encoding="utf-8")
    assert sources.lines("main.csv")[1] == [_line_of(program, "# R1")]


# ---------------------------------------------------------------------------
# A difference copied as markdown
# ---------------------------------------------------------------------------

_FIRST = ("1", "First", "copy(DS1, DS101)")
_LAST = ("3", "Last", "copy(DS3, DS103)")


def _markdown(
    name: str,
    before: list,
    after: list,
    coils: tuple[list[str], list[str]],
    *,
    left_out: bool = False,
) -> str:
    """Return the first difference between two programs as the Copy button copies it."""
    old, new = coils
    panes = difference_panes(
        compare_rungs(_rungs(*old), _rungs(*new)),
        name,
        0,
        before=BundleSources({name.casefold(): _program(*before)}),
        after=BundleSources({name.casefold(): _program(*after)}),
    )
    return difference_markdown(name, panes, 0, left_out=left_out)


def test_a_replaced_rung_copies_as_minus_and_plus_lines_between_its_neighbours() -> None:
    text = _markdown(
        "main.csv",
        [_FIRST, ("2", "Pump", "copy(DS2, DS102)"), _LAST],
        [_FIRST, ("2", "Pump", "copy(DS9, DS102)"), _LAST],
        (["Y001", "Y002", "Y003"], ["Y001", "Y009", "Y003"]),
    )

    assert text == (
        "## main\n"
        "\n"
        "Replace rung 2 in CLICK with 1 new rung.\n"
        "\n"
        "```diff\n"
        " comment('First')\n"
        " with rung(C1):\n"
        "     copy(DS1, DS101)\n"
        "-comment('Pump')\n"
        "-with rung(C1):\n"
        "-    copy(DS2, DS102)\n"
        "+comment('Pump')\n"
        "+with rung(C1):\n"
        "+    copy(DS9, DS102)\n"
        " comment('Last')\n"
        " with rung(C1):\n"
        "     copy(DS3, DS103)\n"
        "```\n"
    )


def test_a_skipped_difference_copies_with_a_line_that_says_it_was_left_out() -> None:
    text = _markdown(
        "main.csv",
        [_FIRST, ("2", "Pump", "copy(DS2, DS102)"), _LAST],
        [_FIRST, ("2", "Pump", "copy(DS9, DS102)"), _LAST],
        (["Y001", "Y002", "Y003"], ["Y001", "Y009", "Y003"]),
        left_out=True,
    )

    assert text.splitlines()[2] == (
        "You left this difference out: replace rung 2 in CLICK with 1 new rung."
    )


def test_an_inserted_rung_copies_as_plus_lines_only() -> None:
    text = _markdown(
        "main.csv",
        [_FIRST, ("2", "Last", "copy(DS3, DS103)")],
        [_FIRST, ("2", "Fill", "copy(DS2, DS102)"), _LAST],
        (["Y001", "Y003"], ["Y001", "Y002", "Y003"]),
    )

    assert text == (
        "## main\n"
        "\n"
        "Insert 1 new rung as rung 2.\n"
        "\n"
        "```diff\n"
        " comment('First')\n"
        " with rung(C1):\n"
        "     copy(DS1, DS101)\n"
        "+comment('Fill')\n"
        "+with rung(C1):\n"
        "+    copy(DS2, DS102)\n"
        " comment('Last')\n"
        " with rung(C1):\n"
        "     copy(DS3, DS103)\n"
        "```\n"
    )


def test_a_deleted_rung_copies_as_minus_lines_only() -> None:
    text = _markdown(
        "main.csv",
        [_FIRST, ("2", "Drain", "copy(DS2, DS102)"), _LAST],
        [_FIRST, ("2", "Last", "copy(DS3, DS103)")],
        (["Y001", "Y002", "Y003"], ["Y001", "Y003"]),
    )

    assert text == (
        "## main\n"
        "\n"
        "Delete rung 2 in CLICK.\n"
        "\n"
        "```diff\n"
        " comment('First')\n"
        " with rung(C1):\n"
        "     copy(DS1, DS101)\n"
        "-comment('Drain')\n"
        "-with rung(C1):\n"
        "-    copy(DS2, DS102)\n"
        " comment('Last')\n"
        " with rung(C1):\n"
        "     copy(DS3, DS103)\n"
        "```\n"
    )


def test_a_subroutines_difference_is_headed_by_the_subroutines_name() -> None:
    text = _markdown(
        "subroutines/Fill Tank.csv",
        [("1", "Open", "copy(DS1, DS101)"), ("2", "Shut", "copy(DS2, DS102)")],
        [("1", "Open", "copy(DS1, DS101)"), ("2", "Shut", "copy(DS7, DS102)")],
        (["Y001", "Y002"], ["Y001", "Y007"]),
    )

    heading, blank, change, *_ = text.splitlines()
    assert (heading, blank, change) == (
        "## Fill Tank",
        "",
        "Replace rung 2 in CLICK with 1 new rung.",
    )
    assert "-    copy(DS2, DS102)" in text.splitlines()
    assert "+    copy(DS7, DS102)" in text.splitlines()


def test_a_step_holds_its_difference_and_the_unchanged_rungs_next_to_it() -> None:
    click = _rungs("Y001", "Y002", "Y003", "Y004", "Y005", "Y006")
    folder = _rungs("Y001", "Y009", "Y003", "Y004", "Y008", "Y006")
    change = compare_rungs(click, folder)

    # The first difference: Y001 above it, and Y003 and Y004 below it, up to the next one
    before, after = step_rungs(change, 0)
    assert [r.instructions[0].operand for r in before] == ["Y001", "Y002", "Y003", "Y004"]
    assert [r.instructions[0].operand for r in after] == ["Y001", "Y009", "Y003", "Y004"]

    before, after = step_rungs(change, 1)
    assert [r.instructions[0].operand for r in before] == ["Y003", "Y004", "Y005", "Y006"]
    assert [r.instructions[0].operand for r in after] == ["Y003", "Y004", "Y008", "Y006"]
