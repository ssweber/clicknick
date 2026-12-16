"""The Ctrl+C check of Review Changes: decode a copy, compare it with a step, and say the result."""

from __future__ import annotations

import ctypes
import warnings

import pytest
from laddercodec import Coil, CompareContact, End, Return, Rung, UndecodedCommentWarning, encode

from clicknick.ladder import clipboard
from clicknick.ladder.program import CopiedRungs, decode_copied, empty_rung
from clicknick.services.copy_check import CopyCheck, Outcome, check_copy
from clicknick.services.review_strip import key, rung
from clicknick.views.review_copy_check import CopyWatch, check_text, short_check_text
from clicknick.views.review_step_card import CardLine, StepCard, StepCardView, plain


def _rung(coil: str, comment: str | None = None) -> Rung:
    return Rung(conditions=[["-"] * 31], instructions=[Coil(coil)], comment=comment)


def _ending(last) -> Rung:
    return Rung(conditions=[[""] * 31], instructions=[last], comment=None)


def _copied(*rungs: Rung, unread: frozenset[int] = frozenset()) -> CopiedRungs:
    return CopiedRungs(tuple(rungs), unread)


HELD = [_rung("Y001", "Pump"), _rung("Y002", "Fan"), _rung("Y003", "Valve"), _rung("Y004")]
NEW = [_rung("Y009", "Mixer")]


def _check(copied, selected, *, held=HELD, new=NEW, ignore_spacing=True, others=None) -> CopyCheck:
    return check_copy(copied, held, selected, new, ignore_spacing=ignore_spacing, others=others)


# ---------------------------------------------------------------------------
# decode_copied
# ---------------------------------------------------------------------------


def test_a_copy_decodes_to_its_rungs() -> None:
    copied = decode_copied(encode([_rung("Y001"), _rung("Y002")]))

    assert copied is not None
    assert [list(rung.instructions) for rung in copied.rungs] == [[Coil("Y001")], [Coil("Y002")]]
    assert copied.unread_comments == frozenset()


def test_a_copy_that_laddercodec_cannot_read_is_none() -> None:
    assert decode_copied(b"not a copy") is None


def test_a_copy_with_a_cell_that_laddercodec_does_not_know_is_none() -> None:
    data = encode(Rung([["-"] * 30 + [CompareContact("==", "DH70", "DH71")]], [Coil("C1")], None))
    old, new = "Compare".encode("utf-16-le"), "Comparx".encode("utf-16-le")

    assert decode_copied(data.replace(old, new)) is None


def test_a_comment_that_laddercodec_cannot_read_is_noted_by_its_rung(monkeypatch) -> None:
    def decode(_data):
        warnings.warn(UndecodedCommentWarning(1, "bad RTF", "Main Program"), stacklevel=1)
        return [_rung("Y001"), _rung("Y002", "UNDECODED comment: bad RTF")]

    monkeypatch.setattr("clicknick.ladder.program.decode", decode)

    copied = decode_copied(b"")

    assert copied is not None
    assert copied.unread_comments == frozenset({1})


# ---------------------------------------------------------------------------
# check_copy
# ---------------------------------------------------------------------------


def test_the_step_rungs_match() -> None:
    check = _check(_copied(HELD[1], HELD[2]), [2, 3])

    assert check.outcome is Outcome.MATCH
    assert check.at == (2, 3)


def test_comment_spacing_follows_the_window_setting() -> None:
    spaced = _rung("Y002", "Fan ")

    assert _check(_copied(spaced), [2]).outcome is Outcome.MATCH
    assert _check(_copied(spaced), [2], ignore_spacing=False).outcome is Outcome.DIFFERS


def test_an_unread_comment_compares_by_logic_only() -> None:
    copied = _copied(_rung("Y002", "UNDECODED comment: bad RTF"), unread=frozenset({0}))

    assert _check(copied, [2]).outcome is Outcome.MATCH


def test_the_same_rungs_elsewhere_match_by_content_only() -> None:
    held = [_rung("Y001"), _rung("Y002"), _rung("Y001"), _rung("Y002")]

    check = _check(_copied(*held[:2]), [3, 4], held=held)

    assert check.outcome is Outcome.SAME_ELSEWHERE
    assert check.elsewhere == (1,)


def test_one_rung_too_many_is_found_where_it_is() -> None:
    check = _check(_copied(*HELD[1:4]), [2, 3])

    assert check.outcome is Outcome.DIFFERS
    assert (check.count, check.at) == (3, (2, 4))


def test_the_same_rungs_in_another_program_match_by_content_only() -> None:
    check = _check(_copied(HELD[1], HELD[2]), [2, 3], others={"subroutines/a.csv": HELD[1:3]})

    assert check.outcome is Outcome.SAME_ELSEWHERE
    assert (check.elsewhere, check.programs) == ((), ("subroutines/a.csv",))


def test_the_rungs_that_the_step_pastes_mean_the_paste_may_be_done() -> None:
    assert _check(_copied(*NEW), [2]).outcome is Outcome.PASTED


def test_a_moved_rung_that_the_step_pastes_is_not_taken_as_pasted() -> None:
    """CLICK holds the step's new rung at rung 4. The user copied that one, not a paste."""
    held = [*HELD[:3], NEW[0]]

    check = _check(_copied(*NEW), [], held=held)

    assert (check.outcome, check.at, check.has_logic) == (Outcome.DIFFERS, (4, 4), True)


def test_new_rungs_in_another_program_are_not_taken_as_pasted() -> None:
    check = _check(_copied(*NEW), [2], others={"subroutines/a.csv": NEW})

    assert (check.outcome, check.programs) == (Outcome.DIFFERS, ("subroutines/a.csv",))


def test_a_program_with_unknown_rungs_rules_out_a_match_and_a_paste() -> None:
    unknown = {"subroutines/a.csv": None}

    match = _check(_copied(HELD[1], HELD[2]), [2, 3], others=unknown)
    pasted = _check(_copied(*NEW), [2], others=unknown)
    empty = _check(_copied(empty_rung("")), [], others=unknown)

    assert (match.outcome, match.unknown) == (Outcome.SAME_ELSEWHERE, ("subroutines/a.csv",))
    assert (pasted.outcome, pasted.unknown) == (Outcome.DIFFERS, ("subroutines/a.csv",))
    assert empty.outcome is Outcome.SAME_ELSEWHERE


def test_another_empty_rung_in_click_leaves_the_add_step_unsure() -> None:
    held = [*HELD[:2], empty_rung("")]

    here = _check(_copied(empty_rung("")), [], held=held)
    there = _check(_copied(empty_rung("")), [], others={"subroutines/a.csv": [empty_rung("")]})

    assert (here.outcome, here.elsewhere) == (Outcome.SAME_ELSEWHERE, (3,))
    assert (there.outcome, there.programs) == (Outcome.SAME_ELSEWHERE, ("subroutines/a.csv",))


def test_an_end_that_the_step_lacks_is_named() -> None:
    held = [*HELD[:2], _ending(End())]

    check = _check(_copied(held[1], held[2]), [2], held=held)

    assert check.ends == (("End", 3),)


def test_an_add_step_wants_one_empty_rung() -> None:
    assert _check(_copied(empty_rung("")), []).outcome is Outcome.MATCH

    check = _check(_copied(HELD[0]), [])
    assert (check.outcome, check.has_logic, check.at) == (Outcome.DIFFERS, True, (1, 1))
    assert _check(_copied(empty_rung(""), empty_rung("")), []).count == 2


@pytest.mark.parametrize("copied", [None, _copied()])
def test_no_rungs_to_compare_is_unknown(copied) -> None:
    assert _check(copied, [2]).outcome is Outcome.UNKNOWN


# ---------------------------------------------------------------------------
# What the card says
# ---------------------------------------------------------------------------


def _say(check: CopyCheck, selected, *, verb: str = "replaces", empty: int = 0) -> str:
    return plain(
        check_text(
            check,
            selected,
            verb=verb,
            program="main.csv",
            empty=empty,
            then="The new rungs are on the clipboard. Press ⟦Ctrl+V⟧.",
            unsure='Then click "Copy 2 rungs" here, and press ⟦Ctrl+V⟧.',
            by_eye="Compare the selection with the red rungs by eye.",
        )
    )


def test_a_match_names_the_rungs_and_the_key() -> None:
    check = _check(_copied(HELD[1], HELD[2]), [2, 3])

    assert _say(check, [2, 3]) == (
        "Selection matches rungs [2] to [3]. The new rungs are on the clipboard. Press [Ctrl+V]."
    )


def test_a_match_of_the_same_rungs_elsewhere_says_only_the_content_matches() -> None:
    held = [_rung("Y001"), _rung("Y002"), _rung("Y001"), _rung("Y002")]
    check = _check(_copied(*held[:2]), [3, 4], held=held, others={"subroutines/a.csv": held})

    assert _say(check, [3, 4]) == (
        "The content matches, but CLICK has the same rungs in another place too. main.csv "
        "also has them at rung [1]. subroutines/a.csv also has them. Check that you selected "
        'rungs [3] to [4] in main.csv. Then click "Copy 2 rungs" here, and press [Ctrl+V].'
    )


def test_a_program_with_unknown_rungs_is_named() -> None:
    check = _check(_copied(HELD[1], HELD[2]), [2, 3], others={"subroutines/a.csv": None})

    assert _say(check, [2, 3]) == (
        "The content matches, but CLICK may have the same rungs in another place too. "
        "ClickNick does not know the rungs of subroutines/a.csv in CLICK. The copy may come "
        'from there. Check that you selected rungs [2] to [3] in main.csv. Then click "Copy 2 '
        'rungs" here, and press [Ctrl+V].'
    )


def test_a_copy_in_one_place_and_another_program_names_both() -> None:
    check = _check(_copied(*NEW), [2], held=[*HELD, *NEW], others={"subroutines/a.csv": NEW})

    assert _say(check, [2]) == (
        "The selection does not match. The copied rungs are not rung [2]. main.csv has the "
        "same rungs at rung [5]. subroutines/a.csv has the same rungs too. The clipboard "
        "holds what you copied in CLICK. Select rung [2] and press [Ctrl+C] again."
    )


def test_another_empty_rung_says_which_one_to_select() -> None:
    check = _check(_copied(empty_rung("")), [], held=[*HELD[:2], empty_rung("")])

    assert _say(check, [], empty=5) == (
        "Selection is an empty rung, but CLICK has other empty rungs too. main.csv also has "
        "an empty rung at rung [3]. Check that you selected the new empty rung [5] in main.csv. "
        'Then click "Copy 2 rungs" here, and press [Ctrl+V].'
    )


def test_a_selection_with_one_rung_too_many_says_which() -> None:
    check = _check(_copied(*HELD[1:4]), [2, 3])

    assert _say(check, [2, 3]) == (
        "The selection does not match. You selected rungs [2] to [4]. That is one rung too "
        "many. Rung [4] is not part of this step. The clipboard holds what you copied in "
        "CLICK. Select rungs [2] to [3] and press [Ctrl+C] again."
    )


def test_a_selection_with_one_rung_too_few_says_which() -> None:
    check = _check(_copied(HELD[1]), [2, 3])

    assert "That is one rung too few. This step also replaces rung [3]." in _say(check, [2, 3])


def test_the_toolbar_line_keeps_the_doubt_of_an_unknown_program() -> None:
    check = _check(_copied(*HELD[1:4]), [2, 3], others={"subroutines/a.csv": None})

    assert plain(short_check_text(check, [2, 3])) == (
        "You may have copied rungs [2] to [4]: one rung too many. Select rungs [2] to [3]."
    )


def test_a_program_with_unknown_rungs_keeps_too_many_and_too_few() -> None:
    unknown = {"subroutines/a.csv": None}

    many = _check(_copied(*HELD[1:4]), [2, 3], others=unknown)
    few = _check(_copied(HELD[1]), [2, 3], others=unknown)

    assert (many.outcome, many.at) == (Outcome.DIFFERS, (2, 4))
    assert _say(many, [2, 3]) == (
        "The selection does not match. You selected rungs [2] to [4]. That is one rung too "
        "many. Rung [4] is not part of this step. ClickNick does not know the rungs of "
        "subroutines/a.csv in CLICK. The copy may come from there. The clipboard holds what "
        "you copied in CLICK. Select rungs [2] to [3] and press [Ctrl+C] again."
    )
    assert "That is one rung too few. This step also replaces rung [3]." in _say(few, [2, 3])
    assert "ClickNick does not know the rungs of subroutines/a.csv" in _say(few, [2, 3])


@pytest.mark.parametrize(
    ("check", "selected", "line"),
    [
        (CopyCheck(Outcome.MATCH, 2, (2, 3)), [2, 3], ""),
        (
            CopyCheck(Outcome.DIFFERS, 3, (2, 4)),
            [2, 3],
            "You copied rungs [2] to [4]: one rung too many. Select rungs [2] to [3].",
        ),
        (
            CopyCheck(Outcome.DIFFERS, 1, (2, 2)),
            [2, 3],
            "You copied rung [2]: one rung too few. Select rungs [2] to [3].",
        ),
        (
            CopyCheck(Outcome.DIFFERS, 1, (7, 7)),
            [2, 3],
            "You copied rung [7]. Select rungs [2] to [3].",
        ),
        (CopyCheck(Outcome.DIFFERS, 1), [2], "The copy is not rung [2]. Select rung [2]."),
        (
            CopyCheck(Outcome.DIFFERS, 1, has_logic=True),
            [],
            "You copied a rung that is not empty. Select the new empty rung [5].",
        ),
        (
            CopyCheck(Outcome.SAME_ELSEWHERE, 1, elsewhere=(4,)),
            [2],
            "Same rungs also at rung [4]. Check that you selected rung [2].",
        ),
        (
            CopyCheck(Outcome.SAME_ELSEWHERE, 1, unknown=("a.csv",)),
            [2],
            "The same rungs may be in another program. Check that you selected rung [2].",
        ),
        (
            CopyCheck(Outcome.PASTED, 1),
            [2],
            "You copied the new rungs. CLICK may already hold the paste.",
        ),
        (
            CopyCheck(Outcome.UNKNOWN),
            [2],
            "ClickNick cannot read this copy. Check the selection by eye.",
        ),
    ],
)
def test_the_toolbar_line_says_the_result_in_one_line(check, selected, line) -> None:
    assert plain(short_check_text(check, selected, empty=5)) == line


def test_a_copied_end_is_named() -> None:
    held = [*HELD[:2], _ending(End())]
    check = _check(_copied(held[1], held[2]), [2], held=held)

    assert "Rung [3] holds an End instruction." in _say(check, [2])


def test_a_copied_return_from_elsewhere_is_named() -> None:
    check = _check(_copied(_ending(Return())), [2])

    said = _say(check, [2])
    assert "ClickNick does not find them in any program in CLICK." in said
    assert "The copy holds a Return instruction." in said


def test_rungs_copied_in_another_program_are_named_there() -> None:
    check = _check(_copied(*NEW), [2], others={"subroutines/a.csv": NEW})

    assert _say(check, [2]) == (
        "The selection does not match. The copied rungs are not rung [2]. subroutines/a.csv "
        "has the same rungs. The clipboard holds what you copied in CLICK. Select rung "
        "[2] and press [Ctrl+C] again."
    )


def test_a_rung_that_cannot_be_read_falls_back_to_the_eye() -> None:
    assert _say(_check(None, [2]), [2]) == (
        "ClickNick cannot read a rung that you copied, so it cannot check the selection. "
        "The clipboard holds what you copied in CLICK. Compare the selection with the red "
        "rungs by eye."
    )


def test_an_add_step_says_which_empty_rung() -> None:
    match = _check(_copied(empty_rung("")), [])
    assert _say(match, [], empty=3) == (
        "Selection is an empty rung. Check that it is rung [3]. The new rungs are on the "
        "clipboard. Press [Ctrl+V]."
    )

    full = _check(_copied(HELD[0]), [])
    assert _say(full, [], empty=3).startswith(
        "The selection does not match. You copied rung [1]. It is not empty."
    )


def test_a_copy_of_the_new_rungs_warns_not_to_paste_again() -> None:
    assert _say(_check(_copied(*NEW), [2]), [2]) == (
        "You copied the rungs that this step pastes, and CLICK has them nowhere else. So CLICK "
        "may already hold the paste. Do not paste again. If the new rungs are in CLICK, click "
        '"Next".'
    )


# ---------------------------------------------------------------------------
# CopyWatch
# ---------------------------------------------------------------------------


class _Widget:
    """Runs no timer. The test calls the watch's tick itself."""

    def __init__(self) -> None:
        self.timers: list[str] = []
        self.cancelled: list[str] = []

    def after(self, _ms: int, _func) -> str:
        self.timers.append(f"after#{len(self.timers)}")
        return self.timers[-1]

    def after_cancel(self, timer: str) -> None:
        self.cancelled.append(timer)


class _FakeUser32:
    def __init__(self) -> None:
        self.sequence = 5
        self.click_rungs = True

    def GetClipboardSequenceNumber(self) -> int:  # noqa: N802 - the Windows name
        return self.sequence

    def IsClipboardFormatAvailable(self, _format: int) -> bool:  # noqa: N802
        return self.click_rungs


@pytest.fixture
def user32(monkeypatch) -> _FakeUser32:
    fake = _FakeUser32()
    monkeypatch.setattr(clipboard, "_user32", fake)
    return fake


def test_the_watch_checks_each_new_copy_once(user32) -> None:
    copies: list[int] = []
    watch = CopyWatch(_Widget(), lambda: copies.append(user32.sequence))
    watch.start()

    watch._tick()  # Nothing changed since the start
    user32.sequence = 6
    watch._tick()
    watch._tick()  # The same copy

    assert copies == [6]


def test_the_watch_ignores_a_copy_of_anything_else(user32) -> None:
    copies: list[int] = []
    watch = CopyWatch(_Widget(), lambda: copies.append(1))
    watch.start()
    user32.sequence, user32.click_rungs = 6, False

    watch._tick()

    assert copies == []


class _FakeKernel32:
    """Hands out a buffer of this test's own in place of global memory."""

    def __init__(self) -> None:
        self.buffer = ctypes.create_string_buffer(64)

    def GlobalAlloc(self, _flags: int, _size: int) -> int:  # noqa: N802
        return 1

    def GlobalLock(self, _handle: int) -> int:  # noqa: N802
        return ctypes.addressof(self.buffer)

    def GlobalUnlock(self, _handle: int) -> None:  # noqa: N802
        pass


class _WritableUser32(_FakeUser32):
    """Lets copy_to_clipboard write. Each write adds 1 to the change count, as Windows does."""

    def OpenClipboard(self, _owner) -> bool:  # noqa: N802
        return True

    def EmptyClipboard(self) -> bool:  # noqa: N802
        self.sequence += 1
        return True

    def SetClipboardData(self, _format: int, _handle: int) -> int:  # noqa: N802
        self.sequence += 1
        return 1

    def CloseClipboard(self) -> bool:  # noqa: N802
        return True


def test_the_watch_ignores_a_copy_that_clicknick_made(monkeypatch) -> None:
    """Review Changes and Load Ladder CSV both write through copy_to_clipboard."""
    user32 = _WritableUser32()
    monkeypatch.setattr(clipboard, "_user32", user32)
    monkeypatch.setattr(clipboard, "_kernel32", _FakeKernel32())
    copies: list[int] = []
    watch = CopyWatch(_Widget(), lambda: copies.append(user32.sequence))
    watch.start()

    clipboard.copy_to_clipboard(b"rungs", owner_hwnd=0)
    watch._tick()
    user32.sequence += 1  # Then the user copies in CLICK
    watch._tick()

    assert copies == [8]


def test_the_watch_stops_its_timer(user32) -> None:
    widget = _Widget()
    watch = CopyWatch(widget, lambda: None)
    watch.start()
    watch.start()  # Still one timer

    watch.stop()

    assert widget.timers == ["after#0"]
    assert widget.cancelled == ["after#0"]
    assert not watch.running


def test_the_card_draws_keys_and_rung_numbers_as_boxes(tk_root) -> None:
    view = StepCardView(tk_root, {})
    card = StepCard(
        "Replace rung 19",
        message=f"Selection matches. Press {key('Ctrl+V')}.",
        lines=(CardLine(f"In CLICK, click {rung(19)}, then press {key('Shift')}+{key('↓')}."),),
    )

    view.show(card)

    (text,) = view.line_texts

    def shown(first="1.0", last="end-1c") -> str:
        # A no-break space pads each box. Show it as "|" here.
        return text.get(first, last).replace(chr(0xA0), "|")

    assert shown() == "In CLICK, click |19|, then press |Shift|+|↓|."
    boxed = {
        tag: [shown(*pair) for pair in zip(*[iter(text.tag_ranges(tag))] * 2, strict=True)]
        for tag in ("key", "rung")
    }
    assert boxed == {"key": ["|Shift|", "|↓|"], "rung": ["|19|"]}
    assert card.text == (
        "Replace rung 19\nSelection matches. Press [Ctrl+V].\n"
        "In CLICK, click [19], then press [Shift]+[↓]."
    )
    view.destroy()


def test_a_check_result_is_not_a_note(tk_root) -> None:
    opened = []
    view = StepCardView(tk_root, {"notes": lambda: opened.append(True)})
    message = "The selection does not match. You selected rungs [2] to [4]."

    view.show(StepCard("Replace rungs 2 to 3", message=message, check="differs", status="x"))
    assert not view._notes_btn.winfo_ismapped() and view._note_count() == 0

    view.show(StepCard("Replace rungs 2 to 3", message="Click Copy first."))
    assert view._note_count() == 1
    view._notes_btn.invoke()
    assert opened == [True]
    view.destroy()


def test_tests_never_reach_the_real_clipboard() -> None:
    def read_and_hide_errors() -> None:
        try:
            clipboard.read_from_clipboard()
        except Exception:  # As _on_click_copy does
            pass

    with pytest.raises(pytest.fail.Exception, match="real clipboard"):
        read_and_hide_errors()
