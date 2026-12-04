"""The Ctrl+C check of Review Changes: decode a copy, compare it with a step, and say the result."""

from __future__ import annotations

import warnings

import pytest
from laddercodec import Coil, CompareContact, End, Return, Rung, UndecodedCommentWarning, encode

from clicknick.ladder import clipboard
from clicknick.ladder.program import CopiedRungs, decode_copied, empty_rung
from clicknick.services.copy_check import CopyCheck, Outcome, check_copy
from clicknick.views.review_copy_check import CopyWatch, check_text
from clicknick.views.review_step_card import CardLine, StepCard, StepCardView, key, plain, rung


def _rung(coil: str, comment: str | None = None) -> Rung:
    return Rung(conditions=[["-"] * 31], instructions=[Coil(coil)], comment=comment)


def _ending(last) -> Rung:
    return Rung(conditions=[[""] * 31], instructions=[last], comment=None)


def _copied(*rungs: Rung, unread: frozenset[int] = frozenset()) -> CopiedRungs:
    return CopiedRungs(tuple(rungs), unread)


HELD = [_rung("Y001", "Pump"), _rung("Y002", "Fan"), _rung("Y003", "Valve"), _rung("Y004")]
NEW = [_rung("Y009", "Mixer")]


def _check(copied, selected, *, held=HELD, new=NEW, ignore_spacing=True) -> CopyCheck:
    return check_copy(copied, held, selected, new, ignore_spacing=ignore_spacing)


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


def test_the_rungs_that_the_step_pastes_mean_the_paste_may_be_done() -> None:
    assert _check(_copied(*NEW), [2]).outcome is Outcome.PASTED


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
            then="press ⟦Ctrl+V⟧",
            by_eye="Check the selection by eye.",
        )
    )


def test_a_match_names_the_rungs_and_the_key() -> None:
    check = _check(_copied(HELD[1], HELD[2]), [2, 3])

    assert _say(check, [2, 3]) == "Selection matches rungs [2] to [3]. Press [Ctrl+V]."


def test_a_match_of_the_same_rungs_elsewhere_says_only_the_content_matches() -> None:
    held = [_rung("Y001"), _rung("Y002"), _rung("Y001"), _rung("Y002")]
    check = _check(_copied(*held[:2]), [3, 4], held=held)

    assert _say(check, [3, 4]) == (
        "The content matches. CLICK has the same rungs at rung [1] too. Check that you "
        "selected rungs [3] to [4]. Then press [Ctrl+V]."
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


def test_a_copied_end_is_named() -> None:
    held = [*HELD[:2], _ending(End())]
    check = _check(_copied(held[1], held[2]), [2], held=held)

    assert "Rung [3] holds an End instruction." in _say(check, [2])


def test_a_copied_return_from_elsewhere_is_named() -> None:
    check = _check(_copied(_ending(Return())), [2])

    said = _say(check, [2])
    assert "ClickNick does not find them anywhere in main.csv." in said
    assert "The copy holds a Return instruction." in said


def test_a_rung_that_cannot_be_read_falls_back_to_the_eye() -> None:
    assert _say(_check(None, [2]), [2]) == (
        "ClickNick cannot read a rung that you copied, so it cannot check the selection. "
        "The clipboard holds what you copied in CLICK. Check the selection by eye."
    )


def test_an_add_step_says_which_empty_rung() -> None:
    match = _check(_copied(empty_rung("")), [])
    assert _say(match, [], empty=3) == (
        "Selection is an empty rung. Check that it is rung [3]. Then press [Ctrl+V]."
    )

    full = _check(_copied(HELD[0]), [])
    assert _say(full, [], empty=3).startswith(
        "The selection does not match. You copied rung [1]. It is not empty."
    )


def test_a_copy_of_the_new_rungs_warns_not_to_paste_again() -> None:
    assert "do not paste again" in _say(_check(_copied(*NEW), [2]), [2])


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


def test_the_watch_ignores_clicknicks_own_copy(user32) -> None:
    copies: list[int] = []
    watch = CopyWatch(_Widget(), lambda: copies.append(1))
    watch.start()
    user32.sequence = 6

    watch.skip_current()
    watch._tick()

    assert copies == []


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


def test_tests_never_reach_the_real_clipboard() -> None:
    with pytest.raises(AssertionError, match="real clipboard"):
        clipboard.read_from_clipboard()
